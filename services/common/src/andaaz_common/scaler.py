"""Non-linear culinary autoscaler.

Doubling a recipe does not double the spice, the salt or the tadka, and it does not double the
simmering time. :func:`scale_recipe` applies per-category exponents (different for scaling up
and down), scales step durations and checks consistently, and renders the result in kitchen
fractions or in the cook's own utensils.
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from typing import Any

from .models import (
    RecipeGraph,
    ScaledIngredientNote,
    ScalingReport,
    Step,
    UserUtensil,
    validate_recipe_graph,
)
from .quantities import DEFAULT_UNITS

# scale_class -> (exponent when scaling up, exponent when scaling down)
SCALE_EXPONENTS: dict[str, tuple[float, float]] = {
    **dict.fromkeys(
        ("bulk", "liquid", "vegetable", "grain", "pulse", "dairy", "meat", "beverage", "nut", "dried_fruit"),
        (1.0, 1.0),
    ),
    "sweetener": (0.92, 0.95),
    "fat": (0.80, 0.88),
    "aromatic": (0.85, 0.92),
    "spice": (0.78, 0.90),
    "ground_spice": (0.78, 0.90),
    "whole_spice": (0.72, 0.88),
    "seasoning": (0.80, 0.92),
    "chilli": (0.72, 0.90),
    "hing": (0.72, 0.90),
    "leavening": (0.82, 0.90),
    "acid": (0.85, 0.92),
    "herb": (0.85, 0.92),
}

# Catalogue categories that differ from our scale classes.
_CATEGORY_ALIASES = {
    "oil": "fat", "ghee": "fat", "fat_oil": "fat", "butter": "fat", "oils": "fat",
    "salt": "seasoning", "masala": "spice", "spice_blend": "spice", "powder": "spice",
    "water": "liquid", "stock": "liquid", "legume": "pulse", "lentil": "pulse", "dal": "pulse",
    "cereal": "grain", "flour": "grain", "rice": "grain", "veg": "vegetable", "vegetables": "vegetable",
    "fruit": "vegetable", "protein": "meat", "egg": "meat", "milk": "dairy", "sugar": "sweetener",
    "jaggery": "sweetener", "sweet": "sweetener", "garlic": "aromatic", "ginger": "aromatic",
    "onion": "aromatic", "leaf": "herb", "herbs": "herb", "citrus": "acid", "sour": "acid",
    "pepper": "chilli", "chili": "chilli", "mirch": "chilli", "asafoetida": "hing", "whole spice": "whole_spice",
}

# Name keywords used when the catalogue gives no class; the first matching row wins.
_NAME_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("hing", ("hing", "asafoetida", "asafetida")),
    ("seasoning", ("salt", "namak", "black salt", "kala namak")),
    ("chilli", ("chilli", "chili", "mirch", "cayenne", "red pepper")),
    ("leavening", ("baking soda", "baking powder", "yeast", "eno", "soda")),
    ("fat", ("oil", "ghee", "butter", "tel ", "makhan", "fat", "cream")),
    ("sweetener", ("sugar", "cheeni", "jaggery", "gud", "honey", "syrup", "sweetener")),
    ("whole_spice", ("cardamom", "elaichi", "clove", "laung", "cinnamon", "dalchini", "bay leaf",
                     "tej patta", "peppercorn", "star anise", "javitri", "mace", "nutmeg", "cumin seed",
                     "jeera", "mustard seed", "rai", "fennel", "saunf", "ajwain", "fenugreek seed")),
    ("spice", ("turmeric", "haldi", "powder", "masala", "garam", "coriander seed", "dhania powder",
               "paprika", "kasuri", "chaat", "amchur")),
    ("aromatic", ("ginger", "adrak", "garlic", "lahsun", "onion", "pyaaz", "shallot", "paste")),
    ("acid", ("lemon", "lime", "nimbu", "tamarind", "imli", "vinegar", "kokum", "amchoor")),
    ("herb", ("mint", "pudina", "coriander leaves", "cilantro", "curry leaves", "kadi patta",
              "fenugreek leaves", "methi", "basil", "dill", "parsley", "thyme")),
    ("liquid", ("water", "paani", "milk", "doodh", "stock", "broth", "juice")),
)

_SPOON_UNITS = frozenset({"tsp", "tbsp", "chammach"})
_VESSEL_UNITS = frozenset({"cup", "katori", "glass", "karchi"})
_UTENSIL_DISPLAY_UNITS = frozenset({"cup", "katori", "glass", "karchi", "ml", "l"})
_PLURALS = {"cup": "cups", "piece": "pieces", "inch": "inches", "sprig": "sprigs", "bunch": "bunches"}

_FRACTION_GLYPHS = {
    0.125: "⅛", 0.25: "¼", 1 / 3: "⅓", 0.5: "½", 2 / 3: "⅔", 0.75: "¾",
}
_QUARTERS = (0.0, 0.25, 0.5, 0.75, 1.0)
_HALVES = (0.0, 0.5, 1.0)
_SPOON_SMALL = (0.125, 0.25, 0.5)
_SPOON_MID = (0.5, 0.75, 1.0)
_VESSEL_FRACTIONS = (0.0, 0.25, 1 / 3, 0.5, 2 / 3, 0.75, 1.0)
_VESSEL_SMALL = (0.125, 0.25, 1 / 3, 0.5, 2 / 3, 0.75, 1.0)
_PINCH_TSP = 1 / 16

_PAN_EXPONENT = 0.8
_LONG_COOK_TECHNIQUES = frozenset({"kadhna", "ubaalna", "bhunna"})
_LONG_COOK_EXPONENT = 0.4
_GENERIC_COOK_EXPONENT = 0.25
_PREP_EXPONENT = 0.75
_ASSEMBLE_EXPONENT = 0.5
_WHISTLE_RE = re.compile(r"(\d+)(\s*(?:whistles?|seeti(?:yan)?|सीटी))", re.IGNORECASE)


# ───────────────────────────── rounding & formatting ─────────────────────────────


def _nearest(value: float, candidates: Sequence[float]) -> float:
    """Closest candidate; ties go to the larger one (round half up)."""
    return min(candidates, key=lambda c: (abs(c - value), -c))


def _glyph(fraction: float) -> str:
    for key, glyph in _FRACTION_GLYPHS.items():
        if math.isclose(key, fraction, abs_tol=1e-9):
            return glyph
    raise ValueError(f"no glyph for fraction {fraction}")


def _snap(value: float, fractions: Sequence[float]) -> float:
    """Snap ``value`` to ``whole + one of fractions`` (fractions in [0, 1])."""
    whole = math.floor(value)
    return whole + _nearest(value - whole, fractions)


def _mixed(value: float) -> str:
    """Render ``1.5`` as ``1½`` and ``0.75`` as ``¾``; whole numbers stay plain."""
    whole = math.floor(value + 1e-9)
    fraction = value - whole
    if fraction < 1e-9:
        return str(whole)
    glyph = _glyph(fraction)
    return glyph if whole == 0 else f"{whole}{glyph}"


def _plain(value: float) -> str:
    return f"{value:.2f}".rstrip("0").rstrip(".") if not float(value).is_integer() else str(int(value))


def _label(unit: str, value: float) -> str:
    return _PLURALS.get(unit, unit) if value > 1 else unit


def _round_spoon(value: float) -> float:
    if value < 0.5:
        return _nearest(value, _SPOON_SMALL)
    if value < 1:
        return _nearest(value, _SPOON_MID)
    if value < 6:
        return _snap(value, _HALVES)
    return float(round(value))


def _round_vessel(value: float) -> float:
    if value < 1:
        return _nearest(value, _VESSEL_SMALL if value < 0.1875 else _VESSEL_FRACTIONS[1:])
    if value < 4:
        return _snap(value, _VESSEL_FRACTIONS)
    if value < 10:
        return _snap(value, _HALVES)
    return float(round(value))


def _round_metric(value: float, unit: str) -> float:
    if unit in ("g", "ml"):
        if value < 1:
            return max(0.1, round(value, 1))
        if value < 20:
            return float(round(value))
        if value < 100:
            return float(round(value / 5) * 5)
        return float(round(value / 10) * 10)
    step = 0.05 if value < 1 else 0.25
    return round(round(value / step) * step, 2)


def _round_count(value: float) -> tuple[float, str | None]:
    """Returns the rounded count and, for awkward counts, a ``lo–hi`` range label."""
    if value < 1:
        return _nearest(value, _QUARTERS[1:]), None
    nearest = round(value)
    if abs(value - nearest) <= 0.2:
        return float(nearest), None
    half = _snap(value, _HALVES)
    return half, f"{math.floor(value)}–{math.ceil(value)}"


def round_kitchen_qty(value: float, unit: str) -> tuple[float, str]:
    """Round to something a person can measure and render it, e.g. ``1.3748 tsp -> (1.5, "1½ tsp")``.

    Spoons and vessels snap to ⅛ ¼ ⅓ ½ ⅔ ¾ fractions, grams/ml to crisp numbers (1 g below 20,
    5 g up to 100, then 10 g), and awkward counts become ranges (``2.33 piece -> (2.5, "2–3 pieces")``).
    """
    if value <= 0:
        return 0.0, f"0 {unit}"
    if unit == "to_taste":
        return value, "to taste"
    if unit in _SPOON_UNITS:
        if value < 0.09375 and unit == "tsp":
            return _PINCH_TSP, "a pinch"
        rounded = _round_spoon(value)
        return rounded, f"{_mixed(rounded)} {unit}"
    if unit in _VESSEL_UNITS:
        rounded = _round_vessel(value)
        return rounded, f"{_mixed(rounded)} {_label(unit, rounded)}"
    if unit in ("g", "ml", "kg", "l"):
        rounded = _round_metric(value, unit)
        return rounded, f"{_plain(rounded)} {unit}"
    if unit == "chutki":
        rounded = float(max(1, round(value)))
        return rounded, f"{_plain(rounded)} {unit}"
    if unit == "mutthi":
        rounded = max(0.5, _snap(value, _HALVES))
        return rounded, f"{_mixed(rounded)} {unit}"
    if unit in ("seeti", "ubaal"):
        rounded = float(max(1, round(value)))
        return rounded, f"{_plain(rounded)} {unit}"
    if unit == "minute":
        rounded = _snap(value, _HALVES) if value < 5 else float(round(value))
        return rounded, f"{_plain(rounded)} min"
    kind = DEFAULT_UNITS.get(unit, {}).get("kind")
    if kind in ("count", "length"):
        rounded, span = _round_count(value)
        if span is not None:
            return rounded, f"{span} {_PLURALS.get(unit, unit)}"
        return rounded, f"{_mixed(rounded)} {_label(unit, rounded)}"
    rounded = round(value, 2)
    return rounded, f"{_plain(rounded)} {unit}"


def promote_spoon_unit(value: float, unit: str) -> tuple[float, str, str]:
    """Step a big spoon count up to the unit a cook would actually reach for.

    A large batch pushes small-spoon amounts past what anyone measures spoon by spoon
    ("40 tbsp" of something): once it clears a full tbsp or cup, step up to tbsp or cup and
    re-round there. "tsp"/"tbsp"/"cup" have a true 1:3 and 1:16 ratio (``quantities.py``'s
    ``ml_nominal``), so this never approximates. "chammach" (a generic, ambiguous spoon
    size) is deliberately left out -- it has no such exact ratio to tbsp/cup. The
    thresholds (12 tsp, 16 tbsp) sit well above anything :func:`round_kitchen_qty` would
    round a small recipe's amount to on its own (e.g. it leaves "7 tsp" alone), so this is
    kept separate rather than folded into that function: its contract is that the returned
    value stays expressed in the unit passed in, which promotion would break for any caller
    that relies on it (see the idempotency test in ``test_common_scaler.py``). Returns
    ``(value, unit, text)`` in whichever unit it ends up as.
    """
    if unit == "tsp" and value >= 12:
        return promote_spoon_unit(round_kitchen_qty(value / 3, "tbsp")[0], "tbsp")
    if unit == "tbsp" and value >= 16:
        rounded, text = round_kitchen_qty(value / 16, "cup")
        return rounded, "cup", text
    rounded, text = round_kitchen_qty(value, unit)
    return rounded, unit, text


def render_in_utensils(
    ml: float, user_utensils: list[UserUtensil], *, preferred_class: str | None = None
) -> str | None:
    """Express ``ml`` in the cook's own vessels, e.g. ``"¾ of your blue katori"``.

    Candidates are utensils that would be filled between 20% and 125%; the one whose fill is
    closest to a full vessel wins. ``preferred_class`` restricts the choice to that utensil class
    when any of them fits.
    """
    if ml <= 0:
        return None
    fits = [
        (u, ml / u.capacity_ml) for u in user_utensils if u.capacity_ml > 0 and 0.2 <= ml / u.capacity_ml <= 1.25
    ]
    if preferred_class:
        preferred = [pair for pair in fits if pair[0].utensil_class == preferred_class]
        fits = preferred or fits
    if not fits:
        return None
    utensil, fill = min(fits, key=lambda pair: abs(1 - pair[1]))
    amount = _snap(fill, _VESSEL_FRACTIONS) if fill >= 1 else _nearest(fill, _VESSEL_SMALL)
    return f"{_mixed(amount)} of your {utensil.label or utensil.utensil_class}"


# ───────────────────────────── classification ─────────────────────────────


def _scale_class(ingredient_id: str, name: str, catalog_ref: str | None, meta: dict[str, Any] | None) -> str:
    if meta:
        for key in ("scale_class", "category"):
            raw = meta.get(key)
            if not raw:
                continue
            candidate = str(raw).strip().lower()
            candidate = _CATEGORY_ALIASES.get(candidate, candidate)
            if candidate in SCALE_EXPONENTS:
                return candidate
    haystack = f" {ingredient_id.replace('_', ' ')} {name} {catalog_ref or ''} ".lower()
    for scale_class, keywords in _NAME_RULES:
        if any(keyword in haystack for keyword in keywords):
            return scale_class
    return "bulk"


def _effective_factor(ratio: float, scale_class: str) -> float:
    up, down = SCALE_EXPONENTS[scale_class]
    return ratio ** (up if ratio > 1 else down if ratio < 1 else 1.0)


def _round_seconds(seconds: float) -> float:
    return float(max(1, round(seconds)))


# ───────────────────────────── scaling ─────────────────────────────


def _meta_for(ingredient_meta: dict[str, dict] | None, ingredient_id: str, catalog_ref: str | None) -> dict[str, Any] | None:
    if not ingredient_meta:
        return None
    return ingredient_meta.get(ingredient_id) or (ingredient_meta.get(catalog_ref) if catalog_ref else None)


def _standard_display(value: float | None, unit: str | None, g: float | None, ml: float | None, count: float | None) -> str | None:
    if value is not None and unit:
        if unit in ("tsp", "tbsp"):
            # Same promotion as fmt_quantity (orchestrator.py), so the ingredient list never
            # disagrees with its own step text on a big batch ("40 tbsp" vs "2½ cups").
            return promote_spoon_unit(value, unit)[2]
        return round_kitchen_qty(value, unit)[1]
    if g is not None:
        return round_kitchen_qty(g, "g")[1]
    if ml is not None:
        return round_kitchen_qty(ml, "ml")[1]
    if count is not None:
        return round_kitchen_qty(count, "piece")[1]
    return None


def _step_time_factor(
    step: Step,
    ratio: float,
    base_pan_cm: float | None,
    target_pan_cm: float | None,
) -> float:
    kind = step.kind
    techniques = {t.lower() for t in (step.techniques or [])}
    if "pressure_cook" in techniques:
        return 1.0  # pressure-cooking time is fixed; larger batches get extra whistles instead
    if kind == "cook":
        if techniques & _LONG_COOK_TECHNIQUES:
            factor = ratio**_LONG_COOK_EXPONENT
            if base_pan_cm and target_pan_cm:
                factor *= (base_pan_cm / target_pan_cm) ** _PAN_EXPONENT
            return factor
        return ratio**_GENERIC_COOK_EXPONENT
    if kind == "prep":
        return ratio**_PREP_EXPONENT
    if kind in ("assemble", "serve"):
        return ratio**_ASSEMBLE_EXPONENT
    return 1.0


def _scale_whistles(step: Step, ratio: float, warnings: list[str]) -> None:
    if ratio <= 1 or not any("pressure_cook" in t.lower() for t in (step.techniques or [])):
        return
    extra = round(0.4 * max(0.0, math.log2(ratio)))
    if extra <= 0:
        return

    def bump(match: re.Match[str]) -> str:
        return f"{int(match.group(1)) + extra}{match.group(2)}"

    changed = False
    for attr in ("title", "instruction"):
        text = getattr(step, attr)
        if text:
            updated = _WHISTLE_RE.sub(bump, text)
            changed |= updated != text
            setattr(step, attr, updated)
    if step.done_when:
        for attr in ("audio", "visual"):
            lines = getattr(step.done_when, attr)
            if lines:
                updated_lines = [_WHISTLE_RE.sub(bump, line) for line in lines]
                changed |= updated_lines != lines
                setattr(step.done_when, attr, updated_lines)
    if changed:
        warnings.append(f"Step {step.id}: added {extra} pressure-cooker whistle(s) for the larger batch.")


def scale_recipe(
    graph: RecipeGraph,
    target_servings: float,
    *,
    ingredient_meta: dict[str, dict] | None = None,
    user_utensils: list[UserUtensil] | None = None,
    target_pan_diameter_cm: float | None = None,
) -> ScalingReport:
    """Scale ``graph`` to ``target_servings`` with ingredient- and step-aware non-linearity.

    The input graph is never modified; the scaled copy is returned in ``ScalingReport.graph`` with
    ``meta.servings_base`` set to ``target_servings`` and ``quantity.display`` filled in.
    """
    if target_servings <= 0:
        raise ValueError("target_servings must be positive")
    base = graph.meta.servings_base
    ratio = target_servings / base
    scaled = graph.model_copy(deep=True)
    notes: list[ScaledIngredientNote] = []
    warnings: list[str] = []
    factors: dict[str, float] = {}

    for ingredient in scaled.ingredients:
        quantity = ingredient.quantity
        meta = _meta_for(ingredient_meta, ingredient.id, ingredient.catalog_ref)
        scale_class = _scale_class(ingredient.id, ingredient.name, ingredient.catalog_ref, meta)
        factor = _effective_factor(ratio, scale_class)
        factors[ingredient.id] = factor
        original_display = quantity.display or _standard_display(
            quantity.value, quantity.unit, quantity.g, quantity.ml, quantity.count
        )

        if quantity.to_taste:
            display = "to taste"
        else:
            if quantity.value is not None:
                quantity.value *= factor
            if quantity.ml is not None:
                quantity.ml *= factor
            if quantity.g is not None:
                quantity.g *= factor
            if quantity.count is not None:
                quantity.count *= factor
            if quantity.range is not None:
                quantity.range = [bound * factor for bound in quantity.range]
            display = _standard_display(quantity.value, quantity.unit, quantity.g, quantity.ml, quantity.count)

        utensil_display = None
        if (
            user_utensils
            and not quantity.to_taste
            and quantity.ml
            and (quantity.unit in _UTENSIL_DISPLAY_UNITS or quantity.unit is None)
        ):
            utensil_display = render_in_utensils(quantity.ml, user_utensils)
        quantity.display = utensil_display or display
        notes.append(
            ScaledIngredientNote(
                ingredient_id=ingredient.id,
                factor_raw=ratio,
                factor_effective=factor,
                scale_class=scale_class,
                original_display=original_display or "",
                scaled_display=display or "",
                utensil_display=utensil_display,
            )
        )
        if ratio >= 3 and scale_class in ("seasoning", "chilli", "hing"):
            warnings.append(
                f"{ingredient.name}: scaled to {factor:.2f}x for a {ratio:.1f}x batch; "
                "add gradually, then taste and adjust."
            )
        elif ratio >= 3 and scale_class in ("spice", "ground_spice", "whole_spice"):
            warnings.append(f"{ingredient.name}: taste and adjust the spice level for a {ratio:.1f}x batch.")

    if ratio >= 4:
        warnings.append("Large batch: use a wider or bigger vessel; cooking times are approximate.")
    elif ratio <= 0.25:
        warnings.append("Very small batch: measure carefully and watch the heat, it can scorch quickly.")

    equipment_diameter = {e.id: e.diameter_cm for e in scaled.equipment or [] if e.diameter_cm}
    default_pan = next(iter(equipment_diameter.values()), None)
    total_delta = 0.0
    for step in scaled.steps:
        base_pan = next((equipment_diameter[e] for e in step.equipment or [] if e in equipment_diameter), default_pan)
        time_factor = _step_time_factor(step, ratio, base_pan, target_pan_diameter_cm)
        if step.duration:
            old = step.duration.expected_s
            if step.duration.expected_s is not None:
                step.duration.expected_s = _round_seconds(step.duration.expected_s * time_factor)
            if step.duration.range_s is not None:
                step.duration.range_s = [_round_seconds(s * time_factor) for s in step.duration.range_s]
            if old is not None and step.duration.expected_s is not None:
                total_delta += step.duration.expected_s - old
        if step.done_when and step.done_when.time_s is not None:
            step.done_when.time_s = _round_seconds(step.done_when.time_s * time_factor)
        for check in step.checks or []:
            target = check.target
            if not target:
                continue
            if check.kind == "portion":
                portion_factor = factors.get(str(target.get("ingredient")), ratio)
                for key in ("ml", "g", "count"):
                    if isinstance(target.get(key), int | float):
                        target[key] = target[key] * portion_factor
            elif check.kind == "timing" and isinstance(target.get("expected_s"), int | float):
                target["expected_s"] = _round_seconds(target["expected_s"] * time_factor)
        _scale_whistles(step, ratio, warnings)

    if scaled.meta.total_time_s is not None and total_delta:
        scaled.meta.total_time_s = max(0.0, scaled.meta.total_time_s + total_delta)
    scaled.meta.servings_base = target_servings

    errors = validate_recipe_graph(scaled)
    if errors:
        raise ValueError(f"scaled recipe violates the Recipe Graph schema: {errors[:3]}")
    return ScalingReport(
        base_servings=base,
        target_servings=target_servings,
        raw_ratio=ratio,
        graph=scaled,
        notes=notes,
        warnings=warnings,
    )
