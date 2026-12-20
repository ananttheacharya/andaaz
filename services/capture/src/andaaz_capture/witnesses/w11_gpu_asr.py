"""W11: a speech model on a GPU server of our own (e.g. Colab A100), over HTTP.

The server is ``tools/colab/andaaz_asr_colab.ipynb``: it loads a large Hindi/Hinglish model (default
``Oriserve/Whisper-Hindi2Hinglish-Prime``, which writes mom's speech as romanized Hinglish) and exposes
``POST /transcribe`` through a tunnel. Each <= 30 s FLAC chunk is posted as raw bytes; the reply is
``{"text", "chunks": [{"text", "timestamp": [s, e]}], "model"}``, the same shape as W10's.
Opt in with ``ANDAAZ_ENABLE_GPU_ASR=1`` and ``ANDAAZ_GPU_ASR_URL=https://<tunnel>``.
"""

from __future__ import annotations

from typing import Any

from andaaz_capture.preprocess import AudioChunk, PreprocessResult
from andaaz_common import WitnessEnvelope, WitnessItem, WitnessUsage

from ._cache import cache_version, cached_run, skipped_envelope, store_raw
from ._context import WitnessContext, map_parallel
from .w10_whisper import language_for, parse_response

WITNESS = "w11_gpu_asr"
VERSION = "1"


def _transcribe_chunk(ctx: WitnessContext, chunk: AudioChunk, language: str) -> tuple[list[WitnessItem], Any]:
    import httpx

    response = httpx.post(
        ctx.settings.gpu_asr_url.rstrip("/") + "/transcribe",
        params={"language": language} if language else None,
        content=chunk.path.read_bytes(),
        headers={"Content-Type": "audio/flac"},
        timeout=300,
    )
    if response.status_code >= 400:
        raise RuntimeError(f"GPU ASR {response.status_code}: {response.text[:300]}")
    parsed = response.json()
    return parse_response(parsed, chunk), parsed


def run(prep: PreprocessResult, ctx: WitnessContext) -> WitnessEnvelope:
    if not ctx.settings.enable_gpu_asr or not ctx.settings.gpu_asr_url:
        return skipped_envelope(WITNESS, prep.capture_id, "GPU ASR off (ANDAAZ_ENABLE_GPU_ASR / ANDAAZ_GPU_ASR_URL)", VERSION)
    if prep.audio_path is None or not prep.audio_chunks:
        return skipped_envelope(WITNESS, prep.capture_id, "capture has no audio", VERSION)
    language = language_for(ctx.settings.gpu_asr_language, ctx.languages)
    # The model is part of the cache key: the server says which one it runs, so ask once up front.
    version = cache_version(VERSION, ctx.settings.gpu_asr_model, language)

    def produce() -> WitnessEnvelope:
        results = map_parallel(lambda c: _transcribe_chunk(ctx, c, language), prep.audio_chunks, max_workers=2)
        items = [item for chunk_items, _ in results for item in chunk_items]
        items.sort(key=lambda i: i.t)
        served = next((r.get("model") for _, r in results if isinstance(r, dict) and r.get("model")), None)
        return WitnessEnvelope(
            witness=WITNESS,
            witness_version=version,
            capture_id=prep.capture_id,
            model_id=str(served or ctx.settings.gpu_asr_model),
            input={"url": ctx.settings.gpu_asr_url, "language": language or "auto", "chunks": len(prep.audio_chunks)},
            items=items,
            raw_uri=store_raw(ctx, prep, WITNESS, [raw for _, raw in results]),
            usage=WitnessUsage(media_seconds=prep.duration_s),
        )

    return cached_run(ctx, prep, WITNESS, version, produce)
