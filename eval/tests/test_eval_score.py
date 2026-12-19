from __future__ import annotations

import pytest

from andaaz_eval.labels import parse_label
from andaaz_eval.run_fixtures import aggregate, load_fixtures, run_all, witness_configs
from andaaz_eval.score import score_graph, word_error_rate


@pytest.fixture(scope="module")
def report() -> dict:
    return run_all(load_fixtures())


@pytest.fixture(scope="module")
def chai_graph():
    from andaaz_catalog import CatalogStore
    from andaaz_eval.run_fixtures import offline_settings
    from andaaz_orchestrator.orchestrator import build_recipe_graph

    fx = next(f for f in load_fixtures() if f.id == "chai_hinglish")
    return build_recipe_graph(
        fx.data["witnesses"],
        catalog=CatalogStore(),
        settings=offline_settings(),
        dish_hint=fx.data["dish_hint"],
        servings_hint=fx.data["servings_hint"],
        languages=fx.data["languages"],
        offline=True,
    )


def _label(ingredients: list[dict], dish: str | None = "masala_chai"):
    return parse_label({"dish_id": dish, "ingredients": ingredients}, "t")


def test_every_fixture_matches_its_label_with_all_witnesses(report) -> None:
    agg = report["aggregate"]["all"]
    assert agg["n"] == 5
    assert agg["dish_acc"] == 1.0 and agg["recall"] == 1.0 and agg["essential_recall"] == 1.0
    assert agg["amount_acc"] >= 0.9 and agg["question_recall"] == 1.0


def test_ablation_shows_speech_carries_the_recipe(report) -> None:
    agg = report["aggregate"]
    assert agg["minus_w6_transcribe"]["recall"] < agg["all"]["recall"] - 0.3
    assert agg["only_w6_transcribe"]["recall"] > agg["only_w7_geometry"]["recall"]


def test_witness_configs() -> None:
    assert witness_configs(["w6"]) == {"all": ["w6"]}
    configs = witness_configs(["b", "a"])
    assert (
        configs["all"] == ["a", "b"] and configs["only_a"] == ["a"] and configs["minus_a"] == ["b"]
    )


def test_amount_ranges_nominal_and_to_taste(chai_graph) -> None:
    water_ml = next(i for i in chai_graph.ingredients if i.catalog_ref == "water").quantity.ml
    label = _label(
        [
            {"catalog_ref": "water", "name": "Water", "range_ml": [water_ml - 1, water_ml + 1]},
            {"catalog_ref": "milk", "name": "Milk", "ml": 1000},  # nominal +-25%: way off
            {"catalog_ref": "ginger", "name": "Ginger", "to_taste": True},
            {"catalog_ref": "saffron", "name": "Saffron", "g": 0.1},  # not in the graph
            {"catalog_ref": "cardamom", "name": "Cardamom", "amount_stated": False},
        ]
    )
    score = score_graph(chai_graph, label)
    by = {r.label: r for r in score.ingredients}
    assert by["water"].amount_ok is True and by["water"].unit == "ml"
    assert by["milk"].amount_ok is False and by["milk"].expected == (750.0, 1250.0)
    assert by["ginger"].amount_ok is (
        next(i for i in chai_graph.ingredients if i.catalog_ref == "ginger").quantity.to_taste
    )
    assert by["saffron"].matched is None and not by["saffron"].amount_scored
    assert not by["cardamom"].amount_scored
    assert score.n_matched == 4 and score.recall == pytest.approx(0.8)
    assert score.dish_ok


def test_unknown_ingredients_match_by_name_and_questions_count(chai_graph) -> None:
    label = _label(
        [
            {"catalog_ref": None, "name": "sugar"},  # null ref falls back to a fuzzy name match
            {"catalog_ref": "sugar", "name": "Sugar", "ambiguous_unit": True},
        ],
        dish=None,
    )
    score = score_graph(chai_graph, label)
    assert score.ingredients[0].matched == "sugar"
    assert score.ingredients[1].matched is None  # each graph ingredient is used once
    assert score.n_questions_expected == 1 and score.n_questions_asked == 0
    assert not score.dish_ok


def test_question_on_ambiguous_chammach_is_counted(chai_graph) -> None:
    score = score_graph(
        chai_graph, _label([{"catalog_ref": "sugar", "name": "Sugar", "ambiguous_unit": True}])
    )
    assert score.question_recall == 1.0


def test_wer_and_empty_aggregate() -> None:
    assert word_error_rate("ek cup paani", "ek cup paani") == 0.0
    assert word_error_rate("ek cup paani", "ek kap paani") == pytest.approx(1 / 3)
    assert aggregate([])["recall"] is None
