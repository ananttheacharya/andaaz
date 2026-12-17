"""Write a Recipe Graph bundle: JSON, YAML, Mermaid DAG, a human recipe card and step assets."""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

import yaml

from andaaz_common import Ingredient, RecipeGraph, Step

from .preprocess import PreprocessResult, extract_audio_clip, extract_sharpest_frame

_LOG = logging.getLogger(__name__)

MAX_VOICE_CLIP_S = 30.0
_RESERVED = {"end", "graph", "subgraph", "flowchart", "style", "class", "classdef", "click", "default"}
_EDGE_ARROWS = {
    "sequence": "-->",
    "parallel_ok": "-. parallel_ok .->",
    "waits_for": "== waits_for ==>",
}
_KIND_STYLE = {
    "prep": "fill:#e0f2fe,stroke:#0369a1",
    "cook": "fill:#fef3c7,stroke:#b45309",
    "rest": "fill:#ede9fe,stroke:#6d28d9",
    "assemble": "fill:#dcfce7,stroke:#15803d",
    "serve": "fill:#fce7f3,stroke:#be185d",
}


# ───────────────────────────── Mermaid ─────────────────────────────


def _node_id(step_id: str) -> str:
    return f"n_{step_id}" if step_id.lower() in _RESERVED else step_id


def _label(text: str) -> str:
    """Mermaid-safe label text: no HTML, no quotes, no line breaks."""
    cleaned = re.sub(r"<[^>]*>", "", text).replace("<", "").replace(">", "")
    cleaned = cleaned.replace('"', "#quot;").replace("\n", " ")
    return re.sub(r"\s+", " ", cleaned).strip()


def render_mermaid_dag(graph: RecipeGraph) -> str:
    lines = ["flowchart TD"]
    for step in graph.steps:
        title = step.title or step.instruction[:48]
        lines.append(f'    {_node_id(step.id)}["{step.index + 1}. {_label(title)}"]')
    known = {s.id for s in graph.steps}
    for edge in graph.edges:
        if edge.from_ not in known or edge.to not in known:
            continue
        arrow = _EDGE_ARROWS.get(edge.kind, "-->")
        lines.append(f"    {_node_id(edge.from_)} {arrow} {_node_id(edge.to)}")
    for kind, style in _KIND_STYLE.items():
        members = [_node_id(s.id) for s in graph.steps if s.kind == kind]
        if members:
            lines.append(f"    classDef {kind} {style};")
            lines.append(f"    class {','.join(members)} {kind};")
    return "\n".join(lines) + "\n"


# ───────────────────────────── Markdown ─────────────────────────────


def _cell(text: Any) -> str:
    return str(text if text not in (None, "") else "–").replace("|", "\\|").replace("\n", " ")


def _clock(seconds: float | None) -> str:
    if seconds is None:
        return "?"
    minutes, secs = divmod(int(round(seconds)), 60)
    return f"{minutes}:{secs:02d}"


def _duration_text(seconds: float | None) -> str | None:
    if not seconds:
        return None
    minutes, secs = divmod(int(round(seconds)), 60)
    if minutes and secs:
        return f"{minutes} min {secs} s"
    return f"{minutes} min" if minutes else f"{secs} s"


def _number(value: float) -> str:
    return f"{value:.1f}".rstrip("0").rstrip(".") if abs(value) < 100 else f"{value:.0f}"


def _confidence_badge(confidence: float | None) -> str:
    if confidence is None:
        return "⚪ Confidence not scored"
    level, icon = ("High", "🟢") if confidence >= 0.8 else ("Medium", "🟡") if confidence >= 0.6 else ("Low", "🔴")
    return f"{icon} {level} confidence ({confidence:.0%})"


def _amount(ing: Ingredient) -> str:
    q = ing.quantity
    if q.display:
        return q.display
    if q.to_taste:
        return "to taste"
    if q.value is not None:
        return f"{_number(q.value)} {q.unit or ''}".strip()
    if q.count is not None:
        return f"{_number(q.count)} pcs"
    return "–"


def _metric(ing: Ingredient) -> str:
    q = ing.quantity
    parts = []
    if q.g is not None:
        parts.append(f"{_number(q.g)} g")
    if q.ml is not None:
        parts.append(f"{_number(q.ml)} ml")
    return " · ".join(parts) or "–"


def _range(ing: Ingredient) -> str:
    q = ing.quantity
    if q.range is None:
        return "–"
    unit = {"unit": ""}.get(q.range_unit or "", q.range_unit or "")
    return f"{_number(q.range[0])}–{_number(q.range[1])} {unit}".strip()


def _prep_text(ing: Ingredient) -> str:
    prep = ing.prep
    if prep is None:
        return "–"
    parts = []
    if prep.cut:
        parts.append(prep.cut)
    if prep.size_mm is not None:
        parts.append(f"{_number(prep.size_mm)} mm")
    elif prep.size_range_mm:
        parts.append(f"{_number(prep.size_range_mm[0])}–{_number(prep.size_range_mm[1])} mm")
    if prep.coarseness:
        parts.append(prep.coarseness)
    if prep.notes:
        parts.append(prep.notes)
    text = ", ".join(parts) or "–"
    return f"{text} ⚠️" if prep.nyquist_limited else text


def _step_meta(step: Step) -> str:
    bits = []
    if step.t and (step.t.start is not None or step.t.end is not None):
        bits.append(f"⏱ {_clock(step.t.start)}–{_clock(step.t.end)}")
    if step.heat:
        bits.append(f"🔥 {step.heat} heat")
    if step.duration and step.duration.expected_s:
        bits.append(f"~{_duration_text(step.duration.expected_s)}")
    return " · ".join(bits)


def render_recipe_markdown(graph: RecipeGraph) -> str:
    meta = graph.meta
    out: list[str] = [f"# {meta.title}"]
    if meta.title_native:
        out.append(f"*{meta.title_native}*")
    facts = [
        meta.cuisine and meta.cuisine.title(),
        meta.region and f"{meta.region.title()} India" if meta.region and meta.cuisine == "indian" else meta.region,
        f"Serves {_number(meta.servings_base)}",
        _duration_text(meta.total_time_s),
        ", ".join(meta.languages),
    ]
    out += ["", " · ".join(str(f) for f in facts if f), ""]
    status = meta.status.replace("_", " ")
    out.append(f"{_confidence_badge(meta.confidence)} · Status: **{status}**")
    if meta.author and (meta.author.display_name or meta.author.relation):
        out.append(f"\nCooked by **{meta.author.display_name or meta.author.relation}**")

    out += ["", "## Ingredients", "", "| Ingredient | Amount | Metric | Range | Said as | Prep | Method |", "|---|---|---|---|---|---|---|"]
    for ing in graph.ingredients:
        name = ing.name + (f" ({ing.name_native})" if ing.name_native else "")
        optional = " *(optional)*" if ing.optional else ""
        out.append(
            "| " + " | ".join(
                [_cell(name + optional), _cell(_amount(ing)), _cell(_metric(ing)), _cell(_range(ing)),
                 _cell(f"“{ing.said_as}”" if ing.said_as else None), _cell(_prep_text(ing)),
                 f"`{ing.quantity.method}` {ing.quantity.confidence:.0%}"]
            ) + " |"
        )  # fmt: skip
    limited = [i.name for i in graph.ingredients if i.prep and i.prep.nyquist_limited]
    if limited:
        out += [
            "",
            f"> ⚠️ **Piece size too fine to measure** for {', '.join(limited)}: the camera could not resolve "
            "grains or cuts this small, so their size is an estimate.",
        ]

    if graph.equipment:
        out += ["", "## Equipment", ""]
        for eq in graph.equipment:
            details = []
            if eq.capacity_ml:
                details.append(f"{_number(eq.capacity_ml)} ml")
            if eq.diameter_cm:
                details.append(f"{_number(eq.diameter_cm)} cm wide")
            if eq.measured:
                details.append("measured")
            out.append(f"- **{eq.name}**" + (f" — {', '.join(details)}" if details else ""))

    out += ["", "## Method"]
    for step in graph.steps:
        out += ["", f"### {step.index + 1}. {step.title or step.kind.title()}"]
        meta_line = _step_meta(step)
        if meta_line:
            out.append(f"*{meta_line}*")
        out += ["", step.instruction]
        if step.instruction_native:
            out.append(f"\n*{step.instruction_native}*")
        if step.mom_quote:
            out.append(f"\n> “{step.mom_quote}”")
        if step.done_when:
            cues = [*(step.done_when.visual or []), *(step.done_when.audio or [])]
            if step.done_when.time_s:
                cues.append(f"about {_duration_text(step.done_when.time_s)}")
            if cues:
                out.append(f"\n**Done when:** {'; '.join(cues)}")
        for tip in step.tips or []:
            out.append(f"\n💡 {tip}")
        for warning in step.warnings or []:
            out.append(f"\n⚠️ {warning}")

    if graph.open_questions:
        out += ["", "## Open questions", ""]
        for q in graph.open_questions:
            suffix = f" → *{q.answer}*" if q.answer else ""
            at = f" (at {_clock(q.t)})" if q.t is not None else ""
            out.append(f"- [{'x' if q.status == 'answered' else ' '}] {q.question}{at}{suffix}")

    prov = graph.provenance
    if prov:
        out += ["", "---", "", "### Provenance"]
        if prov.witnesses:
            out.append("Witnesses: " + ", ".join(f"`{w.name}`" for w in prov.witnesses))
        details = []
        if prov.cost_usd is not None:
            details.append(f"cost ${prov.cost_usd:.2f}")
        if prov.pipeline_version:
            details.append(f"pipeline v{prov.pipeline_version}")
        if prov.created_at:
            details.append(prov.created_at)
        if details:
            out.append("; ".join(details))
    return "\n".join(out).rstrip() + "\n"


# ───────────────────────────── bundle ─────────────────────────────


def _extract_assets(graph: RecipeGraph, out_dir: Path, prep: PreprocessResult) -> dict[str, Path]:
    written: dict[str, Path] = {}
    has_video = prep.modality == "video" and prep.raw_video_path is not None
    source = prep.audio_path or prep.raw_video_path
    for step in graph.steps:
        if step.t is None or step.t.start is None:
            continue
        start, end = step.t.start, step.t.end if step.t.end is not None else step.t.start
        if has_video:
            for label, t in (("start", start + 0.2), ("done", max(end - 0.2, start))):
                rel = f"assets/frames/{step.id}_{label}.jpg"
                try:
                    extract_sharpest_frame(prep, t, out_path=out_dir / rel)
                    written[rel] = out_dir / rel
                except Exception as err:
                    _LOG.warning("frame %s failed: %s", rel, err)
        if source is not None and end > start:
            rel = f"assets/clips/{step.id}.m4a"
            try:
                extract_audio_clip(source, start, min(end, start + MAX_VOICE_CLIP_S), out_dir / rel)
                written[rel] = out_dir / rel
            except Exception as err:
                _LOG.warning("voice clip %s failed: %s", rel, err)
    return written


def persist_recipe_bundle(
    graph: RecipeGraph,
    out_dir: Path,
    *,
    prep: PreprocessResult | None = None,
    extract_assets: bool = True,
) -> dict[str, Path]:
    """Write ``graph.json`` / ``graph.yaml`` / ``graph.mmd`` / ``recipe.md`` and optional assets."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    document = graph.model_dump(mode="json", by_alias=True, exclude_none=True)
    paths = {
        "graph.json": out_dir / "graph.json",
        "graph.yaml": out_dir / "graph.yaml",
        "graph.mmd": out_dir / "graph.mmd",
        "recipe.md": out_dir / "recipe.md",
    }
    paths["graph.json"].write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    paths["graph.yaml"].write_text(
        yaml.safe_dump(document, allow_unicode=True, sort_keys=False, width=100), encoding="utf-8"
    )
    paths["graph.mmd"].write_text(render_mermaid_dag(graph), encoding="utf-8")
    paths["recipe.md"].write_text(render_recipe_markdown(graph), encoding="utf-8")
    if prep is not None and extract_assets:
        paths.update(_extract_assets(graph, out_dir, prep))
    return paths
