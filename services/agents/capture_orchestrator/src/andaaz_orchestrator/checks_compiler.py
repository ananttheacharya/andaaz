"""Live-mode per-step check compiler.

Turns a step list into the deterministic checks the live cooking assistant evaluates:

* ``portion`` per ingredient input, with tolerance by sensitivity (high 20 % warn, medium 30 % nudge,
  low 40 % nudge); "to taste" amounts are never policed;
* ``doneness`` when the step has a reference colour (CIEDE2000 6 for the final cook step, 8 for
  intermediate ones);
* ``cut_size`` only when a real, resolvable size was measured (never Nyquist-limited);
* ``timing`` when the step has an expected duration of at least 30 s;
* ``heat`` / ``order`` for high-heat, burn-prone or tempering steps.

Every check id matches ``^[a-z0-9_]{1,64}$`` and is unique across the whole graph.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import TYPE_CHECKING, Any

from andaaz_common.models import Check, Ingredient, Step

from .lexicon import slugify, unique_key

if TYPE_CHECKING:
    from andaaz_catalog import CatalogStore

_TOLERANCE = {"high": (0.2, "warn"), "medium": (0.3, "nudge"), "low": (0.4, "nudge")}
_LIQUID_CATEGORIES = frozenset({"liquid", "dairy", "fat", "oil", "beverage_liquid", "sauce"})
_HEAT_TECHNIQUES = frozenset({"tadka", "kadhna", "talna", "caramelize", "bhunna", "temper_oil", "dheemi_aanch",
                              "shallow_fry", "stir_fry", "dry_roast"})
_BURN_WORDS = ("burn", "jal", "jalna", "jal jayega", "scorch", "smoke", "dhuan")
MIN_TIMING_S = 30.0


def _sensitivity(ingredient: Ingredient, meta: dict[str, dict[str, Any]]) -> str:
    rec = meta.get(ingredient.catalog_ref or "") or {}
    sens = rec.get("sensitivity")
    return sens if sens in _TOLERANCE else "medium"


def _portion_target(
    ingredient: Ingredient, fraction: float, meta: dict[str, dict[str, Any]]
) -> dict[str, Any] | None:
    q = ingredient.quantity
    if q.to_taste:
        return None
    rec = meta.get(ingredient.catalog_ref or "") or {}
    liquid = str(rec.get("category", "")) in _LIQUID_CATEGORIES
    choices: list[tuple[str, float | None]] = (
        [("ml", q.ml), ("g", q.g), ("count", q.count)] if liquid else [("g", q.g), ("count", q.count), ("ml", q.ml)]
    )
    if q.range_unit == "count" and q.count:
        choices.insert(0, ("count", q.count))
    for dim, value in choices:
        if value is not None and value > 0:
            amount = value * fraction
            amount = round(amount, 2) if amount < 10 else round(amount, 1)
            return {"ingredient": ingredient.id, dim: amount}
    return None


def _check_id(step: Step, suffix: str, used: set[str]) -> str:
    base = f"{step.id}_{suffix}"
    if len(base) > 60:
        base = f"{step.id[:30]}_{slugify(suffix)[:29]}"
    return unique_key(base, used)


def compile_step_checks(
    steps: Sequence[Step],
    ingredients: Sequence[Ingredient],
    catalog: CatalogStore | None,
    *,
    color_samples: dict[str, list[float]] | None = None,
    sources: dict[str, str] | None = None,
    reserved_ids: Iterable[str] = (),
) -> list[Step]:
    """Return copies of ``steps`` with ``checks`` compiled (existing checks are replaced)."""
    meta: dict[str, dict[str, Any]] = {}
    if catalog is not None:
        try:
            meta = catalog.ingredient_meta_map()
        except Exception:
            meta = {}
    by_id = {ing.id: ing for ing in ingredients}
    used: set[str] = set(reserved_ids)
    cook_indices = [i for i, s in enumerate(steps) if s.kind == "cook"]
    last_cook = cook_indices[-1] if cook_indices else None
    out: list[Step] = []

    for i, original in enumerate(steps):
        step = original.model_copy(deep=True)
        checks: list[Check] = []

        for inp in step.inputs or []:
            ing = by_id.get(inp.ref)
            if ing is None:
                continue
            target = _portion_target(ing, inp.amount_fraction, meta)
            if target is None:
                continue
            rel, severity = _TOLERANCE[_sensitivity(ing, meta)]
            source = (sources or {}).get(ing.id) or (f"mom: {ing.said_as}" if ing.said_as else None)
            checks.append(Check(
                id=_check_id(step, f"{ing.id}_portion", used),
                kind="portion",
                target=target,
                tolerance={"rel": rel},
                severity=severity,  # type: ignore[arg-type]
                source=source,
            ))

        lab = None
        if step.done_when is not None and step.done_when.color_ref_lab:
            lab = list(step.done_when.color_ref_lab)
        elif color_samples and step.id in color_samples:
            lab = list(color_samples[step.id])
        if lab is not None and len(lab) == 3:
            cues = list((step.done_when.visual or []) if step.done_when else [])
            target: dict[str, Any] = {"color_ref_lab": [round(float(v), 2) for v in lab]}
            if cues:
                target["cues"] = cues
            checks.append(Check(
                id=_check_id(step, "doneness", used),
                kind="doneness",
                target=target,
                tolerance={"delta_e": 6 if i == last_cook else 8},
                severity="nudge",
                source="w7 colour reference",
            ))

        for inp in step.inputs or []:
            ing = by_id.get(inp.ref)
            prep = ing.prep if ing is not None else None
            if prep is None or prep.size_mm is None or prep.nyquist_limited:
                continue
            tol: dict[str, Any] = {"rel": 0.35}
            if prep.size_range_mm:
                tol["range_mm"] = list(prep.size_range_mm)
            checks.append(Check(
                id=_check_id(step, f"{ing.id}_cut_size", used),  # type: ignore[union-attr]
                kind="cut_size",
                target={"ingredient": ing.id, "median_mm": prep.size_mm},  # type: ignore[union-attr]
                tolerance=tol,
                severity="nudge",
                source=f"w7 grain p50 {prep.size_mm} mm",
            ))

        expected = step.duration.expected_s if step.duration else None
        if expected is not None and expected >= MIN_TIMING_S:
            tolerance: dict[str, Any] = {"rel": 0.35}
            if step.duration and step.duration.range_s:
                tolerance = {"range_s": list(step.duration.range_s)}
            checks.append(Check(
                id=_check_id(step, "timing", used),
                kind="timing",
                target={"expected_s": round(float(expected), 1)},
                tolerance=tolerance,
                severity="info",
            ))

        techniques = set(step.techniques or [])
        warnings_text = " ".join(step.warnings or []).lower()
        burn = any(w in warnings_text for w in _BURN_WORDS)
        # High heat is policed when it can burn (a warning, or tempering/reducing/frying); an
        # explicit low flame is always worth a nudge, since that is where milk and sugar catch.
        if (step.heat == "high" and (burn or techniques & _HEAT_TECHNIQUES)) or step.heat == "low":
            checks.append(Check(
                id=_check_id(step, "heat", used),
                kind="heat",
                target={"heat": step.heat},
                severity="warn" if burn else "nudge",
                source="mom: " + step.warnings[0] if burn and step.warnings else "observed flame level",
            ))
        if "tadka" in techniques and step.inputs:
            order = [inp.ref for inp in step.inputs if inp.ref in by_id]
            if len(order) >= 2:
                checks.append(Check(
                    id=_check_id(step, "order", used),
                    kind="order",
                    target={"sequence": order},
                    severity="nudge",
                    source="tadka: fat hot first, then spices in order",
                ))
        step.checks = checks
        out.append(step)
    return out
