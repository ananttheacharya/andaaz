"""W5: Deepgram Nova-3 multilingual on SageMaker with ingredient-lexicon keyterm prompting."""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import urlencode

from andaaz_capture.preprocess import AudioChunk, PreprocessResult
from andaaz_common import WitnessEnvelope, WitnessItem, WitnessUsage

from ._asr_common import normalize_languages, spread_words, word_item
from ._cache import cache_version, cached_run, skipped_envelope, store_raw
from ._context import WitnessContext, map_parallel

WITNESS = "w5_deepgram"
VERSION = "1"
MODEL_ID = "deepgram-nova-3"
DEFAULT_CONFIDENCE = 0.8
KEYTERM_LIMIT = 100
# SageMaker rejects CustomAttributes longer than 1024 characters.
MAX_ATTRIBUTE_CHARS = 1000


def deepgram_language(languages: list[str]) -> str:
    """The single cook language, or ``multi`` for code-mixed / unknown speech."""
    return languages[0].split("-")[0] if len(languages) == 1 else "multi"


def fit_keyterms(base_query: list[tuple[str, str]], terms: list[str]) -> list[tuple[str, str]]:
    """Add as many ``keyterm`` params as fit inside the SageMaker attribute limit."""
    query = list(base_query)
    for term in terms:
        candidate = [*query, ("keyterm", term)]
        if len("/v1/listen?" + urlencode(candidate)) > MAX_ATTRIBUTE_CHARS:
            break
        query = candidate
    return query


def build_attributes(languages: list[str], keyterms: list[str]) -> str:
    base = [
        ("model", "nova-3"),
        ("language", deepgram_language(languages)),
        ("punctuate", "true"),
        ("diarize", "true"),
        ("smart_format", "false"),
    ]
    return "/v1/listen?" + urlencode(fit_keyterms(base, keyterms))


def parse_response(body: dict[str, Any], chunk: AudioChunk) -> list[WitnessItem]:
    alternatives = ((body.get("results") or {}).get("channels") or [{}])[0].get("alternatives") or [{}]
    alternative = alternatives[0]
    words = alternative.get("words") or []
    if not words:
        return spread_words(str(alternative.get("transcript") or ""), chunk.start_s, chunk.end_s, DEFAULT_CONFIDENCE)
    items: list[WitnessItem] = []
    for w in words:
        text = str(w.get("punctuated_word") or w.get("word") or "").strip()
        if not text:
            continue
        speaker = w.get("speaker")
        items.append(
            word_item(
                text,
                chunk.start_s + float(w.get("start", 0.0)),
                chunk.start_s + float(w.get("end", 0.0)),
                float(w["confidence"]) if w.get("confidence") is not None else DEFAULT_CONFIDENCE,
                None if speaker is None else f"spk_{speaker}",
            )
        )
    return items


def _transcribe_chunk(
    ctx: WitnessContext, chunk: AudioChunk, attributes: str
) -> tuple[list[WitnessItem], dict[str, Any]]:
    client = ctx.client("sagemaker-runtime")
    response = client.invoke_endpoint(
        EndpointName=ctx.settings.sm_deepgram_endpoint,
        ContentType="audio/flac",
        Accept="application/json",
        CustomAttributes=attributes,
        Body=chunk.path.read_bytes(),
    )
    body = response["Body"]
    parsed = json.loads(body.read() if hasattr(body, "read") else body)
    return parse_response(parsed, chunk), parsed


def run(prep: PreprocessResult, ctx: WitnessContext) -> WitnessEnvelope:
    if not ctx.settings.enable_deepgram:
        return skipped_envelope(WITNESS, prep.capture_id, "Deepgram disabled (ANDAAZ_ENABLE_DEEPGRAM=false)", VERSION)
    if prep.audio_path is None or not prep.audio_chunks:
        return skipped_envelope(WITNESS, prep.capture_id, "capture has no audio", VERSION)
    languages = normalize_languages(ctx.languages)
    keyterms = ctx.catalog.export_keyterms(languages or None, limit=KEYTERM_LIMIT) if ctx.catalog else []
    attributes = build_attributes(languages, keyterms)
    version = cache_version(VERSION, *languages, len(keyterms))

    def produce() -> WitnessEnvelope:
        results = map_parallel(lambda c: _transcribe_chunk(ctx, c, attributes), prep.audio_chunks, max_workers=4)
        items = [item for chunk_items, _ in results for item in chunk_items]
        items.sort(key=lambda i: i.t)
        return WitnessEnvelope(
            witness=WITNESS,
            witness_version=version,
            capture_id=prep.capture_id,
            model_id=MODEL_ID,
            input={
                "endpoint": ctx.settings.sm_deepgram_endpoint,
                "language": deepgram_language(languages),
                "keyterms": len(keyterms),
                "chunks": len(prep.audio_chunks),
                "sha256": prep.sha256,
            },
            items=items,
            raw_uri=store_raw(ctx, prep, WITNESS, [raw for _, raw in results]),
            usage=WitnessUsage(media_seconds=prep.duration_s),
        )

    return cached_run(ctx, prep, WITNESS, version, produce)
