"""W10: open-source Whisper on our own SageMaker endpoint, one request per <= 30 s audio chunk.

The stand-in for W6 when Amazon Transcribe is not available (the Free plan blocks it). The
endpoint is the Hugging Face inference container with ``HF_TASK=automatic-speech-recognition``,
made by ``python -m andaaz_capture.whisper_endpoint deploy``. Two ways to call it:

- raw FLAC bytes (default): Whisper picks the language itself and usually writes Hinglish as English
  ("adrak" -> "ginger"); answers ``{"text"}``, so word times are spread evenly over the chunk.
- ``ANDAAZ_WHISPER_LANGUAGE=hindi`` (any Whisper language name): the chunk goes to the media bucket and
  the endpoint gets a short-lived presigned URL plus ``language``/``task=transcribe`` and word timestamps,
  so mom's own words are kept, in Devanagari, with real word times. The container's JSON input can
  carry parameters but not audio bytes, hence the URL.
"""

from __future__ import annotations

import json
from typing import Any

from andaaz_capture.preprocess import AudioChunk, PreprocessResult
from andaaz_common import WitnessEnvelope, WitnessItem, WitnessUsage

from ._asr_common import spread_words, word_item
from ._cache import cache_version, cached_run, skipped_envelope, store_raw
from ._context import WitnessContext, map_parallel

WITNESS = "w10_whisper"
VERSION = "1"
MODEL_ID = "openai-whisper"
DEFAULT_CONFIDENCE = 0.7


def _text_of(body: Any) -> str:
    if isinstance(body, list):
        return " ".join(_text_of(b) for b in body).strip()
    if isinstance(body, dict):
        return str(body.get("text") or body.get("transcript") or "").strip()
    return str(body or "").strip()


def parse_response(body: Any, chunk: AudioChunk) -> list[WitnessItem]:
    """``{"text"}``, ``[{"text"}]`` or ``{"chunks": [{"text", "timestamp": [s, e]}]}``; chunk offset added."""
    offset = chunk.start_s
    stamped = body.get("chunks") if isinstance(body, dict) else None
    if isinstance(stamped, list) and stamped:
        items: list[WitnessItem] = []
        for part in stamped:
            text = str(part.get("text") or "").strip()
            stamp = part.get("timestamp") or [None, None]
            start = float(stamp[0]) if stamp[0] is not None else 0.0
            end = float(stamp[1]) if len(stamp) > 1 and stamp[1] is not None else chunk.end_s - offset
            tokens = text.split()
            if len(tokens) == 1:
                items.append(word_item(tokens[0], offset + start, offset + end, DEFAULT_CONFIDENCE))
            elif tokens:
                items.extend(spread_words(text, offset + start, offset + end, DEFAULT_CONFIDENCE))
        if items:
            return items
    return spread_words(_text_of(body), offset, chunk.end_s, DEFAULT_CONFIDENCE)


URL_TTL_S = 900
# ANDAAZ_WHISPER_LANGUAGE=capture: use the capture's first language.
WHISPER_LANGUAGES = {"hi": "hindi", "en": "english", "mr": "marathi", "kn": "kannada", "ta": "tamil", "te": "telugu",
                     "bn": "bengali", "gu": "gujarati", "ml": "malayalam", "pa": "punjabi", "hinglish": "hindi"}


def language_for(setting: str, languages: list[str] | None) -> str:
    """The Whisper language to force, or "" to let Whisper pick."""
    if setting.strip().lower() != "capture":
        return setting.strip()
    for code in languages or []:
        name = WHISPER_LANGUAGES.get(code.split("-")[0].split("_")[0].lower())
        if name:
            return name
    return ""


def build_request(language: str, url: str) -> dict[str, Any]:
    return {
        "inputs": url,
        "parameters": {"return_timestamps": "word", "generate_kwargs": {"language": language, "task": "transcribe"}},
    }


def _chunk_url(ctx: WitnessContext, prep: PreprocessResult, chunk: AudioChunk) -> tuple[str, str]:
    """Upload the chunk under ``tmp/whisper/`` and return (key, presigned GET URL)."""
    bucket = ctx.settings.media_bucket
    key = f"tmp/whisper/{prep.sha256[:16]}/{chunk.path.name}"
    s3 = ctx.client("s3")
    s3.put_object(Bucket=bucket, Key=key, Body=chunk.path.read_bytes(), ContentType="audio/flac")
    url = s3.generate_presigned_url("get_object", Params={"Bucket": bucket, "Key": key}, ExpiresIn=URL_TTL_S)
    return key, url


def _transcribe_chunk(
    ctx: WitnessContext, prep: PreprocessResult, chunk: AudioChunk, language: str
) -> tuple[list[WitnessItem], Any]:
    client = ctx.client("sagemaker-runtime")
    if language:
        key, url = _chunk_url(ctx, prep, chunk)
        try:
            response = client.invoke_endpoint(
                EndpointName=ctx.settings.sm_whisper_endpoint,
                ContentType="application/json",
                Accept="application/json",
                Body=json.dumps(build_request(language, url)),
            )
        finally:
            ctx.client("s3").delete_object(Bucket=ctx.settings.media_bucket, Key=key)
    else:
        response = client.invoke_endpoint(
            EndpointName=ctx.settings.sm_whisper_endpoint,
            ContentType="audio/x-flac",
            Accept="application/json",
            Body=chunk.path.read_bytes(),
        )
    body = response["Body"]
    parsed = json.loads(body.read() if hasattr(body, "read") else body)
    return parse_response(parsed, chunk), parsed


def run(prep: PreprocessResult, ctx: WitnessContext) -> WitnessEnvelope:
    if not ctx.settings.enable_whisper:
        return skipped_envelope(WITNESS, prep.capture_id, "Whisper disabled (ANDAAZ_ENABLE_WHISPER=false)", VERSION)
    if prep.audio_path is None or not prep.audio_chunks:
        return skipped_envelope(WITNESS, prep.capture_id, "capture has no audio", VERSION)
    endpoint = ctx.settings.sm_whisper_endpoint
    language = language_for(ctx.settings.whisper_language, ctx.languages)
    if language and not ctx.settings.media_bucket:
        return skipped_envelope(WITNESS, prep.capture_id, "ANDAAZ_WHISPER_LANGUAGE needs ANDAAZ_MEDIA_BUCKET", VERSION)
    version = cache_version(VERSION, endpoint, language)

    def produce() -> WitnessEnvelope:
        # Serverless endpoints allow few concurrent calls; 2 keeps us under the default limit.
        results = map_parallel(lambda c: _transcribe_chunk(ctx, prep, c, language), prep.audio_chunks, max_workers=2)
        items = [item for chunk_items, _ in results for item in chunk_items]
        items.sort(key=lambda i: i.t)
        return WitnessEnvelope(
            witness=WITNESS,
            witness_version=version,
            capture_id=prep.capture_id,
            model_id=MODEL_ID,
            input={"endpoint": endpoint, "language": language or "auto", "chunks": len(prep.audio_chunks), "sha256": prep.sha256},
            items=items,
            raw_uri=store_raw(ctx, prep, WITNESS, [raw for _, raw in results]),
            usage=WitnessUsage(media_seconds=prep.duration_s),
        )

    return cached_run(ctx, prep, WITNESS, version, produce)
