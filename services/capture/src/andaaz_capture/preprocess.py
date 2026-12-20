"""Pass 0: normalise any capture input (clips, voice notes, YouTube) into witness-ready artifacts.

Every external tool is invoked with ``subprocess.run([...], shell=False)``. Local paths are made
absolute before they reach ffmpeg/ffprobe (so they can never be parsed as options) and URLs are
passed to yt-dlp after ``--``. Only ``http://`` and ``https://`` URLs are accepted.
"""

from __future__ import annotations

import contextlib
import glob
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import wave
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

import numpy as np
from pydantic import BaseModel, Field

_LOG = logging.getLogger(__name__)

MAX_CHUNK_S = 29.5
MAX_CHUNK_BYTES = 20 * 1024 * 1024
SAMPLE_RATE = 16_000
VAD_FRAME_S = 0.02
MIN_PAUSE_S = 0.25
MIN_CHUNK_S = 8.0
HASH_BLOCK = 1024 * 1024
FRAME_MAX_SIDE = 480
CAPTION_EXTS = (".vtt", ".srt")
CAPTION_LANG_PREFERENCE = ("en", "hi", "kn", "mr", "ta", "te")
SUBPROCESS_TIMEOUT_S = 3600
DOWNLOAD_TIMEOUT_S = 1800
# YouTube serves video and audio as separate streams now; single-file "best[ext=mp4]" is often missing.
YTDLP_FORMAT = "bv*[height<=720][ext=mp4]+ba[ext=m4a]/bv*[height<=720]+ba/b[height<=720]/bv*+ba/b"
YTDLP_SUB_LANGS = "en,hi,kn,mr,ta,te"

_URL_SCHEME = re.compile(r"^([A-Za-z][A-Za-z0-9+.\-]*):")
_FF_BASE = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y"]

# Scale the long side down to 720 (never up) for landscape *and* portrait clips, then force
# even dimensions for libx264.
_SCALE_CHAIN = (
    "scale='if(gt(iw,ih),-2,min(720,iw))':'if(gt(iw,ih),min(720,ih),-2)',"
    "scale=trunc(iw/2)*2:trunc(ih/2)*2"
)


class AudioChunk(BaseModel):
    index: int
    start_s: float
    end_s: float
    path: Path
    size_bytes: int


class FrameMetric(BaseModel):
    t: float
    sharpness: float
    exposure: float
    motion: float


class PreprocessResult(BaseModel):
    capture_id: str
    sha256: str
    modality: Literal["video", "audio_only"]
    source_type: Literal["recording", "youtube"]
    source_uri: str
    duration_s: float
    raw_video_path: Path | None = None
    stab_video_path: Path | None = None
    audio_path: Path | None = None
    audio_chunks: list[AudioChunk] = Field(default_factory=list)
    frames_index: list[FrameMetric] = Field(default_factory=list)
    captions_path: Path | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


# ───────────────────────────── subprocess helpers ─────────────────────────────


def _abs(path: Path | str) -> str:
    """Absolute path string; never starts with ``-`` so tools cannot read it as an option."""
    return str(Path(path).expanduser().resolve())


def _run(cmd: list[str], *, timeout: float = SUBPROCESS_TIMEOUT_S) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            cmd, shell=False, capture_output=True, text=True, check=False, timeout=timeout
        )
    except FileNotFoundError as err:
        raise RuntimeError(f"required tool not found: {cmd[0]}") from err
    except subprocess.TimeoutExpired as err:
        raise RuntimeError(f"{cmd[0]} timed out after {timeout:.0f}s") from err


def _run_checked(cmd: list[str], *, timeout: float = SUBPROCESS_TIMEOUT_S) -> None:
    proc = _run(cmd, timeout=timeout)
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-6:]
        raise RuntimeError(f"{cmd[0]} failed (exit {proc.returncode}): {' | '.join(tail)}")


def _ffmpeg(args: list[str], output: Path | str, *, timeout: float = SUBPROCESS_TIMEOUT_S) -> None:
    """Run ffmpeg; the output path follows ``--`` so it can never be parsed as an option."""
    target = "-" if str(output) == "-" else _abs(output)
    _run_checked([*_FF_BASE, *args, "--", target], timeout=timeout)


def _ff_quote(value: str) -> str:
    """Quote a filtergraph option value (protects ``:`` ``,`` ``[`` ``]`` and spaces in paths)."""
    return "'" + value.replace("'", "'\\''") + "'"


# ───────────────────────────── input validation ─────────────────────────────


def _classify_source(source: Path | str) -> tuple[Literal["url", "file"], str | Path]:
    """Return ``("url", url)`` for http(s) URLs, ``("file", path)`` otherwise; reject other schemes."""
    if isinstance(source, Path):
        return "file", source
    text = str(source).strip()
    if not text:
        raise ValueError("empty source")
    if any(ch in text for ch in "\x00\r\n"):
        raise ValueError("source contains control characters")
    match = _URL_SCHEME.match(text)
    if match and ("://" in text or match.group(1).lower() in {"file", "data", "javascript", "ftp"}):
        scheme = match.group(1).lower()
        if scheme not in ("http", "https"):
            raise ValueError(f"unsupported URL scheme {scheme!r}: only http:// and https:// are allowed")
        parsed = urlparse(text)
        if not parsed.netloc or any(ch.isspace() for ch in text):
            raise ValueError(f"invalid URL: {text!r}")
        return "url", text
    return "file", Path(text)


def _normalize_sources(
    sources: list[Path | str] | tuple[Path | str, ...] | Path | str,
) -> list[tuple[Literal["url", "file"], str | Path]]:
    items = list(sources) if isinstance(sources, list | tuple) else [sources]
    if not items:
        raise ValueError("no sources given")
    classified = [_classify_source(item) for item in items]
    for kind, value in classified:
        if kind == "file":
            path = Path(value).expanduser()
            if not path.is_file():
                raise FileNotFoundError(f"source is not a file: {path}")
    return classified


# ───────────────────────────── probing ─────────────────────────────


def _probe(path: Path) -> dict[str, Any]:
    proc = _run(
        ["ffprobe", "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams", _abs(path)],
        timeout=120,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe could not read {path.name}: not a valid media file")
    try:
        info = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError as err:
        raise RuntimeError(f"ffprobe returned invalid JSON for {path.name}") from err
    if not info.get("streams"):
        raise RuntimeError(f"{path.name} has no media streams")
    return info


def _video_stream(info: dict[str, Any]) -> dict[str, Any] | None:
    for stream in info.get("streams", []):
        if stream.get("codec_type") == "video" and not stream.get("disposition", {}).get("attached_pic"):
            return stream
    return None


def _audio_stream(info: dict[str, Any]) -> dict[str, Any] | None:
    for stream in info.get("streams", []):
        if stream.get("codec_type") == "audio":
            return stream
    return None


def _duration(info: dict[str, Any]) -> float:
    candidates = [info.get("format", {}).get("duration")]
    candidates += [s.get("duration") for s in info.get("streams", [])]
    for value in candidates:
        try:
            seconds = float(value)
        except (TypeError, ValueError):
            continue
        if seconds > 0:
            return seconds
    return 0.0


def _display_size(stream: dict[str, Any]) -> tuple[int, int]:
    width, height = int(stream.get("width") or 0), int(stream.get("height") or 0)
    rotation = 0.0
    with contextlib.suppress(TypeError, ValueError):
        rotation = float(stream.get("tags", {}).get("rotate", 0))
    for side in stream.get("side_data_list", []) or []:
        if "rotation" in side:
            rotation = float(side["rotation"])
    if int(abs(rotation)) % 180 == 90:
        width, height = height, width
    return width, height


def _signature(info: dict[str, Any]) -> tuple[Any, ...]:
    video, audio = _video_stream(info), _audio_stream(info)
    return (
        (video or {}).get("codec_name"),
        (video or {}).get("width"),
        (video or {}).get("height"),
        (video or {}).get("pix_fmt"),
        (video or {}).get("avg_frame_rate"),
        (audio or {}).get("codec_name"),
        (audio or {}).get("sample_rate"),
        (audio or {}).get("channels"),
    )


def _sha256_files(paths: list[Path]) -> str:
    digest = hashlib.sha256()
    for path in paths:
        with path.open("rb") as handle:
            while block := handle.read(HASH_BLOCK):
                digest.update(block)
    return digest.hexdigest()


# ───────────────────────────── download ─────────────────────────────


def _caption_rank(path: Path) -> tuple[int, str]:
    parts = path.stem.split(".")
    lang = parts[-1].split("-")[0].lower() if len(parts) > 1 else ""
    index = CAPTION_LANG_PREFERENCE.index(lang) if lang in CAPTION_LANG_PREFERENCE else 99
    return index, path.name


def _pick_captions(dl_dir: Path) -> Path | None:
    found = [p for p in dl_dir.iterdir() if p.suffix.lower() in CAPTION_EXTS]
    return min(found, key=_caption_rank) if found else None


def _sidecar_captions(media: Path) -> Path | None:
    """``clip.en.vtt`` / ``clip.srt`` next to a local ``clip.mp4`` (a saved YouTube download keeps its captions)."""
    found = [p for p in media.parent.glob(f"{glob.escape(media.stem)}.*") if p.suffix.lower() in CAPTION_EXTS]
    return min(found, key=_caption_rank) if found else None


def _js_runtime_args() -> list[str]:
    """YouTube needs a JS runtime for its challenges; yt-dlp only tries deno unless told otherwise."""
    for name in ("deno", "node", "bun"):
        path = shutil.which(name)
        if path:
            return ["--js-runtimes", f"{name}:{path}"]
    return []


def _download(url: str, dl_dir: Path) -> tuple[Path, Path | None]:
    dl_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable,
        "-m",
        "yt_dlp",
        "-f",
        YTDLP_FORMAT,
        "--write-auto-sub",
        "--write-sub",
        "--sub-lang",
        YTDLP_SUB_LANGS,
        "--sub-format",
        "vtt",
        "--no-playlist",
        "--merge-output-format",
        "mp4",
        "--ignore-errors",  # a rate-limited subtitle (HTTP 429) must not lose the video itself
        *_js_runtime_args(),
        "-o",
        str(dl_dir / "source.%(ext)s"),
        "--",
        url,
    ]
    proc = _run(cmd, timeout=DOWNLOAD_TIMEOUT_S)
    downloaded = any(p.suffix.lower() not in (*CAPTION_EXTS, ".part", ".json", ".ytdl") for p in dl_dir.glob("source.*"))
    if proc.returncode != 0 and not downloaded:
        tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-3:]
        raise RuntimeError(f"yt-dlp failed for {url}: {' | '.join(tail)}")
    media = sorted(
        (
            p
            for p in dl_dir.glob("source.*")
            if p.suffix.lower() not in (*CAPTION_EXTS, ".part", ".json", ".ytdl")
        ),
        key=lambda p: p.stat().st_size,
        reverse=True,
    )
    if not media:
        raise RuntimeError(f"yt-dlp produced no media file for {url}")
    return media[0], _pick_captions(dl_dir)


# ───────────────────────────── concat ─────────────────────────────


def _concat_list_entry(path: Path) -> str:
    return "file '" + _abs(path).replace("'", "'\\''") + "'\n"


def _concat_copy(files: list[Path], out: Path, list_path: Path) -> None:
    list_path.write_text("".join(_concat_list_entry(f) for f in files), encoding="utf-8")
    _ffmpeg(["-f", "concat", "-safe", "0", "-i", _abs(list_path), "-c", "copy"], out)


def _normalize_clip(src: Path, out: Path, *, width: int, height: int, has_audio: bool) -> None:
    """Re-encode one clip to the common concat target (size, 30 fps, H.264/AAC mono)."""
    vf = (
        f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30,format=yuv420p"
    )
    args = ["-i", _abs(src)]
    if has_audio:
        args += ["-map", "0:v:0", "-map", "0:a:0"]
    else:
        args += ["-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono", "-map", "0:v:0", "-map", "1:a:0", "-shortest"]
    args += [
        "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
        "-c:a", "aac", "-ar", "44100", "-ac", "1", "-movflags", "+faststart",
    ]  # fmt: skip
    _ffmpeg(args, out)


def _join_videos(files: list[Path], infos: list[dict[str, Any]], work_dir: Path) -> Path:
    suffix = files[0].suffix or ".mp4"
    out = work_dir / f"joined{suffix}"
    list_path = work_dir / "concat.txt"
    if len({_signature(i) for i in infos}) == 1:
        try:
            _concat_copy(files, out, list_path)
            return out
        except RuntimeError as err:
            _LOG.warning("stream-copy concat failed (%s); re-encoding clips", err)
    first = _video_stream(infos[0]) or {}
    width, height = _display_size(first)
    width, height = min(width or 1280, 1280) // 2 * 2, min(height or 720, 1280) // 2 * 2
    normalized: list[Path] = []
    for index, (path, info) in enumerate(zip(files, infos, strict=True)):
        norm = work_dir / f"norm_{index:03d}.mp4"
        _normalize_clip(path, norm, width=width, height=height, has_audio=_audio_stream(info) is not None)
        normalized.append(norm)
    out = work_dir / "joined.mp4"
    _concat_copy(normalized, out, list_path)
    return out


# ───────────────────────────── audio ─────────────────────────────


def _extract_audio(src: Path, out: Path) -> Path:
    _ffmpeg(["-i", _abs(src), "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE), "-c:a", "flac"], out)
    return out


def _decode_pcm(audio: Path, work_dir: Path) -> np.ndarray:
    """Decode to 16 kHz mono int16 via a temporary WAV (removed afterwards)."""
    fd, tmp_name = tempfile.mkstemp(suffix=".wav", prefix="vad_", dir=work_dir)
    tmp = Path(tmp_name)
    try:
        os.close(fd)
        _ffmpeg(["-i", _abs(audio), "-ac", "1", "-ar", str(SAMPLE_RATE), "-c:a", "pcm_s16le"], tmp)
        with wave.open(str(tmp), "rb") as wav:
            frames = wav.readframes(wav.getnframes())
        return np.frombuffer(frames, dtype="<i2").astype(np.float32)
    finally:
        tmp.unlink(missing_ok=True)


def _vad_pauses(samples: np.ndarray) -> tuple[np.ndarray, np.ndarray, int]:
    """Per-20 ms RMS plus a boolean ``is_pause`` mask using RMS energy and zero-crossing rate."""
    hop = int(SAMPLE_RATE * VAD_FRAME_S)
    n_frames = len(samples) // hop
    if n_frames == 0:
        return np.zeros(0), np.zeros(0, dtype=bool), hop
    framed = samples[: n_frames * hop].reshape(n_frames, hop)
    rms = np.sqrt(np.mean(framed**2, axis=1))
    signs = np.signbit(framed)
    zcr = np.mean(signs[:, 1:] != signs[:, :-1], axis=1)
    kernel = np.ones(5) / 5
    smooth = np.convolve(rms, kernel, mode="same")
    floor, peak = float(np.percentile(smooth, 10)), float(np.percentile(smooth, 95))
    threshold = max(1.5 * floor, 0.06 * peak, 8.0)
    # Weak but noisy frames (fricatives such as "sh", "s") are speech, not pauses.
    speech = (smooth >= threshold) | ((smooth >= 0.6 * threshold) & (zcr >= 0.12))
    return smooth, ~speech, hop


def _pause_runs(is_pause: np.ndarray, min_frames: int) -> list[tuple[int, int]]:
    runs: list[tuple[int, int]] = []
    start: int | None = None
    for index, flag in enumerate(is_pause):
        if flag and start is None:
            start = index
        elif not flag and start is not None:
            if index - start >= min_frames:
                runs.append((start, index))
            start = None
    if start is not None and len(is_pause) - start >= min_frames:
        runs.append((start, len(is_pause)))
    return runs


def _split_points(samples: np.ndarray, max_s: float) -> list[float]:
    """Cut points (seconds) so every chunk is <= ``max_s``, preferring long low-energy pauses."""
    total_s = len(samples) / SAMPLE_RATE
    if total_s <= max_s:
        return []
    rms, is_pause, hop = _vad_pauses(samples)
    frame_s = hop / SAMPLE_RATE
    runs = _pause_runs(is_pause, max(1, int(MIN_PAUSE_S / frame_s)))
    points: list[float] = []
    start = 0.0
    while total_s - start > max_s:
        lo, hi = start + MIN_CHUNK_S, start + max_s
        best: tuple[float, float] | None = None
        for run_start, run_end in runs:
            centre = (run_start + run_end) / 2 * frame_s
            if lo <= centre <= hi:
                length = (run_end - run_start) * frame_s
                # Prefer later cuts (fuller chunks) unless an earlier pause is much longer.
                score = length + 0.05 * (centre - lo)
                if best is None or score > best[0]:
                    best = (score, centre)
        if best is not None:
            cut = best[1]
        else:
            window = slice(int((hi - 6.0) / frame_s), max(int(hi / frame_s), int((hi - 6.0) / frame_s) + 1))
            segment = rms[window]
            cut = (window.start + int(np.argmin(segment))) * frame_s if len(segment) else hi
            cut = min(max(cut, lo), hi)
        points.append(round(cut, 3))
        start = cut
    return points


def _encode_chunk(audio: Path, start_s: float, end_s: float, out: Path) -> None:
    _ffmpeg(
        ["-i", _abs(audio), "-ss", f"{start_s:.3f}", "-t", f"{end_s - start_s:.3f}",
         "-ac", "1", "-ar", str(SAMPLE_RATE), "-c:a", "flac"],
        out,
    )  # fmt: skip


def _chunk_audio(audio: Path, work_dir: Path, *, max_s: float = MAX_CHUNK_S) -> list[AudioChunk]:
    samples = _decode_pcm(audio, work_dir)
    total_s = len(samples) / SAMPLE_RATE
    if total_s <= 0:
        return []
    chunk_dir = work_dir / "chunks"
    if chunk_dir.exists():
        shutil.rmtree(chunk_dir)
    chunk_dir.mkdir(parents=True)
    if total_s <= max_s and audio.stat().st_size <= MAX_CHUNK_BYTES:
        out = chunk_dir / "chunk_000.flac"
        shutil.copyfile(audio, out)
        return [AudioChunk(index=0, start_s=0.0, end_s=round(total_s, 3), path=out, size_bytes=out.stat().st_size)]
    bounds = [0.0, *_split_points(samples, max_s), total_s]
    chunks: list[AudioChunk] = []
    for index, (start, end) in enumerate(zip(bounds[:-1], bounds[1:], strict=True)):
        out = chunk_dir / f"chunk_{index:03d}.flac"
        _encode_chunk(audio, start, end, out)
        chunks.append(
            AudioChunk(index=index, start_s=round(start, 3), end_s=round(end, 3), path=out, size_bytes=out.stat().st_size)
        )
    return chunks


# ───────────────────────────── video ─────────────────────────────


def _plain_scaled_copy(src: Path, out: Path) -> None:
    _ffmpeg(
        ["-i", _abs(src), "-map", "0:v:0", "-map", "0:a:0?", "-vf", _SCALE_CHAIN,
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-ac", "1", "-b:a", "96k", "-movflags", "+faststart"],
        out,
    )  # fmt: skip


def _stabilize(src: Path, out: Path, work_dir: Path) -> str:
    """Two-pass vidstab; falls back to a plain scaled H.264 copy. Returns the method used."""
    trf = work_dir / "transforms.trf"
    try:
        _ffmpeg(
            ["-i", _abs(src), "-map", "0:v:0", "-vf",
             f"vidstabdetect=shakiness=8:accuracy=15:result={_ff_quote(str(trf.resolve()))}", "-f", "null"],
            "-",
        )  # fmt: skip
    except RuntimeError as err:
        _LOG.warning("vidstabdetect failed (%s); using plain scaled copy", err)
        _plain_scaled_copy(src, out)
        return "libx264_scale"
    vf = (
        f"vidstabtransform=input={_ff_quote(str(trf.resolve()))}:smoothing=20,"
        f"unsharp=5:5:0.8:3:3:0.4,{_SCALE_CHAIN}"
    )
    try:
        _ffmpeg(
            ["-i", _abs(src), "-map", "0:v:0", "-map", "0:a:0?", "-vf", vf,
             "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-ac", "1", "-b:a", "96k", "-movflags", "+faststart"],
            out,
        )  # fmt: skip
        return "vidstab"
    except RuntimeError as err:
        _LOG.warning("vidstabtransform failed (%s); using plain scaled copy", err)
        out.unlink(missing_ok=True)
        _plain_scaled_copy(src, out)
        return "libx264_scale"


def _frame_metrics(
    gray_frames: Any, sample_fps: float
) -> list[FrameMetric]:
    import cv2

    metrics: list[FrameMetric] = []
    previous = None
    for index, gray in enumerate(gray_frames):
        sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
        exposure = float(gray.mean())
        motion = 0.0 if previous is None else float(cv2.absdiff(gray, previous).mean())
        metrics.append(
            FrameMetric(t=round(index / sample_fps, 3), sharpness=round(sharpness, 3), exposure=round(exposure, 3), motion=round(motion, 3))
        )
        previous = gray
    return metrics


def _resize_gray(frame: np.ndarray) -> np.ndarray:
    import cv2

    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
    height, width = gray.shape[:2]
    scale = FRAME_MAX_SIDE / max(height, width)
    if scale < 1.0:
        gray = cv2.resize(gray, (max(2, int(width * scale)), max(2, int(height * scale))), interpolation=cv2.INTER_AREA)
    return gray


def _cv2_gray_frames(video: Path, sample_fps: float, duration_s: float) -> list[np.ndarray] | None:
    """Sequentially decode and keep the frame nearest each sample time; ``None`` if cv2 cannot read it."""
    import cv2

    cap = cv2.VideoCapture(_abs(video))
    try:
        if not cap.isOpened():
            return None
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
        if not np.isfinite(fps) or fps <= 0 or fps > 1000:
            return None
        frames: list[np.ndarray] = []
        next_sample = 0
        index = 0
        while True:
            if not cap.grab():
                break
            target = int(round(next_sample / sample_fps * fps))
            if index >= target:
                ok, frame = cap.retrieve()
                if not ok:
                    break
                frames.append(_resize_gray(frame))
                next_sample += 1
            index += 1
        if not frames:
            return None
        return frames
    finally:
        cap.release()


def _ffmpeg_gray_frames(video: Path, size: tuple[int, int], sample_fps: float) -> list[np.ndarray]:
    width, height = size
    cmd = [
        *_FF_BASE, "-i", _abs(video), "-map", "0:v:0",
        "-vf", f"fps={sample_fps},scale={width}:{height}",
        "-pix_fmt", "gray", "-f", "rawvideo", "--", "-",
    ]  # fmt: skip
    proc = subprocess.run(cmd, shell=False, capture_output=True, check=False, timeout=SUBPROCESS_TIMEOUT_S)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg frame decode failed: {proc.stderr.decode(errors='replace')[-300:]}")
    size_bytes = width * height
    data = np.frombuffer(proc.stdout, dtype=np.uint8)
    count = len(data) // size_bytes
    return [data[i * size_bytes : (i + 1) * size_bytes].reshape(height, width) for i in range(count)]


def _score_frames(video: Path, info: dict[str, Any], sample_fps: float, duration_s: float) -> list[FrameMetric]:
    frames: list[np.ndarray] | None = None
    try:
        frames = _cv2_gray_frames(video, sample_fps, duration_s)
    except Exception as err:  # cv2 can raise on odd containers; ffmpeg is the safety net
        _LOG.warning("cv2 could not decode %s (%s); using ffmpeg", video.name, err)
    if frames is None:
        stream = _video_stream(info) or {}
        width, height = _display_size(stream)
        scale = FRAME_MAX_SIDE / max(width, height, 1)
        width, height = max(2, int(width * min(scale, 1.0)) // 2 * 2), max(2, int(height * min(scale, 1.0)) // 2 * 2)
        frames = _ffmpeg_gray_frames(video, (width, height), sample_fps)
    return _frame_metrics(frames, sample_fps)


# ───────────────────────────── entry point ─────────────────────────────


def preprocess_input(
    sources: list[Path | str] | Path | str,
    work_dir: Path,
    *,
    stabilize: bool = True,
    frame_sample_fps: float = 1.0,
    capture_id: str | None = None,
) -> PreprocessResult:
    """Normalise clips, voice notes or http(s) URLs into a :class:`PreprocessResult`.

    With ``stabilize=False`` the model-input proxy ``stab_720p.mp4`` is still produced (a plain
    scaled H.264 copy) so witnesses always receive an mp4; the raw original is never modified.
    """
    if frame_sample_fps <= 0:
        raise ValueError("frame_sample_fps must be > 0")
    classified = _normalize_sources(sources)
    work_dir = Path(work_dir).expanduser().resolve()
    work_dir.mkdir(parents=True, exist_ok=True)

    files: list[Path] = []
    captions_path: Path | None = None
    urls: list[str] = []
    for index, (kind, value) in enumerate(classified):
        if kind == "url":
            media, captions = _download(str(value), work_dir / "download" / f"{index:02d}")
            urls.append(str(value))
            files.append(media)
            captions_path = captions_path or captions
        else:
            local = Path(value).expanduser().resolve()
            files.append(local)
            captions_path = captions_path or _sidecar_captions(local)

    infos = [_probe(f) for f in files]
    has_video = [_video_stream(i) is not None for i in infos]
    if any(has_video) and not all(has_video):
        raise ValueError("cannot mix video and audio-only sources in one capture")
    modality: Literal["video", "audio_only"] = "video" if all(has_video) else "audio_only"
    source_type: Literal["recording", "youtube"] = "youtube" if urls else "recording"
    sha256 = _sha256_files(files)
    cid = capture_id or f"c_{sha256[:12]}"
    warnings: list[str] = []

    raw_video_path: Path | None = None
    stab_video_path: Path | None = None
    audio_path: Path | None = None
    stab_method = "none"
    frames_index: list[FrameMetric] = []
    primary_info = infos[0]

    if modality == "video":
        if len(files) == 1:
            raw_video_path = files[0]
        else:
            raw_video_path = _join_videos(files, infos, work_dir)
            primary_info = _probe(raw_video_path)
        if _audio_stream(primary_info) is not None:
            audio_path = _extract_audio(raw_video_path, work_dir / "audio.flac")
        else:
            warnings.append("no audio stream: speech witnesses will be skipped")
        stab_video_path = work_dir / "stab_720p.mp4"
        if stabilize:
            stab_method = _stabilize(raw_video_path, stab_video_path, work_dir)
        else:
            _plain_scaled_copy(raw_video_path, stab_video_path)
            stab_method = "libx264_scale"
        duration_s = _duration(primary_info)
        try:
            frames_index = _score_frames(raw_video_path, primary_info, frame_sample_fps, duration_s)
        except RuntimeError as err:
            warnings.append(f"frame scoring failed: {err}")
        (work_dir / "frames_index.json").write_text(
            json.dumps([m.model_dump() for m in frames_index]), encoding="utf-8"
        )
    else:
        audio_path = work_dir / "audio.flac"
        if len(files) == 1:
            _extract_audio(files[0], audio_path)
        else:
            parts: list[Path] = []
            for index, path in enumerate(files):
                part = work_dir / f"part_{index:03d}.flac"
                _extract_audio(path, part)
                parts.append(part)
            _concat_copy(parts, audio_path, work_dir / "concat.txt")
        duration_s = _duration(_probe(audio_path))

    chunks: list[AudioChunk] = []
    if audio_path is not None:
        chunks = _chunk_audio(audio_path, work_dir)
        if duration_s <= 0 and chunks:
            duration_s = chunks[-1].end_s

    video_stream = _video_stream(primary_info)
    audio_stream = _audio_stream(primary_info)
    metadata: dict[str, Any] = {
        "work_dir": str(work_dir),
        "sources": [str(v) for _, v in classified],
        "n_sources": len(files),
        "stabilized": stab_method == "vidstab",
        "stabilizer": stab_method,
        "has_audio": audio_stream is not None,
        "warnings": warnings,
    }
    if video_stream:
        width, height = _display_size(video_stream)
        metadata.update(width=width, height=height, video_codec=video_stream.get("codec_name"),
                        fps=video_stream.get("avg_frame_rate"), portrait=height > width)  # fmt: skip
    if audio_stream:
        metadata.update(audio_codec=audio_stream.get("codec_name"), audio_sample_rate=audio_stream.get("sample_rate"))

    return PreprocessResult(
        capture_id=cid,
        sha256=sha256,
        modality=modality,
        source_type=source_type,
        source_uri=urls[0] if urls else str(files[0]),
        duration_s=round(duration_s, 3),
        raw_video_path=raw_video_path,
        stab_video_path=stab_video_path,
        audio_path=audio_path,
        audio_chunks=chunks,
        frames_index=frames_index,
        captions_path=captions_path,
        metadata=metadata,
    )


# ───────────────────────────── extraction helpers ─────────────────────────────


def _result_work_dir(result: PreprocessResult) -> Path:
    work_dir = result.metadata.get("work_dir")
    if work_dir:
        return Path(work_dir)
    return Path(tempfile.mkdtemp(prefix=f"andaaz_{result.capture_id}_"))


def extract_sharpest_frame(
    result: PreprocessResult,
    t: float,
    window_s: float = 1.5,
    out_path: Path | None = None,
    use_raw: bool = True,
) -> tuple[float, Path]:
    """Extract the sharpest scored frame within ``t ± window_s`` (RAW video by default)."""
    if result.modality != "video":
        raise ValueError("audio_only capture has no frames")
    video = (result.raw_video_path if use_raw else result.stab_video_path) or result.raw_video_path
    video = video or result.stab_video_path
    if video is None:
        raise ValueError("capture has no video file")
    horizon = max(result.duration_s - 0.05, 0.0) if result.duration_s > 0 else None

    candidates = [f for f in result.frames_index if t - window_s <= f.t <= t + window_s]
    usable = [f for f in candidates if 8.0 <= f.exposure <= 247.0] or candidates
    best_t = max(usable, key=lambda f: f.sharpness).t if usable else max(t, 0.0)
    if horizon is not None:
        best_t = min(best_t, horizon)

    if out_path is None:
        frames_dir = _result_work_dir(result) / "frames"
        frames_dir.mkdir(parents=True, exist_ok=True)
        out_path = frames_dir / f"frame_{int(round(best_t * 1000)):08d}.jpg"
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    last_error: RuntimeError | None = None
    # Seeking right at the end of a stream can yield no frame; step back until one decodes.
    for attempt in dict.fromkeys(max(best_t - back, 0.0) for back in (0.0, 0.2, 0.5, 1.0, best_t)):
        out_path.unlink(missing_ok=True)
        try:
            _ffmpeg(["-ss", f"{attempt:.3f}", "-i", _abs(video), "-frames:v", "1", "-q:v", "2"], out_path)
        except RuntimeError as err:
            last_error = err
            continue
        if out_path.is_file() and out_path.stat().st_size > 0:
            return attempt, out_path
    raise RuntimeError(f"no frame could be extracted near t={best_t:.2f}s: {last_error}")


def extract_clip(
    video_path: Path,
    t0: float,
    t1: float,
    out_path: Path,
    *,
    max_width: int = 720,
    fps: int | None = None,
) -> Path:
    """Cut ``[t0, t1]`` as an H.264/AAC mp4 with even dimensions (never upscaled)."""
    if t1 <= t0:
        raise ValueError(f"t1 ({t1}) must be greater than t0 ({t0})")
    if max_width < 2:
        raise ValueError("max_width must be >= 2")
    vf = f"scale='min({int(max_width)},iw)':-2,scale=trunc(iw/2)*2:trunc(ih/2)*2"
    if fps:
        vf += f",fps={int(fps)}"
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    _ffmpeg(
        ["-ss", f"{max(t0, 0.0):.3f}", "-i", _abs(video_path), "-t", f"{t1 - max(t0, 0.0):.3f}",
         "-map", "0:v:0", "-map", "0:a:0?", "-vf", vf,
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-ac", "1", "-b:a", "96k", "-movflags", "+faststart"],
        out_path,
    )  # fmt: skip
    return out_path


def extract_audio_clip(audio_or_video: Path, t0: float, t1: float, out_path: Path) -> Path:
    """Cut ``[t0, t1]`` of the audio track as a mono AAC ``.m4a`` voice clip."""
    if t1 <= t0:
        raise ValueError(f"t1 ({t1}) must be greater than t0 ({t0})")
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    _ffmpeg(
        ["-ss", f"{max(t0, 0.0):.3f}", "-i", _abs(audio_or_video), "-t", f"{t1 - max(t0, 0.0):.3f}",
         "-vn", "-ac", "1", "-c:a", "aac", "-b:a", "64k"],
        out_path,
    )  # fmt: skip
    return out_path
