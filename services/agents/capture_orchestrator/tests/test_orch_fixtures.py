"""build_recipe_graph + verify_recipe_graph on the five real offline fixtures (eval/fixtures)."""

from __future__ import annotations

import re
from typing import Any

import pytest
from andaaz_orchestrator_helpers import FIXTURE_NAMES

from andaaz_common.models import RecipeGraph, validate_recipe_graph
from andaaz_orchestrator.orchestrator import build_recipe_graph
from andaaz_orchestrator.tools import OrchestratorToolchain
from andaaz_orchestrator.verifier import VerificationResult, verify_recipe_graph

KEY = re.compile(r"^[a-z0-9_]{1,64}$")
INDIAN_DISHES = ("masala_chai", "gajar_ka_halwa", "kanda_poha", "rava_upma")


@pytest.fixture(scope="module")
def built(catalog, settings, fixtures) -> dict[str, tuple[RecipeGraph, VerificationResult]]:
    out: dict[str, tuple[RecipeGraph, VerificationResult]] = {}
    for name, fx in fixtures.items():
        graph = build_recipe_graph(
            fx["witnesses"], catalog=catalog, settings=settings, dish_hint=fx.get("dish_hint"),
            servings_hint=fx.get("servings_hint"), languages=fx.get("languages"), offline=True,
        )
        out[name] = (graph, verify_recipe_graph(graph, catalog=catalog, witnesses=fx["witnesses"], offline=True))
    return out


def ing(graph: RecipeGraph, ref: str):
    return next((i for i in graph.ingredients if i.catalog_ref == ref), None)


def refs(graph: RecipeGraph) -> set[str]:
    return {i.catalog_ref for i in graph.ingredients if i.catalog_ref}


def _all_ids(graph: RecipeGraph) -> list[str]:
    ids = [i.id for i in graph.ingredients] + [s.id for s in graph.steps]
    ids += [e.id for e in graph.equipment or []] + [i.id for i in graph.intermediates or []]
    ids += [q.id for q in graph.open_questions or []]
    return ids


@pytest.mark.parametrize("name", FIXTURE_NAMES)
def test_every_fixture_yields_a_schema_valid_verified_graph(built, name):
    graph, result = built[name]
    for g in (graph, result.graph):
        assert validate_recipe_graph(g) == [], name
        assert len(g.open_questions or []) <= 5
        assert all(KEY.match(i) for i in _all_ids(g))
        check_ids = [c.id for s in g.steps for c in s.checks or []]
        assert len(check_ids) == len(set(check_ids)) and all(KEY.match(c) for c in check_ids)
        assert [s.index for s in g.steps] == list(range(len(g.steps)))
        assert g.meta.source is not None and g.meta.source.modality in ("video", "audio_only")
        assert g.meta.status == ("needs_answers" if any(q.status == "open" for q in g.open_questions or [])
                                 else "draft")
        assert g.provenance and g.provenance.created_at and g.provenance.created_at.endswith("Z")
    assert result.passed, [v for v in result.violations if v.severity == "error"]
    # The verifier must not have needed structural repairs on orchestrator output.
    assert not [v for v in result.violations if v.code in ("cycle", "dangling_ref", "dangling_edge", "schema")]
    assert graph.to_json_dict() == built[name][0].to_json_dict(), "verify must not mutate its input"


def test_chai_hinglish(built):
    graph, _ = built["chai_hinglish"]
    assert {"water", "milk", "tea_leaves", "sugar", "ginger", "cardamom"} <= refs(graph)
    assert graph.meta.dish_ref == "masala_chai" and graph.meta.source.modality == "video"
    water, milk = ing(graph, "water"), ing(graph, "milk")
    assert water.quantity.ml == pytest.approx(240, rel=0.08)
    assert milk.quantity.ml == pytest.approx(water.quantity.ml, rel=0.1), "'utna hi doodh' = same as the water"
    assert milk.said_as == "utna hi doodh"
    assert ing(graph, "cardamom").quantity.count == 2
    assert ing(graph, "ginger").prep.cut == "crushed"
    assert 3 <= ing(graph, "tea_leaves").quantity.g <= 6.5  # label 3-6 g
    sugar_idx = graph.ingredients.index(ing(graph, "sugar"))
    assert any(q.field_path == f"/ingredients/{sugar_idx}/quantity" for q in graph.open_questions), \
        "bare 'chammach' on sugar must be asked"
    doneness = [c for s in graph.steps for c in s.checks or [] if c.kind == "doneness"]
    assert doneness and doneness[0].target["color_ref_lab"] == [41.7, 13.2, 27.9]
    assert any(e.utensil_ref == "patila" and e.measured for e in graph.equipment)


def test_paratha_video_real_transcript(built):
    # Real Rajshri Food paratha video, real word timings from the live capture c_631f428d78eb,
    # relayed by the other agent working on this repo 2026-12-20. Covers three confirmed bugs:
    # quantity doubling from a later vague mention, a YouTube outro / serving-suggestion ("bell"
    # icon, "curd") becoming a garbage ingredient, and missing knead/rest/roll steps.
    graph, _ = built["paratha_video_real_transcript"]
    assert {"wheat_flour", "salt", "oil", "water"} <= refs(graph)
    assert "curd" not in refs(graph), "a serving suggestion ('goes well with curd') is not an ingredient"
    assert all(i.catalog_ref not in ("try", "thicker_than", "parathas") for i in graph.ingredients)
    wheat_flour, oil = ing(graph, "wheat_flour"), ing(graph, "oil")
    assert wheat_flour.quantity.value == pytest.approx(240, rel=0.02), \
        "one cup + an unmeasured later dusting must not double to 480"
    assert oil.quantity.value == pytest.approx(30, rel=0.02), \
        "two tbsp + two unmeasured brushings must not triple to 90"
    techniques = {t for s in graph.steps for t in (s.kind,)}
    assert "prep" in techniques, "the knead step must not merge into an 'Add' step"


def test_one_misheard_spice_count_does_not_inflate_servings(catalog, settings, fixtures):
    # Live-demo bug, 2026-12-20: a tea recipe for a few people came back inferred for 36. The
    # dish prior's batch factor k is a weighted median across every measured typical-ratio
    # ingredient, including narrow-range spices/pod counts; one ASR slip on a small-magnitude
    # ingredient (e.g. "do elaichi", 2 cardamom, misheard as "bees elaichi", 20) can dominate
    # that median even though the correctly measured liquid (water) never moved. Simulate that
    # exact slip on the real chai_hinglish transcript and confirm servings still comes out near
    # the dish's base of 2, because the batch estimate now prefers the liquid-volume ratio.
    import copy

    fx = copy.deepcopy(fixtures["chai_hinglish"])
    items = fx["witnesses"]["w6_transcribe"]["items"]
    for i, it in enumerate(items):
        if it["kind"] == "word" and it["data"]["word"] == "elaichi":
            items[i - 1]["data"]["word"] = "bees"  # "do" (2) -> "bees" (20)
            break
    else:
        raise AssertionError("fixture text changed; 'elaichi' not found")

    graph = build_recipe_graph(fx["witnesses"], catalog=catalog, settings=settings,
                               dish_hint=fx.get("dish_hint"), languages=fx.get("languages"), offline=True)
    assert graph.meta.servings_base == pytest.approx(2.0, abs=0.1), \
        f"one bad spice count must not inflate servings (got {graph.meta.servings_base})"
    assert ing(graph, "cardamom").quantity.count == 20, "the mis-hearing itself is still recorded truthfully"


def test_gajar_halwa_worst_case(built):
    graph, _ = built["gajar_halwa_worst_case_andaaz"]
    assert graph.meta.dish_ref == "gajar_ka_halwa"
    sugar = ing(graph, "sugar")
    sugar_idx = graph.ingredients.index(sugar)
    sugar_q = [q for q in graph.open_questions if q.field_path == f"/ingredients/{sugar_idx}/quantity"]
    assert sugar_q and sugar_q[0].priority == 1 and "thoda sa" in sugar_q[0].question
    assert 100 <= sugar.quantity.g <= 200
    assert any((e.detail or {}).get("conflict") for e in sugar.evidence if e.witness == "orchestrator_fusion")

    ghee = ing(graph, "ghee")
    fractions = [inp.amount_fraction for s in graph.steps for inp in s.inputs or [] if inp.ref == ghee.id]
    assert len(fractions) == 2 and sum(fractions) == pytest.approx(1.0, abs=0.01)
    assert fractions[0] == pytest.approx(2 / 3, abs=0.01)
    assert ghee.quantity.ml == pytest.approx(45, rel=0.05)

    carrot = ing(graph, "carrot")
    assert carrot.prep.size_mm == pytest.approx(2.4) and carrot.prep.nyquist_limited is False
    assert carrot.prep.cut == "grated"
    for silent in ("cashew", "raisins"):
        item = ing(graph, silent)
        assert item is not None, f"silent {silent} from W3 missing"
        assert any(e.witness == "w3_nova_video" for e in item.evidence)
    milk = ing(graph, "milk")
    assert 750 <= milk.quantity.ml <= 1050


def test_poha_marathi_hinglish(built):
    graph, _ = built["poha_marathi_hinglish"]
    assert {"onion", "turmeric", "mustard_seeds", "salt", "coriander_leaves", "peanuts", "poha"} <= refs(graph)
    assert ing(graph, "salt").quantity.to_taste is True  # "meeth chavinusar"
    assert ing(graph, "salt").said_as.startswith("meeth")
    assert ing(graph, "onion").quantity.count == 1 and ing(graph, "onion").prep.cut == "finely_chopped"
    assert ing(graph, "poha").quantity.ml == pytest.approx(300, rel=0.1)  # don katori x measured 150 ml katori
    assert "water" not in refs(graph), "rinse water (pani ghalun dhuwa) is process water"
    assert graph.meta.languages[0] == "mr-IN"


def test_rava_upma_voice_note(built, catalog, settings, fixtures):
    graph, result = built["rava_upma_grain_voice_note"]
    assert graph.meta.source.modality == "audio_only"
    rava = ing(graph, "rava_coarse")
    assert rava is not None and rava.prep.coarseness == "coarse" and rava.prep.size_mm is None
    assert {"water", "salt", "asafoetida"} <= refs(graph)
    assert 400 <= ing(graph, "water").quantity.ml <= 480
    assert len(result.graph.open_questions or []) <= 5
    salt_idx = graph.ingredients.index(ing(graph, "salt"))
    assert any(q.field_path == f"/ingredients/{salt_idx}/quantity" and q.priority <= 2
               for q in graph.open_questions), "ambiguous 'sawa chammach namk' goes to mom"
    assert {w.name for w in graph.provenance.witnesses} == {"w6_transcribe"}
    assert len(graph.steps) == 5
    tools = OrchestratorToolchain(catalog=catalog, modality="audio_only", settings=settings,
                                  witnesses=fixtures["rava_upma_grain_voice_note"]["witnesses"])
    for name, args in (("inspect_clip", {"t0": 1, "t1": 5, "question": "?"}), ("second_opinion", {"t0": 1, "t1": 5,
                       "question": "?"}), ("inspect_frames", {"ts": [3], "question": "?"}),
                       ("measure", {"t": 3, "object": "rava"})):
        out = tools.dispatch(name, args)
        assert out == {"ok": True, "available": False, "reason": "audio_only_modality"}
    assert not any(s["toolSpec"]["name"] in ("inspect_clip", "measure") for s in tools.bedrock_tool_specs())


def test_unseen_aglio_olio(built, catalog):
    graph, _ = built["unseen_aglio_olio"]
    truffle = [i for i in graph.ingredients if "truffle" in i.name.lower()]
    assert truffle and truffle[0].catalog_ref is None
    assert graph.meta.dish_ref not in INDIAN_DISHES
    if graph.meta.dish_ref is not None:
        dish: dict[str, Any] = catalog.get_dish(graph.meta.dish_ref) or {}
        assert dish.get("cuisine") == "italian"
    salt = ing(graph, "salt")
    assert salt.prep.nyquist_limited is True and salt.prep.size_mm is None
    assert salt.quantity.to_taste is True
    garlic = ing(graph, "garlic")
    assert garlic.quantity.count == 4 and garlic.prep.cut == "thinly_sliced"
    assert not any(c.kind == "cut_size" for s in graph.steps for c in s.checks or [])


def _env(name: str, items: list[dict[str, Any]], **kw: Any) -> dict[str, Any]:
    return {"witness": name, "capture_id": "c_adv", "items": items, **kw}


def _words(text: str, start: float = 0.0, step: float = 0.5, conf: float = 0.85) -> list[dict[str, Any]]:
    return [{"t": start + i * step, "t_end": start + i * step + step * 0.8, "kind": "word", "data": {"word": w},
             "confidence": conf} for i, w in enumerate(text.split())]


def _adversarial(fixtures: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    halwa = fixtures["gajar_halwa_worst_case_andaaz"]["witnesses"]
    return {
        "empty": {},
        "failed_witness": {"w6_transcribe": _env("w6_transcribe", [], status="failed", skip_reason="timeout")},
        "silent_video": {k: v for k, v in halwa.items() if k != "w6_transcribe"},
        "geometry_only": {"w7_geometry": halwa["w7_geometry"]},
        "garbage": {
            "w6_transcribe": _env("w6_transcribe", _words("lorem ipsum ;; ### 9999999 kg salt -3 cup daal do do do")),
            "w3_nova_video": _env("w3_nova_video", [
                {"t": 0, "kind": "ingredient_visual", "data": {"ingredient": ""}},
                {"t": 5, "kind": "ingredient_visual", "data": {"ingredient": "unobtainium"}},
                {"t": 1e9, "kind": "segment", "data": {}},
                {"t": 2, "kind": "weird_kind", "data": None},
            ]),
            "w7_geometry": _env("w7_geometry", [
                {"t": 3, "kind": "pour", "data": {"ml": -50}},
                {"t": 4, "kind": "pour", "data": {"ml": float("nan")}},
                {"t": 5, "kind": "grain", "data": {"p50_mm": -1}},
                {"t": 6, "kind": "color", "data": {"lab": [1, 2]}},
                {"t": 7, "kind": "container", "data": {"utensil_class": "katori", "fill_ml": 1e12}},
            ]),
        },
        "contradictory": {
            "w6_transcribe": _env("w6_transcribe", _words(
                "200 gram namak daalo aur 5 kilo cheeni aur utna hi doodh aur uska aadha ghee")),
            "w7_geometry": _env("w7_geometry", [
                {"t": 1, "kind": "pour", "data": {"ingredient": "salt", "ml": 2, "sigma_ml": 0.5}},
                {"t": 5, "kind": "pour", "data": {"ingredient": "sugar", "ml": 10, "sigma_ml": 2}},
            ]),
        },
        "reversed_segments": {
            "w1_pegasus_segments": _env("w1_pegasus_segments", [
                {"t": 5, "t_end": 2, "kind": "step_segment", "data": {"label": "x", "summary": "Add salt"}},
                {"t": 5, "t_end": 5, "kind": "step_segment", "data": {"label": "x", "summary": "Add salt"}},
            ]),
            "w6_transcribe": _env("w6_transcribe", _words("namak namak")),
        },
    }


ADVERSARIAL = ("empty", "failed_witness", "silent_video", "geometry_only", "garbage", "contradictory",
               "reversed_segments")


@pytest.mark.parametrize("case", ADVERSARIAL)
def test_adversarial_inputs_stay_schema_valid(case, catalog, settings, fixtures):
    witnesses = _adversarial(fixtures)[case]
    graph = build_recipe_graph(witnesses, catalog=catalog, settings=settings, offline=True, dish_hint="???")
    result = verify_recipe_graph(graph, catalog=catalog, witnesses=witnesses, offline=True)
    assert validate_recipe_graph(graph) == [] and validate_recipe_graph(result.graph) == []
    assert len(result.graph.steps) >= 1 and len(result.graph.open_questions or []) <= 5
    if case in ("empty", "failed_witness"):
        assert result.graph.ingredients == [] and result.graph.meta.status == "needs_answers"
    if case == "silent_video":
        assert {"cashew", "raisins", "carrot"} <= refs(result.graph)
    if case == "contradictory":
        assert "sanity_bound" in {v.code for v in result.violations}, "200 g salt / 5 kg sugar must be flagged"


def test_devanagari_transcript(catalog, settings):
    witnesses = {"w6_transcribe": _env("w6_transcribe", _words(
        "एक कप पानी डालो फिर दो चम्मच चीनी और थोड़ा सा नमक स्वादानुसार"))}
    graph = build_recipe_graph(witnesses, catalog=catalog, settings=settings, offline=True, languages=["hi-IN"])
    assert {"water", "sugar", "salt"} <= refs(graph)
    assert ing(graph, "water").quantity.ml == pytest.approx(240, rel=0.1)
    assert ing(graph, "sugar").quantity.unit == "chammach"
    assert ing(graph, "salt").quantity.to_taste is True


def test_self_balanced_colour_is_never_the_doneness_reference(catalog, settings, fixtures):
    """AGENTS.md contract: the learner compares against surround-balanced colour only (PR #5)."""
    import copy

    fx = copy.deepcopy(fixtures["chai_hinglish"])

    def mark_self(node: Any) -> None:
        if isinstance(node, dict):
            if node.get("kind") == "color" and isinstance(node.get("data"), dict):
                node["data"]["white_balance_reference"] = "self"
            for v in node.values():
                mark_self(v)
        elif isinstance(node, list):
            for v in node:
                mark_self(v)

    mark_self(fx["witnesses"])
    graph = build_recipe_graph(fx["witnesses"], catalog=catalog, settings=settings, dish_hint=fx.get("dish_hint"),
                               servings_hint=fx.get("servings_hint"), languages=fx.get("languages"), offline=True)
    assert not [c for s in graph.steps for c in s.checks or [] if c.kind == "doneness" and c.target.get("color_ref_lab")]
    assert any((e.detail or {}).get("white_balance") == "self" for s in graph.steps for e in s.evidence or [])
