"""Run every enabled witness (isolated, cached) and collect their envelopes."""

from __future__ import annotations

import logging
import tempfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from andaaz_capture.preprocess import PreprocessResult
from andaaz_catalog import CatalogStore
from andaaz_common import BedrockClient, CostLedger, Settings, StorageBackend, WitnessEnvelope

from . import (
    w0_captions,
    w1_pegasus_segments,
    w2_pegasus_recipe,
    w3_nova_video,
    w4_saaras,
    w5_deepgram,
    w6_transcribe,
    w7_geometry,
    w8_marengo,
    w10_whisper,
    w11_gpu_asr,
)
from ._cache import failed_envelope
from ._context import WitnessContext
from .mock_witnesses import mock_witnesses

_LOG = logging.getLogger(__name__)

STAGE1: dict[str, Callable[[PreprocessResult, WitnessContext], WitnessEnvelope]] = {
    w0_captions.WITNESS: w0_captions.run,
    w1_pegasus_segments.WITNESS: w1_pegasus_segments.run,
    w2_pegasus_recipe.WITNESS: w2_pegasus_recipe.run,
    w3_nova_video.WITNESS: w3_nova_video.run,
    w4_saaras.WITNESS: w4_saaras.run,
    w5_deepgram.WITNESS: w5_deepgram.run,
    w6_transcribe.WITNESS: w6_transcribe.run,
    w8_marengo.WITNESS: w8_marengo.run,
    w10_whisper.WITNESS: w10_whisper.run,
    w11_gpu_asr.WITNESS: w11_gpu_asr.run,
}
GEOMETRY = w7_geometry.WITNESS
ALL_WITNESSES: tuple[str, ...] = (*STAGE1, GEOMETRY)
NEEDS_VIDEO_URI = {w1_pegasus_segments.WITNESS, w2_pegasus_recipe.WITNESS, w3_nova_video.WITNESS, w8_marengo.WITNESS}
NEEDS_AUDIO_URI = {w6_transcribe.WITNESS}


def _safe(
    name: str, prep: PreprocessResult, fn: Callable[[], WitnessEnvelope]
) -> WitnessEnvelope:
    """Never let one witness abort the capture."""
    try:
        return fn()
    except Exception as err:
        _LOG.warning("witness %s failed: %s: %s", name, type(err).__name__, err)
        return failed_envelope(name, prep.capture_id, f"{type(err).__name__}: {err}"[:500])


def _upload(ctx: WitnessContext, prep: PreprocessResult, path: Path | None) -> str | None:
    """Content-addressed upload of a media file to S3 (no-op on local storage)."""
    if path is None or not ctx.uses_s3 or not Path(path).is_file():
        return None
    key = f"captures/{prep.capture_id}/media/{prep.sha256[:16]}/{Path(path).name}"
    try:
        if not ctx.storage.exists(key):
            return ctx.storage.put_file(key, path)
        return ctx.storage.uri_for(key)
    except Exception as err:
        _LOG.warning("media upload failed for %s: %s", path, err)
        return None


def _persist(ctx: WitnessContext, prep: PreprocessResult, env: WitnessEnvelope) -> None:
    try:
        ctx.storage.put_json(f"captures/{prep.capture_id}/witness/{env.witness}.json", env.model_dump(mode="json"))
    except Exception as err:
        _LOG.warning("could not persist envelope %s: %s", env.witness, err)


def run_witnesses(
    prep: PreprocessResult,
    *,
    settings: Settings,
    storage: StorageBackend,
    bedrock: BedrockClient | None,
    catalog: CatalogStore | None,
    ledger: CostLedger | None = None,
    languages: list[str] | None = None,
    enabled_only: set[str] | None = None,
    transcript_override: str | None = None,
    mock: bool = False,
    work_dir: Path | None = None,
) -> dict[str, WitnessEnvelope]:
    """Stage 1 witnesses in parallel, then W7 geometry at the moments they discovered.

    ``enabled_only`` limits the run to those witness names (ablations); omitted witnesses are not
    in the result. A witness that raises becomes a ``failed`` envelope; the others still run.
    """
    wanted = set(ALL_WITNESSES) if enabled_only is None else set(enabled_only)
    unknown = wanted - set(ALL_WITNESSES)
    if unknown:
        raise ValueError(f"unknown witnesses: {sorted(unknown)}")

    if mock:
        produced = mock_witnesses(prep, transcript_override=transcript_override)
        return {name: env for name in ALL_WITNESSES if name in wanted and (env := produced.get(name))}

    if work_dir is None:
        meta_dir = prep.metadata.get("work_dir")
        work_dir = Path(meta_dir) if meta_dir else Path(tempfile.mkdtemp(prefix=f"andaaz_{prep.capture_id}_"))
    ctx = WitnessContext(
        settings=settings,
        storage=storage,
        bedrock=bedrock,
        catalog=catalog,
        ledger=ledger or (bedrock.ledger if bedrock is not None else None),
        languages=languages,
        transcript_override=transcript_override,
        work_dir=Path(work_dir),
    )
    if wanted & NEEDS_VIDEO_URI and prep.modality == "video":
        ctx.video_s3_uri = _upload(ctx, prep, prep.stab_video_path or prep.raw_video_path)
    if wanted & NEEDS_AUDIO_URI:
        ctx.audio_s3_uri = _upload(ctx, prep, prep.audio_path)

    names = [n for n in STAGE1 if n in wanted]
    results: dict[str, WitnessEnvelope] = {}
    if names:
        with ThreadPoolExecutor(max_workers=6) as pool:
            futures = {n: pool.submit(_safe, n, prep, lambda n=n: STAGE1[n](prep, ctx)) for n in names}
            results = {n: f.result() for n, f in futures.items()}
    if GEOMETRY in wanted:
        results[GEOMETRY] = _safe(GEOMETRY, prep, lambda: w7_geometry.run(prep, ctx, upstream=dict(results)))
    ordered = {n: results[n] for n in ALL_WITNESSES if n in results}
    for env in ordered.values():
        _persist(ctx, prep, env)
    return ordered
