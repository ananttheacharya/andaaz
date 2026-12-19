"""W6: Amazon Transcribe batch -- the primary managed ASR witness (video *and* audio_only)."""

from __future__ import annotations

import logging
import re
import time
import uuid
from collections.abc import Callable
from typing import Any

from andaaz_capture.preprocess import PreprocessResult
from andaaz_common import WitnessEnvelope, WitnessItem, WitnessUsage

from ._asr_common import normalize_languages, spread_words, word_item
from ._cache import cache_version, cached_run, skipped_envelope
from ._context import WitnessContext

_LOG = logging.getLogger(__name__)

WITNESS = "w6_transcribe"
VERSION = "1"
MODEL_ID = "amazon.transcribe"
OVERRIDE_CONFIDENCE = 0.95
DEFAULT_LANGUAGES = ["hi-IN", "en-IN"]
MULTI_LANGUAGE_OK = {"hi-IN", "en-IN", "ta-IN", "te-IN"}
SINGLE_ONLY = {"kn-IN", "mr-IN"}
USD_PER_MINUTE = 0.024
S3_REQUIRED = "Amazon Transcribe requires S3 storage (set ANDAAZ_STORAGE_BACKEND=s3)"


def plan_language(requested: list[str] | None) -> dict[str, Any]:
    """Job parameters: multi-language ID for Hindi/English/Tamil/Telugu mixes, else one language.

    kn-IN and mr-IN are not supported by multi-language identification, so they always use a
    single ``LanguageCode``.
    """
    languages = normalize_languages(requested) or list(DEFAULT_LANGUAGES)
    single_only = [lang for lang in languages if lang in SINGLE_ONLY]
    if single_only:
        return {"LanguageCode": single_only[0]}
    multi = [lang for lang in languages if lang in MULTI_LANGUAGE_OK]
    if len(multi) >= 2:
        return {"IdentifyMultipleLanguages": True, "LanguageOptions": multi}
    return {"LanguageCode": multi[0] if multi else DEFAULT_LANGUAGES[0]}


def vocabulary_settings(plan: dict[str, Any], prefix: str) -> dict[str, Any]:
    """Job parameters that attach the custom vocabularies (only hi-IN and en-IN have one)."""
    from andaaz_capture.transcribe_vocab import VOCAB_LANGUAGES, vocabulary_name

    if not prefix:
        return {}
    if "LanguageCode" in plan:
        lang = plan["LanguageCode"]
        return {"Settings": {"VocabularyName": vocabulary_name(prefix, lang)}} if lang in VOCAB_LANGUAGES else {}
    per_lang = {
        lang: {"VocabularyName": vocabulary_name(prefix, lang)}
        for lang in plan.get("LanguageOptions", [])
        if lang in VOCAB_LANGUAGES
    }
    return {"LanguageIdSettings": per_lang} if per_lang else {}


def job_name(capture_id: str) -> str:
    safe = re.sub(r"[^0-9A-Za-z._-]", "-", capture_id)[:150]
    return f"andaaz-{safe}-{uuid.uuid4().hex[:8]}"


def parse_transcript(doc: dict[str, Any]) -> list[WitnessItem]:
    items: list[WitnessItem] = []
    for entry in (doc.get("results") or {}).get("items", []):
        if entry.get("type") != "pronunciation":
            continue
        alternatives = entry.get("alternatives") or [{}]
        content = str(alternatives[0].get("content") or "").strip()
        if not content or "start_time" not in entry:
            continue
        try:
            confidence = float(alternatives[0].get("confidence"))
        except (TypeError, ValueError):
            confidence = None
        items.append(
            word_item(
                content,
                float(entry["start_time"]),
                float(entry.get("end_time", entry["start_time"])),
                confidence,
                entry.get("speaker_label"),
            )
        )
    return items


def _override_items(text: str, duration_s: float) -> list[WitnessItem]:
    return spread_words(text, 0.0, max(duration_s, 0.0), OVERRIDE_CONFIDENCE)


def _wait_for_job(
    client: Any, name: str, *, timeout_s: float, sleep: Callable[[float], None], clock: Callable[[], float]
) -> dict[str, Any]:
    deadline = clock() + timeout_s
    delay = 2.0
    while True:
        job = client.get_transcription_job(TranscriptionJobName=name)["TranscriptionJob"]
        status = job.get("TranscriptionJobStatus")
        if status == "COMPLETED":
            return job
        if status == "FAILED":
            raise RuntimeError(f"Transcribe job failed: {job.get('FailureReason', 'unknown reason')}")
        if clock() + delay > deadline:
            raise TimeoutError(f"Transcribe job {name} did not finish within {timeout_s:.0f}s")
        sleep(delay)
        delay = min(delay * 1.5, 20.0)


def run(
    prep: PreprocessResult,
    ctx: WitnessContext,
    *,
    transcript_override: str | None = None,
    timeout_s: float = 1800.0,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> WitnessEnvelope:
    override = transcript_override if transcript_override is not None else ctx.transcript_override
    if override is not None and override.strip():
        return WitnessEnvelope(
            witness=WITNESS,
            witness_version=VERSION,
            capture_id=prep.capture_id,
            model_id="transcript_override",
            input={"override": True, "sha256": prep.sha256},
            items=_override_items(override, prep.duration_s),
        )
    if not ctx.settings.enable_transcribe:
        return skipped_envelope(WITNESS, prep.capture_id, "Transcribe disabled (ANDAAZ_ENABLE_TRANSCRIBE=false)", VERSION)
    if prep.audio_path is None:
        return skipped_envelope(WITNESS, prep.capture_id, "capture has no audio", VERSION)
    if not ctx.uses_s3:
        return skipped_envelope(WITNESS, prep.capture_id, S3_REQUIRED, VERSION)

    plan = plan_language(ctx.languages)
    vocab = vocabulary_settings(plan, ctx.settings.transcribe_vocabulary)
    version = cache_version(
        VERSION, *(plan.get("LanguageOptions") or [plan.get("LanguageCode")]), ctx.settings.transcribe_vocabulary
    )

    def produce() -> WitnessEnvelope:
        client = ctx.client("transcribe")
        audio_uri = ctx.audio_s3_uri or ctx.storage.put_file(
            f"captures/{prep.capture_id}/media/{prep.audio_path.name}", prep.audio_path
        )
        name = job_name(prep.capture_id)
        output_key = f"captures/{prep.capture_id}/witness/{WITNESS}.transcript.json"
        params: dict[str, Any] = {
            "TranscriptionJobName": name,
            "Media": {"MediaFileUri": audio_uri},
            "MediaFormat": "flac",
            "OutputBucketName": ctx.settings.media_bucket,
            "OutputKey": output_key,
            **plan,
        }
        if "LanguageCode" in plan:
            params["Settings"] = {"ShowSpeakerLabels": True, "MaxSpeakerLabels": 4}
        if "Settings" in vocab:
            params["Settings"] = {**params.get("Settings", {}), **vocab["Settings"]}
        if "LanguageIdSettings" in vocab:
            params["LanguageIdSettings"] = vocab["LanguageIdSettings"]
        client.start_transcription_job(**params)
        _wait_for_job(client, name, timeout_s=timeout_s, sleep=sleep, clock=clock)
        document = ctx.storage.get_json(output_key)
        cost = prep.duration_s / 60.0 * USD_PER_MINUTE
        if ctx.ledger is not None:
            ctx.ledger.record_llm_call(
                purpose=WITNESS,
                model_id=MODEL_ID,
                capture_id=prep.capture_id,
                media_seconds=prep.duration_s,
                cost_usd=cost,
            )
        return WitnessEnvelope(
            witness=WITNESS,
            witness_version=version,
            capture_id=prep.capture_id,
            model_id=MODEL_ID,
            input={
                "audio_s3": audio_uri,
                "job": name,
                "language": plan,
                "vocabulary": vocab or None,
                "sha256": prep.sha256,
            },
            items=parse_transcript(document),
            raw_uri=ctx.storage.uri_for(output_key),
            usage=WitnessUsage(media_seconds=prep.duration_s, cost_usd=round(cost, 6)),
        )

    return cached_run(ctx, prep, WITNESS, version, produce)
