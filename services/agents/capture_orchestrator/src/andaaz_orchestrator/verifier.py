"""Pass 3: independent adversarial verifier.

Works on a deep copy of the graph alone (plus raw witnesses for the optional LLM pass) and never
sees the orchestrator's reasoning. Deterministic invariants always run and auto-repair what is
safe to repair; everything else becomes a prioritized question for the cook:

1. JSON Schema (Draft 2020-12) compliance.
2. DAG acyclicity (Kahn's algorithm); cycles are broken at their back-edge.
3. Referential integrity of edges, step inputs/outputs/equipment and intermediates.
4. ``amount_fraction`` per ingredient sums to at most 1.05 (normalized otherwise).
5. Every ingredient is used by at least one step (orphans are attached).
6. ``step.index`` is ``0..n-1`` and ``t.start <= t.end``.
7. No zero/negative ``ml``/``g``/``count`` on measured quantities.
8. Culinary sanity ceilings for salt, chilli, hing, soda, whole spices (and > 5x the dish prior),
   which catch unit-parse slips such as "200 g salt" for "2 tsp".
9. Nyquist honesty: a grain below the camera's resolving limit never keeps a ``size_mm``.
10. Questions sorted by (priority, sensitivity, conflict, time) and capped (default 5).
11. Unique, well-formed check ids across the whole graph.

When online, Nova 2 Pro (``reasoning_effort="high"``, never Astra) tries to falsify the graph in a
fresh context; only schema-safe structural fixes are applied and its questions are queued. An
optional self-consistency pass re-extracts quantities with Nova 2 Lite and flags > 30 % diffs.
"""

from __future__ import annotations

import copy
import json
import logging
import math
import re
from collections import defaultdict, deque
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, Field

from andaaz_common.models import (
    Evidence,
    OpenQuestion,
    RecipeGraph,
    StepInput,
    WitnessEnvelope,
    validate_recipe_graph,
)

from .lexicon import KEY_RE, SENSITIVITY_RANK, slugify, unique_key
from .timeline import coerce_envelopes, is_asr_witness, usable

if TYPE_CHECKING:
    from andaaz_catalog import CatalogStore
    from andaaz_common.bedrock import BedrockClient
    from andaaz_common.config import Settings

log = logging.getLogger(__name__)

FRACTION_TOLERANCE = 1.05
PRIOR_OUTLIER_FACTOR = 5.0
SELF_CONSISTENCY_REL = 0.30
# Per-serving ceilings (grams) for ingredients where a unit slip is dangerous or inedible.
SANITY_G_PER_SERVING: dict[str, float] = {
    "salt": 15.0, "black_salt": 15.0, "rock_salt": 15.0, "red_chilli_powder": 15.0,
    "kashmiri_red_chilli": 15.0, "chilli_flakes": 10.0, "asafoetida": 3.0, "baking_soda": 3.0,
    "baking_powder": 5.0, "garam_masala": 8.0, "turmeric": 8.0, "black_pepper": 8.0, "cardamom": 5.0,
    "cloves": 2.0, "green_chilli": 25.0, "citric_acid": 3.0,
}
SANITY_COUNT_PER_SERVING: dict[str, float] = {"cardamom": 10.0, "cloves": 8.0, "green_chilli": 6.0}
SANITY_TOTAL_G_SMALL_DISH: dict[str, float] = {"salt": 60.0}  # for dishes of <= 6 servings


class VerificationViolation(BaseModel):
    code: str
    severity: Literal["error", "warning"]
    path: str
    message: str
    auto_fixed: bool = False


class VerificationResult(BaseModel):
    graph: RecipeGraph
    fixes: list[str] = Field(default_factory=list)
    violations: list[VerificationViolation] = Field(default_factory=list)
    self_consistency_diffs: list[str] = Field(default_factory=list)
    passed: bool = True


class _Ctx:
    def __init__(self, graph: RecipeGraph, catalog: CatalogStore) -> None:
        self.g = graph
        self.catalog = catalog
        self.fixes: list[str] = []
        self.violations: list[VerificationViolation] = []
        self.meta = {}
        try:
            self.meta = catalog.ingredient_meta_map()
        except Exception:
            self.meta = {}

    def violate(self, code: str, path: str, message: str, *, severity: str = "error", fixed: bool = False,
                fix: str | None = None) -> None:
        self.violations.append(VerificationViolation(code=code, severity=severity, path=path,  # type: ignore[arg-type]
                                                     message=message, auto_fixed=fixed))
        if fix:
            self.fixes.append(fix)

    def record(self, ingredient_ref: str | None) -> dict[str, Any]:
        return self.meta.get(ingredient_ref or "") or {}

    def add_question(self, question: str, *, field_path: str | None, priority: int, t: float | None = None,
                     key: str = "qv") -> str:
        existing = self.g.open_questions or []
        for q in existing:
            if q.status == "open" and field_path and q.field_path == field_path:
                q.priority = min(q.priority or 5, priority)
                return q.id
        used = {q.id for q in existing}
        qid = unique_key(key, used)
        existing.append(OpenQuestion(id=qid, question=question, field_path=field_path,
                                     t=None if t is None else max(0.0, t), priority=priority, status="open"))
        self.g.open_questions = existing
        return qid


# ───────────────────────────── public API ─────────────────────────────


def verify_recipe_graph(
    graph: RecipeGraph,
    *,
    catalog: CatalogStore,
    witnesses: Mapping[str, WitnessEnvelope | dict[str, Any]] | None = None,
    bedrock: BedrockClient | None = None,
    settings: Settings | None = None,
    offline: bool = False,
    max_questions: int = 3,
    run_self_consistency: bool = False,
) -> VerificationResult:
    """Verify (and safely repair) a Recipe Graph without mutating the caller's object."""
    original = graph
    g = RecipeGraph.model_validate(copy.deepcopy(graph.to_json_dict()))
    ctx = _Ctx(g, catalog)

    for err in validate_recipe_graph(g):
        ctx.violate("schema", err.split(":", 1)[0], err)
    _unique_ids(ctx)
    _steps_order(ctx)
    _references(ctx)
    _acyclic(ctx)
    _fractions(ctx)
    _orphans(ctx)
    _non_positive(ctx)
    _sanity(ctx)
    _nyquist(ctx)
    _check_ids(ctx)

    diffs: list[str] = []
    cfg = settings or getattr(bedrock, "settings", None)
    # The falsify pass always uses reasoning_effort="high" on Nova Pro, which rejected every
    # attempt in text-only mode before this model even had reasoningConfig support sorted out
    # (4 calls, all failing, confirmed live 2026-12-20) -- on top of being a call text-only mode
    # exists to avoid in the first place.
    online = (
        not offline
        and bedrock is not None
        and not getattr(bedrock, "dry_run", True)
        and not getattr(cfg, "nova_text_only", False)
    )
    if online:
        envs = coerce_envelopes(witnesses or {})
        try:
            _falsify(ctx, bedrock, cfg, envs)  # type: ignore[arg-type]
        except Exception as err:
            ctx.violate("llm_falsify_failed", "", f"adversarial pass skipped: {err}"[:300], severity="warning")
        if run_self_consistency:
            try:
                diffs = _self_consistency(ctx, bedrock, cfg, envs)  # type: ignore[arg-type]
            except Exception as err:
                ctx.violate("self_consistency_failed", "", f"self-consistency skipped: {err}"[:300],
                            severity="warning")
        _references(ctx)
        _fractions(ctx)
    _cap_questions(ctx, max_questions)

    errors = validate_recipe_graph(ctx.g)
    if errors:
        repaired = _schema_repair(ctx.g)
        if repaired is not None:
            ctx.g = repaired
            ctx.fixes.append("schema repair: dropped invalid fields")
        else:
            ctx.violate("schema_unrepairable", "", "; ".join(errors[:3]))
            ctx.g = RecipeGraph.model_validate(copy.deepcopy(original.to_json_dict()))
    passed = not any(v.severity == "error" and not v.auto_fixed for v in ctx.violations)
    return VerificationResult(graph=ctx.g, fixes=ctx.fixes, violations=ctx.violations,
                              self_consistency_diffs=diffs, passed=passed and not validate_recipe_graph(ctx.g))


# ───────────────────────────── invariants ─────────────────────────────


def _unique_ids(ctx: _Ctx) -> None:
    g = ctx.g
    rename: dict[str, str] = {}
    used: set[str] = set()
    for i, step in enumerate(g.steps):
        if step.id in used:
            new = unique_key(step.id, used)
            ctx.violate("duplicate_id", f"/steps/{i}/id", f"duplicate step id {step.id}", fixed=True,
                        fix=f"renamed duplicate step {step.id} -> {new}")
            rename[step.id] = new
            step.id = new
        else:
            used.add(step.id)
    for collection, name in ((g.ingredients, "ingredients"), (g.equipment or [], "equipment"),
                             (g.intermediates or [], "intermediates")):
        seen: set[str] = set()
        for i, item in enumerate(collection):
            if item.id in seen:
                new = unique_key(item.id, seen)
                ctx.violate("duplicate_id", f"/{name}/{i}/id", f"duplicate id {item.id}", fixed=True,
                            fix=f"renamed duplicate {name[:-1]} {item.id} -> {new}")
                item.id = new
            else:
                seen.add(item.id)


def _steps_order(ctx: _Ctx) -> None:
    g = ctx.g
    ordered = sorted(enumerate(g.steps), key=lambda x: (x[1].index, x[0]))
    if [s.index for _, s in ordered] != list(range(len(ordered))) or [i for i, _ in ordered] != list(range(len(ordered))):
        ctx.violate("step_index", "/steps", "step indices were not 0..n-1 in order", fixed=True,
                    fix="re-indexed steps 0..n-1")
    g.steps = [s for _, s in ordered]
    for i, step in enumerate(g.steps):
        step.index = i
        if step.t is not None and step.t.start is not None and step.t.end is not None and step.t.start > step.t.end:
            step.t.start, step.t.end = step.t.end, step.t.start
            ctx.violate("time_range", f"/steps/{i}/t", "t.start > t.end", fixed=True,
                        fix=f"swapped reversed time range on {step.id}")


def _references(ctx: _Ctx) -> None:
    g = ctx.g
    step_ids = {s.id for s in g.steps}
    ingredient_ids = {i.id for i in g.ingredients}
    inter_ids = {i.id for i in g.intermediates or []}
    equip_ids = {e.id for e in g.equipment or []}
    kept = []
    seen_edges: set[tuple[str, str, str]] = set()
    for i, edge in enumerate(g.edges):
        key = (edge.from_, edge.to, edge.kind)
        if edge.from_ not in step_ids or edge.to not in step_ids or edge.from_ == edge.to:
            ctx.violate("dangling_edge", f"/edges/{i}", f"edge {edge.from_}->{edge.to} references a missing step "
                        "or itself", fixed=True, fix=f"removed edge {edge.from_}->{edge.to}")
            continue
        if key in seen_edges:
            ctx.fixes.append(f"removed duplicate edge {edge.from_}->{edge.to}")
            continue
        seen_edges.add(key)
        kept.append(edge)
    g.edges = kept
    for si, step in enumerate(g.steps):
        if step.inputs:
            good = []
            for ii, inp in enumerate(step.inputs):
                if inp.ref in ingredient_ids or inp.ref in inter_ids:
                    good.append(inp)
                else:
                    ctx.violate("dangling_ref", f"/steps/{si}/inputs/{ii}", f"{step.id} input {inp.ref} does not exist",
                                fixed=True, fix=f"removed dangling input {inp.ref} from {step.id}")
            step.inputs = good or None
        if step.equipment:
            good_eq = [e for e in step.equipment if e in equip_ids]
            for e in set(step.equipment) - set(good_eq):
                ctx.violate("dangling_ref", f"/steps/{si}/equipment", f"{step.id} equipment {e} does not exist",
                            fixed=True, fix=f"removed dangling equipment {e} from {step.id}")
            step.equipment = good_eq or None
        if step.outputs:
            good_out = [o for o in step.outputs if o in inter_ids]
            for o in set(step.outputs) - set(good_out):
                ctx.violate("dangling_ref", f"/steps/{si}/outputs", f"{step.id} output {o} is not an intermediate",
                            fixed=True, fix=f"removed dangling output {o} from {step.id}")
            step.outputs = good_out or None
    for ii, inter in enumerate(g.intermediates or []):
        if inter.produced_by is not None and inter.produced_by not in step_ids:
            ctx.violate("dangling_ref", f"/intermediates/{ii}/produced_by", f"{inter.id} producer missing",
                        fixed=True, fix=f"cleared missing producer of {inter.id}")
            inter.produced_by = None


def _acyclic(ctx: _Ctx) -> None:
    """Kahn's topological sort over step edges; each remaining cycle loses its back-edge."""
    g = ctx.g
    position = {s.id: s.index for s in g.steps}
    for _ in range(len(g.edges) + 1):
        indegree: dict[str, int] = {s.id: 0 for s in g.steps}
        out: dict[str, list[str]] = defaultdict(list)
        for e in g.edges:
            indegree[e.to] += 1
            out[e.from_].append(e.to)
        queue = deque(n for n, d in indegree.items() if d == 0)
        seen = 0
        while queue:
            node = queue.popleft()
            seen += 1
            for nxt in out[node]:
                indegree[nxt] -= 1
                if indegree[nxt] == 0:
                    queue.append(nxt)
        if seen == len(indegree):
            return
        cyclic = {n for n, d in indegree.items() if d > 0}
        candidates = [e for e in g.edges if e.from_ in cyclic and e.to in cyclic]
        back = max(candidates, key=lambda e: (position[e.from_] - position[e.to], e.kind != "sequence"))
        g.edges = [e for e in g.edges if e is not back]
        ctx.violate("cycle", "/edges", f"cycle through {sorted(cyclic)}; dropped {back.from_}->{back.to}",
                    fixed=True, fix=f"broke cycle by removing back-edge {back.from_}->{back.to}")


def _fractions(ctx: _Ctx) -> None:
    g = ctx.g
    ingredient_ids = {i.id for i in g.ingredients}
    usage: dict[str, list[StepInput]] = defaultdict(list)
    for step in g.steps:
        for inp in step.inputs or []:
            if inp.ref in ingredient_ids:
                usage[inp.ref].append(inp)
    for ref, inputs in usage.items():
        total = sum(i.amount_fraction for i in inputs)
        if total > FRACTION_TOLERANCE:
            for inp in inputs:
                inp.amount_fraction = round(min(1.0, inp.amount_fraction / total), 4)
            ctx.violate("amount_fraction", f"/ingredients/{ref}", f"{ref} fractions sum to {total:.2f}",
                        severity="warning", fixed=True, fix=f"normalized amount_fraction of {ref} (sum {total:.2f})")


def _orphans(ctx: _Ctx) -> None:
    g = ctx.g
    used = {inp.ref for s in g.steps for inp in s.inputs or []}
    for i, ing in enumerate(g.ingredients):
        if ing.id in used:
            continue
        times = [e.t for e in ing.evidence or [] if e.t is not None]
        target = None
        if times:
            t = sorted(times)[len(times) // 2]
            target = next((s for s in g.steps if s.t and s.t.start is not None and s.t.end is not None
                           and s.t.start <= t <= s.t.end), None)
        if target is None:
            target = next((s for s in g.steps if s.kind == "cook"), g.steps[0])
        target.inputs = [*(target.inputs or []), StepInput(ref=ing.id, amount_fraction=1.0)]
        ctx.violate("orphan_ingredient", f"/ingredients/{i}", f"{ing.id} was not used by any step",
                    severity="warning", fixed=True, fix=f"attached orphan {ing.id} to {target.id}")


def _non_positive(ctx: _Ctx) -> None:
    for i, ing in enumerate(ctx.g.ingredients):
        q = ing.quantity
        if q.to_taste:
            continue
        bad = [f for f in ("value", "ml", "g", "count") if getattr(q, f) is not None and getattr(q, f) <= 0]
        if q.range and (q.range[0] <= 0 or q.range[1] <= 0 or q.range[0] > q.range[1]):
            q.range, q.range_unit = None, None
            bad.append("range")
        if not bad:
            continue
        for f in bad:
            if f != "range":
                setattr(q, f, None)
        q.confidence = min(q.confidence, 0.2)
        ctx.violate("non_positive", f"/ingredients/{i}/quantity", f"{ing.id} had non-positive {bad}", fixed=True,
                    fix=f"cleared non-positive {bad} on {ing.id}")
        ctx.add_question(f"How much {ing.name.lower()} did you use?", field_path=f"/ingredients/{i}/quantity",
                         priority=2, key=f"qv_{ing.id}")


def _grams(q: Any, rec: dict[str, Any]) -> float | None:
    if q.g is not None and q.g > 0:
        return float(q.g)
    density = rec.get("density_g_per_ml")
    if q.ml is not None and q.ml > 0 and density:
        return float(q.ml) * float(density)
    piece = rec.get("typical_piece_g")
    if q.count is not None and q.count > 0 and piece:
        return float(q.count) * float(piece)
    return None


def _prior_hi(ctx: _Ctx, ref: str) -> tuple[str, float] | None:
    dish_ref = ctx.g.meta.dish_ref
    if not dish_ref:
        return None
    dish = ctx.catalog.get_dish(dish_ref) or {}
    ratios = dish.get("typical_ratios") or {}
    base = float(dish.get("servings_base") or 0) or None
    scale = (ctx.g.meta.servings_base / base) if base else 1.0
    for dim in ("g", "ml", "count"):
        value = ratios.get(f"{ref}_{dim}")
        if isinstance(value, list | tuple) and len(value) == 2 and value[1]:
            return dim, float(value[1]) * scale
    return None


def _sanity(ctx: _Ctx) -> None:
    g = ctx.g
    servings = max(0.5, float(g.meta.servings_base))
    for i, ing in enumerate(g.ingredients):
        q = ing.quantity
        if q.to_taste and q.g is None and q.ml is None and q.count is None:
            continue
        ref = ing.catalog_ref or ""
        rec = ctx.record(ref)
        grams = _grams(q, rec)
        reasons: list[str] = []
        if grams is not None and ref in SANITY_G_PER_SERVING and grams / servings > SANITY_G_PER_SERVING[ref]:
            reasons.append(f"{grams:.0f} g is {grams / servings:.1f} g per serving (ceiling "
                           f"{SANITY_G_PER_SERVING[ref]:g} g)")
        if grams is not None and ref in SANITY_TOTAL_G_SMALL_DISH and servings <= 6 and grams > SANITY_TOTAL_G_SMALL_DISH[ref]:
            reasons.append(f"{grams:.0f} g total for {servings:g} servings")
        if q.count is not None and ref in SANITY_COUNT_PER_SERVING and q.count / servings > SANITY_COUNT_PER_SERVING[ref]:
            reasons.append(f"{q.count:g} pieces for {servings:g} servings")
        prior = _prior_hi(ctx, ref) if ref else None
        if prior is not None:
            dim, hi = prior
            amount = {"g": grams, "ml": q.ml, "count": q.count}.get(dim)
            if amount is not None and hi > 0 and amount > PRIOR_OUTLIER_FACTOR * hi:
                reasons.append(f"{amount:.0f} {dim} is over {PRIOR_OUTLIER_FACTOR:g}x the typical {hi:.0f} {dim}")
        if not reasons:
            continue
        q.confidence = min(q.confidence, 0.3)
        message = f"{ing.id}: " + "; ".join(reasons) + " (probable unit slip, e.g. g for tsp)"
        ctx.violate("sanity_bound", f"/ingredients/{i}/quantity", message,
                    fix=f"capped confidence of {ing.id} and asked the cook")
        ctx.add_question(
            f"The recipe says {_amount_text(q)} of {ing.name.lower()} for {servings:g} servings, which looks far "
            f"too much. How much {ing.name.lower()} did you really use?",
            field_path=f"/ingredients/{i}/quantity", priority=1, key=f"qv_{ing.id}_sanity",
        )


def _amount_text(q: Any) -> str:
    if q.value is not None and q.unit:
        return f"{q.value:g} {q.unit}"
    if q.g is not None:
        return f"{q.g:g} g"
    if q.ml is not None:
        return f"{q.ml:g} ml"
    return "this amount"


def _nyquist(ctx: _Ctx) -> None:
    g = ctx.g
    hallucinated: set[str] = set()
    for i, ing in enumerate(g.ingredients):
        prep = ing.prep
        if prep is not None and prep.nyquist_limited and (prep.size_mm is not None or prep.size_range_mm):
            prep.size_mm, prep.size_range_mm = None, None
            hallucinated.add(ing.id)
            ctx.violate("nyquist_hallucination", f"/ingredients/{i}/prep/size_mm",
                        f"{ing.id} reported a size below the camera's resolving limit", fixed=True,
                        fix=f"removed unresolvable size_mm from {ing.id}")
    if hallucinated:
        for step in g.steps:
            if step.checks:
                step.checks = [c for c in step.checks if not (c.kind == "cut_size" and
                                                              (c.target or {}).get("ingredient") in hallucinated)] or None


def _check_ids(ctx: _Ctx) -> None:
    used: set[str] = set()
    for si, step in enumerate(ctx.g.steps):
        for ci, check in enumerate(step.checks or []):
            if not KEY_RE.match(check.id) or check.id in used:
                new = unique_key(slugify(check.id, fallback=f"{step.id}_check"), used)
                ctx.violate("check_id", f"/steps/{si}/checks/{ci}/id", f"invalid or duplicate check id {check.id}",
                            fixed=True, fix=f"renamed check {check.id} -> {new}")
                check.id = new
            else:
                used.add(check.id)


def _question_key(ctx: _Ctx, q: OpenQuestion) -> tuple[Any, ...]:
    sensitivity = 3
    conflict = False
    m = re.match(r"^/ingredients/(\d+)/", q.field_path or "")
    if m and int(m.group(1)) < len(ctx.g.ingredients):
        ing = ctx.g.ingredients[int(m.group(1))]
        sensitivity = SENSITIVITY_RANK.get(ctx.record(ing.catalog_ref).get("sensitivity"), 3)
        conflict = any((e.detail or {}).get("conflict") for e in ing.evidence or [] if e.witness == "orchestrator_fusion")
    return (q.status != "open", q.priority if q.priority is not None else 3, sensitivity, not conflict,
            q.t if q.t is not None else math.inf)


def _cap_questions(ctx: _Ctx, max_questions: int) -> None:
    g = ctx.g
    questions = list(g.open_questions or [])
    seen: set[str] = set()
    for q in questions:
        if q.id in seen or not KEY_RE.match(q.id):
            q.id = unique_key(slugify(q.id, fallback="q"), seen)
        else:
            seen.add(q.id)
    questions.sort(key=lambda q: _question_key(ctx, q))
    if len(questions) > max_questions:
        dropped = len(questions) - max_questions
        ctx.fixes.append(f"capped open_questions at {max_questions} (dropped {dropped} lower-priority)")
        questions = questions[:max_questions]
    g.open_questions = questions or None
    open_q = [q for q in questions if q.status == "open"]
    if g.meta.status != "verified_by_author":
        g.meta.status = "needs_answers" if open_q else "draft"


def _schema_repair(graph: RecipeGraph) -> RecipeGraph | None:
    doc = graph.to_json_dict()
    for _ in range(12):
        errors = validate_recipe_graph(doc)
        if not errors:
            try:
                return RecipeGraph.model_validate(doc)
            except Exception:
                return None
        parts = [p for p in errors[0].split(":", 1)[0].strip("/").split("/") if p]
        if not parts:
            return None
        target: Any = doc
        try:
            for part in parts[:-1]:
                target = target[int(part)] if isinstance(target, list) else target[part]
            last = parts[-1]
            if isinstance(target, list):
                target.pop(int(last))
            else:
                target.pop(last)
        except (KeyError, IndexError, ValueError, TypeError, AttributeError):
            return None
    return None


# ───────────────────────────── adversarial LLM pass ─────────────────────────────

_FALSIFY_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "fixes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "op": {"type": "string", "enum": ["remove_input", "add_input", "lower_confidence", "mark_optional"]},
                    "step_id": {"type": ["string", "null"]},
                    "ingredient_id": {"type": ["string", "null"]},
                    "reason": {"type": "string"},
                },
                "required": ["op", "reason"],
            },
        },
        "new_questions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "question": {"type": "string"},
                    "question_native": {"type": ["string", "null"]},
                    "field_path": {"type": ["string", "null"]},
                    "t": {"type": ["number", "null"]},
                    "priority": {"type": "integer", "minimum": 1, "maximum": 5},
                },
                "required": ["question", "priority"],
            },
        },
    },
    "required": ["fixes", "new_questions"],
}

_EXTRACT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "ingredients": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "catalog_ref": {"type": ["string", "null"]},
                    "ml": {"type": ["number", "null"]},
                    "g": {"type": ["number", "null"]},
                    "count": {"type": ["number", "null"]},
                },
                "required": ["name"],
            },
        }
    },
    "required": ["ingredients"],
}


def _witness_summary(envs: Mapping[str, WitnessEnvelope], limit: int = 12000) -> str:
    lines: list[str] = []
    for name, env in sorted(envs.items()):
        if not usable(env):
            continue
        if is_asr_witness(name, env):
            words = [str(i.data.get("word") or i.data.get("text") or "") for i in env.items]
            lines.append(f"[{name}] transcript: {' '.join(w for w in words if w)[:4000]}")
            continue
        for item in env.items[:60]:
            data = json.dumps(item.data, ensure_ascii=False, default=str)[:200]
            lines.append(f"[{name}] t={item.t:.1f} {item.kind}: {data}")
    return "\n".join(lines)[:limit]


def _falsify(ctx: _Ctx, bedrock: BedrockClient, settings: Settings | None, envs: Mapping[str, WitnessEnvelope]) -> None:
    model = settings.model_nova_pro if settings is not None else bedrock.settings.model_nova_pro
    bedrock.assert_model_allowed(model)
    graph_json = json.dumps(ctx.g.to_json_dict(), ensure_ascii=False)[:30000]
    prompt = (
        "You are an independent verifier. Try to FALSIFY this home-cooking Recipe Graph. For every ingredient "
        "quantity, step order and possible silent (unspoken) addition, ask: what would the evidence show if "
        "this were wrong? Only propose fixes the evidence supports; otherwise ask the cook a question.\n\n"
        f"RECIPE GRAPH:\n{graph_json}\n\nWITNESS EVIDENCE:\n{_witness_summary(envs)}"
    )
    resp = bedrock.invoke_json(prompt=prompt, json_schema=_FALSIFY_SCHEMA, schema_name="emit_verification",
                               model_id=model, system="Adversarial recipe verifier. Be skeptical and precise.",
                               purpose="verifier_falsify", capture_id=_capture_id(ctx.g), reasoning_effort="high",
                               max_tokens=3000)
    data = resp.data or {}
    steps = {s.id: s for s in ctx.g.steps}
    ingredients = {i.id: i for i in ctx.g.ingredients}
    for fix in data.get("fixes") or []:
        if not isinstance(fix, dict):
            continue
        op, sid, iid = fix.get("op"), fix.get("step_id"), fix.get("ingredient_id")
        reason = str(fix.get("reason") or "")[:200]
        if op == "remove_input" and sid in steps and iid:
            before = len(steps[sid].inputs or [])
            steps[sid].inputs = [i for i in steps[sid].inputs or [] if i.ref != iid] or None
            if len(steps[sid].inputs or []) < before:
                ctx.fixes.append(f"llm: removed {iid} from {sid} ({reason})")
        elif op == "add_input" and sid in steps and iid in ingredients:
            if all(i.ref != iid for i in steps[sid].inputs or []):
                steps[sid].inputs = [*(steps[sid].inputs or []), StepInput(ref=iid, amount_fraction=1.0)]
                ctx.fixes.append(f"llm: added {iid} to {sid} ({reason})")
        elif op == "lower_confidence" and iid in ingredients:
            q = ingredients[iid].quantity
            q.confidence = round(min(q.confidence, max(0.05, q.confidence * 0.8)), 3)
            ingredients[iid].evidence = [*(ingredients[iid].evidence or []),
                                         Evidence(witness="verifier_nova", quote=reason or None)]
            ctx.fixes.append(f"llm: lowered confidence of {iid} ({reason})")
        elif op == "mark_optional" and iid in ingredients:
            ingredients[iid].optional = True
            ctx.fixes.append(f"llm: marked {iid} optional ({reason})")
    for q in data.get("new_questions") or []:
        if not isinstance(q, dict) or not str(q.get("question") or "").strip():
            continue
        path = q.get("field_path")
        if path is not None and not re.match(r"^/(ingredients|steps)/\d+(/[a-z_]+)*$", str(path)):
            path = None
        qid = ctx.add_question(str(q["question"])[:400], field_path=path,
                               priority=int(min(5, max(1, int(q.get("priority") or 3)))),
                               t=q.get("t") if isinstance(q.get("t"), int | float) else None, key="qv_llm")
        native = q.get("question_native")
        if isinstance(native, str) and native.strip():
            for existing in ctx.g.open_questions or []:
                if existing.id == qid and not existing.question_native:
                    existing.question_native = native.strip()[:400]


def _self_consistency(
    ctx: _Ctx, bedrock: BedrockClient, settings: Settings | None, envs: Mapping[str, WitnessEnvelope]
) -> list[str]:
    model = settings.model_nova_lite if settings is not None else bedrock.settings.model_nova_lite
    bedrock.assert_model_allowed(model)
    prompt = ("Independently extract every ingredient and its total amount (ml, g or count) from this cooking "
              f"evidence. Do not guess amounts that are not supported.\n\n{_witness_summary(envs)}")
    resp = bedrock.invoke_json(prompt=prompt, json_schema=_EXTRACT_SCHEMA, schema_name="emit_extraction",
                               model_id=model, purpose="verifier_self_consistency", capture_id=_capture_id(ctx.g),
                               max_tokens=2000)
    items = (resp.data or {}).get("ingredients") or []
    diffs: list[str] = []
    for i, ing in enumerate(ctx.g.ingredients):
        other = next((x for x in items if isinstance(x, dict) and (
            x.get("catalog_ref") == ing.catalog_ref and ing.catalog_ref
            or str(x.get("name", "")).strip().lower() == ing.name.lower())), None)
        if other is None:
            continue
        for dim in ("ml", "g", "count"):
            a, b = getattr(ing.quantity, dim), other.get(dim)
            if a and isinstance(b, int | float) and b > 0:
                rel = abs(a - b) / max(a, b)
                if rel > SELF_CONSISTENCY_REL:
                    diffs.append(f"{ing.id}.{dim}: graph {a:g} vs independent {b:g} ({rel:.0%})")
                    ctx.add_question(
                        f"Two independent reads disagree on {ing.name.lower()} ({a:g} vs {b:g} {dim}). How much "
                        "did you use?", field_path=f"/ingredients/{i}/quantity", priority=3, key=f"qv_{ing.id}_sc")
                break
    return diffs


def _capture_id(graph: RecipeGraph) -> str | None:
    return graph.meta.source.capture_id if graph.meta.source else None
