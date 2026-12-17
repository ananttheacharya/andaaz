from __future__ import annotations

from pathlib import Path

from andaaz_capture_helpers import fake_prep

from andaaz_capture.witnesses import w0_captions
from andaaz_capture.witnesses._context import WitnessContext

YOUTUBE_VTT = """WEBVTT
Kind: captions
Language: en

00:00:00.000 --> 00:00:02.000 align:start position:0%
 
hello<00:00:00.500><c> and</c><00:00:00.900><c.colorE5E5E5> welcome</c>

00:00:02.000 --> 00:00:02.010 align:start position:0%
hello and welcome
 

00:00:02.010 --> 00:00:04.000 align:start position:0%
hello and welcome
to<00:00:02.500><c> my</c><00:00:02.900><c> kitchen &amp; tea</c>

00:00:04.000 --> 00:00:04.010 align:start position:0%
to my kitchen &amp; tea
 

00:00:04.010 --> 00:00:06.000 align:start position:0%
to my kitchen &amp; tea
[Music] add<00:00:04.500><c> sugar</c>
"""

SRT = """1
00:00:01,000 --> 00:00:03,000
<i>Namaste</i> doston

2
00:00:03,500 --> 00:00:05,500
aaj {\\an8}chai banate hain
"""


def _words(path: Path) -> list[tuple[str, float, float]]:
    return [(i.data["word"], i.t, i.t_end) for i in w0_captions.parse_captions(path)]


def test_youtube_rolling_captions_are_deduplicated_and_cleaned(tmp_path: Path) -> None:
    path = tmp_path / "source.en.vtt"
    path.write_text(YOUTUBE_VTT, encoding="utf-8")
    words = _words(path)
    assert [w for w, _, _ in words] == ["hello", "and", "welcome", "to", "my", "kitchen", "&", "tea", "add", "sugar"]
    assert not any("<" in w or ">" in w or "&amp;" in w or "Music" in w for w, _, _ in words)
    starts = {w: s for w, s, _ in words}
    assert starts["and"] == 0.5 and starts["welcome"] == 0.9  # inline <00:00:00.500> stamps win
    assert starts["my"] == 2.5 and starts["sugar"] == 4.5
    assert all(a[1] <= b[1] for a, b in zip(words, words[1:], strict=False))
    assert all(e >= s for _, s, e in words)


def test_inline_vs_estimated_timing_flag(tmp_path: Path) -> None:
    path = tmp_path / "a.vtt"
    path.write_text(YOUTUBE_VTT, encoding="utf-8")
    items = w0_captions.parse_captions(path)
    by_word = {i.data["word"]: i.data["timing"] for i in items}
    assert by_word["and"] == "inline" and by_word["hello"] == "estimated"
    assert all(i.kind == "word" and i.confidence == w0_captions.CAPTION_CONFIDENCE for i in items)


def test_srt_parsing_with_markup_and_estimated_word_times(tmp_path: Path) -> None:
    path = tmp_path / "a.srt"
    path.write_text(SRT, encoding="utf-8")
    words = _words(path)
    assert [w for w, _, _ in words] == ["Namaste", "doston", "aaj", "chai", "banate", "hain"]
    assert words[0][1] == 1.0 and words[1][2] == 3.0  # spread across the cue span
    assert words[0][2] <= words[1][1] + 1e-6
    assert words[2][1] == 3.5 and words[-1][2] == 5.5


def test_plain_vtt_cues_that_repeat_far_apart_are_kept(tmp_path: Path) -> None:
    path = tmp_path / "b.vtt"
    path.write_text(
        "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nyes\n\n00:00:03.000 --> 00:00:04.000\nno\n\n"
        "00:00:05.000 --> 00:00:06.000\nyes\n",
        encoding="utf-8",
    )
    assert [w for w, _, _ in _words(path)] == ["yes", "no", "yes"]


def test_run_skips_without_captions(tmp_path: Path, settings, storage) -> None:  # type: ignore[no-untyped-def]
    ctx = WitnessContext(settings=settings, storage=storage)
    prep = fake_prep(tmp_path)
    env = w0_captions.run(prep, ctx)
    assert env.status == "skipped" and "captions" in (env.skip_reason or "")
    prep.captions_path = tmp_path / "empty.vtt"
    prep.captions_path.write_text("WEBVTT\n\n", encoding="utf-8")
    assert w0_captions.run(prep, ctx).status == "skipped"


def test_run_emits_word_envelope(tmp_path: Path, settings, storage) -> None:  # type: ignore[no-untyped-def]
    ctx = WitnessContext(settings=settings, storage=storage)
    prep = fake_prep(tmp_path, modality="audio_only")
    prep.captions_path = tmp_path / "source.en.vtt"
    prep.captions_path.write_text(YOUTUBE_VTT, encoding="utf-8")
    env = w0_captions.run(prep, ctx)
    assert env.status == "done" and env.witness == "w0_captions"
    assert len(env.items) == 10 and env.input["captions"] == "source.en.vtt"
