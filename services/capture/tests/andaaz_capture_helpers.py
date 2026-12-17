"""Shared builders for the andaaz_capture tests (ffmpeg media, fake prep results, envelopes)."""

from __future__ import annotations

import subprocess
import wave
from pathlib import Path
from typing import Any

import numpy as np

from andaaz_capture.preprocess import AudioChunk, FrameMetric, PreprocessResult
from andaaz_common import WitnessEnvelope, WitnessItem

FF = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y"]


def ffmpeg(*args: str) -> None:
    subprocess.run([*FF, *args], shell=False, check=True, capture_output=True, text=True)


def ffprobe_json(path: Path) -> dict[str, Any]:
    import json

    out = subprocess.run(
        ["ffprobe", "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams", str(path)],
        shell=False,
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return json.loads(out)


def video_size(path: Path) -> tuple[int, int]:
    stream = next(s for s in ffprobe_json(path)["streams"] if s["codec_type"] == "video")
    return int(stream["width"]), int(stream["height"])


def media_duration(path: Path) -> float:
    return float(ffprobe_json(path)["format"]["duration"])


def make_video(
    path: Path,
    *,
    width: int = 320,
    height: int = 180,
    duration: float = 2.0,
    fps: int = 10,
    audio: bool = True,
    noise: bool = True,
) -> Path:
    """Synthetic clip: test pattern (+ temporal noise) with an optional sine track."""
    vf = "noise=alls=18:allf=t" if noise else "null"
    args = ["-f", "lavfi", "-i", f"testsrc2=s={width}x{height}:r={fps}:d={duration}"]
    if audio:
        args += ["-f", "lavfi", "-i", f"sine=frequency=330:sample_rate=44100:duration={duration}"]
    args += ["-vf", vf, "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"]
    if audio:
        args += ["-c:a", "aac", "-shortest"]
    ffmpeg(*args, str(path))
    return path


def make_scene_video(path: Path, *, duration: float = 6.0, with_audio: bool = True) -> Path:
    """A warm-grey table with a blue-brown 'pan' box, large enough for the CPU metrology."""
    args = [
        "-f", "lavfi", "-i",
        f"color=c=0xC8BEB4:s=640x480:r=5:d={duration},"
        "drawbox=x=170:y=200:w=300:h=120:color=0x3C5AA0:t=fill",
    ]  # fmt: skip
    if with_audio:
        args += ["-f", "lavfi", "-i", f"sine=frequency=220:sample_rate=44100:duration={duration}"]
    args += ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"]
    if with_audio:
        args += ["-c:a", "aac", "-shortest"]
    ffmpeg(*args, str(path))
    return path


def write_speechlike_wav(
    path: Path, segments: list[tuple[float, bool]], *, sample_rate: int = 16_000, seed: int = 7
) -> list[tuple[float, float]]:
    """Mono WAV from ``(seconds, is_speech)`` runs; returns the silent intervals in seconds."""
    rng = np.random.default_rng(seed)
    parts: list[np.ndarray] = []
    pauses: list[tuple[float, float]] = []
    cursor = 0.0
    for seconds, speech in segments:
        n = int(seconds * sample_rate)
        if speech:
            t = np.arange(n) / sample_rate
            tone = np.sin(2 * np.pi * 180 * t) * (0.5 + 0.3 * np.sin(2 * np.pi * 3 * t))
            parts.append((0.6 * tone + 0.2 * rng.standard_normal(n)) * 9000)
        else:
            parts.append(rng.standard_normal(n) * 2.0)
            pauses.append((cursor, cursor + seconds))
        cursor += seconds
    samples = np.concatenate(parts).clip(-32768, 32767).astype("<i2")
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(samples.tobytes())
    return pauses


def word_env(
    witness: str,
    words: list[tuple[str, float, float, float]],
    *,
    capture_id: str = "c_test",
    status: str = "done",
) -> WitnessEnvelope:
    return WitnessEnvelope(
        witness=witness,
        capture_id=capture_id,
        status=status,  # type: ignore[arg-type]
        items=[
            WitnessItem(t=s, t_end=e, kind="word", data={"word": w}, confidence=c)
            for w, s, e, c in words
        ],
    )


def sequence(
    words: str, *, start: float = 0.0, step: float = 0.5, conf: float = 0.9, shift: float = 0.0
) -> list[tuple[str, float, float, float]]:
    return [
        (w, start + i * step + shift, start + i * step + shift + 0.4, conf)
        for i, w in enumerate(words.split())
    ]


def fake_prep(
    tmp_path: Path,
    *,
    modality: str = "video",
    duration: float = 30.0,
    video: Path | None = None,
    audio: bool = True,
    capture_id: str = "c_fake",
    sha256: str = "ab" * 32,
    chunks: int = 1,
) -> PreprocessResult:
    """A ``PreprocessResult`` without running ffmpeg; media files are placeholders unless given."""
    audio_path = None
    audio_chunks: list[AudioChunk] = []
    if audio:
        audio_path = tmp_path / "audio.flac"
        audio_path.write_bytes(b"fLaC-placeholder")
        step = duration / chunks
        for i in range(chunks):
            path = tmp_path / f"chunk_{i:03d}.flac"
            path.write_bytes(f"fLaC-chunk-{i}".encode())
            audio_chunks.append(
                AudioChunk(index=i, start_s=i * step, end_s=(i + 1) * step, path=path, size_bytes=16)
            )
    is_video = modality == "video"
    return PreprocessResult(
        capture_id=capture_id,
        sha256=sha256,
        modality=modality,  # type: ignore[arg-type]
        source_type="recording",
        source_uri=str(video or tmp_path / "source.mp4"),
        duration_s=duration,
        raw_video_path=video if is_video else None,
        stab_video_path=video if is_video else None,
        audio_path=audio_path,
        audio_chunks=audio_chunks,
        frames_index=[
            FrameMetric(t=float(i), sharpness=100.0 + i, exposure=120.0, motion=1.0)
            for i in range(int(duration))
        ]
        if is_video
        else [],
        metadata={"work_dir": str(tmp_path)},
    )
