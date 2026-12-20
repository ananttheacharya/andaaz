"""W4: Sarvam Saaras v3 (``codemix``), one request per <= 30 s audio chunk.

Two backends: a Marketplace SageMaker endpoint (default) or Sarvam's own REST API
(``ANDAAZ_SAARAS_BACKEND=api``, key in ``SARVAM_API_KEY`` or added by the network proxy).
"""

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
        # Sarvam's REST API puts whole phrases in "words": spread each phrase's tokens over its span.
        items: list[WitnessItem] = []
        for w, s, e in zip(words, starts, ends, strict=True):
            text = str(w).strip()
            if len(text.split()) == 1:
                items.append(word_item(text, offset + float(s), offset + float(e), DEFAULT_CONFIDENCE))
            elif text:
                items.extend(spread_words(text, offset + float(s), offset + float(e), DEFAULT_CONFIDENCE))
        return items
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


def api_form(settings: Any, languages: list[str]) -> dict[str, str]:
    form = {"model": settings.saaras_model, "mode": settings.saaras_mode, "with_timestamps": "true"}
    form["language_code"] = languages[0] if len(languages) == 1 else "unknown"
    return form


def _transcribe_chunk_api(
    ctx: WitnessContext, chunk: AudioChunk, languages: list[str]
) -> tuple[list[WitnessItem], dict[str, Any]]:
    import httpx

    response = httpx.post(
        ctx.settings.sarvam_api_url,
        headers={"api-subscription-key": ctx.settings.sarvam_api_key or "set-by-proxy"},
        data=api_form(ctx.settings, languages),
        files={"file": (chunk.path.name, chunk.path.read_bytes(), "audio/flac")},
        timeout=120,
    )
    if response.status_code >= 400:
        raise RuntimeError(f"Sarvam API {response.status_code}: {response.text[:300]}")
    parsed = response.json()
    return parse_response(parsed, chunk), parsed


def _transcribe_chunk(
    ctx: WitnessContext, chunk: AudioChunk, languages: list[str]
) -> tuple[list[WitnessItem], dict[str, Any]]:
    if ctx.settings.saaras_backend == "api":
        return _transcribe_chunk_api(ctx, chunk, languages)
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
    api = ctx.settings.saaras_backend == "api"
    target = ctx.settings.sarvam_api_url if api else ctx.settings.sm_saaras_endpoint
    extra = (ctx.settings.saaras_model, ctx.settings.saaras_mode) if api else ()
    version = cache_version(VERSION, *languages, *extra)

    def produce() -> WitnessEnvelope:
        results = map_parallel(lambda c: _transcribe_chunk(ctx, c, languages), prep.audio_chunks, max_workers=4)
        items = [item for chunk_items, _ in results for item in chunk_items]
        items.sort(key=lambda i: i.t)
        return WitnessEnvelope(
            witness=WITNESS,
            witness_version=version,
            capture_id=prep.capture_id,
            model_id=MODEL_ID,
            input={"endpoint": target, "chunks": len(prep.audio_chunks), "sha256": prep.sha256},
            items=items,
            raw_uri=store_raw(ctx, prep, WITNESS, [raw for _, raw in results]),
            usage=WitnessUsage(media_seconds=prep.duration_s),
        )

    return cached_run(ctx, prep, WITNESS, version, produce)
