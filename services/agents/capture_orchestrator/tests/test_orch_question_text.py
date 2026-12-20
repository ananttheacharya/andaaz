"""Mom-facing question text: no ml/g conversions (docs/mom-ux.md) and no counting words as ingredients."""

from __future__ import annotations

from andaaz_common.models import Quantity
from andaaz_orchestrator.lexicon import STOPWORDS
from andaaz_orchestrator.orchestrator import fmt_quantity, spoken_amount


def test_spoken_amount_drops_metric_conversions():
    cup = Quantity(value=1.0, unit="cup", ml=240.0, confidence=0.8, method="speech")
    assert fmt_quantity(cup) == "1 cup (~240 ml)"
    assert spoken_amount(cup) == "1 cup"
    assert "ml" not in spoken_amount(Quantity(value=1.5, unit="chammach", ml=15.0, confidence=0.8, method="speech"))


def test_repetition_words_are_not_ingredients():
    # "do baar ubaal aane do" = "let it boil twice"; "baar" must never become an ingredient
    assert {"baar", "dafa", "martaba"} <= STOPWORDS


def test_mom_questions_never_show_grams_or_ml_even_when_she_said_them(catalog, settings):
    """YouTube ingestion suite, gajar halwa: '17.9 g of sugar is unusual for Gajar ka halwa' reached mom."""
    from andaaz_orchestrator.orchestrator import METRIC_UNIT
    from andaaz_orchestrator.pipeline import run_capture_pipeline

    for text in ("1 kg gajar lo. 1 litre doodh daalo. 18 g cheeni daalo. 2 chammach ghee.",
                 "add 500 ml milk. add 20 grams sugar. add 3 tbsp ghee. add 1 kg carrots."):
        result = run_capture_pipeline(None, preloaded_witnesses={}, transcript_override=text, settings=settings,
                                      catalog=catalog, dish_hint="gajar ka halwa", offline=True,
                                      modality_override="audio_only")
        for q in result.graph.open_questions or []:
            assert not METRIC_UNIT.search(q.question), q.question
