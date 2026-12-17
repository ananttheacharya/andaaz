"""W8: Marengo 3.0 async video embeddings (the moment index) plus a cosine search helper."""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Sequence
from typing import Any

from andaaz_capture.preprocess import PreprocessResult
from andaaz_common import WitnessEnvelope, WitnessItem, WitnessUsage, estimate_cost_usd

from ._cache import cached_run, skipped_envelope
from ._context import WitnessContext

WITNESS = "w8_marengo"
VERSION = "1"
DONE = {"Completed", "COMPLETED"}
FAILED = {"Failed", "FAILED", "Expired", "EXPIRED"}


def parse_output(doc: dict[str, Any]) -> list[WitnessItem]:
    items: list[WitnessItem] = []
    for entry in doc.get("data") or []:
        embedding = entry.get("embedding")
        if not isinstance(embedding, list) or not embedding:
            continue
        start = float(entry.get("startSec", entry.get("start_sec", 0.0)))
        end = entry.get("endSec", entry.get("end_sec"))
        items.append(
            WitnessItem(
                t=start,
                t_end=None if end is None else float(end),
                kind="moment_embedding",
                data={
                    "embedding_option": entry.get("embeddingOption", entry.get("embedding_option", "visual")),
                    "embedding": [round(float(x), 5) for x in embedding],
                },
            )
        )
    items.sort(key=lambda i: i.t)
    return items


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def search_moments(
    query_vec: Sequence[float], items: Sequence[WitnessItem], k: int = 5
) -> list[tuple[float, WitnessItem]]:
    """Top-``k`` ``(similarity, item)`` pairs by cosine similarity against ``data.embedding``."""
    scored = [
        (cosine(query_vec, item.data["embedding"]), item)
        for item in items
        if isinstance(item.data.get("embedding"), list)
    ]
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return scored[: max(k, 0)]


def _wait(
    ctx: WitnessContext, arn: str, *, timeout_s: float, sleep: Callable[[float], None], clock: Callable[[], float]
) -> dict[str, Any]:
    assert ctx.bedrock is not None
    deadline = clock() + timeout_s
    delay = 5.0
    while True:
        job = ctx.bedrock.runtime.get_async_invoke(invocationArn=arn)
        status = str(job.get("status"))
        if status in DONE:
            return job
        if status in FAILED:
            raise RuntimeError(f"Marengo job {status}: {job.get('failureMessage', 'unknown reason')}")
        if clock() + delay > deadline:
            raise TimeoutError(f"Marengo job did not finish within {timeout_s:.0f}s")
        sleep(delay)
        delay = min(delay * 1.5, 30.0)


def run(
    prep: PreprocessResult,
    ctx: WitnessContext,
    *,
    timeout_s: float = 1800.0,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> WitnessEnvelope:
    if prep.modality == "audio_only":
        return skipped_envelope(WITNESS, prep.capture_id, "audio_only capture has no video", VERSION)
    if not ctx.settings.enable_marengo:
        return skipped_envelope(WITNESS, prep.capture_id, "Marengo disabled (ANDAAZ_ENABLE_MARENGO=false)", VERSION)
    if ctx.bedrock is None:
        return skipped_envelope(WITNESS, prep.capture_id, "no Bedrock client", VERSION)
    if not ctx.uses_s3 or not ctx.video_s3_uri:
        return skipped_envelope(WITNESS, prep.capture_id, "Marengo requires the video in S3 (set ANDAAZ_STORAGE_BACKEND=s3)", VERSION)

    def produce() -> WitnessEnvelope:
        assert ctx.bedrock is not None
        out_prefix = f"captures/{prep.capture_id}/witness/{WITNESS}_out"
        arn = ctx.bedrock.start_marengo_async(
            video_s3_uri=str(ctx.video_s3_uri),
            output_s3_uri=ctx.storage.uri_for(out_prefix),
            bucket_owner=ctx.settings.bucket_owner or None,
            capture_id=prep.capture_id,
            media_seconds=prep.duration_s,
        )
        _wait(ctx, arn, timeout_s=timeout_s, sleep=sleep, clock=clock)
        output_key = f"{out_prefix}/{arn.rsplit('/', 1)[-1]}/output.json"
        document = ctx.storage.get_json(output_key)
        return WitnessEnvelope(
            witness=WITNESS,
            witness_version=VERSION,
            capture_id=prep.capture_id,
            model_id=ctx.settings.model_marengo,
            input={"video_s3": ctx.video_s3_uri, "invocation": arn, "sha256": prep.sha256},
            items=parse_output(document),
            raw_uri=ctx.storage.uri_for(output_key),
            usage=WitnessUsage(
                media_seconds=prep.duration_s,
                cost_usd=estimate_cost_usd(ctx.settings.model_marengo, media_seconds=prep.duration_s),
            ),
        )

    return cached_run(ctx, prep, WITNESS, VERSION, produce)
