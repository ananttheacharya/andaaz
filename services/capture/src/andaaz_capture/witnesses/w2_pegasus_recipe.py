"""W2: Pegasus 1.5 ``general`` mode whole-video recipe hypothesis (JSON-schema output)."""

from __future__ import annotations

from typing import Any

from andaaz_capture.preprocess import PreprocessResult
from andaaz_common import WitnessEnvelope, WitnessItem, WitnessUsage

from ._cache import cached_run, store_raw
from ._context import WitnessContext
from ._pegasus import (
    parse_json_message,
    pegasus_cost,
    pegasus_media_source,
    skip_or_none,
)

WITNESS = "w2_pegasus_recipe"
VERSION = "1"
HYPOTHESIS_CONFIDENCE = 0.6

PROMPT = (
    "Watch this home-cooking video and describe the recipe being made. Name the dish, estimate "
    "the servings, list every ingredient with the amount said aloud and the amount you can see, "
    "and summarise each cooking step with its start and end time in seconds. Speech may mix Hindi, "
    "Kannada, Marathi, Tamil, Telugu or English. Use empty strings for anything not observable."
)

RECIPE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "dish_hypothesis": {"type": "string"},
        "servings_hint": {"type": "string"},
        "ingredients": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "amount_spoken": {"type": "string"},
                    "amount_visual": {"type": "string"},
                },
                "required": ["name"],
            },
        },
        "steps": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "summary": {"type": "string"},
                    "start_sec": {"type": "number"},
                    "end_sec": {"type": "number"},
                },
                "required": ["summary"],
            },
        },
    },
    "required": ["dish_hypothesis", "ingredients", "steps"],
}


def build_body(ctx: WitnessContext) -> dict[str, Any]:
    return {
        "analysis_mode": "general",
        "inputPrompt": PROMPT,
        "mediaSource": pegasus_media_source(ctx),
        "responseFormat": {"type": "json_schema", "json_schema": RECIPE_SCHEMA},
        "temperature": 0,
        "maxOutputTokens": 8192,
    }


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
        recipe = parse_json_message(raw)
        item = WitnessItem(
            t=0.0,
            t_end=prep.duration_s or None,
            kind="recipe_hypothesis",
            data=recipe,
            confidence=HYPOTHESIS_CONFIDENCE,
        )
        return WitnessEnvelope(
            witness=WITNESS,
            witness_version=VERSION,
            capture_id=prep.capture_id,
            model_id=ctx.settings.model_pegasus,
            input={"video_s3": ctx.video_s3_uri, "sha256": prep.sha256},
            items=[item],
            raw_uri=store_raw(ctx, prep, WITNESS, raw),
            usage=WitnessUsage(media_seconds=prep.duration_s, cost_usd=pegasus_cost(ctx, prep)),
        )

    return cached_run(ctx, prep, WITNESS, VERSION, produce)
