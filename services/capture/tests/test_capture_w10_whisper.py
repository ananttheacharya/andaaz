from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from andaaz_capture_helpers import fake_prep

from andaaz_capture import whisper_endpoint as we
from andaaz_capture.asr_fusion import DEFAULT_WITNESS_PRIORS
from andaaz_capture.witnesses import ALL_WITNESSES
from andaaz_capture.witnesses import w10_whisper as w10
from andaaz_capture.witnesses._context import WitnessContext
from andaaz_common import Settings


def _sm_client(payloads: list[Any]) -> MagicMock:
    """Answers by chunk: the fake FLAC bytes end in the chunk index."""

    def invoke(**kw: Any) -> dict[str, Any]:
        audio = kw["Body"]
        index = int(audio.decode().rsplit("-", 1)[-1]) if isinstance(audio, bytes) and audio.startswith(b"fLaC-chunk-") else 0
        return {"Body": io.BytesIO(json.dumps(payloads[min(index, len(payloads) - 1)]).encode())}

    client = MagicMock()
    client.invoke_endpoint.side_effect = invoke
    return client


def _ctx(storage, client, **settings_kw: Any) -> WitnessContext:  # type: ignore[no-untyped-def]
    ctx = WitnessContext(settings=Settings(_env_file=None, **settings_kw), storage=storage, languages=["hi-IN", "en-IN"])
    ctx.clients["sagemaker-runtime"] = client
    return ctx


def test_registered_as_a_speech_witness() -> None:
    from andaaz_orchestrator.timeline import ASR_WITNESSES, VISUAL_PREFIXES

    assert "w10_whisper" in ALL_WITNESSES
    assert "w10_whisper".startswith(ASR_WITNESSES)
    assert not "w10_whisper".startswith(VISUAL_PREFIXES)
    assert all("w10_whisper" in weights for weights in DEFAULT_WITNESS_PRIORS.values())


def test_skips_when_disabled_or_no_audio(tmp_path: Path, storage) -> None:  # type: ignore[no-untyped-def]
    client = _sm_client([])
    off = w10.run(fake_prep(tmp_path), _ctx(storage, client))
    assert off.status == "skipped" and "ENABLE_WHISPER" in (off.skip_reason or "")
    silent = w10.run(fake_prep(tmp_path, audio=False), _ctx(storage, client, enable_whisper=True))
    assert "no audio" in (silent.skip_reason or "")
    client.invoke_endpoint.assert_not_called()


def test_sends_raw_flac_spreads_words_and_caches(tmp_path: Path, storage) -> None:  # type: ignore[no-untyped-def]
    client = _sm_client([{"text": " ek cup paani"}, [{"text": "adrak daalo"}]])
    ctx = _ctx(storage, client, enable_whisper=True, sm_whisper_endpoint="my-whisper")
    env = w10.run(fake_prep(tmp_path, duration=40.0, chunks=2), ctx)  # chunk 1 starts at 20 s
    assert env.status == "done" and env.model_id == "openai-whisper"
    assert [i.data["word"] for i in env.items] == ["ek", "cup", "paani", "adrak", "daalo"]
    assert env.items[0].t == pytest.approx(0.0) and env.items[3].t == pytest.approx(20.0)
    call = client.invoke_endpoint.call_args.kwargs
    assert call["EndpointName"] == "my-whisper" and call["ContentType"] == "audio/x-flac"
    assert isinstance(call["Body"], bytes)
    w10.run(fake_prep(tmp_path, duration=40.0, chunks=2, capture_id="c_again"), ctx)
    assert client.invoke_endpoint.call_count == 2  # second run served from the cache


def test_uses_chunk_timestamps_when_given(tmp_path: Path, storage) -> None:  # type: ignore[no-untyped-def]
    reply = {"text": "ek cup", "chunks": [{"text": " ek", "timestamp": [0.5, 0.9]}, {"text": " cup", "timestamp": [1.0, 1.4]}]}
    env = w10.run(fake_prep(tmp_path, duration=8.0), _ctx(storage, _sm_client([reply]), enable_whisper=True))
    assert [(i.data["word"], i.t, i.t_end) for i in env.items] == [("ek", 0.5, 0.9), ("cup", 1.0, 1.4)]


def test_endpoint_specs() -> None:
    model = we.model_spec("andaaz-whisper", "arn:aws:iam::1:role/r", "ap-southeast-2", "openai/whisper-small")
    container = model["PrimaryContainer"]
    assert container["Image"].startswith("763104351884.dkr.ecr.ap-southeast-2.amazonaws.com/huggingface-pytorch-inference:")
    assert container["Environment"]["HF_TASK"] == "automatic-speech-recognition"
    variant = we.endpoint_config_spec("andaaz-whisper")["ProductionVariants"][0]
    assert variant["ServerlessConfig"]["MemorySizeInMB"] == 3072 and variant["ModelName"] == "andaaz-whisper"


def test_deploy_creates_only_what_is_missing() -> None:
    sm = MagicMock()
    sm.describe_model.return_value = {}  # model already there
    sm.describe_endpoint_config.side_effect = Exception("Could not find endpoint configuration")
    sm.describe_endpoint.side_effect = [Exception("Could not find endpoint"), {"EndpointStatus": "Creating"}]
    status = we.deploy(sm, "andaaz-whisper", "arn:role", "ap-southeast-2", "openai/whisper-small", None, wait=False)
    assert status == "Creating"
    sm.create_model.assert_not_called()
    sm.create_endpoint_config.assert_called_once()
    sm.create_endpoint.assert_called_once_with(EndpointName="andaaz-whisper", EndpointConfigName="andaaz-whisper")


def test_language_mode_sends_a_presigned_url_and_cleans_up(tmp_path: Path, storage) -> None:  # type: ignore[no-untyped-def]
    reply = {"text": "एक कप", "chunks": [{"text": " एक", "timestamp": [0.0, 0.4]}, {"text": " कप", "timestamp": [0.4, 0.8]}]}
    client = _sm_client([reply])
    s3 = MagicMock()
    s3.generate_presigned_url.return_value = "https://bucket/tmp/whisper/x.flac?sig"
    ctx = _ctx(storage, client, enable_whisper=True, whisper_language="hindi", media_bucket="bkt")
    ctx.clients["s3"] = s3
    env = w10.run(fake_prep(tmp_path, duration=8.0), ctx)
    assert [i.data["word"] for i in env.items] == ["एक", "कप"]
    body = json.loads(client.invoke_endpoint.call_args.kwargs["Body"])
    assert body["inputs"].startswith("https://") and body["parameters"]["return_timestamps"] == "word"
    assert body["parameters"]["generate_kwargs"] == {"language": "hindi", "task": "transcribe"}
    key = s3.put_object.call_args.kwargs["Key"]
    assert key.startswith("tmp/whisper/") and s3.delete_object.call_args.kwargs == {"Bucket": "bkt", "Key": key}


def test_language_mode_needs_a_bucket(tmp_path: Path, storage) -> None:  # type: ignore[no-untyped-def]
    env = w10.run(fake_prep(tmp_path), _ctx(storage, _sm_client([]), enable_whisper=True, whisper_language="hindi"))
    assert env.status == "skipped" and "MEDIA_BUCKET" in (env.skip_reason or "")


def test_language_for() -> None:
    assert w10.language_for("", ["hi-IN"]) == ""
    assert w10.language_for("hindi", ["en"]) == "hindi"
    assert w10.language_for("capture", ["mr-IN", "hi-IN"]) == "marathi"
    assert w10.language_for("capture", ["en"]) == "english"
    assert w10.language_for("capture", ["xx"]) == ""
