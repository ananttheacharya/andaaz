from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest
from andaaz_capture_helpers import fake_prep, write_speechlike_wav

from andaaz_capture import preprocess_input
from andaaz_capture.witnesses import ALL_WITNESSES, run_witnesses
from andaaz_capture.witnesses import runner as runner_mod
from andaaz_capture.witnesses.mock_witnesses import DEFAULT_TRANSCRIPT, mock_witnesses
from andaaz_common import REPO_ROOT, WitnessEnvelope, WitnessItem

REAL_CLIP = REPO_ROOT / "eval" / "data" / "videos" / "cc_dosa_crispy.webm"


def _done(name: str, items: list[WitnessItem] | None = None):  # type: ignore[no-untyped-def]
    def run(prep, ctx):  # type: ignore[no-untyped-def]
        return WitnessEnvelope(witness=name, capture_id=prep.capture_id, items=items or [])

    return run


def _patch_stage1(monkeypatch: pytest.MonkeyPatch, **overrides) -> dict[str, MagicMock]:  # type: ignore[no-untyped-def]
    fakes: dict[str, MagicMock] = {}
    patched = {}
    for name in runner_mod.STAGE1:
        fake = MagicMock(side_effect=overrides.get(name) or _done(name))
        fakes[name] = fake
        patched[name] = fake
    monkeypatch.setattr(runner_mod, "STAGE1", patched)
    return fakes


def test_one_failing_witness_does_not_abort_the_others(
    tmp_path: Path, settings, storage, monkeypatch: pytest.MonkeyPatch  # type: ignore[no-untyped-def]
) -> None:
    def boom(prep, ctx):  # type: ignore[no-untyped-def]
        raise RuntimeError("kaboom")

    fakes = _patch_stage1(monkeypatch, w3_nova_video=boom)
    monkeypatch.setattr(runner_mod.w7_geometry, "run", lambda prep, ctx, upstream: _done("w7_geometry")(prep, ctx))
    result = run_witnesses(
        fake_prep(tmp_path), settings=settings, storage=storage, bedrock=None, catalog=None, work_dir=tmp_path
    )
    assert list(result) == list(ALL_WITNESSES)
    assert result["w3_nova_video"].status == "failed"
    assert "RuntimeError: kaboom" in (result["w3_nova_video"].skip_reason or "")
    assert all(result[n].status == "done" for n in ALL_WITNESSES if n != "w3_nova_video")
    assert all(f.call_count == 1 for f in fakes.values())


def test_enabled_only_filters_witnesses(
    tmp_path: Path, settings, storage, monkeypatch: pytest.MonkeyPatch  # type: ignore[no-untyped-def]
) -> None:
    fakes = _patch_stage1(monkeypatch)
    result = run_witnesses(
        fake_prep(tmp_path), settings=settings, storage=storage, bedrock=None, catalog=None,
        enabled_only={"w6_transcribe", "w0_captions"}, work_dir=tmp_path,
    )  # fmt: skip
    assert set(result) == {"w6_transcribe", "w0_captions"}
    assert fakes["w6_transcribe"].call_count == 1 and fakes["w3_nova_video"].call_count == 0
    with pytest.raises(ValueError, match="unknown witnesses"):
        run_witnesses(fake_prep(tmp_path), settings=settings, storage=storage, bedrock=None, catalog=None, enabled_only={"w99"})


def test_geometry_runs_after_stage_one_with_their_output(
    tmp_path: Path, settings, storage, monkeypatch: pytest.MonkeyPatch  # type: ignore[no-untyped-def]
) -> None:
    add = WitnessItem(t=4.0, kind="ingredient_add", data={"ingredient": "sugar"})
    _patch_stage1(monkeypatch, w3_nova_video=_done("w3_nova_video", [add]))
    seen: dict[str, object] = {}

    def geometry(prep, ctx, upstream):  # type: ignore[no-untyped-def]
        seen["upstream"] = upstream
        return _done("w7_geometry")(prep, ctx)

    monkeypatch.setattr(runner_mod.w7_geometry, "run", geometry)
    result = run_witnesses(fake_prep(tmp_path), settings=settings, storage=storage, bedrock=None, catalog=None, work_dir=tmp_path)
    assert result["w7_geometry"].status == "done"
    assert set(seen["upstream"]) == set(runner_mod.STAGE1)  # type: ignore[arg-type]
    assert seen["upstream"]["w3_nova_video"].items == [add]  # type: ignore[index]


def test_geometry_failure_is_isolated_too(
    tmp_path: Path, settings, storage, monkeypatch: pytest.MonkeyPatch  # type: ignore[no-untyped-def]
) -> None:
    _patch_stage1(monkeypatch)

    def bad(prep, ctx, upstream):  # type: ignore[no-untyped-def]
        raise OSError("gpu unreachable")

    monkeypatch.setattr(runner_mod.w7_geometry, "run", bad)
    result = run_witnesses(fake_prep(tmp_path), settings=settings, storage=storage, bedrock=None, catalog=None, work_dir=tmp_path)
    assert result["w7_geometry"].status == "failed" and result["w6_transcribe"].status == "done"


def test_envelopes_are_persisted_and_media_uploaded_only_on_s3(
    tmp_path: Path, settings, s3_settings, storage, monkeypatch: pytest.MonkeyPatch, landscape_clip: Path  # type: ignore[no-untyped-def]
) -> None:
    ctx_seen: list[object] = []

    def capture_ctx(prep, ctx):  # type: ignore[no-untyped-def]
        ctx_seen.append((ctx.video_s3_uri, ctx.audio_s3_uri))
        return WitnessEnvelope(witness="w6_transcribe", capture_id=prep.capture_id)

    _patch_stage1(monkeypatch, w6_transcribe=capture_ctx, w3_nova_video=capture_ctx)
    prep = fake_prep(tmp_path, video=landscape_clip, duration=2.0)
    run_witnesses(prep, settings=settings, storage=storage, bedrock=None, catalog=None, enabled_only={"w6_transcribe"}, work_dir=tmp_path)
    assert ctx_seen == [(None, None)]  # local storage: nothing to upload
    assert storage.exists("captures/c_fake/witness/w6_transcribe.json")

    ctx_seen.clear()
    run_witnesses(prep, settings=s3_settings, storage=storage, bedrock=None, catalog=None, enabled_only={"w3_nova_video", "w6_transcribe"}, work_dir=tmp_path)
    assert len(ctx_seen) == 2
    video_uri, audio_uri = ctx_seen[0]  # type: ignore[misc]
    assert video_uri and video_uri.endswith("land.mp4") and audio_uri and audio_uri.endswith("audio.flac")
    assert storage.exists(f"captures/c_fake/media/{prep.sha256[:16]}/audio.flac")


def test_mock_mode_video_and_audio_only(tmp_path: Path, settings, storage) -> None:  # type: ignore[no-untyped-def]
    video = fake_prep(tmp_path, duration=60.0)
    result = run_witnesses(video, settings=settings, storage=storage, bedrock=None, catalog=None, mock=True)
    assert list(result) == ["w3_nova_video", "w6_transcribe", "w7_geometry"]
    assert all(e.status == "done" and e.items for e in result.values())
    assert {i.kind for i in result["w3_nova_video"].items} >= {"ingredient_add", "technique", "state_change", "prep", "utterance_tip"}
    assert {i.kind for i in result["w7_geometry"].items} == {"scale", "container", "pour", "color"}
    words = [i.data["word"] for i in result["w6_transcribe"].items]
    assert " ".join(words) == DEFAULT_TRANSCRIPT
    assert result["w6_transcribe"].items[-1].t_end == pytest.approx(60.0)
    adds = [i.t for i in result["w3_nova_video"].items if i.kind == "ingredient_add"]
    assert adds == sorted(adds) and all(0 <= t <= 60 for t in adds)

    audio = fake_prep(tmp_path, modality="audio_only", duration=20.0)
    only = run_witnesses(audio, settings=settings, storage=storage, bedrock=None, catalog=None, mock=True, transcript_override="ek do teen")
    assert list(only) == ["w6_transcribe"]
    assert [i.data["word"] for i in only["w6_transcribe"].items] == ["ek", "do", "teen"]

    filtered = run_witnesses(video, settings=settings, storage=storage, bedrock=None, catalog=None, mock=True, enabled_only={"w7_geometry"})
    assert list(filtered) == ["w7_geometry"]


def test_mock_witnesses_are_deterministic(tmp_path: Path) -> None:
    prep = fake_prep(tmp_path, duration=45.0)
    a = {k: v.model_dump(exclude={"created_at"}) for k, v in mock_witnesses(prep).items()}
    b = {k: v.model_dump(exclude={"created_at"}) for k, v in mock_witnesses(prep).items()}
    assert a == b


@pytest.mark.skipif(not REAL_CLIP.is_file(), reason="eval clip not downloaded")
def test_real_clip_end_to_end_without_aws(tmp_path: Path, settings, storage) -> None:  # type: ignore[no-untyped-def]
    prep = preprocess_input(REAL_CLIP, tmp_path / "w", stabilize=False)
    result = run_witnesses(
        prep, settings=settings, storage=storage, bedrock=None, catalog=None,
        transcript_override="thoda tel daalo aur dosa phailao", work_dir=tmp_path / "w",
    )  # fmt: skip
    assert list(result) == list(ALL_WITNESSES)
    assert result["w6_transcribe"].status == "done" and len(result["w6_transcribe"].items) == 6
    assert result["w0_captions"].status == "skipped"
    assert result["w1_pegasus_segments"].status == "skipped"  # Pegasus disabled by default
    assert result["w3_nova_video"].status == "skipped"  # no Bedrock client
    assert result["w4_saaras"].status == "skipped" and result["w5_deepgram"].status == "skipped"
    geometry = result["w7_geometry"]
    assert geometry.status == "done" and {i.data["phase"] for i in geometry.items if i.kind == "color"} == {"start", "mid", "done"}


def test_audio_only_voice_note_through_the_runner(tmp_path: Path, settings, storage) -> None:  # type: ignore[no-untyped-def]
    wav = tmp_path / "note.wav"
    write_speechlike_wav(wav, [(2.0, True), (0.5, False), (2.0, True)])
    prep = preprocess_input(wav, tmp_path / "w")
    result = run_witnesses(prep, settings=settings, storage=storage, bedrock=None, catalog=None, transcript_override="do chammach cheeni")
    assert result["w6_transcribe"].status == "done"
    assert result["w7_geometry"].status == "skipped" and result["w3_nova_video"].status == "skipped"
