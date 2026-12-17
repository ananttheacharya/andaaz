from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from andaaz_capture_helpers import fake_prep

from andaaz_capture import SEGMENT_DEFINITIONS
from andaaz_capture.witnesses import (
    w1_pegasus_segments as w1,
)
from andaaz_capture.witnesses import (
    w2_pegasus_recipe as w2,
)
from andaaz_capture.witnesses import (
    w4_saaras as w4,
)
from andaaz_capture.witnesses import (
    w5_deepgram as w5,
)
from andaaz_capture.witnesses import (
    w8_marengo as w8,
)
from andaaz_capture.witnesses._cache import (
    cache_version,
    load_cached,
    save_cached,
    skipped_envelope,
)
from andaaz_capture.witnesses._context import WitnessContext
from andaaz_common import Settings, WitnessEnvelope, WitnessItem

S3_VIDEO = "s3://test-bucket/captures/c/stab.mp4"


# ───────────────────────────── helpers ─────────────────────────────


def test_cache_roundtrip_and_misses(storage) -> None:  # type: ignore[no-untyped-def]
    env = WitnessEnvelope(witness="w1", capture_id="c", items=[WitnessItem(t=1.0, kind="x")])
    assert load_cached(storage, "ff" * 32, "w1", "1") is None
    uri = save_cached(storage, "ff" * 32, "w1", "1", env)
    assert uri is not None
    assert load_cached(storage, "ff" * 32, "w1", "1") == env
    assert load_cached(storage, "ff" * 32, "w1", "2") is None  # version is part of the key
    storage.put_json(storage.cache_key("aa" * 32, "w1", "1"), {"not": "an envelope"})
    assert load_cached(storage, "aa" * 32, "w1", "1") is None  # corrupt entries are ignored


def test_skipped_envelope_and_cache_version() -> None:
    env = skipped_envelope("w9", "c1", "because", "3")
    assert (env.status, env.skip_reason, env.witness_version, env.items) == ("skipped", "because", "3", [])
    assert cache_version("1") == "1" and cache_version("1", None, "") == "1"
    assert cache_version("1", "hi-IN") != cache_version("1", "kn-IN")
    assert cache_version("1", "hi-IN") == cache_version("1", "hi-IN")


def test_segment_definitions_match_the_capture_engine_spec() -> None:
    by_id = {d["id"]: d for d in SEGMENT_DEFINITIONS}
    assert list(by_id) == ["ingredient_add", "technique", "state_change", "utterance_tip", "prep"]
    fields = {i: [f["name"] for f in d["fields"]] for i, d in by_id.items()}
    assert fields == {
        "ingredient_add": ["ingredient", "form", "container", "amount_spoken", "amount_visual", "label_text"],
        "technique": ["name", "heat", "utensil", "intensity"],
        "state_change": ["what", "cue"],
        "utterance_tip": ["quote", "meaning_en"],
        "prep": ["ingredient", "action", "size_hint"],
    }  # fmt: skip
    assert all(f["type"] == "string" for d in SEGMENT_DEFINITIONS for f in d["fields"])
    heat = next(f for f in by_id["technique"]["fields"] if f["name"] == "heat")
    assert heat["enum"] == ["off", "low", "medium", "high"]
    assert json.dumps(SEGMENT_DEFINITIONS)  # serialisable as a request body


# ───────────────────────────── W1 / W2 Pegasus ─────────────────────────────


def _pegasus_ctx(storage, bedrock, *, enabled: bool = True, uri: str | None = S3_VIDEO, **kw: Any) -> WitnessContext:  # type: ignore[no-untyped-def]
    settings = Settings(_env_file=None, enable_pegasus=enabled, storage_backend="s3", media_bucket="test-bucket", bucket_owner="111122223333")
    return WitnessContext(settings=settings, storage=storage, bedrock=bedrock, video_s3_uri=uri, **kw)


SEGMENTS = {
    "segments": [
        {"start_sec": 12.0, "end_sec": 18.5, "_definition_id": "ingredient_add", "ingredient": "sugar", "form": "", "container": "steel katori", "amount_spoken": "aadhi katori"},
        {"start_sec": 3.0, "end_sec": 9.0, "_definition_id": "technique", "name": "boil", "heat": "high"},
    ]
}  # fmt: skip


def test_w1_builds_segment_request_without_input_prompt_and_parses(tmp_path: Path, storage) -> None:  # type: ignore[no-untyped-def]
    bedrock = MagicMock()
    bedrock.invoke_pegasus.return_value = SEGMENTS
    env = w1.run(fake_prep(tmp_path, duration=40.0), _pegasus_ctx(storage, bedrock))

    body = bedrock.invoke_pegasus.call_args.kwargs["body"]
    assert "inputPrompt" not in body
    assert body["analysis_mode"] == "time_based_metadata"
    assert body["segment_definitions"] is SEGMENT_DEFINITIONS
    assert body["mediaSource"] == {"s3Location": {"uri": S3_VIDEO, "bucketOwner": "111122223333"}}
    assert bedrock.invoke_pegasus.call_args.kwargs["media_seconds"] == 40.0

    assert env.status == "done" and env.model_id == "us.twelvelabs.pegasus-1-5-v1:0"
    assert [(i.t, i.t_end, i.kind) for i in env.items] == [(3.0, 9.0, "technique"), (12.0, 18.5, "ingredient_add")]
    add = env.items[1]
    assert add.data == {"ingredient": "sugar", "container": "steel katori", "amount_spoken": "aadhi katori"}
    assert env.usage.media_seconds == 40.0 and env.usage.cost_usd > 0
    assert env.raw_uri is not None and env.input["video_s3"] == S3_VIDEO


def test_w1_accepts_segments_inside_a_json_message(tmp_path: Path, storage) -> None:  # type: ignore[no-untyped-def]
    bedrock = MagicMock()
    bedrock.invoke_pegasus.return_value = {"message": json.dumps(SEGMENTS)}
    env = w1.run(fake_prep(tmp_path), _pegasus_ctx(storage, bedrock))
    assert len(env.items) == 2


@pytest.mark.parametrize(
    ("kwargs", "ctx_kwargs", "needle"),
    [
        ({"modality": "audio_only"}, {}, "audio_only"),
        ({}, {"enabled": False}, "ENABLE_PEGASUS"),
        ({}, {"uri": None}, "S3"),
    ],
)
def test_w1_and_w2_skip_cleanly(tmp_path: Path, storage, kwargs, ctx_kwargs, needle) -> None:  # type: ignore[no-untyped-def]
    bedrock = MagicMock()
    for module in (w1, w2):
        env = module.run(fake_prep(tmp_path, **kwargs), _pegasus_ctx(storage, bedrock, **ctx_kwargs))
        assert env.status == "skipped" and needle in (env.skip_reason or "")
    bedrock.invoke_pegasus.assert_not_called()
    no_client = w1.run(fake_prep(tmp_path), _pegasus_ctx(storage, None))
    assert no_client.status == "skipped"


def test_w1_content_hash_cache(tmp_path: Path, storage) -> None:  # type: ignore[no-untyped-def]
    bedrock = MagicMock()
    bedrock.invoke_pegasus.return_value = SEGMENTS
    ctx = _pegasus_ctx(storage, bedrock)
    first = w1.run(fake_prep(tmp_path, capture_id="c_a"), ctx)
    second = w1.run(fake_prep(tmp_path, capture_id="c_b"), ctx)
    assert bedrock.invoke_pegasus.call_count == 1
    assert second.capture_id == "c_b" and second.items == first.items
    w1.run(fake_prep(tmp_path, sha256="cd" * 32), ctx)  # different content -> new call
    assert bedrock.invoke_pegasus.call_count == 2


RECIPE = {
    "dish_hypothesis": "masala chai",
    "servings_hint": "2",
    "ingredients": [{"name": "water", "amount_spoken": "ek cup"}],
    "steps": [{"summary": "boil water", "start_sec": 0, "end_sec": 30}],
}


def test_w2_general_mode_with_json_schema_and_string_message(tmp_path: Path, storage) -> None:  # type: ignore[no-untyped-def]
    bedrock = MagicMock()
    bedrock.invoke_pegasus.return_value = {"message": json.dumps(RECIPE), "finishReason": "stop"}
    ctx = _pegasus_ctx(storage, bedrock)
    env = w2.run(fake_prep(tmp_path, duration=61.0), ctx)
    body = bedrock.invoke_pegasus.call_args.kwargs["body"]
    assert body["analysis_mode"] == "general"
    assert body["responseFormat"]["json_schema"] is w2.RECIPE_SCHEMA
    assert body["inputPrompt"] and "mediaSource" in body
    assert len(env.items) == 1
    item = env.items[0]
    assert (item.kind, item.t, item.t_end) == ("recipe_hypothesis", 0.0, 61.0)
    assert item.data["dish_hypothesis"] == "masala chai"
    w2.run(fake_prep(tmp_path, duration=61.0, capture_id="c_two"), ctx)
    assert bedrock.invoke_pegasus.call_count == 1  # cache hit


def test_w2_rejects_replies_without_json(tmp_path: Path, storage) -> None:  # type: ignore[no-untyped-def]
    bedrock = MagicMock()
    bedrock.invoke_pegasus.return_value = {"message": "I could not tell."}
    with pytest.raises(ValueError):
        w2.run(fake_prep(tmp_path), _pegasus_ctx(storage, bedrock))


# ───────────────────────────── W4 Saaras / W5 Deepgram ─────────────────────────────


def _sm_client(payloads: list[dict[str, Any]]) -> MagicMock:
    """Answers by chunk (requests run in parallel): the audio bytes end in the chunk index."""
    import base64

    def invoke(**kw: Any) -> dict[str, Any]:
        body = kw["Body"]
        audio = base64.b64decode(json.loads(body)["audio"]) if isinstance(body, str) else body
        index = int(audio.decode().rsplit("-", 1)[-1]) if audio.startswith(b"fLaC-chunk-") else 0
        return {"Body": io.BytesIO(json.dumps(payloads[min(index, len(payloads) - 1)]).encode())}

    client = MagicMock()
    client.invoke_endpoint.side_effect = invoke
    return client


def _asr_ctx(storage, client, **settings_kw: Any) -> WitnessContext:  # type: ignore[no-untyped-def]
    ctx = WitnessContext(settings=Settings(_env_file=None, **settings_kw), storage=storage, languages=["hi-IN", "en-IN"])
    ctx.clients["sagemaker-runtime"] = client
    return ctx


def test_w4_and_w5_skip_when_disabled_or_no_audio(tmp_path: Path, storage) -> None:  # type: ignore[no-untyped-def]
    client = _sm_client([])
    off = _asr_ctx(storage, client)
    assert w4.run(fake_prep(tmp_path), off).status == "skipped"
    assert w5.run(fake_prep(tmp_path), off).status == "skipped"
    assert "ENABLE_SAARAS" in (w4.run(fake_prep(tmp_path), off).skip_reason or "")
    on = _asr_ctx(storage, client, enable_saaras=True, enable_deepgram=True)
    silent = fake_prep(tmp_path, audio=False)
    assert "no audio" in (w4.run(silent, on).skip_reason or "")
    assert "no audio" in (w5.run(silent, on).skip_reason or "")
    client.invoke_endpoint.assert_not_called()


def test_w4_saaras_adds_chunk_offsets_and_caches(tmp_path: Path, storage) -> None:  # type: ignore[no-untyped-def]
    payloads = [
        {"transcript": "ek cup", "timestamps": {"words": ["ek", "cup"], "start_time_seconds": [0.1, 0.6], "end_time_seconds": [0.5, 1.0]}},
        {"transcript": "paani daalo", "timestamps": {"words": ["paani", "daalo"], "start_time_seconds": [0.2, 0.9], "end_time_seconds": [0.8, 1.3]}},
    ]  # fmt: skip
    client = _sm_client(payloads)
    ctx = _asr_ctx(storage, client, enable_saaras=True, sm_saaras_endpoint="my-saaras")
    prep = fake_prep(tmp_path, duration=40.0, chunks=2)  # chunk 1 starts at 20 s
    env = w4.run(prep, ctx)
    assert env.status == "done" and env.model_id == "sarvam-saaras-v3"
    assert [(i.data["word"], i.t) for i in env.items] == [("ek", 0.1), ("cup", 0.6), ("paani", 20.2), ("daalo", 20.9)]
    sent = [json.loads(c.kwargs["Body"]) for c in client.invoke_endpoint.call_args_list]
    assert all(b["mode"] == "codemix" and b["with_timestamps"] is True for b in sent)
    assert client.invoke_endpoint.call_args.kwargs["EndpointName"] == "my-saaras"
    w4.run(fake_prep(tmp_path, duration=40.0, chunks=2, capture_id="c_again"), ctx)
    assert client.invoke_endpoint.call_count == 2  # second run served from the cache


def test_w4_falls_back_to_spreading_the_transcript(tmp_path: Path, storage) -> None:  # type: ignore[no-untyped-def]
    client = _sm_client([{"transcript": "ek do teen chaar"}])
    env = w4.run(fake_prep(tmp_path, duration=8.0), _asr_ctx(storage, client, enable_saaras=True))
    assert [i.data["word"] for i in env.items] == ["ek", "do", "teen", "chaar"]
    assert env.items[-1].t_end == pytest.approx(8.0)


DEEPGRAM_REPLY = {
    "results": {"channels": [{"alternatives": [{"transcript": "ek cup", "words": [
        {"word": "ek", "punctuated_word": "Ek", "start": 0.1, "end": 0.4, "confidence": 0.93, "speaker": 0},
        {"word": "cup", "start": 0.5, "end": 0.9, "confidence": 0.88, "speaker": 1},
    ]}]}]}
}  # fmt: skip


def test_w5_deepgram_keyterms_diarisation_and_cache(tmp_path: Path, storage) -> None:  # type: ignore[no-untyped-def]
    client = _sm_client([DEEPGRAM_REPLY, DEEPGRAM_REPLY])
    catalog = MagicMock()
    catalog.export_keyterms.return_value = ["jeera", "hing", "elaichi", "katori"] + [f"term{i:03d}-with-long-name" for i in range(200)]
    ctx = _asr_ctx(storage, client, enable_deepgram=True)
    ctx.catalog = catalog
    prep = fake_prep(tmp_path, duration=40.0, chunks=2)
    env = w5.run(prep, ctx)

    catalog.export_keyterms.assert_called_once()
    call = client.invoke_endpoint.call_args.kwargs
    attributes = call["CustomAttributes"]
    assert len(attributes) <= 1024
    assert attributes.startswith("/v1/listen?") and "model=nova-3" in attributes
    assert "diarize=true" in attributes and "language=multi" in attributes
    assert "keyterm=jeera" in attributes and "keyterm=katori" in attributes
    assert call["ContentType"] == "audio/flac"
    assert env.input["keyterms"] == 204 and env.model_id == "deepgram-nova-3"
    words = [(i.data["word"], i.t, i.data.get("speaker")) for i in env.items]
    assert words == [("Ek", 0.1, "spk_0"), ("cup", 0.5, "spk_1"), ("Ek", 20.1, "spk_0"), ("cup", 20.5, "spk_1")]
    w5.run(fake_prep(tmp_path, duration=40.0, chunks=2, capture_id="c_again"), ctx)
    assert client.invoke_endpoint.call_count == 2


def test_w5_single_language_is_passed_through(tmp_path: Path, storage) -> None:  # type: ignore[no-untyped-def]
    client = _sm_client([DEEPGRAM_REPLY])
    ctx = _asr_ctx(storage, client, enable_deepgram=True)
    ctx.languages = ["kn-IN"]
    w5.run(fake_prep(tmp_path), ctx)
    assert "language=kn" in client.invoke_endpoint.call_args.kwargs["CustomAttributes"]


# ───────────────────────────── W8 Marengo ─────────────────────────────

ARN = "arn:aws:bedrock:us-east-1:111122223333:async-invoke/abc123xyz"


def _marengo_ctx(storage, bedrock, **settings_kw: Any) -> WitnessContext:  # type: ignore[no-untyped-def]
    settings = Settings(_env_file=None, storage_backend="s3", media_bucket="test-bucket", enable_marengo=True, **settings_kw)
    return WitnessContext(settings=settings, storage=storage, bedrock=bedrock, video_s3_uri=S3_VIDEO)


def test_w8_skips_cleanly(tmp_path: Path, storage, settings) -> None:  # type: ignore[no-untyped-def]
    bedrock = MagicMock()
    off = WitnessContext(settings=settings, storage=storage, bedrock=bedrock, video_s3_uri=S3_VIDEO)
    assert "ENABLE_MARENGO" in (w8.run(fake_prep(tmp_path), off).skip_reason or "")
    on = _marengo_ctx(storage, bedrock)
    assert "audio_only" in (w8.run(fake_prep(tmp_path, modality="audio_only"), on).skip_reason or "")
    on.video_s3_uri = None
    assert "S3" in (w8.run(fake_prep(tmp_path), on).skip_reason or "")
    bedrock.start_marengo_async.assert_not_called()


def test_w8_happy_path_polls_parses_and_caches(tmp_path: Path, storage) -> None:  # type: ignore[no-untyped-def]
    bedrock = MagicMock()
    bedrock.start_marengo_async.return_value = ARN
    bedrock.runtime.get_async_invoke.side_effect = [{"status": "InProgress"}, {"status": "Completed"}]
    storage.put_json(
        "captures/c_fake/witness/w8_marengo_out/abc123xyz/output.json",
        {"data": [
            {"embedding": [1.0, 0.0, 0.0], "embeddingOption": "visual", "startSec": 4.0, "endSec": 8.0},
            {"embedding": [0.0, 1.0, 0.0], "embeddingOption": "audio", "startSec": 0.0, "endSec": 4.0},
            {"embedding": [], "startSec": 8.0},
        ]},
    )  # fmt: skip
    ctx = _marengo_ctx(storage, bedrock, bucket_owner="111122223333")
    sleeps: list[float] = []
    env = w8.run(fake_prep(tmp_path, duration=12.0), ctx, sleep=sleeps.append)

    kwargs = bedrock.start_marengo_async.call_args.kwargs
    assert kwargs["video_s3_uri"] == S3_VIDEO and kwargs["bucket_owner"] == "111122223333"
    assert kwargs["output_s3_uri"].endswith("captures/c_fake/witness/w8_marengo_out")
    assert env.status == "done" and env.model_id == "us.twelvelabs.marengo-embed-3-0-v1:0"
    assert [(i.t, i.t_end, i.data["embedding_option"]) for i in env.items] == [(0.0, 4.0, "audio"), (4.0, 8.0, "visual")]
    assert sleeps == [5.0]
    w8.run(fake_prep(tmp_path, duration=12.0, capture_id="c_two"), ctx, sleep=sleeps.append)
    assert bedrock.start_marengo_async.call_count == 1


def test_w8_job_failure_and_timeout(tmp_path: Path, storage) -> None:  # type: ignore[no-untyped-def]
    bedrock = MagicMock()
    bedrock.start_marengo_async.return_value = ARN
    bedrock.runtime.get_async_invoke.return_value = {"status": "Failed", "failureMessage": "bad video"}
    with pytest.raises(RuntimeError, match="bad video"):
        w8.run(fake_prep(tmp_path), _marengo_ctx(storage, bedrock), sleep=lambda _: None)
    bedrock.runtime.get_async_invoke.return_value = {"status": "InProgress"}
    now = [0.0]

    def sleep(s: float) -> None:
        now[0] += s

    with pytest.raises(TimeoutError):
        w8.run(fake_prep(tmp_path, sha256="ee" * 32), _marengo_ctx(storage, bedrock), timeout_s=30, sleep=sleep, clock=lambda: now[0])


def test_search_moments_ranks_by_cosine() -> None:
    items = [
        WitnessItem(t=0.0, kind="moment_embedding", data={"embedding": [1.0, 0.0]}),
        WitnessItem(t=4.0, kind="moment_embedding", data={"embedding": [0.7, 0.7]}),
        WitnessItem(t=8.0, kind="moment_embedding", data={"embedding": [0.0, 1.0]}),
        WitnessItem(t=9.0, kind="word", data={"word": "no embedding"}),
    ]
    hits = w8.search_moments([0.9, 0.1], items, k=2)
    assert [item.t for _, item in hits] == [0.0, 4.0]
    assert hits[0][0] > hits[1][0] > 0.5
    assert w8.search_moments([0.0, 0.0], items, k=1)[0][0] == 0.0
    assert w8.search_moments([1.0, 0.0], [], k=5) == []
    assert w8.cosine([1.0, 0.0], [0.0, 1.0]) == 0.0
