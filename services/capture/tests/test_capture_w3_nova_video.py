from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from andaaz_capture_helpers import fake_prep

from andaaz_capture.witnesses import w3_nova_video as w3
from andaaz_capture.witnesses._context import WitnessContext
from andaaz_common import BedrockClient, BedrockResponse


def _bedrock(*results: dict[str, Any]) -> MagicMock:
    bedrock = MagicMock()
    bedrock.converse_video_block.side_effect = BedrockClient.converse_video_block
    bedrock.converse.side_effect = [
        BedrockResponse(text="", data=r, model_id="nova", input_tokens=100, output_tokens=40, cost_usd=0.01)
        for r in results
    ]
    return bedrock


FULL: dict[str, Any] = {
    "dish_hypothesis": "masala chai",
    "servings_hint": "2",
    "segments": [{"t": 0, "t_end": 4, "summary": "pan on burner", "confidence": 0.8}],
    "ingredient_adds": [
        {
            "ingredient": "sugar", "form": "powder", "container": "steel katori",
            "amount_spoken": "aadhi katori", "amount_visual": "half bowl", "label_text": "",
            "t": 1.5, "t_end": 3.0, "confidence": 0.9,
        }
    ],
    "techniques": [{"name": "boil", "heat": "high", "utensil": "patila", "t": 2.0}],
    "state_changes": [{"what": "milk", "cue": "rises", "t": 3.0, "confidence": 0.6}],
    "preps": [{"ingredient": "ginger", "action": "crush", "size_hint": "coarse", "t": 0.5}],
    "utterance_tips": [{"quote": "dheemi aanch", "meaning_en": "low flame", "t": 3.5}],
}  # fmt: skip


def test_plan_windows() -> None:
    assert w3.plan_windows(45.0) == [(0.0, 45.0)]
    assert w3.plan_windows(60.0) == [(0.0, 60.0)]
    assert w3.plan_windows(130.0) == [(0.0, 50.0), (45.0, 95.0), (90.0, 130.0)]
    windows = w3.plan_windows(100.0)
    assert windows[0] == (0.0, 50.0) and windows[-1][1] == 100.0
    assert all(b[0] == a[1] - 5.0 for a, b in zip(windows, windows[1:], strict=False))  # 5 s overlap


def test_single_window_local_uses_inline_video_bytes(tmp_path: Path, settings, storage, landscape_clip: Path) -> None:  # type: ignore[no-untyped-def]
    bedrock = _bedrock(FULL)
    ctx = WitnessContext(settings=settings, storage=storage, bedrock=bedrock, work_dir=tmp_path / "w")
    prep = fake_prep(tmp_path, video=landscape_clip, duration=2.0)
    env = w3.run(prep, ctx)

    assert env.status == "done" and env.witness == "w3_nova_video"
    assert env.model_id == settings.model_nova_lite
    kinds = {i.kind for i in env.items}
    assert kinds == {
        "recipe_hypothesis", "segment", "ingredient_add", "technique",
        "state_change", "prep", "utterance_tip",
    }  # fmt: skip
    add = next(i for i in env.items if i.kind == "ingredient_add")
    assert add.t == 1.5 and add.t_end == 3.0 and add.confidence == 0.9
    assert add.data == {
        "ingredient": "sugar", "form": "powder", "container": "steel katori",
        "amount_spoken": "aadhi katori", "amount_visual": "half bowl",
    }  # fmt: skip  (empty label_text dropped)
    hypo = next(i for i in env.items if i.kind == "recipe_hypothesis")
    assert hypo.data == {"dish_hypothesis": "masala chai", "servings_hint": "2"}
    assert next(i for i in env.items if i.kind == "technique").confidence == w3.DEFAULT_CONFIDENCE

    bedrock.converse_video_block.assert_called_once()
    kwargs = bedrock.converse_video_block.call_args.kwargs
    assert kwargs["video_bytes"] == landscape_clip.read_bytes() and "s3_uri" not in kwargs
    call = bedrock.converse.call_args.kwargs
    assert call["json_schema"] is w3.VIDEO_SCHEMA and call["model_id"] == settings.model_nova_lite
    assert call["capture_id"] == "c_fake" and call["purpose"] == "w3_nova_video"
    content = call["messages"][0]["content"]
    assert "video" in content[0] and "text" in content[1]
    assert env.usage.input_tokens == 100 and env.usage.cost_usd == pytest.approx(0.01)


def test_single_window_on_s3_prefers_s3_uri(tmp_path: Path, s3_settings, storage, landscape_clip: Path) -> None:  # type: ignore[no-untyped-def]
    s3 = s3_settings.model_copy(update={"bucket_owner": "123456789012"})
    bedrock = _bedrock(FULL)
    ctx = WitnessContext(
        settings=s3, storage=storage, bedrock=bedrock, video_s3_uri="s3://test-bucket/captures/c/stab.mp4",
        work_dir=tmp_path / "w",
    )  # fmt: skip
    env = w3.run(fake_prep(tmp_path, video=landscape_clip, duration=2.0), ctx)
    assert env.status == "done"
    kwargs = bedrock.converse_video_block.call_args.kwargs
    assert kwargs == {"s3_uri": "s3://test-bucket/captures/c/stab.mp4", "bucket_owner": "123456789012"}


def test_long_video_is_windowed_with_overlap_dedup(
    tmp_path: Path, settings, storage, long_clip: Path, monkeypatch: pytest.MonkeyPatch  # type: ignore[no-untyped-def]
) -> None:
    window0 = {
        "dish_hypothesis": "dal",
        "ingredient_adds": [{"ingredient": "Sugar", "t": 48.0, "confidence": 0.7}, {"ingredient": "salt", "t": 10.0}],
        "techniques": [{"name": "boil", "t": 20.0}],
    }
    window1 = {  # offset 45: sugar at t=3.2 -> 48.2 again (overlap), ghee at t=10 -> 55
        "dish_hypothesis": "dal",
        "ingredient_adds": [{"ingredient": "sugar", "t": 3.2, "t_end": 6.0, "confidence": 0.95}, {"ingredient": "ghee", "t": 10.0}],
    }
    window2 = {"dish_hypothesis": "dal tadka", "preps": [{"ingredient": "onion", "t": 5.0}]}
    # run windows in order so each canned answer lines up with its window
    monkeypatch.setattr(w3, "map_parallel", lambda fn, items, max_workers=1: [fn(i) for i in items])
    bedrock = _bedrock(window0, window1, window2)
    ctx = WitnessContext(settings=settings, storage=storage, bedrock=bedrock, work_dir=tmp_path / "w")
    env = w3.run(fake_prep(tmp_path, video=long_clip, duration=130.0), ctx)

    assert bedrock.converse.call_count == 3 and bedrock.converse_video_block.call_count == 3
    for call in bedrock.converse_video_block.call_args_list:
        assert 0 < len(call.kwargs["video_bytes"]) <= 20 * 1024 * 1024
    adds = [(i.data["ingredient"].lower(), i.t) for i in env.items if i.kind == "ingredient_add"]
    assert adds == [("salt", 10.0), ("sugar", 48.2), ("ghee", 55.0)]
    sugar = next(i for i in env.items if i.kind == "ingredient_add" and i.data["ingredient"].lower() == "sugar")
    assert sugar.confidence == 0.95 and sugar.t_end == 51.0  # the more confident duplicate wins
    assert next(i for i in env.items if i.kind == "prep").t == 95.0  # window offset 90 + 5
    assert next(i for i in env.items if i.kind == "recipe_hypothesis").data["dish_hypothesis"] == "dal"
    rest = [i.t for i in env.items if i.kind != "recipe_hypothesis"]
    assert rest == sorted(rest)
    assert env.usage.cost_usd == pytest.approx(0.03)
    assert env.input["windows"] == [[0.0, 50.0], [45.0, 95.0], [90.0, 130.0]]


def test_dedupe_keeps_distinct_items_and_merges_overlaps() -> None:
    from andaaz_common import WitnessItem

    items = [
        WitnessItem(t=10.0, kind="ingredient_add", data={"ingredient": "sugar"}, confidence=0.5),
        WitnessItem(t=11.5, t_end=14.0, kind="ingredient_add", data={"ingredient": "Sugar!"}, confidence=0.4),
        WitnessItem(t=30.0, kind="ingredient_add", data={"ingredient": "sugar"}, confidence=0.5),  # real 2nd add
        WitnessItem(t=11.0, kind="technique", data={"name": "sugar"}, confidence=0.5),  # other kind
    ]
    merged = w3.dedupe_items(items)
    assert len(merged) == 3
    first = merged[0]
    assert first.t == 10.0 and first.t_end == 14.0  # lower-confidence twin extended the span


def test_audio_only_is_skipped_without_calling_bedrock(tmp_path: Path, settings, storage) -> None:  # type: ignore[no-untyped-def]
    bedrock = _bedrock(FULL)
    ctx = WitnessContext(settings=settings, storage=storage, bedrock=bedrock, work_dir=tmp_path)
    env = w3.run(fake_prep(tmp_path, modality="audio_only"), ctx)
    assert env.status == "skipped" and "audio_only" in (env.skip_reason or "")
    bedrock.converse.assert_not_called()


def test_no_bedrock_client_skips(tmp_path: Path, settings, storage, landscape_clip: Path) -> None:  # type: ignore[no-untyped-def]
    ctx = WitnessContext(settings=settings, storage=storage, bedrock=None, work_dir=tmp_path)
    env = w3.run(fake_prep(tmp_path, video=landscape_clip, duration=2.0), ctx)
    assert env.status == "skipped"


def test_content_hash_cache_avoids_second_call(tmp_path: Path, settings, storage, landscape_clip: Path) -> None:  # type: ignore[no-untyped-def]
    bedrock = _bedrock(FULL, FULL)
    ctx = WitnessContext(settings=settings, storage=storage, bedrock=bedrock, work_dir=tmp_path / "w")
    first = w3.run(fake_prep(tmp_path, video=landscape_clip, duration=2.0, capture_id="c_one"), ctx)
    second = w3.run(fake_prep(tmp_path, video=landscape_clip, duration=2.0, capture_id="c_two"), ctx)
    assert bedrock.converse.call_count == 1
    assert second.capture_id == "c_two" and len(second.items) == len(first.items)


def test_pro_variant_is_cached_separately(tmp_path: Path, settings, storage, landscape_clip: Path) -> None:  # type: ignore[no-untyped-def]
    bedrock = _bedrock(FULL, FULL)
    ctx = WitnessContext(settings=settings, storage=storage, bedrock=bedrock, work_dir=tmp_path / "w")
    prep = fake_prep(tmp_path, video=landscape_clip, duration=2.0)
    w3.run(prep, ctx)
    pro = w3.run(prep, ctx, model_id=settings.model_nova_pro)
    assert bedrock.converse.call_count == 2 and pro.model_id == settings.model_nova_pro


def test_oversized_inline_window_is_downscaled_or_rejected(tmp_path: Path, settings, storage, landscape_clip: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(w3, "MAX_INLINE_BYTES", 10)
    ctx = WitnessContext(settings=settings, storage=storage, bedrock=_bedrock(FULL), work_dir=tmp_path / "w")
    with pytest.raises(RuntimeError, match="20 MB"):
        w3.run(fake_prep(tmp_path, video=landscape_clip, duration=2.0), ctx)
