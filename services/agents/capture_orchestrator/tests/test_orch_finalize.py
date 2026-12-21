"""Nova finalize: the checked rebuild of a recipe from transcript + draft + mom's answers.

Fixtures are the real plain-paratha capture from 20 Dec 2026 (rule-built graph + Saaras transcript),
the one where the rules doubled the flour (480 ml for "one cup"), tripled the oil, listed "parathas",
"thicker than" and "try" as ingredients and collapsed the method into four "Add ..." steps.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from andaaz_orchestrator_helpers import FakeBedrock

from andaaz_common.models import RecipeGraph, validate_recipe_graph
from andaaz_orchestrator.finalize import (
    FINAL_SCHEMA,
    PROVENANCE_NAME,
    finalize_recipe,
    needs_finalize,
    segments_from_envelope,
    transcript_segments,
)
from andaaz_orchestrator.orchestrator import input_amount, short_name

DATA = Path(__file__).parent / "fixtures"


@pytest.fixture()
def segments() -> list[dict[str, Any]]:
    return json.loads((DATA / "paratha_transcript.json").read_text("utf-8"))


@pytest.fixture()
def answered() -> RecipeGraph:
    """The rule-built paratha with all three of mom's questions answered."""
    graph = RecipeGraph.model_validate_json((DATA / "paratha_rules_graph.json").read_text("utf-8"))
    for q in graph.open_questions or []:
        if q.status == "open":
            q.status = "answered"
            q.answer = {"q_ajwain": "it is optional, half a teaspoon if you add it",
                        "q_water": "about half a cup, add slowly"}[q.id]
    return graph


def good_reply() -> dict[str, Any]:
    """What a good Nova reply for this capture looks like."""
    return {
        "title": "Plain triangle paratha",
        "ingredients": [
            {"id": "wheat_flour", "name": "Wheat flour", "amount": 1, "unit": "cup", "to_taste": False,
             "optional": False, "quote": "one cup of wheat flour"},
            {"id": "salt", "name": "Salt", "amount": None, "unit": None, "to_taste": True, "optional": False,
             "quote": "some salt"},
            {"id": "oil", "name": "Oil", "amount": 2, "unit": "tablespoon", "to_taste": False, "optional": False,
             "quote": "two tablespoons of oil"},
            {"id": "water", "name": "Water", "amount": 0.5, "unit": "cup", "to_taste": False, "optional": False,
             "quote": "about half a cup, add slowly"},
            {"id": "cumin", "name": "Cumin seeds", "amount": 1, "unit": "teaspoon", "to_taste": False,
             "optional": True, "quote": "a teaspoon of jeera"},
            {"id": "ajwain", "name": "Ajwain", "amount": 0.5, "unit": "teaspoon", "to_taste": False,
             "optional": True, "quote": "half a teaspoon if you add it"},
        ],
        "steps": [
            {"kind": "prep", "title": "Mix the dry dough", "instruction": "In a bowl, add {wheat_flour}, {salt} and {oil}. Mix.",
             "uses": [{"id": "wheat_flour", "share": 1}, {"id": "salt", "share": 1}, {"id": "oil", "share": 0.5}],
             "start_s": 15.4, "end_s": 32.3, "duration_s": None, "heat": None, "done_when": None,
             "quote": "Into this I'm going to add some salt and two tablespoons of oil.", "tip": None},
            {"kind": "prep", "title": "Knead", "instruction": "Add {water} little by little and knead a soft dough.",
             "uses": [{"id": "water", "share": 1}], "start_s": 32.4, "end_s": 57.8, "duration_s": None,
             "heat": None, "done_when": "The dough is ready", "quote": "Knead the dough nicely while mixing only.",
             "tip": None},
            {"kind": "rest", "title": "Rest", "instruction": "Cover and rest the dough.", "uses": [],
             "start_s": 57.8, "end_s": 64.3, "duration_s": 600, "heat": None, "done_when": None,
             "quote": "leave it for 10 minutes to rest", "tip": None},
            {"kind": "prep", "title": "Roll and fold",
             "instruction": "Make a ball, dust with a little dry flour, roll a small round, brush a little oil, "
                            "fold in half twice into a triangle and roll again.",
             "uses": [{"id": "wheat_flour", "share": 0}, {"id": "oil", "share": 0.25}],
             "start_s": 70.7, "end_s": 142.9, "duration_s": None, "heat": None, "done_when": None,
             "quote": "fold it into half", "tip": "Parathas are about 2 mm thick, a bit thicker than rotis."},
            {"kind": "cook", "title": "Roast", "instruction": "Roast on a hot pan, about 20 seconds a side, oiling each side.",
             "uses": [{"id": "oil", "share": 0.25}], "start_s": 142.9, "end_s": 194.5, "duration_s": 40,
             "heat": "medium", "done_when": "nice brown spots", "quote": "cook it till you get nice brown spots",
             "tip": None},
            {"kind": "serve", "title": "Serve", "instruction": "Serve with curry, dal, curd or raita.", "uses": [],
             "start_s": 222.9, "end_s": 234.0, "duration_s": None, "heat": None, "done_when": None,
             "quote": None, "tip": None},
        ],
        "dropped": [{"id": "parathas", "reason": "the dish"}, {"id": "thicker_than", "reason": "not food"},
                    {"id": "try", "reason": "not food"}, {"id": "curd", "reason": "served alongside"}],
    }


def run(graph: RecipeGraph, segments, catalog, settings, reply: dict[str, Any] | None):
    fake = FakeBedrock(settings, synthesis=reply)
    return finalize_recipe(graph, segments, catalog=catalog, bedrock=fake), fake  # type: ignore[arg-type]


# ───────────────────────────── transcript ─────────────────────────────


def test_transcript_segments_split_at_sentences_and_pauses():
    words = [{"word": w, "start": s, "end": s + 0.3} for w, s in
             [("Take", 0), ("flour.", 0.4), ("Add", 1.0), ("salt", 1.4), ("now", 5.0), ("knead", 5.4)]]
    assert transcript_segments(words) == [
        {"t": 0.0, "t_end": 0.7, "text": "Take flour."},
        {"t": 1.0, "t_end": 1.7, "text": "Add salt"},
        {"t": 5.0, "t_end": 5.7, "text": "now knead"},
    ]
    envelope = {"items": [{"t": 2.0, "t_end": 2.2, "kind": "word", "data": {"word": "b."}},
                          {"t": 1.0, "t_end": 1.2, "kind": "word", "data": {"word": "a"}},
                          {"t": 1.5, "kind": "scene", "data": {}}]}
    assert [s["text"] for s in segments_from_envelope(envelope)] == ["a b."]


def test_fixture_transcript_has_the_whole_method(segments):
    text = " ".join(s["text"] for s in segments)
    for said in ("one cup of wheat flour", "two tablespoons of oil", "10 minutes to rest", "fold it into half"):
        assert said in text


# ───────────────────────────── a good reply ─────────────────────────────


def test_good_reply_rebuilds_the_recipe(answered, segments, catalog, settings):
    assert needs_finalize(answered)
    result, fake = run(answered, segments, catalog, settings, good_reply())
    assert result.status == "applied", result.reason
    g = result.graph
    assert validate_recipe_graph(g) == []
    ing = {i.id: i for i in g.ingredients}
    # Mom's amounts, said once.
    assert ing["wheat_flour"].quantity.ml == 240 and ing["wheat_flour"].quantity.unit == "cup"
    assert ing["oil"].quantity.ml == 30 and ing["oil"].quantity.value == 2
    # Not ingredients.
    assert not {"parathas", "thicker_than", "try", "curd"} & set(ing)
    # "You could also add ..." is optional.
    assert ing["cumin"].optional and ing["ajwain"].optional and not ing["wheat_flour"].optional
    # Her answer about salt wins over the model.
    before = {i.id: i for i in answered.ingredients}
    assert ing["salt"].quantity == before["salt"].quantity
    # Real method, in order, with timings.
    kinds = [s.kind for s in g.steps]
    assert len(g.steps) == 6 and "rest" in kinds and kinds[-1] == "serve"
    assert g.steps[2].duration is not None and g.steps[2].duration.expected_s == 600
    assert g.steps[4].heat == "medium" and g.steps[4].done_when.visual == ["nice brown spots"]
    assert [e.from_ for e in g.edges] == [s.id for s in g.steps[:-1]]
    # Step text carries the graph's own amounts, so the scaler can rewrite them.
    first = g.steps[0]
    assert "1 cup" in first.instruction and "{" not in first.instruction
    assert "2 tbsp" in first.instruction, "the later \"brush a little oil\" is not a share of the 2 tbsp"
    for step, raw in zip(g.steps, good_reply()["steps"], strict=True):
        for inp in step.inputs or []:
            q = ing[inp.ref].quantity
            if inp.amount_fraction > 0 and f"{{{inp.ref}}}" in raw["instruction"] and (q.ml or q.g):
                assert f"{input_amount(q, inp.amount_fraction)} {short_name(ing[inp.ref].name, inp.ref).lower()}" in step.instruction
    # Oil is split across three uses (0.5 + 0.25 + 0.25 of 2 tbsp).
    oil_shares = [i.amount_fraction for s in g.steps for i in s.inputs or [] if i.ref == "oil"]
    assert sum(oil_shares) == pytest.approx(1.0)
    # Bookkeeping: one call, marked in provenance, never run twice, questions still point at the right ingredient.
    assert [c["purpose"] for c in fake.calls] == ["clarify_finalize"]
    assert fake.calls[0]["json_schema"] is FINAL_SCHEMA
    assert any(w.name == PROVENANCE_NAME for w in g.provenance.witnesses)
    assert not needs_finalize(g)
    for q in g.open_questions:
        idx = int(q.field_path.split("/")[2])
        old_idx = int(next(o for o in answered.open_questions if o.id == q.id).field_path.split("/")[2])
        assert g.ingredients[idx].id == answered.ingredients[old_idx].id
    assert g.meta.title == "Plain triangle paratha" and g.meta.status == "verified_by_author"
    assert answered.ingredients[0].quantity.value == 480, "the caller's graph is untouched"


def test_prompt_carries_transcript_draft_and_answers(answered, segments, catalog, settings):
    _, fake = run(answered, segments, catalog, settings, good_reply())
    prompt = fake.calls[0]["messages"][0]["content"][0]["text"]
    assert "[15.4-18.9] For the dough I've taken one cup of wheat flour." in prompt
    assert "half a cup, add slowly" in prompt and '"ingredient_id": "water"' in prompt
    assert '"fixed_by_mom": true' in prompt  # salt


# ───────────────────────────── replies that must not be trusted ─────────────────────────────


def test_invented_ingredient_and_unbacked_amounts_are_refused(answered, segments, catalog, settings):
    reply = good_reply()
    reply["ingredients"].append({"id": "saffron", "name": "Saffron", "amount": 1, "unit": "pinch", "to_taste": False,
                                 "optional": False, "quote": "a pinch of saffron for colour"})
    reply["ingredients"][0].update(amount=3, quote="one cup of wheat flour")  # says one, claims three
    reply["ingredients"][2].update(amount=5, quote="five tablespoons of ghee")  # not in what she said
    result, _ = run(answered, segments, catalog, settings, reply)
    assert result.status == "applied"
    ing = {i.id: i for i in result.graph.ingredients}
    assert "saffron" not in ing
    before = {i.id: i for i in answered.ingredients}
    assert ing["wheat_flour"].quantity == before["wheat_flour"].quantity
    assert ing["oil"].quantity == before["oil"].quantity
    assert any("saffron" in n.lower() for n in result.notes)


def test_new_name_for_a_draft_ingredient_reuses_it(answered, segments, catalog, settings):
    reply = good_reply()
    reply["ingredients"][0]["id"] = "atta"
    for step in reply["steps"]:
        step["instruction"] = step["instruction"].replace("{wheat_flour}", "{atta}")
        for use in step["uses"]:
            use["id"] = "atta" if use["id"] == "wheat_flour" else use["id"]
    result, _ = run(answered, segments, catalog, settings, reply)
    assert result.status == "applied"
    ing = {i.id: i for i in result.graph.ingredients}
    assert "wheat_flour" in ing and "atta" not in ing
    assert ing["wheat_flour"].evidence, "the draft's evidence travels with it"
    assert "1 cup" in result.graph.steps[0].instruction


def test_ingredient_used_in_no_step_still_reaches_the_pan(answered, segments, catalog, settings):
    reply = good_reply()
    reply["steps"][1]["uses"] = []
    reply["steps"][1]["instruction"] = "Add water little by little and knead a soft dough."
    result, _ = run(answered, segments, catalog, settings, reply)
    assert result.status == "applied"
    assert any(i.ref == "water" for i in result.graph.steps[0].inputs)
    assert "water" in result.graph.steps[0].instruction.lower(), "and the step says so"


def test_amount_in_text_without_a_listed_use_counts_once(answered, segments, catalog, settings):
    reply = good_reply()
    reply["steps"][0]["uses"] = [u for u in reply["steps"][0]["uses"] if u["id"] != "salt"]
    result, _ = run(answered, segments, catalog, settings, reply)
    step = result.graph.steps[0]
    assert [i.ref for i in step.inputs].count("salt") == 1 and step.instruction.lower().count("salt") == 1


def test_mom_answered_ingredient_survives_being_dropped(answered, segments, catalog, settings):
    reply = good_reply()
    reply["ingredients"] = [i for i in reply["ingredients"] if i["id"] != "salt"]
    result, _ = run(answered, segments, catalog, settings, reply)
    assert "salt" in {i.id for i in result.graph.ingredients}


@pytest.mark.parametrize("breakage", ["one_step", "no_ingredients", "drops_everything_known", "empty_text", "not_json"])
def test_untrustworthy_reply_keeps_the_current_recipe(answered, segments, catalog, settings, breakage):
    reply: dict[str, Any] | None = good_reply()
    if breakage == "one_step":
        reply["steps"] = reply["steps"][:1]
    elif breakage == "no_ingredients":
        reply["ingredients"] = []
    elif breakage == "drops_everything_known":
        reply["ingredients"] = reply["ingredients"][3:4]
    elif breakage == "empty_text":
        reply["steps"][1]["instruction"] = "   "
    else:
        reply = None
    snapshot = answered.model_dump()
    result, _ = run(answered, segments, catalog, settings, reply)
    assert result.status == "kept", result
    assert result.graph is answered and answered.model_dump() == snapshot


def test_bedrock_failure_or_throttle_keeps_the_recipe(answered, segments, catalog, settings):
    class Throttled(FakeBedrock):
        def converse(self, **kwargs: Any):
            raise RuntimeError("ThrottlingException: rate exceeded")

    result = finalize_recipe(answered, segments, catalog=catalog, bedrock=Throttled(settings))  # type: ignore[arg-type]
    assert result.status == "kept" and "Throttling" in result.reason
    assert result.graph is answered


def test_nothing_to_do_without_bedrock_or_transcript(answered, segments, catalog, settings):
    assert finalize_recipe(answered, segments, catalog=catalog, bedrock=None).status == "skipped"
    assert finalize_recipe(answered, [], catalog=catalog, bedrock=FakeBedrock(settings)).status == "skipped"  # type: ignore[arg-type]


def test_waits_while_a_question_is_open(answered):
    waiting = copy.deepcopy(answered)
    waiting.open_questions[0].status = "open"
    assert not needs_finalize(waiting)


def test_a_written_recipe_page_has_no_times(answered, segments, catalog, settings):
    result = finalize_recipe(answered, segments, catalog=catalog, bedrock=FakeBedrock(settings, synthesis=good_reply()),  # type: ignore[arg-type]
                             written=True)
    assert result.status == "applied"
    assert all(s.t is None for s in result.graph.steps)
    fake = FakeBedrock(settings, synthesis=good_reply())
    finalize_recipe(answered, segments, catalog=catalog, bedrock=fake, written=True)  # type: ignore[arg-type]
    prompt = fake.calls[0]["messages"][0]["content"][0]["text"]
    assert prompt.startswith("RECIPE PAGE") and "[15.4-18.9]" not in prompt


def test_a_unit_with_no_fixed_size_is_kept_as_written(answered, segments, catalog, settings):
    reply = good_reply()
    reply["ingredients"][2].update(amount=2, unit="packet")  # quote still "two tablespoons of oil": the number matches
    result, _ = run(answered, segments, catalog, settings, reply)
    oil = next(i for i in result.graph.ingredients if i.id == "oil")
    assert (oil.quantity.value, oil.quantity.unit, oil.quantity.ml) == (2, "packet", None)


def test_replacing_wrong_draft_guesses_is_allowed(answered, segments, catalog, settings):
    """A corrected reply keeps few draft ids but enough real ingredients: that is not a gutted reply."""
    reply = good_reply()
    for item in reply["ingredients"]:
        if item["id"] in ("cumin", "ajwain"):
            item["id"] = item["id"] + "_seeds"
    result, _ = run(answered, segments, catalog, settings, reply)
    assert result.status == "applied", result.reason


# ───────────────────────────── live-mode checks survive finalize ─────────────────────────────

# The draft's cook step s3 (104-216 s in her video) has mom's measured done colour (W7).
DRAFT_DONE = [62.99, 2.1, -6.12]


def _checks(step, kind):
    return [c for c in step.checks or [] if c.kind == kind]


def test_finalize_keeps_portion_and_doneness_checks(answered, segments, catalog, settings):
    before_water = {i.id: i for i in answered.ingredients}["water"].quantity
    result, _ = run(answered, segments, catalog, settings, good_reply())
    assert result.status == "applied", result.reason
    g = result.graph
    assert validate_recipe_graph(g) == []
    by_title = {s.title: s for s in g.steps}
    # Portions come from the final amounts and shares, not the draft's: water is mom's answered half cup.
    water = {i.id: i for i in g.ingredients}["water"].quantity
    assert water.ml == 120 and water.ml != before_water.ml, "the amount changed in finalize"
    knead = _checks(by_title["Knead"], "portion")
    assert [c.target.get("ingredient") for c in knead] == ["water"]
    assert knead[0].target.get("ml") == pytest.approx(120)
    # The roast (143-195 s) is, one to one, the draft's cook step over those seconds: mom's colour carries over.
    done = _checks(by_title["Roast"], "doneness")
    assert len(done) == 1 and done[0].target["color_ref_lab"] == DRAFT_DONE
    # No other step invents one (the draft's s4 colour belongs to no new cook step).
    assert [s.title for s in g.steps if _checks(s, "doneness")] == ["Roast"]


def test_a_split_cook_step_gets_no_stale_colour(answered, segments, catalog, settings):
    reply = good_reply()
    roast = reply["steps"][4]
    first, second = dict(roast), dict(roast)
    first.update(title="Roast side one", end_s=168.0)
    second.update(title="Roast side two", start_s=168.0, uses=[])
    reply["steps"][4:5] = [first, second]
    result, _ = run(answered, segments, catalog, settings, reply)
    assert result.status == "applied", result.reason
    assert not any(_checks(s, "doneness") for s in result.graph.steps), "two new steps claim one draft step"
    assert any(_checks(s, "portion") for s in result.graph.steps), "portions are still compiled"


def test_a_merged_cook_step_gets_no_colour_but_an_unchanged_one_keeps_its_own():
    from andaaz_common.models import DoneWhen, Step, TimeRange
    from andaaz_orchestrator.finalize import _doneness_carry

    def cook(sid, start, end, lab=None):
        return Step(id=sid, index=0, kind="cook", title=sid, instruction=sid, t=TimeRange(start=start, end=end),
                    done_when=DoneWhen(visual=["done"], color_ref_lab=lab) if lab else None)

    draft = RecipeGraph.model_validate_json((DATA / "paratha_rules_graph.json").read_text("utf-8"))
    draft.steps = [cook("saute", 0, 20, [60.0, 5.0, 20.0]), cook("brown", 20, 35, [45.0, 15.0, 30.0])]
    assert _doneness_carry(draft, [cook("merged", 0, 35)]) == {}, "sauté + browning merged: neither colour applies"
    assert _doneness_carry(draft, [cook("saute_again", 0, 20)]) == {"saute_again": [60.0, 5.0, 20.0]}
