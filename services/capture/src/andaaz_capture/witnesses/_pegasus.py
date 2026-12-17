"""Shared helpers for the two Pegasus 1.5 witnesses (W1 segments, W2 recipe)."""

from __future__ import annotations

import json
from typing import Any

from andaaz_capture.preprocess import PreprocessResult
from andaaz_common import estimate_cost_usd

from ._cache import skipped_envelope
from ._context import WitnessContext


def pegasus_media_source(ctx: WitnessContext) -> dict[str, Any]:
    location: dict[str, Any] = {"uri": ctx.video_s3_uri}
    if ctx.settings.bucket_owner:
        location["bucketOwner"] = ctx.settings.bucket_owner
    return {"s3Location": location}


def pegasus_skip_reason(prep: PreprocessResult, ctx: WitnessContext) -> str | None:
    if prep.modality == "audio_only":
        return "audio_only capture has no video"
    if not ctx.settings.enable_pegasus:
        return "Pegasus disabled (ANDAAZ_ENABLE_PEGASUS=false)"
    if ctx.bedrock is None:
        return "no Bedrock client"
    if not ctx.video_s3_uri:
        return "Pegasus requires the video in S3 (set ANDAAZ_STORAGE_BACKEND=s3)"
    return None


def skip_or_none(prep: PreprocessResult, ctx: WitnessContext, witness: str, version: str) -> Any:
    reason = pegasus_skip_reason(prep, ctx)
    return None if reason is None else skipped_envelope(witness, prep.capture_id, reason, version)


def pegasus_cost(ctx: WitnessContext, prep: PreprocessResult) -> float:
    return estimate_cost_usd(ctx.settings.model_pegasus, media_seconds=prep.duration_s)


def parse_json_message(raw: dict[str, Any]) -> dict[str, Any]:
    """Pegasus returns structured output as a JSON *string* in ``message``."""
    message = raw.get("message")
    if isinstance(message, dict):
        return message
    if isinstance(message, str) and message.strip():
        text = message.strip()
        if text.startswith("```"):
            text = text.strip("`").removeprefix("json").strip()
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    raise ValueError("Pegasus response contained no JSON message")
