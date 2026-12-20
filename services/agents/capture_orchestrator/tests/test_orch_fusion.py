"""Log-normal multi-cue fusion, split sums, relative refs, vague cues and grain honesty."""

from __future__ import annotations

import math
import random

import pytest

from andaaz_common.models import Ingredient, Meta, RecipeGraph, Step, validate_recipe_graph
from andaaz_orchestrator.fusion import (
    QuantityCue,
    calibrate_hand_cue,
    fuse_grain_prep,
    fuse_ingredient_quantity,
    sum_split_quantities,
)


def speech(**kw) -> QuantityCue:
    return QuantityCue(source="speech", witness="w6_transcribe", confidence=kw.pop("confidence", 0.9), **kw)


def geometry(ml: float, sigma: float, conf: float = 0.6, **kw) -> QuantityCue:
    return QuantityCue(source="geometry", witness="w7_geometry", ml=ml, sigma_ml=sigma, confidence=conf, **kw)


def prior(**kw) -> QuantityCue:
    return QuantityCue(source="prior", witness="catalog_prior", confidence=0.4, **kw)


def _graph_with(quantity) -> RecipeGraph:
    return RecipeGraph(
        meta=Meta(id="r_t", title="t", languages=["hi-IN"], servings_base=2, status="draft"),
        ingredients=[Ingredient(id="x", name="X", quantity=quantity)],
        steps=[Step(id="s1", index=0, kind="cook", instruction="Cook.")],
        edges=[],
    )


def test_single_speech_cue_keeps_mom_words_and_is_valid():
    fused = fuse_ingredient_quantity([speech(value=1, unit="cup", ml=240, ml_lo=200, ml_hi=250)],
                                     density_g_per_ml=1.0)
    q = fused.quantity
    assert (q.value, q.unit, q.method) == (1, "cup", "speech")
    assert q.ml == pytest.approx(240, rel=0.01) and q.g == pytest.approx(240, rel=0.01)
    assert 0 < q.range[0] < 240 < q.range[1]
    assert q.range_unit == "ml" and q.confidence > 0.8
    assert not fused.conflict and not fused.needs_question
    assert validate_recipe_graph(_graph_with(q)) == []


def test_five_agreeing_cues_shrink_uncertainty_and_raise_confidence():
    cues = [
        speech(ml=100, sigma_ml=15, confidence=0.7),
        geometry(110, 16, conf=0.7),
        QuantityCue(source="vision", witness="w3_nova_video", ml=90, sigma_ml=14, confidence=0.7),
        QuantityCue(source="hand_pour", witness="w7_geometry", ml=105, sigma_ml=16, confidence=0.7),
        geometry(98, 15, conf=0.7),
    ]
    fused = fuse_ingredient_quantity(cues)
    singles = [fuse_ingredient_quantity([c]) for c in cues]
    assert fused.quantity.ml == pytest.approx(101, rel=0.05)
    assert fused.sigma_log < min(s.sigma_log for s in singles)
    assert fused.quantity.confidence > max(s.quantity.confidence for s in singles)
    assert not fused.conflict and fused.max_z_score < 2


def test_lognormal_interval_is_strictly_positive_for_any_input():
    rng = random.Random(7)
    for _ in range(200):
        cues = []
        for _ in range(rng.randint(1, 4)):
            x = 10 ** rng.uniform(-3, 4)
            cues.append(geometry(x, x * rng.uniform(0.01, 3.0), conf=rng.uniform(0.05, 1.0)))
        q = fuse_ingredient_quantity(cues).quantity
        assert q.ml is not None and q.ml > 0
        assert q.range is not None and 0 < q.range[0] <= q.range[1] and math.isfinite(q.range[1])


def test_two_sigma_conflict_detected_and_birge_widens_interval():
    a, b = geometry(100, 5, conf=0.8), geometry(300, 15, conf=0.8)
    fused = fuse_ingredient_quantity([a, b])
    assert fused.conflict and fused.max_z_score > 2.0
    assert fused.chi2_red > 1.0
    raw_sigma = 1 / math.sqrt(sum(0.8 / 0.08**2 for _ in range(2)))  # both cues floored at 0.08
    assert fused.sigma_log > raw_sigma * 2
    lo, hi = fused.quantity.range
    assert lo <= 100 and hi >= 300, "widened interval must honestly cover both measurements"
    assert fused.needs_question and fused.question_reason == "conflict"
    assert fused.quantity.confidence < 0.5


def test_thoda_sa_cheeni_versus_180ml_pour_is_a_conflict_not_an_average():
    cues = [
        speech(is_vague=True, vague_kind="small", quote="thoda sa cheeni", t=130.0),
        geometry(180, 20, conf=0.6, t=134.0),
        prior(g_lo=138, g_hi=230),
    ]
    fused = fuse_ingredient_quantity(cues, density_g_per_ml=0.85, sensitivity="high", typical_small_ml=5)
    assert fused.conflict and fused.needs_question and fused.question_reason == "conflict"
    assert fused.max_z_score > 2
    q = fused.quantity
    assert q.method == "geometry", "the measured pour drives the value"
    assert 120 <= q.ml <= 260 and q.g == pytest.approx(q.ml * 0.85, rel=0.02)
    assert q.range[0] < q.ml < q.range[1]


def test_worst_case_sugar_with_mutthi_and_pour():
    cues = [
        speech(value=1, unit="mutthi", ml=50, ml_lo=30, ml_hi=80, confidence=0.85),
        speech(is_vague=True, vague_kind="small"),
        geometry(180, 20, conf=0.6),
        prior(g_lo=138, g_hi=230),
    ]
    fused = fuse_ingredient_quantity(cues, density_g_per_ml=0.85, sensitivity="high", typical_small_ml=5)
    assert fused.conflict and fused.question_reason == "conflict"
    assert 100 <= fused.quantity.g <= 200  # label range 120-200 g; never silently ~50 ml


@pytest.mark.parametrize("hand_ml", [None, 62.0])
def test_mutthi_bhar_with_and_without_hand_biometrics(hand_ml):
    cue = speech(value=1, unit="mutthi", ml=50, ml_lo=30, ml_hi=80, confidence=0.85)
    if hand_ml is not None:
        cue = calibrate_hand_cue(cue, mutthi_ml=hand_ml, sigma_ml=8, witness="w7_geometry")
    fused = fuse_ingredient_quantity([cue])
    q = fused.quantity
    if hand_ml is None:
        assert q.ml == pytest.approx(50, rel=0.02) and q.method == "speech"
        assert q.range[0] == pytest.approx(30, rel=0.1) and q.range[1] == pytest.approx(80, rel=0.12)
    else:
        generic = fuse_ingredient_quantity([speech(value=1, unit="mutthi", ml=50, ml_lo=30, ml_hi=80)])
        assert q.ml == pytest.approx(62, rel=0.02)
        assert q.method == "geometry"  # hand_pour maps to schema method "geometry"
        assert fused.sigma_log < generic.sigma_log
        assert fused.evidence[0].detail["calibrated_by"] == "hand_volume"
        assert fused.evidence[0].detail["source"] == "hand_pour"


def test_relative_utna_hi_doodh_follows_the_water():
    water = fuse_ingredient_quantity([speech(value=1, unit="cup", ml=240, ml_lo=200, ml_hi=250)], density_g_per_ml=1.0)
    milk = fuse_ingredient_quantity([prior(ml_lo=150, ml_hi=260)], density_g_per_ml=1.03,
                                    reference_ml={"water": water}, relative_ref="water", relative_factor=1.0)
    assert milk.quantity.ml == pytest.approx(water.quantity.ml, rel=0.08)
    assert (milk.quantity.value, milk.quantity.unit) == (1, "cup")
    assert milk.quantity.method == "speech"
    rel = next(e for e in milk.evidence if e.detail and e.detail.get("relative_ref"))
    assert rel.detail["relative_ref"] == "water" and rel.detail["relative_factor"] == 1.0
    half = fuse_ingredient_quantity([], reference_ml={"water": water}, relative_ref="water", relative_factor=0.5)
    assert half.quantity.ml == pytest.approx(water.quantity.ml / 2, rel=0.05)


def test_split_ghee_two_plus_one_tablespoon():
    first = fuse_ingredient_quantity([speech(value=2, unit="tbsp", ml=30, ml_lo=24, ml_hi=36)], density_g_per_ml=0.91)
    second = fuse_ingredient_quantity([speech(value=1, unit="tbsp", ml=15, ml_lo=12, ml_hi=18)], density_g_per_ml=0.91)
    total, fractions = sum_split_quantities([first, second])
    assert (total.value, total.unit) == (3, "tbsp")
    assert total.ml == pytest.approx(45, rel=0.01) and total.g == pytest.approx(41, rel=0.02)
    assert fractions == pytest.approx([0.6667, 0.3333], abs=1e-3)
    assert sum(fractions) == pytest.approx(1.0, abs=1e-6)
    width = total.range[1] - total.range[0]
    linear = (first.quantity.range[1] - first.quantity.range[0]) + (second.quantity.range[1] - second.quantity.range[0])
    assert 0 < width < linear, "variances add in quadrature, not linearly"


def test_restated_quantity_is_not_summed_like_a_split():
    # Confirmed live, 2026-12-20: 240 ml wheat flour named once, then restated/confirmed later
    # (not a second physical addition), became two equal "parts" and 240+240=480 ml.
    first = fuse_ingredient_quantity([speech(value=240, unit="ml", ml=240, ml_lo=220, ml_hi=260)])
    second = fuse_ingredient_quantity(
        [speech(value=240, unit="ml", ml=240, ml_lo=220, ml_hi=260, confidence=0.7)]
    )
    total, fractions = sum_split_quantities([first, second])
    assert total.ml == pytest.approx(240, rel=0.01), "must not double the restated amount"
    assert fractions == [1.0, 0.0], "the more confident mention is the one kept"


def test_genuinely_different_split_amounts_still_sum():
    # A real split addition (unlike the restatement above) keeps summing: the two amounts differ.
    first = fuse_ingredient_quantity([speech(value=120, unit="ml", ml=120, ml_lo=110, ml_hi=130)])
    second = fuse_ingredient_quantity([speech(value=150, unit="ml", ml=150, ml_lo=140, ml_hi=160)])
    total, fractions = sum_split_quantities([first, second])
    assert total.ml == pytest.approx(270, rel=0.01)
    assert fractions[0] < 1.0 and fractions[1] < 1.0 and sum(fractions) == pytest.approx(1.0, abs=1e-6)


def test_vague_later_mention_is_not_filled_with_the_known_amount():
    # Confirmed live, 2026-12-20 (real paratha transcript): "one cup" (240 ml) wheat flour, then
    # later "a little bit of wheat flour" for dusting -- no measure was ever given for the second
    # mention. The old filler logic substituted the known median for the missing amount, as if the
    # dusting were another full cup, giving 240+240=480 ml. A genuinely vague mention with no
    # measure should contribute nothing countable to the total.
    measured = fuse_ingredient_quantity([speech(value=240, unit="ml", ml=240, ml_lo=220, ml_hi=260)])
    dusting = fuse_ingredient_quantity([speech(is_vague=True, vague_kind="small", confidence=0.5)])
    assert dusting.quantity.to_taste and dusting.quantity.ml is None, "a vague-only cue has no amount"
    total, fractions = sum_split_quantities([measured, dusting])
    assert total.value == pytest.approx(240, rel=0.01), "must not fill the vague part with the known amount"
    assert fractions == [1.0, 0.0]

    # Two more vague mentions (brushing oil on each side) must not inflate it either.
    oil = fuse_ingredient_quantity([speech(value=30, unit="ml", ml=30, ml_lo=25, ml_hi=35)])
    brush1 = fuse_ingredient_quantity([speech(is_vague=True, vague_kind="small", confidence=0.5)])
    brush2 = fuse_ingredient_quantity([speech(is_vague=True, vague_kind="small", confidence=0.5)])
    total, fractions = sum_split_quantities([oil, brush1, brush2])
    assert total.value == pytest.approx(30, rel=0.01)


def test_count_only_cardamom_with_piece_weight():
    fused = fuse_ingredient_quantity([speech(value=2, unit="piece", count=2), prior(count_lo=1, count_hi=3)],
                                     density_g_per_ml=0.38, typical_piece_g=0.25)
    q = fused.quantity
    assert (q.count, q.unit, q.range_unit) == (2, "piece", "count")
    assert q.g == pytest.approx(0.5, rel=0.1) and q.ml is None
    assert q.range[0] < 2 < q.range[1]


def test_nyquist_limited_grain_never_leaks_a_size():
    limited = {"t": 28, "kind": "grain", "confidence": 0.2,
               "data": {"mode": "nyquist_limited", "p50_mm": 0.4, "p10_mm": 0.2, "p90_mm": 0.6,
                        "nyquist_min_mm": 1.8, "nyquist_limited": True, "coarseness": "fine"}}
    prep = fuse_grain_prep([limited], speech_hints=["bareek"])
    assert prep is not None and prep.nyquist_limited is True
    assert prep.size_mm is None and prep.size_range_mm is None
    assert prep.coarseness == "fine" and "Nyquist" in (prep.notes or "")


def test_resolved_grain_reports_size_and_cut():
    item = {"t": 12, "kind": "grain", "confidence": 0.6,
            "data": {"mode": "granular_fft", "p10_mm": 1.6, "p50_mm": 2.4, "p90_mm": 3.4, "nyquist_limited": False,
                     "coarseness": "medium", "cut_class": "grated_fine", "notes": "grated carrot shreds"}}
    prep = fuse_grain_prep([item])
    assert (prep.size_mm, prep.size_range_mm, prep.cut, prep.coarseness, prep.nyquist_limited) == (
        2.4, [1.6, 3.4], "grated", "medium", False)


@pytest.mark.parametrize(("hints", "cut", "coarse"), [
    (["mota"], None, "coarse"), (["bareek"], None, "fine"), (["kootke"], "crushed", None),
    (["kaddu kas"], "grated", None), (["finely chopped"], "finely_chopped", None),
])
def test_audio_only_prep_from_speech_hints(hints, cut, coarse):
    prep = fuse_grain_prep([], speech_hints=hints)
    assert prep is not None and prep.cut == cut and prep.coarseness == coarse
    assert prep.size_mm is None


def test_swaad_anusaar_voice_note_is_to_taste_without_a_question():
    fused = fuse_ingredient_quantity([speech(is_vague=True, vague_kind="to_taste", quote="namak swaad anusaar")],
                                     sensitivity="high")
    assert fused.quantity.to_taste and fused.quantity.value is None
    assert not fused.needs_question


def test_vague_only_high_sensitivity_keeps_prior_range_and_asks():
    fused = fuse_ingredient_quantity([speech(is_vague=True, vague_kind="small"), prior(g_lo=4, g_hi=12)],
                                     density_g_per_ml=0.85, sensitivity="high")
    q = fused.quantity
    assert q.to_taste and q.range is not None and q.method == "prior"
    assert q.confidence <= 0.45
    assert fused.needs_question and fused.question_reason == "vague_high_sensitivity"


def test_a_pinch_is_not_dragged_by_the_dish_prior():
    pinch = speech(value=1, unit="chutki", ml=0.3, ml_lo=0.15, ml_hi=0.6, detail={"andaaz_unit": True})
    fused = fuse_ingredient_quantity([pinch, prior(g_lo=1.5, g_hi=2.5)], density_g_per_ml=0.55, sensitivity="medium")
    q = fused.quantity
    assert (q.value, q.unit, q.to_taste) == (1, "chutki", True)
    assert q.ml == pytest.approx(0.3, rel=0.05)
    assert not fused.needs_question


def test_ambiguous_chammach_on_sugar_asks_and_prior_tempers_it():
    cue = speech(value=2, unit="chammach", ml=20, ml_lo=9, ml_hi=36, detail={"ambiguous_unit": "chammach"})
    fused = fuse_ingredient_quantity([cue, prior(g_lo=4, g_hi=12)], density_g_per_ml=0.85, sensitivity="high",
                                     ambiguous_unit=True)
    assert fused.needs_question and fused.question_reason == "ambiguous_unit"
    assert 5 < fused.quantity.g < 17


def test_no_cues_is_a_missing_quantity():
    fused = fuse_ingredient_quantity([])
    assert fused.needs_question and fused.question_reason == "missing_quantity"
    assert validate_recipe_graph(_graph_with(fused.quantity)) == []
