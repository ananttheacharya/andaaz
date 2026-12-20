from __future__ import annotations

import copy
from typing import Any

import pytest

from andaaz_common import (
    RecipeGraph,
    UserUtensil,
    promote_spoon_unit,
    render_in_utensils,
    round_kitchen_qty,
    scale_recipe,
    validate_recipe_graph,
)

UTENSILS = [
    UserUtensil(utensil_class="katori", label="blue katori", capacity_ml=150),
    UserUtensil(utensil_class="glass", label="steel glass", capacity_ml=250),
]


def ingredient(report: Any, ingredient_id: str) -> Any:
    return next(i for i in report.graph.ingredients if i.id == ingredient_id)


def note(report: Any, ingredient_id: str) -> Any:
    return next(n for n in report.notes if n.ingredient_id == ingredient_id)


def step(report: Any, step_id: str) -> Any:
    return next(s for s in report.graph.steps if s.id == step_id)


def with_extra_ingredient(doc: dict[str, Any], **fields: Any) -> RecipeGraph:
    doc = copy.deepcopy(doc)
    doc["ingredients"].append(
        {"quantity": {"confidence": 0.9, "method": "author"}, **fields}
    )
    return RecipeGraph.model_validate(doc)


# ───────────────────────────── ingredient scaling ─────────────────────────────


def test_scale_up_two_to_ten_is_non_linear_per_category(chai_graph: RecipeGraph) -> None:
    report = scale_recipe(chai_graph, 10)
    assert report.base_servings == 2 and report.target_servings == 10 and report.raw_ratio == 5.0
    assert note(report, "water").scale_class == "liquid"
    assert ingredient(report, "water").quantity.value == pytest.approx(5.0)
    assert ingredient(report, "milk").quantity.ml == pytest.approx(240 * 5)
    assert ingredient(report, "tea_leaves").quantity.value == pytest.approx(10.0)

    sugar = ingredient(report, "sugar").quantity
    assert note(report, "sugar").scale_class == "sweetener"
    assert note(report, "sugar").factor_effective == pytest.approx(5**0.92)
    assert sugar.value == pytest.approx(1.5 * 5**0.92)
    assert sugar.g == pytest.approx(6.4 * 5**0.92)

    assert note(report, "ginger").scale_class == "aromatic"
    assert note(report, "ginger").factor_effective == pytest.approx(5**0.85)
    assert note(report, "cardamom").scale_class == "whole_spice"
    assert ingredient(report, "cardamom").quantity.count == pytest.approx(2 * 5**0.72)
    assert ingredient(report, "cardamom").quantity.range == pytest.approx([2 * 5**0.72, 3 * 5**0.72])


def test_scale_down_four_to_one_uses_gentler_exponents() -> None:
    doc = {
        "schema_version": "1.0",
        "meta": {"id": "r", "title": "t", "status": "draft", "languages": ["en"], "servings_base": 4},
        "ingredients": [
            {"id": "rice", "name": "Rice", "quantity": {"value": 2, "unit": "cup", "confidence": 1, "method": "author"}},
            {"id": "oil", "name": "Oil", "quantity": {"value": 4, "unit": "tbsp", "confidence": 1, "method": "author"}},
            {"id": "cumin", "name": "Cumin seeds", "quantity": {"value": 2, "unit": "tsp", "confidence": 1, "method": "author"}},
            {"id": "salt", "name": "Salt", "quantity": {"value": 2, "unit": "tsp", "confidence": 1, "method": "author"}},
            {"id": "garam", "name": "Garam masala", "quantity": {"value": 1, "unit": "tsp", "confidence": 1, "method": "author"}},
            {"id": "chilli", "name": "Red chilli powder", "quantity": {"value": 2, "unit": "tsp", "confidence": 1, "method": "author"}},
            {"id": "hing", "name": "Hing", "quantity": {"value": 1, "unit": "chutki", "confidence": 1, "method": "author"}},
            {"id": "soda", "name": "Baking soda", "quantity": {"value": 1, "unit": "tsp", "confidence": 1, "method": "author"}},
            {"id": "lemon", "name": "Lemon juice", "quantity": {"value": 2, "unit": "tbsp", "confidence": 1, "method": "author"}},
            {"id": "mint", "name": "Mint leaves", "quantity": {"value": 1, "unit": "bunch", "confidence": 1, "method": "author"}},
        ],
        "steps": [{"id": "s1", "index": 0, "kind": "cook", "instruction": "Cook."}],
        "edges": [],
    }  # fmt: skip
    report = scale_recipe(RecipeGraph.model_validate(doc), 1)
    assert report.raw_ratio == 0.25
    expected = {
        "rice": ("bulk", 1.0),
        "oil": ("fat", 0.88),
        "cumin": ("whole_spice", 0.88),
        "salt": ("seasoning", 0.92),
        "garam": ("spice", 0.90),
        "chilli": ("chilli", 0.90),
        "hing": ("hing", 0.90),
        "soda": ("leavening", 0.90),
        "lemon": ("acid", 0.92),
        "mint": ("herb", 0.92),
    }
    for ingredient_id, (scale_class, exponent) in expected.items():
        n = note(report, ingredient_id)
        assert n.scale_class == scale_class, ingredient_id
        assert n.factor_effective == pytest.approx(0.25**exponent), ingredient_id
    assert ingredient(report, "rice").quantity.value == pytest.approx(0.5)
    assert ingredient(report, "salt").quantity.value > 2 * 0.25  # spices shrink less than linearly
    assert report.graph.meta.servings_base == 1
    assert any("Very small batch" in w for w in report.warnings)


def test_scale_up_factors_are_below_linear_and_down_above_linear(chai_graph: RecipeGraph) -> None:
    up = scale_recipe(chai_graph, 8)
    down = scale_recipe(chai_graph, 1)
    for n in up.notes:
        assert n.factor_effective <= n.factor_raw + 1e-9
    for n in down.notes:
        assert n.factor_effective >= n.factor_raw - 1e-9


def test_same_servings_is_identity(chai_graph: RecipeGraph) -> None:
    report = scale_recipe(chai_graph, 2)
    assert all(n.factor_effective == 1.0 for n in report.notes)
    assert ingredient(report, "sugar").quantity.value == pytest.approx(1.5)
    assert step(report, "s2").duration.expected_s == 90  # type: ignore[union-attr]


def test_input_graph_is_never_mutated(chai_graph: RecipeGraph) -> None:
    before = chai_graph.model_dump(mode="json", by_alias=True)
    report = scale_recipe(chai_graph, 7, user_utensils=UTENSILS, target_pan_diameter_cm=30)
    assert chai_graph.model_dump(mode="json", by_alias=True) == before
    assert report.graph is not chai_graph
    assert chai_graph.meta.servings_base == 2 and report.graph.meta.servings_base == 7


def test_scaled_graph_stays_schema_valid(chai_graph: RecipeGraph) -> None:
    for target in (0.5, 1, 3, 10, 40):
        report = scale_recipe(chai_graph, target, user_utensils=UTENSILS)
        assert validate_recipe_graph(report.graph) == []
        assert report.graph.meta.servings_base == target
        assert RecipeGraph.model_validate(report.graph.to_json_dict()) is not None


def test_ingredient_list_display_promotes_like_step_text() -> None:
    # The ingredient list (scale_recipe's quantity.display) must never disagree with the step
    # instructions and mom's questions (orchestrator.py's fmt_quantity) on the same scaled-up
    # amount: both go through promote_spoon_unit for tsp/tbsp.
    doc = {
        "schema_version": "1.0",
        "meta": {"id": "r", "title": "t", "status": "draft", "languages": ["en"], "servings_base": 2},
        "ingredients": [
            {"id": "oil", "name": "Oil", "quantity": {"value": 2, "unit": "tbsp", "confidence": 1, "method": "author"}},
        ],
        "steps": [{"id": "s1", "index": 0, "kind": "cook", "instruction": "Cook."}],
        "edges": [],
    }  # fmt: skip
    report = scale_recipe(RecipeGraph.model_validate(doc), 40)
    oil = ingredient(report, "oil")
    assert oil.quantity.unit == "tbsp"  # the stored unit is untouched, only the display promotes
    assert oil.quantity.value > 16  # big enough to cross the promotion threshold
    assert "cup" in oil.quantity.display


def test_invalid_target_servings(chai_graph: RecipeGraph) -> None:
    for bad in (0, -1):
        with pytest.raises(ValueError):
            scale_recipe(chai_graph, bad)


def test_ingredient_meta_overrides_classification(chai_graph: RecipeGraph) -> None:
    meta = {"tea_leaves": {"scale_class": "spice"}, "milk": {"category": "oil"}, "water": {"category": "weird"}}
    report = scale_recipe(chai_graph, 10, ingredient_meta=meta)
    assert note(report, "tea_leaves").scale_class == "spice"
    assert note(report, "tea_leaves").factor_effective == pytest.approx(5**0.78)
    assert note(report, "milk").scale_class == "fat"  # category alias
    assert note(report, "water").scale_class == "liquid"  # unknown category falls back to heuristics


def test_ingredient_meta_is_found_via_catalog_ref(chai_graph: RecipeGraph) -> None:
    graph = chai_graph.model_copy(deep=True)
    graph.ingredients[2].id = "chai_patti"
    graph.ingredients[2].catalog_ref = "tea_leaves"
    report = scale_recipe(graph, 10, ingredient_meta={"tea_leaves": {"scale_class": "whole_spice"}})
    assert note(report, "chai_patti").scale_class == "whole_spice"


def test_salt_warns_when_scaling_three_times_or_more(chai_example: dict[str, Any]) -> None:
    graph = with_extra_ingredient(
        chai_example, id="salt", name="Salt", quantity={"value": 1, "unit": "tsp", "g": 6, "confidence": 0.9, "method": "author"}
    )
    small = scale_recipe(graph, 4)
    assert not any("Salt" in w for w in small.warnings)
    big = scale_recipe(graph, 6)
    warning = next(w for w in big.warnings if w.startswith("Salt"))
    assert "taste" in warning
    assert note(big, "salt").scale_class == "seasoning"
    assert note(big, "salt").factor_effective == pytest.approx(3**0.80)


def test_to_taste_quantities_are_left_alone(chai_example: dict[str, Any]) -> None:
    graph = with_extra_ingredient(
        chai_example, id="salt", name="Salt",
        quantity={"unit": "to_taste", "to_taste": True, "confidence": 0.5, "method": "prior"},
    )  # fmt: skip
    report = scale_recipe(graph, 10)
    quantity = ingredient(report, "salt").quantity
    assert quantity.to_taste and quantity.value is None and quantity.display == "to taste"


# ───────────────────────────── steps ─────────────────────────────


def test_step_durations_scale_by_kind_and_technique(chai_graph: RecipeGraph) -> None:
    report = scale_recipe(chai_graph, 10)
    s2, s3 = step(report, "s2"), step(report, "s3")
    assert s2.duration.expected_s == round(90 * 5**0.4)  # ubaalna
    assert s2.duration.range_s == [round(60 * 5**0.4), round(120 * 5**0.4)]
    assert s2.done_when.time_s == round(90 * 5**0.4)
    assert s3.duration.expected_s == round(60 * 5**0.25)  # generic cook
    assert step(report, "s1").duration is None
    assert report.graph.steps[1].t.start == 50  # media timestamps are untouched
    original_total = chai_graph.meta.total_time_s
    delta = sum(
        (step(report, s).duration.expected_s - o.duration.expected_s)  # type: ignore[union-attr]
        for s, o in ((o.id, o) for o in chai_graph.steps)
        if o.duration is not None
    )
    assert report.graph.meta.total_time_s == pytest.approx(original_total + delta)


def test_prep_steps_scale_with_exponent_three_quarters(chai_example: dict[str, Any]) -> None:
    doc = copy.deepcopy(chai_example)
    doc["steps"][0]["duration"] = {"expected_s": 120, "range_s": [100, 160]}
    report = scale_recipe(RecipeGraph.model_validate(doc), 8)
    assert step(report, "s1").duration.expected_s == round(120 * 4**0.75)
    scaled_down = scale_recipe(RecipeGraph.model_validate(doc), 1)
    assert step(scaled_down, "s1").duration.expected_s == round(120 * 0.5**0.75)


def test_pan_diameter_adjusts_long_cook_steps_only(chai_graph: RecipeGraph) -> None:
    wide = scale_recipe(chai_graph, 10, target_pan_diameter_cm=28)  # base saucepan is 14 cm
    plain = scale_recipe(chai_graph, 10)
    factor = (14 / 28) ** 0.8
    assert step(wide, "s2").duration.expected_s == round(90 * 5**0.4 * factor)
    assert step(wide, "s2").duration.expected_s < step(plain, "s2").duration.expected_s
    assert step(wide, "s3").duration.expected_s == step(plain, "s3").duration.expected_s


def test_portion_and_timing_checks_follow_their_ingredient_and_step(chai_graph: RecipeGraph) -> None:
    report = scale_recipe(chai_graph, 10)
    s2_check = step(report, "s2").checks[0]
    assert s2_check.target == {"ingredient": "water", "ml": pytest.approx(1200.0)}
    assert ingredient(report, "water").quantity.ml == pytest.approx(1200.0)
    sugar_check = step(report, "s3").checks[0]
    assert sugar_check.target["g"] == pytest.approx(ingredient(report, "sugar").quantity.g)
    color_check = step(report, "s3").checks[1]
    assert color_check.target == {"color_ref_lab": [32.0, 18.0, 30.0]}
    timing = step(report, "s4").checks[2]
    assert timing.target["expected_s"] == step(report, "s4").duration.expected_s
    assert step(report, "s4").checks[0].target["ml"] == pytest.approx(ingredient(report, "milk").quantity.ml)


def test_pressure_cooker_whistles_increase_with_batch_size(chai_example: dict[str, Any]) -> None:
    doc = copy.deepcopy(chai_example)
    doc["steps"][1]["techniques"] = ["pressure_cook"]
    doc["steps"][1]["instruction"] = "Pressure cook for 3 whistles."
    doc["steps"][1]["done_when"] = {"audio": ["3 seeti"], "visual": ["steam stops"], "time_s": 90}
    graph = RecipeGraph.model_validate(doc)

    big = scale_recipe(graph, 8)  # ratio 4 -> round(0.4 * 2) = 1 extra whistle
    s2 = step(big, "s2")
    assert "4 whistles" in s2.instruction and s2.done_when.audio == ["4 seeti"]
    assert s2.duration.expected_s == 90  # pressure-cook time itself does not scale
    assert any("whistle" in w for w in big.warnings)

    huge = scale_recipe(graph, 32)  # ratio 16 -> round(0.4 * 4) = 2
    assert "5 whistles" in step(huge, "s2").instruction
    assert "3 whistles" in step(scale_recipe(graph, 3), "s2").instruction  # ratio 1.5 -> +0
    assert "3 whistles" in step(scale_recipe(graph, 1), "s2").instruction  # never fewer on scale-down


# ───────────────────────────── display & utensils ─────────────────────────────


def test_display_uses_kitchen_fractions(chai_graph: RecipeGraph) -> None:
    report = scale_recipe(chai_graph, 1)
    assert ingredient(report, "sugar").quantity.display == "¾ tsp"
    assert note(report, "sugar").original_display == "1½ tsp"
    assert note(report, "sugar").scaled_display == "¾ tsp"
    assert ingredient(report, "milk").quantity.display == "120 ml"
    assert ingredient(report, "water").quantity.display == "½ cup"
    assert note(report, "sugar").utensil_display is None


def test_display_prefers_the_cooks_own_utensils(chai_graph: RecipeGraph) -> None:
    report = scale_recipe(chai_graph, 1, user_utensils=UTENSILS)
    assert note(report, "water").utensil_display == "¾ of your blue katori"
    assert ingredient(report, "water").quantity.display == "¾ of your blue katori"
    assert note(report, "water").scaled_display == "½ cup"
    # a pinch-sized spoon quantity does not fit any vessel, so the normal rendering stays
    assert ingredient(report, "sugar").quantity.display == "¾ tsp"


# ───────────────────────────── rounding ─────────────────────────────


@pytest.mark.parametrize(
    ("value", "unit", "expected"),
    [
        (1.3748, "tsp", (1.5, "1½ tsp")),
        (0.3, "tsp", (0.25, "¼ tsp")),
        (0.1, "tsp", (0.125, "⅛ tsp")),
        (0.7, "tsp", (0.75, "¾ tsp")),
        (0.04, "tsp", (0.0625, "a pinch")),
        (2.2, "tsp", (2.0, "2 tsp")),
        (7.3, "tsp", (7.0, "7 tsp")),
        (0.6, "tbsp", (0.5, "½ tbsp")),
        (1.8, "tbsp", (2.0, "2 tbsp")),
        (2.6, "chammach", (2.5, "2½ chammach")),
        (1.3748, "cup", (pytest.approx(4 / 3), "1⅓ cups")),
        (1.0, "cup", (1.0, "1 cup")),
        (2.0, "cup", (2.0, "2 cups")),
        (0.6, "katori", (pytest.approx(2 / 3), "⅔ katori")),
        (0.15, "cup", (0.125, "⅛ cup")),
        (0.8, "katori", (0.75, "¾ katori")),
        (1.5, "glass", (1.5, "1½ glass")),
        (5.2, "katori", (5.0, "5 katori")),
        (12.4, "katori", (12.0, "12 katori")),
        (0.34, "g", (0.3, "0.3 g")),
        (7.6, "g", (8.0, "8 g")),
        (19.4, "g", (19.0, "19 g")),
        (37.0, "g", (35.0, "35 g")),
        (123.0, "g", (120.0, "120 g")),
        (1234.0, "g", (1230.0, "1230 g")),
        (47.0, "ml", (45.0, "45 ml")),
        (0.5, "kg", (0.5, "0.5 kg")),
        (1.13, "kg", (1.25, "1.25 kg")),
        (2.33, "piece", (2.5, "2–3 pieces")),
        (2.1, "piece", (2.0, "2 pieces")),
        (2.9, "piece", (3.0, "3 pieces")),
        (1.0, "piece", (1.0, "1 piece")),
        (0.4, "piece", (0.5, "½ piece")),
        (2.5, "inch", (2.5, "2–3 inches")),
        (1.0, "inch", (1.0, "1 inch")),
        (2.6, "seeti", (3.0, "3 seeti")),
        (0.3, "chutki", (1.0, "1 chutki")),
        (2.4, "chutki", (2.0, "2 chutki")),
        (1.4, "mutthi", (1.5, "1½ mutthi")),
        (0.1, "mutthi", (0.5, "½ mutthi")),
        (3.0, "minute", (3.0, "3 min")),
        (2.2, "bogus", (2.2, "2.2 bogus")),
    ],
)
def test_round_kitchen_qty(value: float, unit: str, expected: tuple[float, str]) -> None:
    assert round_kitchen_qty(value, unit) == expected


def test_round_kitchen_qty_edge_cases() -> None:
    assert round_kitchen_qty(0, "tsp") == (0.0, "0 tsp")
    assert round_kitchen_qty(-1, "g") == (0.0, "0 g")
    assert round_kitchen_qty(3, "to_taste") == (3, "to taste")


def test_rounding_is_idempotent() -> None:
    for unit in ("tsp", "tbsp", "cup", "katori", "g", "ml", "piece"):
        for raw in (0.07, 0.3, 0.9, 1.37, 2.6, 5.4, 23.0, 140.0):
            once = round_kitchen_qty(raw, unit)
            assert round_kitchen_qty(once[0], unit) == once, (raw, unit)


@pytest.mark.parametrize(
    ("value", "unit", "expected"),
    [
        (7.3, "tsp", (7.0, "tsp", "7 tsp")),  # below the promotion threshold: unchanged
        (1.8, "tbsp", (2.0, "tbsp", "2 tbsp")),
        (20, "tbsp", (1.25, "cup", "1¼ cups")),  # "a large amount of tablespoons = a cup"
        (40, "tbsp", (2.5, "cup", "2½ cups")),
        (90, "tsp", (2.0, "cup", "2 cups")),  # chains tsp -> tbsp -> cup
        (13, "tsp", (4.5, "tbsp", "4½ tbsp")),
    ],
)
def test_promote_spoon_unit(value: float, unit: str, expected: tuple[float, str, str]) -> None:
    assert promote_spoon_unit(value, unit) == expected


def test_promote_spoon_unit_leaves_round_kitchen_qty_untouched() -> None:
    # round_kitchen_qty's own contract (same unit in, same unit out) must not change: a big
    # tbsp count stays in tbsp there, promotion is only reachable through the new function.
    assert round_kitchen_qty(40, "tbsp") == (40.0, "40 tbsp")


# ───────────────────────────── utensil rendering ─────────────────────────────


@pytest.mark.parametrize(
    ("ml", "preferred", "expected"),
    [
        (112, None, "¾ of your blue katori"),
        (75, None, "½ of your blue katori"),
        (150, None, "1 of your blue katori"),
        (240, None, "1 of your steel glass"),
        (300, None, "1¼ of your steel glass"),
        (112, "glass", "½ of your steel glass"),
        (112, "bowl", "¾ of your blue katori"),  # preferred class absent -> best overall
        (40, "glass", "¼ of your blue katori"),  # preferred class would be under 20% full
        (100, None, "⅔ of your blue katori"),
    ],
)
def test_render_in_utensils(ml: float, preferred: str | None, expected: str) -> None:
    assert render_in_utensils(ml, UTENSILS, preferred_class=preferred) == expected


def test_render_in_utensils_none_cases() -> None:
    assert render_in_utensils(10, UTENSILS) is None  # under 20% of every vessel
    assert render_in_utensils(2000, UTENSILS) is None  # over 125% of every vessel
    assert render_in_utensils(100, []) is None
    assert render_in_utensils(0, UTENSILS) is None
    assert render_in_utensils(100, [UserUtensil(utensil_class="x", label="x", capacity_ml=0)]) is None


def test_render_uses_class_when_label_missing() -> None:
    bowl = UserUtensil(utensil_class="bowl", label="", capacity_ml=200)
    assert render_in_utensils(100, [bowl]) == "½ of your bowl"
