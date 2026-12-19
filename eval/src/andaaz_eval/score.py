"""Score a Recipe Graph against a ground-truth label: dish, ingredients, amounts, questions to mom."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from rapidfuzz import fuzz

from andaaz_common.models import Ingredient, RecipeGraph

from .labels import LabelIngredient, RecipeLabel

NOMINAL_REL_TOL = 0.25
NAME_MATCH_MIN = 80


@dataclass
class IngredientResult:
    label: str
    matched: str | None
    essential: bool
    amount_scored: bool = False
    amount_ok: bool | None = None
    predicted: float | None = None
    unit: str | None = None
    expected: tuple[float, float] | None = None
    question_expected: bool = False
    question_asked: bool | None = None


@dataclass
class Score:
    slug: str
    dish_expected: str | None
    dish_predicted: str | None
    n_label: int
    n_predicted: int
    n_matched: int
    n_essential: int
    n_essential_matched: int
    n_amount_scored: int
    n_amount_ok: int
    n_questions_expected: int
    n_questions_asked: int
    n_open_questions: int
    wer: float | None = None
    ingredients: list[IngredientResult] = field(default_factory=list)

    @property
    def dish_ok(self) -> bool:
        return self.dish_expected == self.dish_predicted

    @property
    def recall(self) -> float:
        return self.n_matched / self.n_label if self.n_label else 1.0

    @property
    def precision(self) -> float:
        return self.n_matched / self.n_predicted if self.n_predicted else 1.0

    @property
    def essential_recall(self) -> float:
        return self.n_essential_matched / self.n_essential if self.n_essential else 1.0

    @property
    def amount_accuracy(self) -> float | None:
        return self.n_amount_ok / self.n_amount_scored if self.n_amount_scored else None

    @property
    def question_recall(self) -> float | None:
        return (
            self.n_questions_asked / self.n_questions_expected
            if self.n_questions_expected
            else None
        )

    def summary(self) -> dict[str, Any]:
        return {
            "slug": self.slug,
            "dish_ok": self.dish_ok,
            "recall": round(self.recall, 3),
            "precision": round(self.precision, 3),
            "essential_recall": round(self.essential_recall, 3),
            "amount_accuracy": None
            if self.amount_accuracy is None
            else round(self.amount_accuracy, 3),
            "question_recall": None
            if self.question_recall is None
            else round(self.question_recall, 3),
            "open_questions": self.n_open_questions,
            "wer": None if self.wer is None else round(self.wer, 3),
        }

    def to_dict(self) -> dict[str, Any]:
        return {**self.summary(), "ingredients": [asdict(i) for i in self.ingredients]}


def _match(label: LabelIngredient, candidates: list[Ingredient]) -> Ingredient | None:
    if label.catalog_ref:
        return next((c for c in candidates if c.catalog_ref == label.catalog_ref), None)
    best, best_score = None, 0.0
    for c in candidates:
        score = fuzz.token_set_ratio(label.name.casefold(), c.name.casefold())
        if score >= NAME_MATCH_MIN and score > best_score:
            best, best_score = c, score
    return best


def _expected_band(label: LabelIngredient) -> list[tuple[str, tuple[float, float]]]:
    """Accepted (unit, [lo, hi]) bands in preference order: explicit ranges, then nominal +-25%."""
    bands: list[tuple[str, tuple[float, float]]] = []
    for unit in ("ml", "g", "count"):
        rng = getattr(label, f"range_{unit}")
        if rng:
            bands.append((unit, rng))
    for unit in ("ml", "g", "count"):
        nominal = getattr(label, unit)
        if nominal is not None and not any(u == unit for u, _ in bands):
            tol = 0.0 if unit == "count" else NOMINAL_REL_TOL * nominal
            bands.append((unit, (nominal - tol, nominal + tol)))
    return bands


def _score_amount(label: LabelIngredient, ing: Ingredient, result: IngredientResult) -> None:
    if label.to_taste:
        result.amount_scored, result.amount_ok, result.unit = (
            True,
            bool(ing.quantity.to_taste),
            "to_taste",
        )
        return
    if not label.amount_stated:
        return
    for unit, (lo, hi) in _expected_band(label):
        predicted = getattr(ing.quantity, unit)
        if predicted is None:
            continue
        result.amount_scored, result.unit, result.expected, result.predicted = (
            True,
            unit,
            (lo, hi),
            predicted,
        )
        result.amount_ok = lo <= predicted <= hi
        return
    bands = _expected_band(label)
    if bands:  # label has a number but the graph gave none in any comparable unit: a miss
        result.amount_scored, result.amount_ok = True, False
        result.unit, result.expected = bands[0]


def _asked_about(graph: RecipeGraph, index: int) -> bool:
    prefix = f"/ingredients/{index}/"
    return any(
        (q.field_path or "").startswith(prefix) or q.field_path == f"/ingredients/{index}"
        for q in graph.open_questions or []
        if q.status == "open"
    )


def word_error_rate(reference: str, hypothesis: str) -> float:
    import jiwer

    return float(jiwer.wer(reference.casefold(), hypothesis.casefold() or "<empty>"))


def score_graph(
    graph: RecipeGraph | dict[str, Any], label: RecipeLabel, *, transcript: str | None = None
) -> Score:
    if isinstance(graph, dict):
        graph = RecipeGraph.model_validate(graph)
    remaining = list(graph.ingredients)
    results: list[IngredientResult] = []
    for item in label.ingredients:
        ing = _match(item, remaining)
        result = IngredientResult(
            label=item.catalog_ref or item.name,
            matched=None,
            essential=item.essential,
            question_expected=item.ambiguous_unit,
        )
        if ing is not None:
            remaining.remove(ing)
            result.matched = ing.catalog_ref or ing.name
            _score_amount(item, ing, result)
            if item.ambiguous_unit:
                result.question_asked = _asked_about(graph, graph.ingredients.index(ing))
        results.append(result)

    matched = [r for r in results if r.matched]
    wer = None
    if label.reference_transcript and transcript is not None:
        wer = word_error_rate(label.reference_transcript, transcript)
    return Score(
        slug=label.slug,
        dish_expected=label.dish_id,
        dish_predicted=graph.meta.dish_ref,
        n_label=len(results),
        n_predicted=len(graph.ingredients),
        n_matched=len(matched),
        n_essential=sum(r.essential for r in results),
        n_essential_matched=sum(r.essential for r in matched),
        n_amount_scored=sum(r.amount_scored for r in results),
        n_amount_ok=sum(bool(r.amount_ok) for r in results),
        n_questions_expected=sum(r.question_expected for r in results),
        n_questions_asked=sum(bool(r.question_asked) for r in results),
        n_open_questions=sum(q.status == "open" for q in graph.open_questions or []),
        wer=wer,
        ingredients=results,
    )
