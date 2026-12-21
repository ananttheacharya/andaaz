"""Pass 3 verifier invariants and Pass 4 clarify (J7) behaviour."""

from __future__ import annotations

import pytest
from andaaz_orchestrator_helpers import FakeBedrock, StubRouter, offline_settings

from andaaz_common.models import (
    Check,
    Edge,
    Evidence,
    Ingredient,
    Meta,
    OpenQuestion,
    Prep,
    Quantity,
    RecipeGraph,
    Source,
    Step,
    StepInput,
    validate_recipe_graph,
)
from andaaz_orchestrator.clarify import apply_answers, classify_answer_text
from andaaz_orchestrator.orchestrator import build_recipe_graph
from andaaz_orchestrator.verifier import verify_recipe_graph


def make_graph(**overrides) -> RecipeGraph:
    ingredients = [
        Ingredient(id="salt", catalog_ref="salt", name="Salt",
                   quantity=Quantity(value=1, unit="tsp", ml=5, g=6, range=[4, 6], range_unit="ml",
                                     confidence=0.8, method="speech"),
                   evidence=[Evidence(witness="w6_transcribe", t=12.0)]),
        Ingredient(id="sugar", catalog_ref="sugar", name="Sugar",
                   quantity=Quantity(value=2, unit="chammach", ml=20, g=17, confidence=0.5, method="speech"),
                   evidence=[Evidence(witness="w6_transcribe", t=30.0)]),
        Ingredient(id="ghee", catalog_ref="ghee", name="Ghee",
                   quantity=Quantity(value=1, unit="tbsp", ml=15, g=13.7, confidence=0.8, method="speech")),
    ]
    steps = [
        Step(id="s1", index=0, kind="cook", instruction="Heat ghee.", inputs=[StepInput(ref="ghee")],
             t={"start": 0, "end": 10}),
        Step(id="s2", index=1, kind="cook", instruction="Add salt.", inputs=[StepInput(ref="salt")],
             t={"start": 10, "end": 20}),
        Step(id="s3", index=2, kind="cook", instruction="Add sugar.", inputs=[StepInput(ref="sugar")],
             t={"start": 20, "end": 40}),
    ]
    graph = RecipeGraph(
        meta=Meta(id="r_test", title="Test", languages=["hi-IN"], servings_base=2, status="draft",
                  source=Source(type="recording", modality="video", capture_id="c_test")),
        ingredients=ingredients,
        steps=steps,
        edges=[Edge(**{"from": "s1", "to": "s2", "kind": "sequence"}),
               Edge(**{"from": "s2", "to": "s3", "kind": "sequence"})],
        open_questions=[OpenQuestion(id="q_sugar", question="Teaspoon or tablespoon?",
                                     field_path="/ingredients/1/quantity", t=30.0, priority=2, status="open")],
    )
    for key, value in overrides.items():
        setattr(graph, key, value)
    return graph


def codes(result) -> set[str]:
    return {v.code for v in result.violations}


# ───────────────────────────── verifier ─────────────────────────────


def test_clean_graph_passes_untouched(catalog):
    graph = make_graph()
    result = verify_recipe_graph(graph, catalog=catalog, offline=True)
    assert result.passed and validate_recipe_graph(result.graph) == []
    assert result.graph.meta.status == "needs_answers"
    assert graph.meta.status == "draft", "the caller's graph is never mutated"


def test_cycle_is_broken_at_the_back_edge(catalog):
    graph = make_graph()
    graph.edges.append(Edge(**{"from": "s3", "to": "s1", "kind": "waits_for"}))
    result = verify_recipe_graph(graph, catalog=catalog, offline=True)
    assert "cycle" in codes(result)
    assert all(not (e.from_ == "s3" and e.to == "s1") for e in result.graph.edges)
    assert len(result.graph.edges) == 2 and result.passed
    assert len(graph.edges) == 3


def test_dangling_references_are_removed(catalog):
    graph = make_graph()
    graph.steps[1].inputs.append(StepInput(ref="ghost_ingredient"))
    graph.steps[1].equipment = ["no_such_pan"]
    graph.edges.append(Edge(**{"from": "s2", "to": "s_missing", "kind": "sequence"}))
    result = verify_recipe_graph(graph, catalog=catalog, offline=True)
    assert "dangling_ref" in codes(result) and "dangling_edge" in codes(result)
    s2 = result.graph.steps[1]
    assert [i.ref for i in s2.inputs] == ["salt"] and s2.equipment is None
    assert result.passed and validate_recipe_graph(result.graph) == []


def test_200g_salt_unit_slip_is_caught(catalog):
    graph = make_graph()
    graph.ingredients[0].quantity = Quantity(value=2, unit="g", g=200, confidence=0.9, method="speech")
    result = verify_recipe_graph(graph, catalog=catalog, offline=True)
    assert "sanity_bound" in codes(result) and not result.passed
    salt = result.graph.ingredients[0]
    assert salt.quantity.confidence <= 0.3
    q = [q for q in result.graph.open_questions if q.field_path == "/ingredients/0/quantity"]
    assert q and q[0].priority == 1
    assert result.graph.open_questions[0].field_path == "/ingredients/0/quantity", "priority 1 sorts first"


def test_normal_salt_is_not_flagged(catalog):
    result = verify_recipe_graph(make_graph(), catalog=catalog, offline=True)
    assert "sanity_bound" not in codes(result)


def test_nyquist_hallucination_is_stripped(catalog):
    graph = make_graph()
    graph.ingredients[0].prep = Prep(size_mm=0.35, size_range_mm=[0.2, 0.5], coarseness="fine", nyquist_limited=True)
    graph.steps[1].checks = [Check(id="s2_salt_cut_size", kind="cut_size",
                                   target={"ingredient": "salt", "median_mm": 0.35}, severity="nudge")]
    result = verify_recipe_graph(graph, catalog=catalog, offline=True)
    prep = result.graph.ingredients[0].prep
    assert prep.size_mm is None and prep.size_range_mm is None and prep.nyquist_limited is True
    assert "nyquist_hallucination" in codes(result)
    assert not result.graph.steps[1].checks


def test_more_than_five_questions_capped_by_priority(catalog):
    graph = make_graph()
    priorities = [5, 4, 3, 2, 1, 5, 3, 2]
    graph.open_questions = [OpenQuestion(id=f"q{i}", question=f"Q{i}?", priority=p, t=float(i), status="open")
                            for i, p in enumerate(priorities)]
    result = verify_recipe_graph(graph, catalog=catalog, offline=True, max_questions=5)
    kept = result.graph.open_questions
    assert len(kept) == 5
    assert [q.priority for q in kept] == [1, 2, 2, 3, 3]
    assert [q.id for q in kept[:3]] == ["q4", "q3", "q7"]


def test_fraction_overflow_is_normalized_and_orphans_attached(catalog):
    graph = make_graph()
    graph.steps[2].inputs.append(StepInput(ref="ghee", amount_fraction=1.0))
    graph.steps[1].inputs = []  # salt becomes an orphan
    result = verify_recipe_graph(graph, catalog=catalog, offline=True)
    ghee = [i.amount_fraction for s in result.graph.steps for i in s.inputs or [] if i.ref == "ghee"]
    assert sum(ghee) == pytest.approx(1.0, abs=0.01)
    salt_steps = [s.id for s in result.graph.steps for i in s.inputs or [] if i.ref == "salt"]
    assert salt_steps == ["s2"], "orphan attached to the step its evidence time falls in"
    assert {"amount_fraction", "orphan_ingredient"} <= codes(result)


def test_index_and_time_range_repairs(catalog):
    graph = make_graph()
    graph.steps[0].index, graph.steps[2].index = 2, 0
    graph.steps[1].t.start, graph.steps[1].t.end = 20, 10
    result = verify_recipe_graph(graph, catalog=catalog, offline=True)
    assert [s.index for s in result.graph.steps] == [0, 1, 2]
    assert [s.id for s in result.graph.steps] == ["s3", "s2", "s1"]
    assert result.graph.steps[1].t.start <= result.graph.steps[1].t.end


def test_online_falsification_adds_questions_via_nova_pro(catalog, settings):
    fake = FakeBedrock(settings, invoke_data={
        "fixes": [{"op": "lower_confidence", "ingredient_id": "ghee", "reason": "never shown on camera"}],
        "new_questions": [{"question": "Was ghee really added at the start?", "field_path": "/ingredients/2/quantity",
                           "priority": 2}],
    })
    result = verify_recipe_graph(make_graph(), catalog=catalog, bedrock=fake, settings=settings)
    call = next(c for c in fake.calls if c["purpose"] == "verifier_falsify")
    assert call["model_id"] == settings.model_nova_pro and call["reasoning_effort"] == "high"
    assert fake.ledger.astra_call_count() == 0
    assert any("ghee" in f for f in result.fixes)
    assert any(q.field_path == "/ingredients/2/quantity" for q in result.graph.open_questions)
    assert validate_recipe_graph(result.graph) == []


def test_nova_text_only_skips_the_falsify_pass(catalog):
    # Confirmed live, 2026-12-20: with no reasoningConfig/maxTokens fix yet, the falsify pass's
    # reasoning_effort="high" call failed outright every time in text-only mode (4 calls, all
    # failing) -- and it is a Bedrock call text-only mode exists to avoid even once that is fixed.
    settings = offline_settings(nova_text_only=True)
    fake = FakeBedrock(settings)
    result = verify_recipe_graph(make_graph(), catalog=catalog, bedrock=fake, settings=settings)
    assert not any(c["purpose"] == "verifier_falsify" for c in fake.calls)
    assert validate_recipe_graph(result.graph) == []


# ───────────────────────────── clarify ─────────────────────────────


@pytest.mark.parametrize(("text", "kind"), [
    ("haan, sahi hai", "confirm"),
    ("dedh chammach, zyada nahi", "correct_value"),
    ("pata nahi", "unsure"),
    ("step 3 pehle, phir step 2", "correct_order"),
    ("nahi, do chammach", "correct_value"),
])
def test_deterministic_answer_classifier(text, kind, catalog):
    from andaaz_orchestrator.speech_extractor import augmented_units, quantity_parser

    assert classify_answer_text(text, quantity_parser(augmented_units(catalog)).parse(text)) == kind


def test_clarify_confirm_upgrades_to_author_without_llm(catalog, settings):
    fake, router = FakeBedrock(settings), StubRouter(answer_kind="confirm")
    result = apply_answers(make_graph(), [{"question_id": "q_sugar", "text": "haan bilkul"}], catalog=catalog,
                           router=router, bedrock=fake)
    sugar = result.graph.ingredients[1]
    assert sugar.quantity.method == "author" and sugar.quantity.confidence == pytest.approx(0.98)
    assert sugar.quantity.value == 2 and sugar.quantity.unit == "chammach"
    assert result.graph.open_questions[0].status == "answered"
    assert fake.calls == [] and router.points() == ["J7"]
    assert result.status == "verified_by_author"


def test_clarify_correct_value_dedh_chammach(catalog, settings):
    fake, router = FakeBedrock(settings), StubRouter(answer_kind="correct_value")
    result = apply_answers(make_graph(), [{"question_id": "q_sugar", "text": "dedh chammach, zyada nahi"}],
                           catalog=catalog, router=router, bedrock=fake)
    q = result.graph.ingredients[1].quantity
    assert (q.value, q.unit, q.method) == (1.5, "chammach", "author")
    assert q.ml == pytest.approx(15) and q.g == pytest.approx(15 * 0.85, rel=0.02)
    assert q.confidence == pytest.approx(0.98)
    assert any(e.witness == "author" and e.quote == "dedh chammach, zyada nahi"
               for e in result.graph.ingredients[1].evidence)
    assert fake.calls == [], "a parseable answer never needs Nova"
    assert result.applied[0]["kind"] == "correct_value"
    assert validate_recipe_graph(result.graph) == []


def test_clarify_unsure_keeps_estimate_without_llm(catalog, settings):
    fake, router = FakeBedrock(settings), StubRouter(answer_kind="unsure")
    graph = make_graph()
    result = apply_answers(graph, [{"question_id": "q_sugar", "text": "pata nahi yaad nahi"}], catalog=catalog,
                           router=router, bedrock=fake)
    assert result.graph.open_questions[0].status == "dismissed"
    assert result.graph.ingredients[1].quantity == graph.ingredients[1].quantity
    assert fake.calls == []


def test_clarify_correct_order_moves_steps(catalog, settings):
    graph = make_graph()
    graph.open_questions.append(OpenQuestion(id="q_order", question="Was the order right?", priority=3,
                                             status="open"))
    router = StubRouter(answer_kind="correct_order")
    result = apply_answers(graph, [{"question_id": "q_order", "text": "step 3 pehle, phir step 2"}],
                           catalog=catalog, router=router, offline=True)
    assert [s.id for s in result.graph.steps] == ["s1", "s3", "s2"]
    assert [s.index for s in result.graph.steps] == [0, 1, 2]
    pairs = {(e.from_, e.to) for e in result.graph.edges}
    assert pairs == {("s1", "s3"), ("s3", "s2")}
    assert validate_recipe_graph(result.graph) == []


def test_clarify_without_router_uses_deterministic_classifier(catalog):
    result = apply_answers(make_graph(), [{"question_id": "q_sugar", "text": "do chhote chammach"}],
                           catalog=catalog, offline=True)
    q = result.graph.ingredients[1].quantity
    assert q.method == "author" and q.unit == "tsp" and q.value == 2
    assert result.applied[0]["provider"] == "deterministic"


def test_clarify_unknown_question_is_skipped(catalog):
    result = apply_answers(make_graph(), [{"question_id": "nope", "text": "haan"}], catalog=catalog, offline=True)
    assert result.skipped and not result.applied
    assert result.status == "needs_answers"


def test_clarify_keeps_an_answer_no_rule_can_read(catalog, settings):
    router = StubRouter(answer_kind="correct_value")
    result = apply_answers(make_graph(), [{"question_id": "q_sugar", "text": "jaisa pichli baar kiya tha"}],
                           catalog=catalog, router=router, offline=True)
    q = result.graph.open_questions[0]
    assert q.status == "answered" and q.answer == "jaisa pichli baar kiya tha", "her words are never dropped"
    assert result.skipped and not result.applied
    assert result.graph.ingredients[1].quantity == make_graph().ingredients[1].quantity


def test_clarify_on_a_real_fixture_graph(catalog, settings, fixtures):
    fx = fixtures["chai_hinglish"]
    graph = build_recipe_graph(fx["witnesses"], catalog=catalog, settings=settings, dish_hint=fx["dish_hint"],
                               servings_hint=fx["servings_hint"], languages=fx["languages"], offline=True)
    answers = [{"question_id": q.id, "text": "chhota chammach" if "chammach" in q.question else "haan"}
               for q in graph.open_questions]
    result = apply_answers(graph, answers, catalog=catalog, offline=True)
    assert result.status == "verified_by_author"
    sugar = next(i for i in result.graph.ingredients if i.catalog_ref == "sugar")
    assert sugar.quantity.method == "author" and sugar.quantity.unit == "tsp"
    assert validate_recipe_graph(result.graph) == []


def test_self_consistency_flags_large_disagreements(catalog, settings):
    # One scripted reply serves both passes: falsify reads fixes/new_questions, extraction reads ingredients.
    fake = FakeBedrock(settings, invoke_data={"fixes": [], "new_questions": [],
                                              "ingredients": [{"name": "Sugar", "catalog_ref": "sugar", "g": 40},
                                                              {"name": "Salt", "catalog_ref": "salt", "g": 6.2}]})
    result = verify_recipe_graph(make_graph(), catalog=catalog, bedrock=fake, settings=settings,
                                 run_self_consistency=True)
    assert len(result.self_consistency_diffs) == 1 and result.self_consistency_diffs[0].startswith("sugar.g")
    extraction = next(c for c in fake.calls if c["purpose"] == "verifier_self_consistency")
    assert extraction["model_id"] == settings.model_nova_lite
    assert any(q.field_path == "/ingredients/1/quantity" for q in result.graph.open_questions)
    assert validate_recipe_graph(result.graph) == []


@pytest.mark.parametrize("text,changed", [
    ("sugar ke baad salt dalo", True),       # Hindi: X ke baad Y = X first
    ("cheeni ke baad namak dalo", True),
    ("namak ke baad cheeni dalo", False),    # already the spoken order
    ("sugar nantar salt", True),             # Marathi: X nantar Y = X first
    ("step 3 ke baad step 2", True),
    ("step 2 ke baad step 3", False),
    ("salt after sugar", True),              # English: X after Y = Y first
    ("sugar after salt", False),
    ("after sugar, add salt", True),         # English, "after" leading: X first
])
def test_spoken_order_is_kept(catalog, text, changed):
    from andaaz_orchestrator.clarify import _apply_order

    g = make_graph()
    assert _apply_order(g, text, catalog, {}) is changed
    assert [s.id for s in g.steps] == (["s1", "s3", "s2"] if changed else ["s1", "s2", "s3"])
