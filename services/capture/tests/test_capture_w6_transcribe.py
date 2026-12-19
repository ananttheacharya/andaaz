from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from andaaz_capture_helpers import fake_prep

from andaaz_capture.witnesses import w6_transcribe as w6
from andaaz_capture.witnesses._context import WitnessContext
from andaaz_common import CostLedger

TRANSCRIPT = {
    "results": {
        "items": [
            {"type": "pronunciation", "start_time": "0.5", "end_time": "0.9", "alternatives": [{"content": "ek", "confidence": "0.98"}], "speaker_label": "spk_0"},
            {"type": "pronunciation", "start_time": "1.0", "end_time": "1.4", "alternatives": [{"content": "cup", "confidence": "0.91"}], "speaker_label": "spk_0"},
            {"type": "punctuation", "alternatives": [{"content": ",", "confidence": "0.0"}]},
            {"type": "pronunciation", "start_time": "1.5", "end_time": "2.0", "alternatives": [{"content": "paani", "confidence": "0.62"}]},
        ]
    }
}  # fmt: skip


def _transcribe_client(storage, key_prefix: str = "captures/c_fake/witness", polls: int = 1) -> MagicMock:  # type: ignore[no-untyped-def]
    client = MagicMock()
    client.start_transcription_job.side_effect = lambda **kw: storage.put_json(kw["OutputKey"], TRANSCRIPT)
    statuses = [{"TranscriptionJob": {"TranscriptionJobStatus": "IN_PROGRESS"}}] * polls
    statuses.append({"TranscriptionJob": {"TranscriptionJobStatus": "COMPLETED"}})
    client.get_transcription_job.side_effect = statuses
    return client


def _ctx(settings, storage, client=None, **kw: Any) -> WitnessContext:  # type: ignore[no-untyped-def]
    ctx = WitnessContext(settings=settings, storage=storage, **kw)
    if client is not None:
        ctx.clients["transcribe"] = client
    return ctx


def test_plan_language_rules() -> None:
    assert w6.plan_language(None) == {"IdentifyMultipleLanguages": True, "LanguageOptions": ["hi-IN", "en-IN"]}
    assert w6.plan_language(["hi", "en-IN", "ta"]) == {
        "IdentifyMultipleLanguages": True, "LanguageOptions": ["hi-IN", "en-IN", "ta-IN"],
    }  # fmt: skip
    assert w6.plan_language(["kn-IN"]) == {"LanguageCode": "kn-IN"}
    assert w6.plan_language(["hi-IN", "en-IN", "kn-IN"]) == {"LanguageCode": "kn-IN"}  # kn/mr: single language only
    assert w6.plan_language(["mr"]) == {"LanguageCode": "mr-IN"}
    assert w6.plan_language(["te-IN"]) == {"LanguageCode": "te-IN"}
    assert w6.plan_language(["xx"]) == w6.plan_language(None)


def test_transcript_override_needs_no_aws(tmp_path: Path, settings, storage) -> None:  # type: ignore[no-untyped-def]
    ctx = _ctx(settings, storage)
    prep = fake_prep(tmp_path, duration=10.0)
    env = w6.run(prep, ctx, transcript_override="ek cup paani daalo aur ubaal")
    assert env.status == "done" and env.model_id == "transcript_override"
    assert [i.data["word"] for i in env.items] == ["ek", "cup", "paani", "daalo", "aur", "ubaal"]
    assert all(i.kind == "word" and i.confidence == 0.95 for i in env.items)
    assert env.items[0].t == 0.0 and env.items[-1].t_end == pytest.approx(10.0)
    step = 10.0 / 6
    assert env.items[1].t == pytest.approx(step, abs=1e-2)  # evenly spread across duration_s
    # the context-level override works too (that is how the runner passes it)
    ctx2 = _ctx(settings, storage, transcript_override="ek do teen")
    assert [i.data["word"] for i in w6.run(prep, ctx2).items] == ["ek", "do", "teen"]


def test_override_works_for_audio_only_and_ignores_disabled_flag(tmp_path: Path, storage) -> None:  # type: ignore[no-untyped-def]
    from andaaz_common import Settings

    off = Settings(_env_file=None, enable_transcribe=False)
    prep = fake_prep(tmp_path, modality="audio_only", duration=4.0)
    assert w6.run(prep, _ctx(off, storage), transcript_override="hello there").status == "done"
    assert w6.run(prep, _ctx(off, storage)).status == "skipped"


def test_local_storage_skips_with_clear_message(tmp_path: Path, settings, storage) -> None:  # type: ignore[no-untyped-def]
    env = w6.run(fake_prep(tmp_path), _ctx(settings, storage))
    assert env.status == "skipped"
    assert env.skip_reason == "Amazon Transcribe requires S3 storage (set ANDAAZ_STORAGE_BACKEND=s3)"


def test_no_audio_is_skipped(tmp_path: Path, s3_settings, storage) -> None:  # type: ignore[no-untyped-def]
    env = w6.run(fake_prep(tmp_path, audio=False), _ctx(s3_settings, storage))
    assert env.status == "skipped" and "no audio" in (env.skip_reason or "")


def test_multi_language_job_for_hinglish(tmp_path: Path, s3_settings, storage) -> None:  # type: ignore[no-untyped-def]
    client = _transcribe_client(storage)
    ledger = CostLedger(":memory:")
    ctx = _ctx(s3_settings, storage, client, languages=["hi-IN", "en-IN"], ledger=ledger)
    sleeps: list[float] = []
    env = w6.run(fake_prep(tmp_path, duration=120.0), ctx, sleep=sleeps.append)

    params = client.start_transcription_job.call_args.kwargs
    assert params["IdentifyMultipleLanguages"] is True
    assert params["LanguageOptions"] == ["hi-IN", "en-IN"]
    assert "LanguageCode" not in params and "Settings" not in params
    assert params["MediaFormat"] == "flac"
    assert params["OutputBucketName"] == "test-bucket"
    assert params["OutputKey"] == "captures/c_fake/witness/w6_transcribe.transcript.json"
    assert params["Media"]["MediaFileUri"].endswith("captures/c_fake/media/audio.flac")
    assert params["TranscriptionJobName"].startswith("andaaz-c_fake-")

    assert env.status == "done" and env.model_id == "amazon.transcribe"
    assert [(i.data["word"], i.t, i.t_end) for i in env.items] == [("ek", 0.5, 0.9), ("cup", 1.0, 1.4), ("paani", 1.5, 2.0)]
    assert env.items[0].confidence == pytest.approx(0.98) and env.items[0].data["speaker"] == "spk_0"
    assert "speaker" not in env.items[2].data
    assert env.usage.media_seconds == 120.0 and env.usage.cost_usd == pytest.approx(0.048)
    assert sleeps and sleeps[0] == 2.0  # polled once before completion
    assert ledger.capture_cost("c_fake") == pytest.approx(0.048)


def test_single_language_job_for_kannada(tmp_path: Path, s3_settings, storage) -> None:  # type: ignore[no-untyped-def]
    client = _transcribe_client(storage, polls=0)
    env = w6.run(fake_prep(tmp_path), _ctx(s3_settings, storage, client, languages=["kn-IN"]), sleep=lambda _: None)
    params = client.start_transcription_job.call_args.kwargs
    assert params["LanguageCode"] == "kn-IN"
    assert "IdentifyMultipleLanguages" not in params and "LanguageOptions" not in params
    assert params["Settings"]["ShowSpeakerLabels"] is True
    assert env.status == "done"


def test_works_for_audio_only_captures(tmp_path: Path, s3_settings, storage) -> None:  # type: ignore[no-untyped-def]
    client = _transcribe_client(storage, polls=0)
    env = w6.run(fake_prep(tmp_path, modality="audio_only"), _ctx(s3_settings, storage, client), sleep=lambda _: None)
    assert env.status == "done" and len(env.items) == 3


def test_failed_job_raises_with_reason(tmp_path: Path, s3_settings, storage) -> None:  # type: ignore[no-untyped-def]
    client = MagicMock()
    client.get_transcription_job.return_value = {
        "TranscriptionJob": {"TranscriptionJobStatus": "FAILED", "FailureReason": "Unsupported media"}
    }
    with pytest.raises(RuntimeError, match="Unsupported media"):
        w6.run(fake_prep(tmp_path), _ctx(s3_settings, storage, client), sleep=lambda _: None)


def test_polling_times_out_with_exponential_backoff(tmp_path: Path, s3_settings, storage) -> None:  # type: ignore[no-untyped-def]
    client = MagicMock()
    client.get_transcription_job.return_value = {"TranscriptionJob": {"TranscriptionJobStatus": "IN_PROGRESS"}}
    now = [0.0]
    sleeps: list[float] = []

    def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        now[0] += seconds

    with pytest.raises(TimeoutError):
        w6.run(fake_prep(tmp_path), _ctx(s3_settings, storage, client), timeout_s=60, sleep=sleep, clock=lambda: now[0])
    assert sleeps[:3] == [2.0, 3.0, 4.5]
    assert sum(sleeps) <= 60


def test_cache_hit_skips_second_job(tmp_path: Path, s3_settings, storage) -> None:  # type: ignore[no-untyped-def]
    client = _transcribe_client(storage, polls=0)
    ctx = _ctx(s3_settings, storage, client)
    w6.run(fake_prep(tmp_path, capture_id="c_fake"), ctx, sleep=lambda _: None)
    again = w6.run(fake_prep(tmp_path, capture_id="c_other"), ctx, sleep=lambda _: None)
    assert client.start_transcription_job.call_count == 1
    assert again.capture_id == "c_other" and len(again.items) == 3


def test_parse_transcript_ignores_items_without_times() -> None:
    doc = {"results": {"items": [{"type": "pronunciation", "alternatives": [{"content": "x"}]}]}}
    assert w6.parse_transcript(doc) == []
    assert w6.parse_transcript({}) == []


def test_vocabulary_settings() -> None:
    multi = w6.plan_language(["hi-IN", "en-IN", "ta-IN"])
    assert w6.vocabulary_settings(multi, "") == {}
    assert w6.vocabulary_settings(multi, "voc") == {
        "LanguageIdSettings": {"hi-IN": {"VocabularyName": "voc-hi-IN"}, "en-IN": {"VocabularyName": "voc-en-IN"}}
    }
    assert w6.vocabulary_settings({"LanguageCode": "hi-IN"}, "voc") == {"Settings": {"VocabularyName": "voc-hi-IN"}}
    assert w6.vocabulary_settings({"LanguageCode": "kn-IN"}, "voc") == {}


def test_jobs_use_the_vocabulary_when_configured(tmp_path: Path, s3_settings, storage) -> None:  # type: ignore[no-untyped-def]
    vocab_settings = s3_settings.model_copy(update={"transcribe_vocabulary": "andaaz-cooking"})
    client = _transcribe_client(storage, polls=0)
    ctx = _ctx(vocab_settings, storage, client, languages=["hi-IN", "en-IN"])
    env = w6.run(fake_prep(tmp_path), ctx, sleep=lambda _: None)
    params = client.start_transcription_job.call_args.kwargs
    assert params["LanguageIdSettings"]["hi-IN"] == {"VocabularyName": "andaaz-cooking-hi-IN"}
    assert env.input["vocabulary"] == {"LanguageIdSettings": params["LanguageIdSettings"]}

    client = _transcribe_client(storage, polls=0)
    ctx = _ctx(vocab_settings, storage, client, languages=["hi-IN"])
    w6.run(fake_prep(tmp_path, capture_id="c_hi"), ctx, sleep=lambda _: None)
    assert client.start_transcription_job.call_args.kwargs["Settings"] == {
        "ShowSpeakerLabels": True, "MaxSpeakerLabels": 4, "VocabularyName": "andaaz-cooking-hi-IN",
    }  # fmt: skip
    plain_ctx = _ctx(s3_settings, storage, _transcribe_client(storage, polls=0), languages=["hi-IN", "en-IN"])
    plain = w6.run(fake_prep(tmp_path, capture_id="c_plain"), plain_ctx, sleep=lambda _: None)
    assert plain.witness_version != env.witness_version  # a vocabulary changes the cache key
