"""W1: Pegasus 1.5 ``time_based_metadata`` timeline of ingredient adds, techniques and tips."""

from __future__ import annotations

from typing import Any

from andaaz_capture.preprocess import PreprocessResult
from andaaz_capture.segment_definitions import SEGMENT_DEFINITIONS
from andaaz_common import WitnessEnvelope, WitnessItem, WitnessUsage

from ._cache import cached_run, store_raw
from ._context import WitnessContext
from ._pegasus import (
    parse_json_message,
    pegasus_cost,
    pegasus_media_source,
    skip_or_none,
)

WITNESS = "w1_pegasus_segments"
VERSION = "1"
SEGMENT_CONFIDENCE = 0.75


def build_body(ctx: WitnessContext) -> dict[str, Any]:
    """``inputPrompt`` must be omitted in segment mode; definitions sit at the top level."""
    return {
        "analysis_mode": "time_based_metadata",
        "segment_definitions": SEGMENT_DEFINITIONS,
        "mediaSource": pegasus_media_source(ctx),
        "temperature": 0,
        "maxOutputTokens": 16384,
    }


def parse_segments(raw: dict[str, Any]) -> list[WitnessItem]:
    segments = raw.get("segments")
    if segments is None:
        segments = parse_json_message(raw).get("segments", [])
    items: list[WitnessItem] = []
    for segment in segments or []:
        if not isinstance(segment, dict):
            continue
        kind = str(segment.get("_definition_id") or segment.get("definition_id") or "segment")
        try:
            start = float(segment["start_sec"])
        except (KeyError, TypeError, ValueError):
            continue
        end = segment.get("end_sec")
        data = {
            k: v
            for k, v in segment.items()
            if k not in {"start_sec", "end_sec", "_definition_id", "definition_id"}
            and v not in ("", None)
        }
        items.append(
            WitnessItem(
                t=start,
                t_end=float(end) if end is not None else None,
                kind=kind,
                data=data,
                confidence=SEGMENT_CONFIDENCE,
            )
        )
    items.sort(key=lambda item: item.t)
    return items


def run(prep: PreprocessResult, ctx: WitnessContext) -> WitnessEnvelope:
    skipped = skip_or_none(prep, ctx, WITNESS, VERSION)
    if skipped is not None:
        return skipped

    def produce() -> WitnessEnvelope:
        assert ctx.bedrock is not None
        raw = ctx.bedrock.invoke_pegasus(
            body=build_body(ctx),
            purpose=WITNESS,
            capture_id=prep.capture_id,
            media_seconds=prep.duration_s,
        )
        return WitnessEnvelope(
            witness=WITNESS,
            witness_version=VERSION,
            capture_id=prep.capture_id,
            model_id=ctx.settings.model_pegasus,
            input={"video_s3": ctx.video_s3_uri, "sha256": prep.sha256},
            items=parse_segments(raw),
            raw_uri=store_raw(ctx, prep, WITNESS, raw),
            usage=WitnessUsage(media_seconds=prep.duration_s, cost_usd=pegasus_cost(ctx, prep)),
        )

    return cached_run(ctx, prep, WITNESS, VERSION, produce)
