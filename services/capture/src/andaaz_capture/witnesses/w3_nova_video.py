"""W3: Amazon Nova 2 native-video witness (Converse ``video`` block) -- the primary video witness.

Short videos go in one request; longer ones are cut into overlapping windows (50 s with 5 s
overlap) and the per-window timelines are merged, de-duplicating items seen twice in an overlap.
"""

from __future__ import annotations

import logging
import re
from collections import Counter
from pathlib import Path
from typing import Any

from andaaz_capture.preprocess import PreprocessResult, extract_clip
from andaaz_common import WitnessEnvelope, WitnessItem, WitnessUsage

from ._cache import cached_run, skipped_envelope
from ._context import WitnessContext, map_parallel

_LOG = logging.getLogger(__name__)

WITNESS = "w3_nova_video"
VERSION = "1"
CHUNK_S = 50.0
OVERLAP_S = 5.0
SINGLE_MAX_S = 60.0
DEDUP_WINDOW_S = 3.0
MAX_INLINE_BYTES = 20 * 1024 * 1024
DEFAULT_CONFIDENCE = 0.7

_STR = {"type": "string"}
_NUM = {"type": "number"}


def _array(props: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {
        "type": "array",
        "items": {"type": "object", "properties": props, "required": required},
    }


VIDEO_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "dish_hypothesis": _STR,
        "servings_hint": _STR,
        "segments": _array(
            {"t": _NUM, "t_end": _NUM, "summary": _STR, "confidence": _NUM}, ["t", "summary"]
        ),
        "ingredient_adds": _array(
            {
                "ingredient": _STR,
                "form": _STR,
                "container": _STR,
                "amount_spoken": _STR,
                "amount_visual": _STR,
                "label_text": _STR,
                "t": _NUM,
                "t_end": _NUM,
                "confidence": _NUM,
            },
            ["ingredient", "t"],
        ),
        "techniques": _array(
            {
                "name": _STR,
                "heat": {"type": "string", "enum": ["off", "low", "medium", "high"]},
                "utensil": _STR,
                "intensity": _STR,
                "t": _NUM,
                "t_end": _NUM,
                "confidence": _NUM,
            },
            ["name", "t"],
        ),
        "state_changes": _array(
            {"what": _STR, "cue": _STR, "t": _NUM, "t_end": _NUM, "confidence": _NUM},
            ["what", "t"],
        ),
        "preps": _array(
            {
                "ingredient": _STR,
                "action": _STR,
                "size_hint": _STR,
                "t": _NUM,
                "t_end": _NUM,
                "confidence": _NUM,
            },
            ["ingredient", "t"],
        ),
        "utterance_tips": _array(
            {"quote": _STR, "meaning_en": _STR, "t": _NUM, "t_end": _NUM, "confidence": _NUM},
            ["quote", "t"],
        ),
    },
    "required": ["segments", "ingredient_adds", "techniques", "state_changes", "preps", "utterance_tips"],
}

# result key -> (witness item kind, fields copied into ``data``, field used to de-duplicate)
_SECTIONS: dict[str, tuple[str, tuple[str, ...], str]] = {
    "segments": ("segment", ("summary",), "summary"),
    "ingredient_adds": (
        "ingredient_add",
        ("ingredient", "form", "container", "amount_spoken", "amount_visual", "label_text"),
        "ingredient",
    ),
    "techniques": ("technique", ("name", "heat", "utensil", "intensity"), "name"),
    "state_changes": ("state_change", ("what", "cue"), "what"),
    "preps": ("prep", ("ingredient", "action", "size_hint"), "ingredient"),
    "utterance_tips": ("utterance_tip", ("quote", "meaning_en"), "quote"),
}

SYSTEM = (
    "You are a meticulous kitchen observer. You watch a home-cooking video clip and report only "
    "what you can see or hear. Timestamps are seconds from the start of THIS clip. Speech may mix "
    "Hindi, Kannada, Marathi, Tamil, Telugu and English; copy spoken amounts verbatim. Use empty "
    "strings for fields you cannot observe. Never guess quantities."
)


def prompt_for(start_s: float, end_s: float) -> str:
    return (
        f"This clip covers {end_s - start_s:.0f} seconds of a longer cooking video. Report the dish, "
        "scene segments, every ingredient added (what, form, utensil used, amount said aloud, amount "
        "seen, any packet text), cooking techniques with heat level, visible state changes (colour, "
        "texture, bubbling), prep actions (cut, grate, grind, soak) and spoken tips. "
        "Call the emit tool with the result."
    )


def plan_windows(
    duration_s: float, *, chunk_s: float = CHUNK_S, overlap_s: float = OVERLAP_S
) -> list[tuple[float, float]]:
    """Windows ``[start, end]`` covering the video; one window if it is short."""
    if duration_s <= SINGLE_MAX_S:
        return [(0.0, max(duration_s, 0.0))]
    step = chunk_s - overlap_s
    windows: list[tuple[float, float]] = []
    start = 0.0
    while start + overlap_s < duration_s:
        windows.append((start, min(start + chunk_s, duration_s)))
        start += step
    return windows


def _norm(text: Any) -> str:
    return re.sub(r"[^\w]+", " ", str(text or "").casefold()).strip()


def _to_float(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None  # NaN guard


def items_from_result(result: dict[str, Any], offset_s: float) -> list[WitnessItem]:
    items: list[WitnessItem] = []
    for key, (kind, fields, _) in _SECTIONS.items():
        for entry in result.get(key) or []:
            if not isinstance(entry, dict):
                continue
            t = _to_float(entry.get("t"))
            if t is None:
                continue
            t_end = _to_float(entry.get("t_end"))
            confidence = _to_float(entry.get("confidence"))
            data = {f: entry[f] for f in fields if entry.get(f) not in (None, "")}
            items.append(
                WitnessItem(
                    t=round(offset_s + max(t, 0.0), 3),
                    t_end=None if t_end is None else round(offset_s + max(t_end, t), 3),
                    kind=kind,
                    data=data,
                    confidence=DEFAULT_CONFIDENCE
                    if confidence is None
                    else min(max(confidence, 0.0), 1.0),
                )
            )
    return items


def dedupe_items(items: list[WitnessItem]) -> list[WitnessItem]:
    """Merge items of the same kind and key seen within ``DEDUP_WINDOW_S`` (overlapping windows)."""
    dedup_field = {kind: field for kind, _, field in _SECTIONS.values()}
    kept: list[WitnessItem] = []
    last: dict[tuple[str, str], int] = {}
    for item in sorted(items, key=lambda i: i.t):
        key = (item.kind, _norm(item.data.get(dedup_field.get(item.kind, ""), "")))
        index = last.get(key)
        if index is not None and item.t - kept[index].t <= DEDUP_WINDOW_S:
            existing = kept[index]
            if (item.confidence or 0.0) > (existing.confidence or 0.0):
                kept[index] = item
            elif item.t_end is not None and (existing.t_end is None or item.t_end > existing.t_end):
                existing.t_end = item.t_end
            continue
        last[key] = len(kept)
        kept.append(item)
    return kept


def _merge_hypothesis(results: list[dict[str, Any]]) -> WitnessItem | None:
    dishes = Counter(
        str(r["dish_hypothesis"]).strip() for r in results if str(r.get("dish_hypothesis") or "").strip()
    )
    servings = [str(r["servings_hint"]).strip() for r in results if str(r.get("servings_hint") or "").strip()]
    if not dishes and not servings:
        return None
    data: dict[str, Any] = {}
    if dishes:
        data["dish_hypothesis"] = dishes.most_common(1)[0][0]
    if servings:
        data["servings_hint"] = servings[0]
    return WitnessItem(t=0.0, kind="recipe_hypothesis", data=data, confidence=DEFAULT_CONFIDENCE)


def _video_block(
    ctx: WitnessContext,
    prep: PreprocessResult,
    video: Path,
    index: int,
    window: tuple[float, float],
    single: bool,
) -> dict[str, Any]:
    """A Converse video block for one window: S3 URI when on S3, else inline bytes <= 20 MB."""
    assert ctx.bedrock is not None
    owner = ctx.settings.bucket_owner or None
    if single and ctx.uses_s3 and ctx.video_s3_uri:
        return ctx.bedrock.converse_video_block(s3_uri=ctx.video_s3_uri, bucket_owner=owner)

    out_dir = ctx.work_dir / "w3_windows"
    clip = out_dir / f"window_{index:03d}.mp4"
    if single and video.suffix.lower() == ".mp4" and video.stat().st_size <= MAX_INLINE_BYTES:
        clip = video
    else:
        extract_clip(video, window[0], max(window[1], window[0] + 0.1), clip, max_width=720)
    if ctx.uses_s3:
        uri = ctx.storage.put_file(f"captures/{prep.capture_id}/w3_chunks/window_{index:03d}.mp4", clip)
        return ctx.bedrock.converse_video_block(s3_uri=uri, bucket_owner=owner)
    if clip.stat().st_size > MAX_INLINE_BYTES:
        extract_clip(video, window[0], max(window[1], window[0] + 0.1), clip, max_width=480, fps=10)
        if clip.stat().st_size > MAX_INLINE_BYTES:
            raise RuntimeError(f"window {index} exceeds the 20 MB inline video limit")
    return ctx.bedrock.converse_video_block(video_bytes=clip.read_bytes())


def _analyse_window(
    ctx: WitnessContext,
    prep: PreprocessResult,
    video: Path,
    model_id: str,
    index: int,
    window: tuple[float, float],
    single: bool,
) -> tuple[float, dict[str, Any], Any]:
    assert ctx.bedrock is not None
    block = _video_block(ctx, prep, video, index, window, single)
    response = ctx.bedrock.converse(
        messages=[{"role": "user", "content": [block, {"text": prompt_for(*window)}]}],
        model_id=model_id,
        system=SYSTEM,
        purpose=WITNESS,
        capture_id=prep.capture_id,
        max_tokens=4096,
        json_schema=VIDEO_SCHEMA,
        schema_name="emit",
    )
    return window[0], response.data or {}, response


def run(
    prep: PreprocessResult, ctx: WitnessContext, *, model_id: str | None = None
) -> WitnessEnvelope:
    """``model_id`` defaults to Nova 2 Lite; pass ``settings.model_nova_pro`` for the Pro variant."""
    if prep.modality == "audio_only":
        return skipped_envelope(WITNESS, prep.capture_id, "audio_only capture has no video", VERSION)
    if ctx.bedrock is None:
        return skipped_envelope(WITNESS, prep.capture_id, "no Bedrock client", VERSION)
    video = prep.stab_video_path or prep.raw_video_path
    if video is None:
        return skipped_envelope(WITNESS, prep.capture_id, "no video file", VERSION)
    model = model_id or ctx.settings.model_nova_lite
    version = VERSION if model == ctx.settings.model_nova_lite else f"{VERSION}-{model.split('.')[-1][:24]}"

    def produce() -> WitnessEnvelope:
        windows = plan_windows(prep.duration_s)
        single = len(windows) == 1
        outputs = map_parallel(
            lambda args: _analyse_window(ctx, prep, video, model, args[0], args[1], single),
            list(enumerate(windows)),
            max_workers=3,
        )
        items: list[WitnessItem] = []
        usage = WitnessUsage(media_seconds=prep.duration_s)
        for offset, result, response in outputs:
            items.extend(items_from_result(result, offset))
            usage.input_tokens += response.input_tokens
            usage.output_tokens += response.output_tokens
            usage.cost_usd += response.cost_usd
        merged = dedupe_items(items)
        hypothesis = _merge_hypothesis([r for _, r, _ in outputs])
        if hypothesis is not None:
            merged.insert(0, hypothesis)
        return WitnessEnvelope(
            witness=WITNESS,
            witness_version=version,
            capture_id=prep.capture_id,
            model_id=model,
            input={"windows": [list(w) for w in windows], "sha256": prep.sha256},
            items=merged,
            usage=usage,
        )

    return cached_run(ctx, prep, WITNESS, version, produce)
