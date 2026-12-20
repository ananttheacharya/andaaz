from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from andaaz_capture_helpers import (
    ffprobe_json,
    make_video,
    media_duration,
    video_size,
    write_speechlike_wav,
)

from andaaz_capture import preprocess
from andaaz_capture.preprocess import (
    PreprocessResult,
    extract_audio_clip,
    extract_clip,
    extract_sharpest_frame,
    preprocess_input,
)
from andaaz_common import REPO_ROOT

REAL_CLIP = REPO_ROOT / "eval" / "data" / "videos" / "cc_dosa_crispy.webm"
PKG = Path(preprocess.__file__).parent


def _assert_video_result(result: PreprocessResult, work: Path) -> None:
    assert result.modality == "video"
    assert result.raw_video_path is not None and result.raw_video_path.is_file()
    assert result.stab_video_path is not None and result.stab_video_path.is_file()
    assert len(result.sha256) == 64
    assert result.frames_index and result.frames_index[0].t == 0.0
    assert (work / "frames_index.json").is_file()


@pytest.mark.skipif(not REAL_CLIP.is_file(), reason="eval clip not downloaded")
def test_real_portrait_webm(tmp_path: Path) -> None:
    result = preprocess_input(REAL_CLIP, tmp_path / "w", stabilize=True)
    _assert_video_result(result, tmp_path / "w")
    assert result.source_type == "recording"
    assert result.duration_s == pytest.approx(2.84, abs=0.2)
    assert video_size(result.stab_video_path) == (720, 1280)  # type: ignore[arg-type]
    assert result.raw_video_path == REAL_CLIP.resolve()  # raw original is never rewritten
    assert result.metadata["portrait"] is True
    # vidstab wrote its transforms inside work_dir, not the CWD.
    if result.metadata["stabilizer"] == "vidstab":
        assert (tmp_path / "w" / "transforms.trf").is_file()
    assert len(result.audio_chunks) == 1
    assert result.audio_chunks[0].path.name == "chunk_000.flac"
    assert result.audio_path is not None and result.audio_path.suffix == ".flac"
    info = ffprobe_json(result.audio_path)["streams"][0]
    assert (info["sample_rate"], info["channels"]) == ("16000", 1)


@pytest.mark.parametrize(
    ("size", "expected"),
    [
        ((298, 168), (298, 168)),  # tiny: never upscaled, already even
        ((360, 640), (360, 640)),  # portrait phone clip stays portrait
        ((1440, 810), (1280, 720)),  # landscape: short side capped at 720
    ],
)
def test_stabilised_size_rules(tmp_path: Path, size: tuple[int, int], expected: tuple[int, int]) -> None:
    clip = make_video(tmp_path / "in.mp4", width=size[0], height=size[1], duration=1.5, fps=10)
    result = preprocess_input(clip, tmp_path / "w", stabilize=True)
    _assert_video_result(result, tmp_path / "w")
    assert video_size(result.stab_video_path) == expected  # type: ignore[arg-type]
    assert expected[0] % 2 == 0 and expected[1] % 2 == 0


def test_stabilize_false_still_produces_model_proxy(tmp_path: Path, landscape_clip: Path) -> None:
    result = preprocess_input(landscape_clip, tmp_path / "w", stabilize=False)
    assert result.metadata["stabilized"] is False
    assert result.stab_video_path is not None and result.stab_video_path.is_file()
    assert not (tmp_path / "w" / "transforms.trf").exists()


def test_vidstab_failure_falls_back_to_plain_copy(
    tmp_path: Path, landscape_clip: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_run = preprocess._run

    def failing(cmd: list[str], **kw: object) -> subprocess.CompletedProcess[str]:
        if "-vf" in cmd and "vidstab" in cmd[cmd.index("-vf") + 1]:
            return subprocess.CompletedProcess(cmd, 1, "", "vidstab unavailable")
        return real_run(cmd, **kw)  # type: ignore[arg-type]

    monkeypatch.setattr(preprocess, "_run", failing)
    result = preprocess_input(landscape_clip, tmp_path / "w", stabilize=True)
    assert result.metadata["stabilizer"] == "libx264_scale"
    assert result.stab_video_path is not None and result.stab_video_path.stat().st_size > 0


def test_silent_video_has_no_audio(tmp_path: Path) -> None:
    clip = make_video(tmp_path / "silent.mp4", audio=False, duration=1.5)
    result = preprocess_input(clip, tmp_path / "w", stabilize=False)
    assert result.modality == "video"
    assert result.audio_path is None
    assert result.audio_chunks == []
    assert result.metadata["has_audio"] is False
    assert result.frames_index


def test_audio_only_voice_note(tmp_path: Path) -> None:
    wav = tmp_path / "note.wav"
    write_speechlike_wav(wav, [(2.0, True), (0.6, False), (3.0, True)])
    result = preprocess_input(wav, tmp_path / "w")
    assert result.modality == "audio_only"
    assert result.raw_video_path is None and result.stab_video_path is None
    assert result.frames_index == []
    assert result.duration_s == pytest.approx(5.6, abs=0.2)
    assert len(result.audio_chunks) == 1
    assert result.capture_id == f"c_{result.sha256[:12]}"


def test_cover_art_mp3_counts_as_audio_only(tmp_path: Path) -> None:
    from andaaz_capture_helpers import ffmpeg

    cover = tmp_path / "cover.png"
    ffmpeg("-f", "lavfi", "-i", "color=c=red:s=64x64:d=1", "-frames:v", "1", str(cover))
    mp3 = tmp_path / "note.mp3"
    ffmpeg(
        "-f", "lavfi", "-i", "sine=frequency=300:duration=2", "-i", str(cover),
        "-map", "0:a", "-map", "1:v", "-c:a", "libmp3lame", "-c:v", "mjpeg",
        "-disposition:v", "attached_pic", str(mp3),
    )  # fmt: skip
    streams = ffprobe_json(mp3)["streams"]
    assert any(s["codec_type"] == "video" for s in streams)  # cover art really is a video stream
    result = preprocess_input(mp3, tmp_path / "w")
    assert result.modality == "audio_only"


def test_65s_voice_note_is_split_at_pauses(tmp_path: Path) -> None:
    wav = tmp_path / "long_note.wav"
    plan: list[tuple[float, bool]] = []
    for burst in (5.0, 6.0, 4.5, 7.0, 5.5, 6.5, 4.0, 5.0, 6.0, 4.5, 5.0):
        plan += [(burst, True), (0.7, False)]
    pauses = write_speechlike_wav(wav, plan)
    total = sum(s for s, _ in plan)
    assert total > 60
    result = preprocess_input(wav, tmp_path / "w")
    chunks = result.audio_chunks
    assert len(chunks) >= 3
    assert all(c.end_s - c.start_s <= 29.5 + 1e-6 for c in chunks)
    assert all(c.size_bytes <= 20 * 1024 * 1024 and c.path.is_file() for c in chunks)
    assert chunks[0].start_s == 0.0
    assert all(b.start_s == a.end_s for a, b in zip(chunks, chunks[1:], strict=False))
    assert chunks[-1].end_s == pytest.approx(total, abs=0.1)
    assert [c.index for c in chunks] == list(range(len(chunks)))
    for chunk in chunks:  # decoded flac really is <= 30 s
        assert media_duration(chunk.path) <= 30.0
    # every internal cut lands inside a silence, so no word is cut in half
    for cut in (c.start_s for c in chunks[1:]):
        assert any(lo - 0.05 <= cut <= hi + 0.05 for lo, hi in pauses), cut


def test_continuous_audio_without_pauses_is_hard_cut(tmp_path: Path) -> None:
    wav = tmp_path / "drone.wav"
    write_speechlike_wav(wav, [(70.0, True)])
    result = preprocess_input(wav, tmp_path / "w")
    assert len(result.audio_chunks) >= 3
    assert all(c.end_s - c.start_s <= 29.5 + 1e-6 for c in result.audio_chunks)


def test_concatenate_matching_clips_uses_stream_copy(tmp_path: Path) -> None:
    a = make_video(tmp_path / "a.mp4", duration=1.5)
    b = make_video(tmp_path / "b.mp4", duration=1.5)
    result = preprocess_input([a, b], tmp_path / "w", stabilize=False)
    assert result.metadata["n_sources"] == 2
    assert result.raw_video_path is not None and result.raw_video_path.name == "joined.mp4"
    assert result.duration_s == pytest.approx(3.0, abs=0.3)
    # the cache key covers every input file
    single = preprocess_input(a, tmp_path / "w2", stabilize=False)
    assert single.sha256 != result.sha256


def test_concatenate_mismatched_clips_reencodes(tmp_path: Path) -> None:
    landscape = make_video(tmp_path / "a.mp4", width=320, height=180, duration=1.5)
    portrait_silent = make_video(tmp_path / "b.mp4", width=180, height=320, duration=1.5, audio=False)
    result = preprocess_input([landscape, portrait_silent], tmp_path / "w", stabilize=False)
    assert result.modality == "video"
    assert result.duration_s == pytest.approx(3.0, abs=0.4)
    assert result.audio_path is not None  # silent clip got a silent track so the join has audio


def test_mixing_video_and_audio_is_rejected(tmp_path: Path, landscape_clip: Path) -> None:
    wav = tmp_path / "note.wav"
    write_speechlike_wav(wav, [(1.0, True)])
    with pytest.raises(ValueError, match="mix"):
        preprocess_input([landscape_clip, wav], tmp_path / "w")


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ftp://example.com/video.mp4",
        "FILE:///etc/passwd",
        "javascript:alert(1)",
        "data:text/plain;base64,AAAA",
        "gopher://example.com/x",
    ],
)
def test_non_http_urls_are_rejected(tmp_path: Path, url: str) -> None:
    with pytest.raises(ValueError, match="scheme"):
        preprocess_input(url, tmp_path / "w")
    assert not (tmp_path / "w" / "download").exists()


def test_malformed_http_url_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="invalid URL"):
        preprocess_input("https://", tmp_path / "w")
    with pytest.raises(ValueError, match="invalid URL"):
        preprocess_input("https://example.com/a b", tmp_path / "w")


def test_missing_and_empty_sources(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        preprocess_input(tmp_path / "nope.mp4", tmp_path / "w")
    with pytest.raises(ValueError, match="no sources"):
        preprocess_input([], tmp_path / "w")
    with pytest.raises(ValueError, match="frame_sample_fps"):
        preprocess_input(tmp_path / "x", tmp_path / "w", frame_sample_fps=0)


def test_dash_prefixed_filename_cannot_inject_options(tmp_path: Path) -> None:
    clip = make_video(tmp_path / "-i.mp4", duration=1.0)
    result = preprocess_input(clip, tmp_path / "w", stabilize=False)
    assert result.modality == "video"


def test_youtube_download_uses_double_dash_and_argument_list(
    tmp_path: Path, landscape_clip: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    url = "https://www.youtube.com/watch?v=abc123"
    seen: dict[str, list[str]] = {}
    real_run = preprocess._run

    def fake_run(cmd: list[str], **kw: object) -> subprocess.CompletedProcess[str]:
        if "yt_dlp" in cmd:
            seen["cmd"] = cmd
            dl = Path(cmd[cmd.index("-o") + 1]).parent
            dl.mkdir(parents=True, exist_ok=True)
            (dl / "source.mp4").write_bytes(landscape_clip.read_bytes())
            (dl / "source.en.vtt").write_text("WEBVTT\n\n00:00:00.000 --> 00:00:01.000\nhello world\n")
            (dl / "source.hi.vtt").write_text("WEBVTT\n\n00:00:00.000 --> 00:00:01.000\nnamaste\n")
            return subprocess.CompletedProcess(cmd, 0, "", "")
        return real_run(cmd, **kw)  # type: ignore[arg-type]

    monkeypatch.setattr(preprocess, "_run", fake_run)
    result = preprocess_input(url, tmp_path / "w", stabilize=False)
    cmd = seen["cmd"]
    assert cmd[-2:] == ["--", url]
    assert cmd[1:3] == ["-m", "yt_dlp"]
    # YouTube serves separate video/audio streams: ask for them and merge, never a single-file-only format.
    assert cmd[cmd.index("-f") + 1] == preprocess.YTDLP_FORMAT and "+ba" in preprocess.YTDLP_FORMAT
    assert cmd[cmd.index("--merge-output-format") + 1] == "mp4" and "--ignore-errors" in cmd
    assert cmd[cmd.index("--sub-lang") + 1] == "en,hi,kn,mr,ta,te"
    assert result.source_type == "youtube"
    assert result.source_uri == url
    assert result.captions_path is not None and result.captions_path.name == "source.en.vtt"


def test_youtube_subtitle_error_keeps_the_video(tmp_path: Path, landscape_clip: Path,
                                                monkeypatch: pytest.MonkeyPatch) -> None:
    """yt-dlp exits non-zero when only the subtitles failed (HTTP 429); the downloaded video still counts."""
    def fake_run(cmd: list[str], **kw: object) -> subprocess.CompletedProcess[str]:
        if "yt_dlp" in cmd:
            dl = Path(cmd[cmd.index("-o") + 1]).parent
            dl.mkdir(parents=True, exist_ok=True)
            (dl / "source.mp4").write_bytes(landscape_clip.read_bytes())
            return subprocess.CompletedProcess(cmd, 1, "", "ERROR: Unable to download video subtitles: HTTP Error 429")
        return real_run(cmd, **kw)  # type: ignore[arg-type]

    real_run = preprocess._run
    monkeypatch.setattr(preprocess, "_run", fake_run)
    result = preprocess_input("https://youtu.be/abc", tmp_path / "w", stabilize=False)
    assert result.source_type == "youtube" and result.captions_path is None


def test_youtube_download_failure_is_a_clean_runtime_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake_run(cmd: list[str], **kw: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(cmd, 1, "", "ERROR: Video unavailable")

    monkeypatch.setattr(preprocess, "_run", fake_run)
    with pytest.raises(RuntimeError, match="yt-dlp failed.*Video unavailable"):
        preprocess_input("https://youtu.be/xyz", tmp_path / "w")


def test_package_never_uses_shell_true() -> None:
    offenders = [str(p) for p in PKG.rglob("*.py") if "shell=True" in p.read_text(encoding="utf-8")]
    assert offenders == []


# ───────────────────────────── extraction helpers ─────────────────────────────


def test_extract_sharpest_frame_prefers_sharpest_in_window(tmp_path: Path, landscape_clip: Path) -> None:
    from andaaz_capture.preprocess import FrameMetric

    prep = preprocess_input(landscape_clip, tmp_path / "w", stabilize=False, frame_sample_fps=2.0)
    prep.frames_index = [
        FrameMetric(t=0.0, sharpness=10.0, exposure=100.0, motion=0.0),
        FrameMetric(t=0.5, sharpness=500.0, exposure=100.0, motion=0.0),
        FrameMetric(t=1.0, sharpness=900.0, exposure=250.0, motion=0.0),  # blown out: skipped
        FrameMetric(t=1.5, sharpness=300.0, exposure=100.0, motion=0.0),
    ]
    t, path = extract_sharpest_frame(prep, 0.8, window_s=1.0)
    assert t == 0.5
    assert path.suffix == ".jpg" and path.stat().st_size > 500
    assert path.parent == tmp_path / "w" / "frames"
    import cv2

    image = cv2.imread(str(path))
    assert image is not None and image.shape[:2] == (180, 320)  # exact frame from the RAW video

    out = tmp_path / "custom" / "f.jpg"
    t2, path2 = extract_sharpest_frame(prep, 0.8, window_s=1.0, out_path=out, use_raw=False)
    assert path2 == out and out.is_file() and t2 == 0.5


def test_extract_sharpest_frame_falls_back_to_clamped_t(tmp_path: Path, landscape_clip: Path) -> None:
    prep = preprocess_input(landscape_clip, tmp_path / "w", stabilize=False)
    prep.frames_index = []
    t, path = extract_sharpest_frame(prep, 99.0)
    assert prep.duration_s - 0.6 <= t <= prep.duration_s - 0.04  # clamped, then stepped back to a real frame
    assert path.is_file()
    t0, _ = extract_sharpest_frame(prep, -5.0)
    assert t0 == 0.0


def test_extract_sharpest_frame_rejects_audio_only(tmp_path: Path) -> None:
    wav = tmp_path / "n.wav"
    write_speechlike_wav(wav, [(1.0, True)])
    prep = preprocess_input(wav, tmp_path / "w")
    with pytest.raises(ValueError, match="audio_only"):
        extract_sharpest_frame(prep, 0.5)


def test_extract_clip_scales_and_keeps_even_dimensions(tmp_path: Path) -> None:
    src = make_video(tmp_path / "p.mp4", width=360, height=640, duration=3.0, fps=10)
    clip = extract_clip(src, 0.5, 2.0, tmp_path / "out" / "c.mp4", max_width=200, fps=5)
    assert clip.is_file()
    width, height = video_size(clip)
    assert (width, height) == (200, 356)
    streams = {s["codec_type"]: s for s in ffprobe_json(clip)["streams"]}
    assert streams["video"]["codec_name"] == "h264"
    assert streams["audio"]["codec_name"] == "aac"
    assert streams["video"]["avg_frame_rate"] == "5/1"
    assert media_duration(clip) == pytest.approx(1.5, abs=0.3)


def test_extract_clip_does_not_upscale_tiny_video(tmp_path: Path) -> None:
    src = make_video(tmp_path / "t.mp4", width=298, height=168, duration=2.0)
    clip = extract_clip(src, 0.0, 1.0, tmp_path / "c.mp4", max_width=720)
    assert video_size(clip) == (298, 168)


def test_extract_clip_validates_range(tmp_path: Path, landscape_clip: Path) -> None:
    with pytest.raises(ValueError):
        extract_clip(landscape_clip, 2.0, 1.0, tmp_path / "c.mp4")


def test_extract_audio_clip_from_video_and_audio(tmp_path: Path, landscape_clip: Path) -> None:
    clip = extract_audio_clip(landscape_clip, 0.5, 1.5, tmp_path / "v" / "mom.m4a")
    info = ffprobe_json(clip)
    assert info["streams"][0]["codec_name"] == "aac"
    assert info["streams"][0]["channels"] == 1
    assert media_duration(clip) == pytest.approx(1.0, abs=0.25)
    wav = tmp_path / "n.wav"
    write_speechlike_wav(wav, [(3.0, True)])
    clip2 = extract_audio_clip(wav, 1.0, 2.0, tmp_path / "w.m4a")
    assert media_duration(clip2) == pytest.approx(1.0, abs=0.25)
    with pytest.raises(ValueError):
        extract_audio_clip(wav, 2.0, 2.0, tmp_path / "bad.m4a")
