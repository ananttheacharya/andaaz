"""W4: Sarvam Saaras v3 (``codemix``) on SageMaker, one request per <= 30 s audio chunk."""

from __future__ import annotations

import base64
import json
from typing import Any

from andaaz_capture.preprocess import AudioChunk, PreprocessResult
from andaaz_common import WitnessEnvelope, WitnessItem, WitnessUsage

from ._asr_common import normalize_languages, spread_words, word_item
from ._cache import cache_version, cached_run, skipped_envelope, store_raw
from ._context import WitnessContext, map_parallel

WITNESS = "w4_saaras"
VERSION = "1"
MODEL_ID = "sarvam-saaras-v3"
DEFAULT_CONFIDENCE = 0.8


def build_payload(audio: bytes, languages: list[str]) -> dict[str, Any]:
    return {
        "audio": base64.b64encode(audio).decode("ascii"),
        "model": "saaras:v3",
        "mode": "codemix",
        "language_code": languages[0] if len(languages) == 1 else "unknown",
        "with_timestamps": True,
    }


def parse_response(body: dict[str, Any], chunk: AudioChunk) -> list[WitnessItem]:
    """Accept the REST-style ``timestamps`` block or a ``words`` list; offsets are added back."""
    offset = chunk.start_s
    stamps = body.get("timestamps") or {}
    words = stamps.get("words")
    starts, ends = stamps.get("start_time_seconds"), stamps.get("end_time_seconds")
    if words and starts and ends and len(words) == len(starts) == len(ends):
        return [
            word_item(str(w), offset + float(s), offset + float(e), DEFAULT_CONFIDENCE)
            for w, s, e in zip(words, starts, ends, strict=True)
            if str(w).strip()
        ]
    listed = body.get("words")
    if isinstance(listed, list) and listed:
        return [
            word_item(
                str(w.get("word") or w.get("text") or ""),
                offset + float(w.get("start", w.get("start_time", 0.0))),
                offset + float(w.get("end", w.get("end_time", 0.0))),
                float(w["confidence"]) if w.get("confidence") is not None else DEFAULT_CONFIDENCE,
            )
            for w in listed
            if str(w.get("word") or w.get("text") or "").strip()
        ]
    return spread_words(str(body.get("transcript") or ""), offset, chunk.end_s, DEFAULT_CONFIDENCE)


def _transcribe_chunk(
    ctx: WitnessContext, chunk: AudioChunk, languages: list[str]
) -> tuple[list[WitnessItem], dict[str, Any]]:
    client = ctx.client("sagemaker-runtime")
    response = client.invoke_endpoint(
        EndpointName=ctx.settings.sm_saaras_endpoint,
        ContentType="application/json",
        Accept="application/json",
        Body=json.dumps(build_payload(chunk.path.read_bytes(), languages)),
    )
    body = response["Body"]
    parsed = json.loads(body.read() if hasattr(body, "read") else body)
    return parse_response(parsed, chunk), parsed


def run(prep: PreprocessResult, ctx: WitnessContext) -> WitnessEnvelope:
    if not ctx.settings.enable_saaras:
        return skipped_envelope(WITNESS, prep.capture_id, "Saaras disabled (ANDAAZ_ENABLE_SAARAS=false)", VERSION)
    if prep.audio_path is None or not prep.audio_chunks:
        return skipped_envelope(WITNESS, prep.capture_id, "capture has no audio", VERSION)
    languages = normalize_languages(ctx.languages)
    version = cache_version(VERSION, *languages)

    def produce() -> WitnessEnvelope:
        results = map_parallel(lambda c: _transcribe_chunk(ctx, c, languages), prep.audio_chunks, max_workers=4)
        items = [item for chunk_items, _ in results for item in chunk_items]
        items.sort(key=lambda i: i.t)
        return WitnessEnvelope(
            witness=WITNESS,
            witness_version=version,
            capture_id=prep.capture_id,
            model_id=MODEL_ID,
            input={"endpoint": ctx.settings.sm_saaras_endpoint, "chunks": len(prep.audio_chunks), "sha256": prep.sha256},
            items=items,
            raw_uri=store_raw(ctx, prep, WITNESS, [raw for _, raw in results]),
            usage=WitnessUsage(media_seconds=prep.duration_s),
        )

    return cached_run(ctx, prep, WITNESS, version, produce)
