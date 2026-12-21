"""Nova finalize: once mom has answered her questions, one Nova call rebuilds the recipe with full context.

The rule-based builder and the pre-question Nova patch can only reword what the rules found; neither
may change structure or numbers. Finalize may: it sees the whole transcript, the draft and every answer,
and returns real ingredients (mom's amounts, said once, in her units), real steps (knead, rest, roll,
cook ...) and which extras are optional.

Nova only proposes; this module decides. Its reply is checked before anything replaces the draft:
- a new ingredient needs a quote that is really in the transcript or her answers;
- an amount she gave in an answer always wins over the model;
- step inputs must name kept ingredients, step text is re-rendered from the graph's own quantities
  (``{id}`` placeholders), so scaling still rewrites the amounts;
- the result must pass ``validate_recipe_graph``.
Any failure (Bedrock error, throttle, bad JSON, failed check) keeps the current graph unchanged.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from andaaz_common.models import (
    DoneWhen,
    Duration,
    Edge,
    Evidence,
    Ingredient,
    Quantity,
    RecipeGraph,
    Step,
    StepInput,
    TimeRange,
    WitnessProvenance,
    validate_recipe_graph,
)

from .checks_compiler import compile_step_checks
from .clarify import quantity_from_parsed
from .lexicon import slugify, unique_key
from .orchestrator import fmt_quantity, input_amount, short_name
from .resolver import get_resolver
from .speech_extractor import augmented_units, quantity_parser

if TYPE_CHECKING:
    from andaaz_catalog import CatalogStore
    from andaaz_common.bedrock import BedrockClient

log = logging.getLogger(__name__)

PURPOSE = "clarify_finalize"
PROVENANCE_NAME = "nova_finalize"
MAX_TRANSCRIPT_CHARS = 14_000
MAX_STEPS = 30
_STEP_KINDS = ("prep", "cook", "rest", "assemble", "serve")
_HEATS = ("off", "low", "medium", "high", "variable")
_PLACEHOLDER = re.compile(r"\{([a-z0-9_]{1,64})\}")
_FIELD = re.compile(r"^/ingredients/(\d+)/")
_WORD = re.compile(r"[a-z0-9\u0900-\u0d7f]+")

SYSTEM = """You finish a home-cooking recipe that a mother recorded while cooking. You get the transcript \
of what she said (with times in seconds), a rough draft made by rules, and her answers to follow-up questions. \
Return the final recipe a learner can cook from.

Rules:
1. Ingredients: only real foods she actually uses. Drop anything that is not an ingredient (words like \
"try", "thicker than", the dish itself, "parathas", utensils, YouTube talk) and list it in `dropped`. \
Reuse the draft's `id` for an ingredient that is in the draft; make a short snake_case id for a new one.
2. Amounts: exactly what she said, in her units (cup, tbsp, tsp, pinch, g, ml, piece, katori, chammach). \
An amount said once is that amount once: never add up repeated mentions of the same ingredient. \
A later "a little bit of X" for dusting or greasing is not a second measured amount. If she gave no \
amount, use null and set `to_taste` when she says to taste / as needed.
3. Her answers to the questions are the truth and override the transcript and the draft. If the draft \
marks an ingredient `fixed_by_mom`, keep her amount.
4. `optional`: true when she says "you could also add", "if you like", "optional", or answered that it is optional.
5. `quote`: copy her exact words (from the transcript or her answer) that name the ingredient or the step.
6. Steps: the method in order, as a cook would follow it: usually 6 to 10 steps. One step is one stage \
(make the dough, rest it, shape and roll, cook, serve); small actions of the same stage ("dust with flour", \
"brush oil", "fold twice", "flip and oil the other side") go together in that stage's step, in order. Never \
drop an action she does; never split a stage into one-line steps. Short imperative English, at most 2 \
sentences per step. Write every measured ingredient as \
`{id}` (the id in braces) where its amount should appear, e.g. "Add {wheat_flour} and {salt} to a bowl." \
For an unmeasured use ("dust with a little flour") write the words without braces and give that use share 0.
7. `uses`: the ingredients a step uses, with `share` = the fraction of the total amount used in that step \
(shares of one ingredient add up to 1; 0 for unmeasured uses). Every ingredient, optional ones too, is in \
the `uses` and the text of the step where it goes in ("Add {cumin} to the flour if you like").
8. `kind`: prep (measuring, mixing, kneading, shaping, rolling, folding), rest (waiting, resting, soaking), \
cook (anything on the heat), assemble (putting cooked parts together), serve.
9. `start_s` / `end_s`: where in the transcript she does this step. `duration_s` only if she says a time \
("rest for 15 minutes" = 900). `heat`: off, low, medium, high or null. `done_when`: what tells it is done, \
in her words, or null. `tip`: one short tip she gives for this step, or null.
10. Never invent ingredients, amounts, times or tips that she did not say."""

FINAL_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "ingredients": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "name": {"type": "string"},
                    "amount": {"type": ["number", "null"]},
                    "unit": {"type": ["string", "null"]},
                    "to_taste": {"type": "boolean"},
                    "optional": {"type": "boolean"},
                    "quote": {"type": ["string", "null"]},
                },
                "required": ["id", "name", "amount", "unit", "to_taste", "optional", "quote"],
            },
        },
        "steps": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": list(_STEP_KINDS)},
                    "title": {"type": "string"},
                    "instruction": {"type": "string"},
                    "uses": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {"id": {"type": "string"}, "share": {"type": "number"}},
                            "required": ["id", "share"],
                        },
                    },
                    "start_s": {"type": ["number", "null"]},
                    "end_s": {"type": ["number", "null"]},
                    "duration_s": {"type": ["number", "null"]},
                    "heat": {"type": ["string", "null"]},
                    "done_when": {"type": ["string", "null"]},
                    "quote": {"type": ["string", "null"]},
                    "tip": {"type": ["string", "null"]},
                },
                "required": ["kind", "title", "instruction", "uses", "start_s", "end_s"],
            },
        },
        "dropped": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"id": {"type": "string"}, "reason": {"type": "string"}},
                "required": ["id", "reason"],
            },
        },
    },
    "required": ["title", "ingredients", "steps", "dropped"],
}


class FinalizeRejected(ValueError):
    """Nova's reply failed a check; the current graph is kept."""


@dataclass
class FinalizeResult:
    graph: RecipeGraph
    status: str  # "applied" | "kept" (a check or the call failed) | "skipped" (nothing to do)
    reason: str = ""
    model_id: str | None = None
    notes: list[str] = field(default_factory=list)

    def summary(self) -> dict[str, Any]:
        return {"status": self.status, "reason": self.reason, "model_id": self.model_id, "notes": self.notes[:20],
                "ingredients": len(self.graph.ingredients), "steps": len(self.graph.steps)}


# ───────────────────────────── transcript ─────────────────────────────


def transcript_segments(words: Iterable[Any], *, gap_s: float = 1.0, max_words: int = 28) -> list[dict[str, Any]]:
    """Timed sentences from word timings (``FusedWord``/``WordToken`` objects or witness ``word`` items).

    A segment ends at sentence punctuation, a pause of ``gap_s`` or ``max_words`` words.
    """
    out: list[dict[str, Any]] = []
    cur: list[str] = []
    start = end = 0.0
    for w in words:
        text, t0, t1 = _word_fields(w)
        if not text:
            continue
        if cur and (t0 - end > gap_s or len(cur) >= max_words):
            out.append({"t": round(start, 2), "t_end": round(end, 2), "text": " ".join(cur)})
            cur = []
        if not cur:
            start = t0
        cur.append(text)
        end = max(t1, t0)
        if text[-1] in ".?!।":
            out.append({"t": round(start, 2), "t_end": round(end, 2), "text": " ".join(cur)})
            cur = []
    if cur:
        out.append({"t": round(start, 2), "t_end": round(end, 2), "text": " ".join(cur)})
    return out


def _word_fields(w: Any) -> tuple[str, float, float]:
    if isinstance(w, dict):
        data = w.get("data") if isinstance(w.get("data"), dict) else {}
        text = str(w.get("word") or data.get("word") or "").strip()
        t0 = float(w.get("start", w.get("t", 0.0)) or 0.0)
        t1 = float(w.get("end", w.get("t_end", t0)) or t0)
        return text, t0, t1
    return str(getattr(w, "word", "") or "").strip(), float(getattr(w, "start", 0.0)), float(getattr(w, "end", 0.0))


def segments_from_envelope(envelope: dict[str, Any]) -> list[dict[str, Any]]:
    """Segments from a saved ASR witness envelope (``captures/<id>/witness/<name>.json``)."""
    items = [i for i in envelope.get("items") or [] if isinstance(i, dict) and i.get("kind") == "word"]
    return transcript_segments(sorted(items, key=lambda i: float(i.get("t") or 0.0)))


# ───────────────────────────── the call ─────────────────────────────


def needs_finalize(graph: RecipeGraph) -> bool:
    """True once no question is open and this graph has not been finalized yet."""
    if any(q.status == "open" for q in graph.open_questions or []):
        return False
    return not any(w.name == PROVENANCE_NAME for w in (graph.provenance.witnesses or [] if graph.provenance else []))


def finalize_recipe(
    graph: RecipeGraph,
    segments: list[dict[str, Any]],
    *,
    catalog: CatalogStore,
    bedrock: BedrockClient | None,
    model_id: str | None = None,
    written: bool = False,
) -> FinalizeResult:
    """One Nova call over transcript + draft + answers; returns the checked new graph or the old one.

    ``written``: the source is a recipe page, not her speech: Nova is told so and steps get no times.
    """
    if bedrock is None or getattr(bedrock, "dry_run", False):
        return FinalizeResult(graph, "skipped", "Bedrock is off")
    if not segments:
        return FinalizeResult(graph, "skipped", "no transcript")
    model = model_id or bedrock.settings.model_nova_lite
    capture_id = graph.meta.source.capture_id if graph.meta.source else None
    try:
        response = bedrock.converse(
            messages=[{"role": "user", "content": [{"text": build_prompt(graph, segments, written=written)}]}],
            model_id=model, system=SYSTEM, purpose=PURPOSE, capture_id=capture_id,
            max_tokens=6000, temperature=0.1, json_schema=FINAL_SCHEMA, schema_name="final_recipe",
        )
    except Exception as err:  # throttle, quota, network, no JSON: mom keeps the recipe she already has
        log.warning("Nova finalize call failed, keeping the current recipe: %s", err)
        return FinalizeResult(graph, "kept", f"call failed: {type(err).__name__}: {err}"[:300], model)
    if not isinstance(response.data, dict):
        return FinalizeResult(graph, "kept", "no JSON in the reply", response.model_id or model)
    log.info("Nova finalize reply for %s: %s", capture_id, json.dumps(response.data, ensure_ascii=False)[:4000])
    notes: list[str] = []
    try:
        out = apply_final(graph, response.data, segments, catalog=catalog, notes=notes,
                          model_id=response.model_id or model, written=written)
    except FinalizeRejected as err:
        log.warning("Nova finalize reply rejected for %s: %s", capture_id, err)
        return FinalizeResult(graph, "kept", f"rejected: {err}"[:300], response.model_id or model, notes)
    return FinalizeResult(out, "applied", "", response.model_id or model, notes)


def build_prompt(graph: RecipeGraph, segments: list[dict[str, Any]], *, written: bool = False) -> str:
    fixed = {i.id for i in graph.ingredients if i.quantity.method == "author"}
    by_index = {idx: ing.id for idx, ing in enumerate(graph.ingredients)}
    draft = {
        "title": graph.meta.title,
        "servings": graph.meta.servings_base,
        "ingredients": [
            {"id": i.id, "name": i.name, "said_as": i.said_as, "draft_amount": fmt_quantity(i.quantity),
             "optional": i.optional, **({"fixed_by_mom": True} if i.id in fixed else {})}
            for i in graph.ingredients
        ],
        "steps": [{"title": s.title, "instruction": s.instruction} for s in graph.steps],
    }
    answers = []
    for q in graph.open_questions or []:
        if not q.answer:
            continue
        m = _FIELD.match(q.field_path or "")
        answers.append({"question": q.question, "answer": q.answer, "status": q.status,
                        **({"ingredient_id": by_index.get(int(m.group(1)))} if m else {})})
    lines, used = [], 0
    for seg in segments:
        line = seg["text"] if written else f"[{seg['t']:.1f}-{seg['t_end']:.1f}] {seg['text']}"
        if used + len(line) > MAX_TRANSCRIPT_CHARS:
            lines.append("[... transcript cut for length ...]")
            break
        lines.append(line)
        used += len(line) + 1
    source = ("RECIPE PAGE (a written recipe she chose; quote its words; it has no times, so start_s and end_s "
              "are null):\n" if written else "TRANSCRIPT (what she said while cooking):\n")
    return (
        source + "\n".join(lines)
        + "\n\nDRAFT (made by rules; amounts and steps may be wrong):\n" + json.dumps(draft, ensure_ascii=False)
        + "\n\nHER ANSWERS TO THE FOLLOW-UP QUESTIONS (these are the truth):\n"
        + (json.dumps(answers, ensure_ascii=False) if answers else "(none)")
        + "\n\nReturn the final recipe by calling the `final_recipe` tool."
    )


# ───────────────────────────── checking and applying the reply ─────────────────────────────


def apply_final(
    graph: RecipeGraph,
    data: dict[str, Any],
    segments: list[dict[str, Any]],
    *,
    catalog: CatalogStore,
    notes: list[str],
    model_id: str,
    written: bool = False,
) -> RecipeGraph:
    """Turn a checked Nova reply into a new graph; raises ``FinalizeRejected`` when it can't be trusted."""
    old = {i.id: i for i in graph.ingredients}
    answer_text = " ".join(q.answer or "" for q in graph.open_questions or [])
    vocab = _Said(" ".join(s["text"] for s in segments) + " " + answer_text)
    units = augmented_units(catalog)
    parser = quantity_parser(units)
    resolver = get_resolver(catalog)

    # Ingredients.
    ingredients: list[Ingredient] = []
    used_ids: set[str] = set()
    alias: dict[str, str] = {}  # id Nova used -> id in the new graph
    for item in data.get("ingredients") or []:
        if not isinstance(item, dict):
            continue
        name = _clean(item.get("name"), 80)
        raw_id = str(item.get("id") or "").strip()
        if not name and raw_id not in old:
            continue
        quote = _clean(item.get("quote"), 200)
        base = old.get(raw_id)
        hit = None
        if base is None:
            hit = resolver.resolve(name or "") or (resolver.resolve(quote) if quote else None)
            same = next((i for i in old.values() if hit and i.catalog_ref == hit.id), None)
            if same is not None:  # the draft's ingredient under another id ("atta" for wheat_flour)
                base = same
        if base is None:  # a new ingredient: it must really be in what she said
            if not quote or not _grounded(quote, vocab):
                notes.append(f"dropped ungrounded new ingredient {name!r}")
                continue
            new_id = unique_key(hit.id if hit and hit.id not in used_ids else (name or "item"), used_ids)
            base = Ingredient(id=new_id, catalog_ref=hit.id if hit else None, name=(name or new_id).capitalize(),
                              said_as=quote, quantity=Quantity(confidence=0.5, method="speech"),
                              evidence=[Evidence(witness=PROVENANCE_NAME, quote=quote, confidence=0.6)])
        elif base.id in used_ids:
            alias[raw_id] = base.id
            continue  # Nova listed it twice
        else:
            used_ids.add(base.id)
        ing = base.model_copy(deep=True)
        if name and base.id in old:
            # A page's own words ("ground black pepper") over the catalog's ("Whole black peppercorns");
            # for her speech the catalog name is the cleaner one.
            ing.name = name[:1].upper() + name[1:] if written else old[base.id].name
        ing.optional = bool(item.get("optional"))
        ing.quantity = _quantity(ing, item, quote, vocab, parser, catalog, notes)
        if quote and base.id in old and _grounded(quote, vocab):
            ing.said_as = quote
        alias[raw_id or ing.id] = ing.id
        alias[ing.id] = ing.id
        ingredients.append(ing)

    # Anything mom answered about stays, whatever the model said.
    for ing in graph.ingredients:
        if ing.id not in used_ids and ing.quantity.method == "author":
            notes.append(f"kept {ing.id}: mom answered about it")
            ingredients.append(ing.model_copy(deep=True))
            used_ids.add(ing.id)
            alias[ing.id] = ing.id
    if not ingredients:
        raise FinalizeRejected("no ingredients")
    # Catch a gutted reply, not a corrected one: the rules' guesses may all be wrong ("french beans" for
    # refried beans) and Nova may replace them, since every new ingredient is already quote-checked.
    known_old = [i for i in graph.ingredients if i.catalog_ref]
    if known_old and len(ingredients) < max(1, len(known_old) // 2):
        raise FinalizeRejected(f"too few ingredients left ({len(ingredients)} for {len(known_old)} in the draft)")
    by_id = {i.id: i for i in ingredients}

    # Steps.
    raw_steps = [s for s in data.get("steps") or [] if isinstance(s, dict)][:MAX_STEPS]
    if len(raw_steps) < 2:
        raise FinalizeRejected(f"only {len(raw_steps)} step(s)")
    total = graph.meta.total_time_s or max((s["t_end"] for s in segments), default=None)
    shares: dict[str, float] = {}
    placed = [{alias[m] for m in _PLACEHOLDER.findall(str(s.get("instruction") or "")) if m in alias} for s in raw_steps]
    placed_any = set().union(*placed)
    for s, here in zip(raw_steps, placed, strict=True):  # "{salt}" in the text but not in `uses` is still a use
        listed = {alias.get(str(u.get("id"))) for u in s.get("uses") or [] if isinstance(u, dict)}
        s["uses"] = [*(s.get("uses") or []), *({"id": ref, "share": 1.0} for ref in sorted(here - listed))]

    def share_of(use: Any, ref: str, index: int) -> float:
        # Where the amount is written ({oil}) is the measured use; "brush a little oil" elsewhere is not,
        # whatever share the model gave it (live: it split 2 tbsp in the dough with the later brushing).
        if ref in placed_any and ref not in placed[index]:
            return 0.0
        return max(0.0, _num(use.get("share") if isinstance(use, dict) else None, 1.0))

    for index, s in enumerate(raw_steps):
        for use in s.get("uses") or []:
            ref = alias.get(str(use.get("id") if isinstance(use, dict) else ""))
            if ref:
                shares[ref] = shares.get(ref, 0.0) + share_of(use, ref, index)
    steps: list[Step] = []
    step_ids: set[str] = set()
    used_in_steps: set[str] = set()
    for index, s in enumerate(raw_steps):
        title = _clean(s.get("title"), 80) or f"Step {index + 1}"
        inputs: list[StepInput] = []
        seen: set[str] = set()
        for use in s.get("uses") or []:
            ref = alias.get(str(use.get("id") if isinstance(use, dict) else ""))
            if not ref or ref in seen:
                continue
            seen.add(ref)
            share = share_of(use, ref, index)
            fraction = share / shares[ref] if shares.get(ref) else (1.0 if share else 0.0)
            inputs.append(StepInput(ref=ref, amount_fraction=round(min(1.0, fraction), 4)))
        used_in_steps.update(i.ref for i in inputs if i.amount_fraction > 0)
        instruction = _render(str(s.get("instruction") or ""), {i.ref: i.amount_fraction for i in inputs}, by_id, alias)
        if not instruction:
            raise FinalizeRejected(f"step {index + 1} has no instruction")
        kind = str(s.get("kind") or "").strip().lower()
        kind = kind if kind in _STEP_KINDS else "cook"
        heat = s.get("heat") if s.get("heat") in _HEATS else None
        start, end = (None, None) if written else (_clamp(s.get("start_s"), total), _clamp(s.get("end_s"), total))
        if start is not None and end is not None and end < start:
            start, end = end, start
        duration = _num(s.get("duration_s"), 0.0)
        quote = _clean(s.get("quote"), 300)
        done = _clean(s.get("done_when"), 160)
        tip = _clean(s.get("tip"), 200)
        step_id = unique_key(f"s{index + 1}_{slugify(title, max_len=40)}", step_ids)
        steps.append(Step(
            id=step_id, index=index, kind=kind, title=title, instruction=instruction,  # type: ignore[arg-type]
            mom_quote=quote if quote and _grounded(quote, vocab) else None,
            t=TimeRange(start=start, end=end) if start is not None or end is not None else None,
            duration=Duration(expected_s=duration) if 0 < duration < 6 * 3600 else None,
            heat=heat,  # type: ignore[arg-type]
            inputs=inputs or None,
            done_when=DoneWhen(visual=[done], time_s=duration or None) if done else None,
            tips=[tip] if tip and _grounded(tip, vocab, need=0.6) else None,
            reference=_reference(graph, start, end),
        ))

    # A kept ingredient no step uses still has to reach the pan: the first prep step gets it, in words too.
    first = next((st for st in steps if st.kind == "prep"), steps[0])
    for ing in ingredients:
        if ing.id not in used_in_steps and not any(i.ref == ing.id for st in steps for i in st.inputs or []):
            notes.append(f"{ing.id} was in no step; added to {first.id}")
            first.inputs = [*(first.inputs or []), StepInput(ref=ing.id, amount_fraction=1.0)]
            amount, name = input_amount(ing.quantity, 1.0), short_name(ing.name, ing.id).lower()
            phrase = f"{name} ({amount})" if amount in ("to taste", "some") else f"{amount} {name}"
            first.instruction = f"{first.instruction.rstrip('.')}. {'Optionally add' if ing.optional else 'Add'} {phrase}."

    # Live-mode checks: portions recompiled from the final amounts and shares, a doneness colour carried only
    # from the draft step this one clearly is (see _doneness_carry). Without this the fill line and the
    # "looks like mom's colour" check were lost on every successful finalize.
    steps = compile_step_checks(steps, ingredients, catalog, color_samples=_doneness_carry(graph, steps))

    out = graph.model_copy(deep=True)
    out.ingredients = ingredients
    out.steps = steps
    out.edges = [Edge.model_validate({"from": a.id, "to": b.id, "kind": "sequence"}) for a, b in zip(steps, steps[1:], strict=False)]
    out.intermediates = None
    title = _clean(data.get("title"), 120)
    if title:
        out.meta.title = title
    if not any(q.status == "open" for q in out.open_questions or []):
        out.meta.status = "verified_by_author"
    _remap_questions(out, graph)
    witnesses = [w for w in (out.provenance.witnesses or []) if w.name != PROVENANCE_NAME] if out.provenance else []
    witnesses.append(WitnessProvenance(name=PROVENANCE_NAME, model_id=model_id, version="applied"))
    if out.provenance is None:
        from andaaz_common.models import Provenance

        out.provenance = Provenance()
    out.provenance.witnesses = witnesses
    errors = validate_recipe_graph(out)
    if errors:
        raise FinalizeRejected(f"invalid graph: {errors[:3]}")
    dropped = [d.get("id") for d in data.get("dropped") or [] if isinstance(d, dict)]
    if dropped:
        notes.append(f"dropped: {', '.join(str(d) for d in dropped[:10])}")
    return out


def _quantity(ing: Ingredient, item: dict[str, Any], quote: str | None, vocab: _Said, parser: Any,
              catalog: CatalogStore, notes: list[str]) -> Quantity:
    current = ing.quantity
    if current.method == "author":
        return current  # her answer wins
    amount = item.get("amount")
    unit = _clean(item.get("unit"), 24)
    if isinstance(amount, (int, float)) and amount > 0:
        said = {float(e.detail["value"]) for e in ing.evidence or []
                if e.detail and isinstance(e.detail.get("value"), (int, float))}
        if not (quote and _grounded(quote, vocab)) and float(amount) not in said:
            notes.append(f"{ing.id}: amount {amount:g} not backed by her words, kept the draft amount")
            return current
        density = catalog.get_density(ing.catalog_ref) if ing.catalog_ref else None
        rec = catalog.get_ingredient(ing.catalog_ref) if ing.catalog_ref else None
        in_quote = parser.parse(quote, density).value if quote else None
        if in_quote is not None and abs(in_quote - float(amount)) > 1e-6 and float(amount) not in said:
            notes.append(f"{ing.id}: amount {amount:g} disagrees with her words {quote!r}, kept the draft amount")
            return current
        parsed = parser.parse(f"{amount:g} {unit or ''}".strip(), density)
        if unit and (parsed.unit_code is None or (parsed.value is None and parsed.count is None)):
            # A unit with no fixed size ("1 package", "1 can"): keep it as written, with no ml/g guess.
            notes.append(f"{ing.id}: unit {unit!r} kept as written")
            return Quantity(value=float(amount), unit=unit.lower(), display=f"{amount:g} {unit}", confidence=0.7,
                            method="speech")
        if parsed.value is None and parsed.count is None:
            notes.append(f"{ing.id}: could not read {amount} {unit}, kept the draft amount")
            return current
        return quantity_from_parsed(parsed, density=density, piece_g=(rec or {}).get("typical_piece_g"),
                                    method="speech", confidence=0.8)
    if item.get("to_taste"):
        return Quantity(to_taste=True, unit="to_taste", confidence=0.8, method="speech")
    return current


def _render(text: str, fractions: dict[str, float], by_id: dict[str, Ingredient], alias: dict[str, str]) -> str:
    """``{id}`` -> "<amount> <name>" from the graph's own quantity, so the scaler can rewrite it later."""

    def sub(m: re.Match[str]) -> str:
        ref = alias.get(m.group(1))
        ing = by_id.get(ref) if ref else None
        if ing is None:
            return m.group(1).replace("_", " ")
        name = short_name(ing.name, ing.id).lower()
        amount = input_amount(ing.quantity, fractions.get(ing.id, 1.0) or 1.0)
        return f"{name} ({amount})" if amount in ("to taste", "some") else f"{amount} {name}"

    text = _PLACEHOLDER.sub(sub, re.sub(r"\s+", " ", text).strip())
    text = text.replace("{", "").replace("}", "")
    return text[:1].upper() + text[1:] if text else ""


def _doneness_colour(step: Step) -> list[float] | None:
    if step.done_when is not None and step.done_when.color_ref_lab and len(step.done_when.color_ref_lab) == 3:
        return list(step.done_when.color_ref_lab)
    for check in step.checks or []:
        lab = (check.target or {}).get("color_ref_lab") if check.kind == "doneness" else None
        if lab and len(lab) == 3:
            return [float(v) for v in lab]
    return None


def _doneness_carry(before: RecipeGraph, steps: list[Step]) -> dict[str, list[float]]:
    """Mom's measured "done" colour for new cook steps that are, one to one, a draft cook step that had one.

    Matched by time in her video, never by index (Nova reorders and merges steps): the new step's best overlap
    must be at least half of it, the draft step must be no one else's best match, and both must be cook steps.
    A written recipe (no times) or a merged or split step gets no colour rather than a wrong one.
    """
    best: dict[str, Step] = {}
    for new in steps:
        if new.kind != "cook" or new.t is None or new.t.start is None or new.t.end is None or new.t.end <= new.t.start:
            continue
        top, top_overlap, cooks = None, 0.0, 0
        for old in before.steps:
            if old.t is None or old.t.start is None or old.t.end is None:
                continue
            overlap = min(new.t.end, old.t.end) - max(new.t.start, old.t.start)
            if old.kind == "cook" and overlap >= 0.25 * (new.t.end - new.t.start):
                cooks += 1
            if overlap > top_overlap:
                top, top_overlap = old, overlap
        if cooks > 1:
            continue  # a merged step (sauté + browning): neither draft colour is its target
        if top is not None and top_overlap >= 0.5 * (new.t.end - new.t.start):
            best[new.id] = top
    claimed: dict[str, int] = {}
    for old in best.values():
        claimed[old.id] = claimed.get(old.id, 0) + 1
    out: dict[str, list[float]] = {}
    for new_id, old in best.items():
        lab = _doneness_colour(old)
        if old.kind == "cook" and claimed[old.id] == 1 and lab is not None:
            out[new_id] = lab
    return out


def _reference(graph: RecipeGraph, start: float | None, end: float | None) -> Any:
    """Reuse the start/done frames of the draft step that overlaps this one most (≥ half of it)."""
    if start is None or end is None or end <= start:
        return None
    best, best_overlap = None, 0.0
    for s in graph.steps:
        if s.reference is None or s.t is None or s.t.start is None or s.t.end is None:
            continue
        overlap = min(end, s.t.end) - max(start, s.t.start)
        if overlap > best_overlap:
            best, best_overlap = s.reference, overlap
    return best.model_copy(deep=True) if best is not None and best_overlap >= 0.5 * (end - start) else None


def _remap_questions(out: RecipeGraph, before: RecipeGraph) -> None:
    """Answered questions point at ingredient indexes; keep them pointing at the same ingredient."""
    new_index = {ing.id: idx for idx, ing in enumerate(out.ingredients)}
    for q in out.open_questions or []:
        m = _FIELD.match(q.field_path or "")
        if not m:
            continue
        old_idx = int(m.group(1))
        ref = before.ingredients[old_idx].id if old_idx < len(before.ingredients) else None
        if ref in new_index:
            q.field_path = q.field_path.replace(f"/ingredients/{old_idx}/", f"/ingredients/{new_index[ref]}/", 1)  # type: ignore[union-attr]
        else:
            q.field_path = None


class _Said:
    """What she really said (transcript + her answers), for checking the model's quotes against."""

    def __init__(self, text: str) -> None:
        self.words = _WORD.findall(text.lower())
        self.vocab = set(self.words)
        self.pairs = set(zip(self.words, self.words[1:], strict=False))
        self.flat = " ".join(self.words)


def _grounded(text: str, said: _Said, need: float = 0.8) -> bool:
    """The quote is her words: it appears verbatim, or most of its word pairs do (single words for one-word quotes).

    Pairs, not single words, so "five tablespoons of ghee" is refused when she said "two tablespoons of oil".
    """
    words = _WORD.findall(text.lower())
    if not words:
        return False
    if " ".join(words) in said.flat:
        return True
    pairs = list(zip(words, words[1:], strict=False))
    if not pairs:
        return words[0] in said.vocab
    return sum(p in said.pairs for p in pairs) / len(pairs) >= need


def _clean(value: Any, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    text = re.sub(r"\s+", " ", value).strip()
    return text[:limit] if text else None


def _num(value: Any, default: float) -> float:
    return float(value) if isinstance(value, (int, float)) and value == value else default


def _clamp(value: Any, total: float | None) -> float | None:
    if not isinstance(value, (int, float)) or value != value or value < 0:
        return None
    return round(min(float(value), total), 2) if total else round(float(value), 2)
