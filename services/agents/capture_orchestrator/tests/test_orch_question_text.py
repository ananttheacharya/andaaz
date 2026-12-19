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
