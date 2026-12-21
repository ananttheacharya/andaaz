"""Pass 4: mom clarifies (Jev J7 answer routing).

Each answer is classified (``confirm | correct_value | correct_order | unsure``) by the Jev router
(J7) or, without one, by a deterministic classifier. ``confirm`` and ``unsure`` never call a model.
``correct_value`` is parsed deterministically with the andaaz parser and the catalog unit table
("dedh chammach, zyada nahi" -> 1.5 chammach); Nova 2 Lite is only a fallback when the parse finds
nothing and the pipeline is online. ``correct_order`` moves steps deterministically when the answer
names steps or ingredients. The result is re-verified offline so every invariant still holds.
"""

from __future__ import annotations

import copy
import logging
import re
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, Field

from andaaz_common.models import Edge, Evidence, OpenQuestion, Quantity, RecipeGraph
from andaaz_common.quantities import ParsedQuantity

from .lexicon import tokenize_text
from .resolver import get_resolver
from .speech_extractor import augmented_units, quantity_parser
from .verifier import verify_recipe_graph

if TYPE_CHECKING:
    from andaaz_catalog import CatalogStore
    from andaaz_common.bedrock import BedrockClient
    from andaaz_common.router import JevRouter

log = logging.getLogger(__name__)

AnswerKind = Literal["confirm", "correct_value", "correct_order", "unsure"]
AUTHOR_CONFIDENCE = 0.98

_UNSURE = (
    "pata nahi", "pta nahi", "maloom nahi", "malum nahi", "yaad nahi", "yad nahi", "not sure", "don't know",
    "dont know", "no idea", "shayad", "maybe", "unsure", "mahit nahi", "mahiti nahi", "gottilla", "theriyadhu",
    "teliyadu", "can't remember", "cant remember", "andaaz se", "andaz se",
)
_CONFIRM = frozenset(
    ["haan", "ha", "han", "haanji", "haan", "ji", "yes", "yeah", "yep", "sahi", "correct", "theek", "thik", "bilkul", "right", "ok", "okay", "sure", "ho", "hoy", "houdu", "aamaam", "avunu", "barobar", "exactly"]
)
_NEGATION = frozenset(["nahi", "nahin", "nai", "no", "wrong", "galat", "nope", "actually"])
_ORDER_WORDS = frozenset(["pehle", "pahle", "baad", "before", "after", "first", "then", "order", "swap", "phir", "fir", "pahila", "nantar"])
_FIELD_RE = re.compile(r"^/ingredients/(\d+)/(quantity|name)$")


class ClarifyResult(BaseModel):
    graph: RecipeGraph
    applied: list[dict[str, Any]] = Field(default_factory=list)
    skipped: list[str] = Field(default_factory=list)
    status: str


def classify_answer_text(text: str, parsed: ParsedQuantity | None = None) -> AnswerKind:
    """Deterministic J7 fallback used when no router is available (or it only had a static rule)."""
    lowered = f" {text.lower()} "
    tokens = set(tokenize_text(text))
    if any(f" {u} " in lowered or lowered.strip().startswith(u) for u in _UNSURE) and not _has_amount(parsed):
        return "unsure"
    # "step 3 pehle, phir step 2" is an order fix even though it contains numbers.
    if tokens & _ORDER_WORDS and ("step" in tokens or "steps" in tokens):
        return "correct_order"
    if _has_amount(parsed):
        return "correct_value"
    if tokens & _ORDER_WORDS and len(tokens) > 3:
        return "correct_order"
    if tokens & _CONFIRM and not tokens & _NEGATION:
        return "confirm"
    if tokens & _NEGATION:
        return "correct_value"
    return "unsure"


def _has_amount(parsed: ParsedQuantity | None) -> bool:
    if parsed is None:
        return False
    return bool(parsed.value is not None or parsed.count is not None or parsed.is_relative or
                (parsed.unit_code and parsed.unit_code != "to_taste") or parsed.is_vague)


# ───────────────────────────── public API ─────────────────────────────


def apply_answers(
    graph: RecipeGraph,
    answers: list[dict[str, Any]],
    *,
    catalog: CatalogStore,
    router: JevRouter | None = None,
    bedrock: BedrockClient | None = None,
    offline: bool = False,
) -> ClarifyResult:
    """Apply the cook's answers to open questions; never mutates the caller's graph."""
    g = RecipeGraph.model_validate(copy.deepcopy(graph.to_json_dict()))
    applied: list[dict[str, Any]] = []
    skipped: list[str] = []
    online = not offline and bedrock is not None and not getattr(bedrock, "dry_run", True)
    units = augmented_units(catalog)
    parser = quantity_parser(units)
    capture_id = g.meta.source.capture_id if g.meta.source else None

    for answer in answers or []:
        qid = str(answer.get("question_id") or "")
        text = str(answer.get("text") or answer.get("audio_text") or "").strip()
        question = next((q for q in g.open_questions or [] if q.id == qid), None)
        if question is None:
            skipped.append(f"{qid}: no such question")
            continue
        if not text:
            skipped.append(f"{qid}: empty answer")
            continue
        target = _target(g, question)
        density = None
        if target is not None and g.ingredients[target[0]].catalog_ref:
            density = catalog.get_density(g.ingredients[target[0]].catalog_ref)  # type: ignore[arg-type]
        parsed = parser.parse(text, density)
        kind, provider = _classify(text, parsed, router, capture_id)
        record: dict[str, Any] = {"question_id": qid, "kind": kind, "provider": provider, "answer": text,
                                  "field_path": question.field_path}

        if kind == "confirm":
            if target is not None and target[1] == "quantity":
                ing = g.ingredients[target[0]]
                record["before"] = ing.quantity.model_dump(exclude_none=True)
                ing.quantity.method = "author"
                ing.quantity.confidence = AUTHOR_CONFIDENCE
                ing.evidence = [*(ing.evidence or []), _author_evidence(text, qid, {"confirmed": True})]
                record["after"] = ing.quantity.model_dump(exclude_none=True)
            _answer(question, text, "answered")
            applied.append(record)
            continue
        if kind == "unsure":
            _answer(question, text, "dismissed")
            applied.append(record)
            continue
        if kind == "correct_value":
            ok = _apply_value(g, question, target, text, parsed, parser, density, catalog, record)
            if not ok and online:
                ok = _llm_value(g, question, target, text, bedrock, record)  # type: ignore[arg-type]
            if ok:
                _answer(question, text, "answered")
                applied.append(record)
            else:
                # Keep her words even when no rule reads them: the finalize pass applies them with context.
                _answer(question, text, "answered")
                skipped.append(f"{qid}: could not read an amount from {text!r}")
            continue
        ok = _apply_order(g, text, catalog, record)
        if not ok and online:
            ok = _llm_order(g, text, bedrock, record)  # type: ignore[arg-type]
        if ok:
            _answer(question, text, "answered")
            applied.append(record)
        else:
            _answer(question, text, "answered")
            skipped.append(f"{qid}: could not read a step order from {text!r}")

    open_high = [q for q in g.open_questions or [] if q.status == "open" and (q.priority or 3) <= 2]
    any_open = any(q.status == "open" for q in g.open_questions or [])
    if applied and (not open_high or not any_open):
        g.meta.status = "verified_by_author"
    result = verify_recipe_graph(g, catalog=catalog, offline=True)
    return ClarifyResult(graph=result.graph, applied=applied, skipped=skipped, status=result.graph.meta.status)


# ───────────────────────────── helpers ─────────────────────────────


def _classify(text: str, parsed: ParsedQuantity, router: JevRouter | None, capture_id: str | None
              ) -> tuple[AnswerKind, str]:
    fallback = classify_answer_text(text, parsed)
    if router is None:
        return fallback, "deterministic"
    try:
        decision = router.classify_answer(text, capture_id=capture_id)
    except Exception as err:
        log.warning("J7 classify_answer failed: %s", err)
        return fallback, "deterministic"
    kind = str(decision.answers.get("answer_kind") or "")
    if decision.provider == "static_rule" or kind not in ("confirm", "correct_value", "correct_order", "unsure"):
        return fallback, f"{decision.provider}+deterministic"
    if kind == "confirm" and _has_amount(parsed) and parsed.unit_code != "to_taste":
        return "correct_value", f"{decision.provider}+amount_override"
    return kind, decision.provider  # type: ignore[return-value]


def _target(g: RecipeGraph, question: OpenQuestion) -> tuple[int, str] | None:
    m = _FIELD_RE.match(question.field_path or "")
    if not m or int(m.group(1)) >= len(g.ingredients):
        return None
    return int(m.group(1)), m.group(2)


def _answer(question: OpenQuestion, text: str, status: str) -> None:
    question.status = status  # type: ignore[assignment]
    question.answer = text[:400]


def _author_evidence(text: str, qid: str, detail: dict[str, Any]) -> Evidence:
    return Evidence(witness="author", quote=text[:300], confidence=AUTHOR_CONFIDENCE,
                    detail={"question_id": qid, **detail})


def _round(x: float | None) -> float | None:
    if x is None:
        return None
    return round(x, 2) if x < 10 else round(x, 1)


def _apply_value(
    g: RecipeGraph,
    question: OpenQuestion,
    target: tuple[int, str] | None,
    text: str,
    parsed: ParsedQuantity,
    parser: Any,
    density: float | None,
    catalog: CatalogStore,
    record: dict[str, Any],
) -> bool:
    if target is None:
        return False
    idx, field = target
    ing = g.ingredients[idx]
    if field == "name":
        name = re.sub(r"\s+", " ", text).strip(" .")[:80]
        if not name:
            return False
        record["before"] = {"name": ing.name, "catalog_ref": ing.catalog_ref}
        hit = get_resolver(catalog).resolve(name)
        ing.name = name[:1].upper() + name[1:]
        if hit is not None and ing.catalog_ref is None:
            ing.catalog_ref = hit.id
        ing.evidence = [*(ing.evidence or []), _author_evidence(text, question.id, {"field": "name"})]
        record["after"] = {"name": ing.name, "catalog_ref": ing.catalog_ref}
        return True

    current = ing.quantity
    # "do" alone answers in the unit already on the table ("do chammach" asked -> 2 chammach).
    if parsed.unit_code is None and parsed.value is not None and current.unit not in (None, "piece", "to_taste", "ml", "g"):
        reparsed = parser.parse(f"{parsed.value:g} {current.unit}", density)
        if reparsed.unit_code:
            parsed = reparsed
    rec = catalog.get_ingredient(ing.catalog_ref) if ing.catalog_ref else None
    piece_g = (rec or {}).get("typical_piece_g")
    record["before"] = current.model_dump(exclude_none=True)
    if parsed.is_vague and parsed.value is None:
        if parsed.unit_code != "to_taste":
            return False
        new = current.model_copy(update={"to_taste": True, "method": "author", "confidence": AUTHOR_CONFIDENCE})
    elif parsed.value is None and parsed.count is None:
        return False
    else:
        new = quantity_from_parsed(parsed, density=density, piece_g=piece_g)
    ing.quantity = new
    ing.evidence = [*(ing.evidence or []), _author_evidence(text, question.id, {
        "parsed": {k: v for k, v in parsed.model_dump().items() if v not in (None, False, "", 1.0)}})]
    record["after"] = new.model_dump(exclude_none=True)
    return True


def quantity_from_parsed(
    parsed: ParsedQuantity,
    *,
    density: float | None,
    piece_g: float | None,
    method: Literal["speech", "author"] = "author",
    confidence: float = AUTHOR_CONFIDENCE,
) -> Quantity:
    """A parsed amount ("1 cup", "do chammach", "5") as a Recipe Graph quantity with ml/g/count filled in."""
    ml, g_nom, count = parsed.ml_nominal, parsed.g_nominal, parsed.count
    if parsed.unit_code in ("piece", "kali") and count is None:
        count = parsed.value
    if count is not None and piece_g and g_nom is None:
        g_nom = count * float(piece_g)
    if parsed.unit_code in ("inch", "cm") and piece_g and parsed.value:
        g_nom = parsed.value * float(piece_g) / (1.0 if parsed.unit_code == "inch" else 2.54)
    if g_nom is None and ml is not None and density:
        g_nom = ml * density
    if ml is None and g_nom is not None and density and parsed.unit_code in ("g", "kg"):
        ml = g_nom / density
    rng, rng_unit = None, None
    if parsed.ml_lo and parsed.ml_hi and parsed.ml_hi >= parsed.ml_lo:
        rng, rng_unit = [_round(parsed.ml_lo), _round(parsed.ml_hi)], "ml"
    elif parsed.g_lo and parsed.g_hi and parsed.g_hi >= parsed.g_lo:
        rng, rng_unit = [_round(parsed.g_lo), _round(parsed.g_hi)], "g"
    elif parsed.value_lo is not None and parsed.value_hi is not None and count is not None:
        rng, rng_unit = [parsed.value_lo, parsed.value_hi], "count"
    return Quantity(
        value=parsed.value,
        unit=parsed.unit_code or ("piece" if count is not None else None),
        ml=_round(ml),
        g=_round(g_nom),
        count=count,
        range=rng,  # type: ignore[arg-type]
        range_unit=rng_unit,  # type: ignore[arg-type]
        to_taste=parsed.unit_code in ("chutki", "pinch"),
        confidence=confidence,
        method=method,
    )


_VALUE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "value": {"type": ["number", "null"]},
        "unit": {"type": ["string", "null"]},
        "ml": {"type": ["number", "null"]},
        "g": {"type": ["number", "null"]},
        "count": {"type": ["number", "null"]},
        "to_taste": {"type": "boolean"},
    },
    "required": ["value", "unit"],
}


def _llm_value(g: RecipeGraph, question: OpenQuestion, target: tuple[int, str] | None, text: str,
               bedrock: BedrockClient, record: dict[str, Any]) -> bool:
    if target is None or target[1] != "quantity":
        return False
    ing = g.ingredients[target[0]]
    try:
        resp = bedrock.invoke_json(
            prompt=(f"A home cook answered a question about {ing.name}.\nQuestion: {question.question}\n"
                    f"Answer: {text}\nCurrent: {ing.quantity.model_dump(exclude_none=True)}\n"
                    "Return the amount she means. Use null when she did not give one."),
            json_schema=_VALUE_SCHEMA, schema_name="emit_amount", model_id=bedrock.settings.model_nova_lite,
            purpose="clarify_value_patch", capture_id=g.meta.source.capture_id if g.meta.source else None,
            max_tokens=300,
        )
    except Exception as err:
        log.warning("clarify Nova patch failed: %s", err)
        return False
    data = resp.data or {}
    numbers = {k: data.get(k) for k in ("ml", "g", "count", "value")}
    if not any(isinstance(v, int | float) and v > 0 for v in numbers.values()) and not data.get("to_taste"):
        return False
    record["before"] = ing.quantity.model_dump(exclude_none=True)
    ing.quantity = Quantity(
        value=numbers["value"] if isinstance(numbers["value"], int | float) and numbers["value"] > 0 else None,
        unit=str(data["unit"])[:20] if data.get("unit") else None,
        ml=numbers["ml"] if isinstance(numbers["ml"], int | float) and numbers["ml"] > 0 else None,
        g=numbers["g"] if isinstance(numbers["g"], int | float) and numbers["g"] > 0 else None,
        count=numbers["count"] if isinstance(numbers["count"], int | float) and numbers["count"] > 0 else None,
        to_taste=bool(data.get("to_taste")),
        confidence=0.9,
        method="author",
    )
    ing.evidence = [*(ing.evidence or []), _author_evidence(text, question.id, {"parsed_by": "nova_lite"})]
    record["after"] = ing.quantity.model_dump(exclude_none=True)
    record["provider"] = f"{record.get('provider')}+nova_lite_patch"
    return True


_NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
                 "ek": 1, "do": 2, "teen": 3, "char": 4, "chaar": 4, "paanch": 5, "first": 1, "second": 2,
                 "third": 3, "fourth": 4, "fifth": 5, "pehla": 1, "doosra": 2, "teesra": 3}


def _mentioned_steps(g: RecipeGraph, text: str, catalog: CatalogStore) -> list[int]:
    """Step positions the answer names, in the order it names them (numbers or ingredients)."""
    tokens = tokenize_text(text)
    positions: list[int] = []
    for i, tok in enumerate(tokens):
        number = int(tok) if tok.isdigit() else None
        if number is None and tok in _NUMBER_WORDS and (i > 0 and tokens[i - 1] == "step" or
                                                        i + 1 < len(tokens) and tokens[i + 1] == "step"):
            number = _NUMBER_WORDS[tok]
        if number is not None and 1 <= number <= len(g.steps) and (number - 1) not in positions:
            positions.append(number - 1)
    if len(positions) >= 2:
        return positions
    resolver = get_resolver(catalog)
    by_ingredient: dict[str, int] = {}
    for idx, step in enumerate(g.steps):
        for inp in step.inputs or []:
            by_ingredient.setdefault(inp.ref, idx)
    names = {ing.id: ing for ing in g.ingredients}
    for _, _, hit in resolver.scan(text):
        for ing_id, ing in names.items():
            if (ing.catalog_ref == hit.id or ing_id == hit.id) and ing_id in by_ingredient:
                pos = by_ingredient[ing_id]
                if pos not in positions:
                    positions.append(pos)
    return positions


def _apply_order(g: RecipeGraph, text: str, catalog: CatalogStore, record: dict[str, Any]) -> bool:
    named = _mentioned_steps(g, text, catalog)
    if len(named) < 2:
        return False
    tokens = tokenize_text(text)
    # Only English "X after Y" names the later step first. "X ke baad Y" (Hindi), "X nantar Y" (Marathi) and a
    # leading "after X, Y" already say X first, so the spoken order stands.
    if "after" in tokens[1:] and not any(t in ("pehle", "before", "first", "pahle") for t in tokens):
        named = list(reversed(named))
    slots = sorted(named)
    order = list(range(len(g.steps)))
    for slot, pos in zip(slots, named, strict=True):
        order[slot] = pos
    if order == list(range(len(g.steps))):
        return False
    record["before"] = [s.id for s in g.steps]
    _reorder(g, order)
    record["after"] = [s.id for s in g.steps]
    return True


def _reorder(g: RecipeGraph, order: list[int]) -> None:
    steps = [g.steps[i] for i in order]
    for i, step in enumerate(steps):
        step.index = i
    g.steps = steps
    position = {s.id: s.index for s in steps}
    producer = {i.id: i.produced_by for i in g.intermediates or []}
    # An intermediate can only flow forward: re-route any input that now comes from a later step.
    for step in steps:
        if not step.inputs:
            continue
        kept = []
        for inp in step.inputs:
            src = producer.get(inp.ref)
            if src is not None and src in position and position[src] >= step.index:
                continue
            kept.append(inp)
        step.inputs = kept or None
    edges = [e for e in g.edges if e.kind != "sequence" and position.get(e.from_, 0) < position.get(e.to, 0)]
    for a, b in zip(steps, steps[1:], strict=False):
        edges.append(Edge(**{"from": a.id, "to": b.id, "kind": "sequence"}))
    g.edges = edges


_ORDER_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"step_ids": {"type": "array", "items": {"type": "string"}}},
    "required": ["step_ids"],
}


def _llm_order(g: RecipeGraph, text: str, bedrock: BedrockClient, record: dict[str, Any]) -> bool:
    try:
        resp = bedrock.invoke_json(
            prompt=("Reorder these recipe steps according to the cook's correction. Return every step id once.\n"
                    f"Steps: {[(s.id, s.title or s.instruction[:60]) for s in g.steps]}\nCorrection: {text}"),
            json_schema=_ORDER_SCHEMA, schema_name="emit_order", model_id=bedrock.settings.model_nova_lite,
            purpose="clarify_order_patch", capture_id=g.meta.source.capture_id if g.meta.source else None,
            max_tokens=300,
        )
    except Exception as err:
        log.warning("clarify Nova order failed: %s", err)
        return False
    ids = (resp.data or {}).get("step_ids") or []
    current = [s.id for s in g.steps]
    if sorted(ids) != sorted(current) or ids == current:
        return False
    record["before"] = current
    _reorder(g, [current.index(i) for i in ids])
    record["after"] = [s.id for s in g.steps]
    record["provider"] = f"{record.get('provider')}+nova_lite_order"
    return True
