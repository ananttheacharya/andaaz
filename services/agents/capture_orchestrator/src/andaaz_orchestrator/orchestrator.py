"""Pass 2 capture orchestrator: witnesses -> schema-valid Recipe Graph.

**Step 1, deterministic foundation (always runs, no model calls).** ASR fusion and the timeline
merge, dish resolution and prior scaling, log-normal fusion per ingredient addition (relative
"utna hi" amounts resolved in a second pass once their anchors are fused; split additions summed
with ``amount_fraction``), grain/cut prep, ordered steps, equipment, intermediates, DAG edges,
prioritized open questions and live checks.

**Step 2, Nova 2 enrichment (only when online).** Jev J1 picks the Nova tier, Jev J5 picks a probe
for each uncertain ingredient (``inspect_clip`` / ``second_opinion`` / ``measure``, or ``ask_mom``
for voice notes), then a bounded Nova 2 Pro/Lite tool loop (at most 4 tool turns) and one strict
structured synthesis refine the wording of titles, instructions, tips and questions. Nova never
touches structure or numbers. Its patch is applied to text fields of existing ids only and the
result is re-validated; anything malformed falls back to the validated deterministic draft.
GPT-6.3 Astra is never called.

**Step 3, finalize.** Modality, unique ``^[a-z0-9_]{1,64}$`` ids, provenance (witnesses, model ids,
cost, ISO-8601 time), status, and a final JSON Schema (Draft 2020-12) assertion.
"""

from __future__ import annotations

import contextlib
import copy
import json
import logging
import math
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict, Field

from andaaz_common.models import (
    DoneWhen,
    Duration,
    Edge,
    Equipment,
    Evidence,
    Ingredient,
    Intermediate,
    Meta,
    OpenQuestion,
    Prep,
    Provenance,
    Quantity,
    RecipeGraph,
    Source,
    Step,
    StepInput,
    TimeRange,
    WitnessEnvelope,
    WitnessProvenance,
    validate_recipe_graph,
)
from andaaz_common.scaler import promote_spoon_unit, round_kitchen_qty

from .checks_compiler import compile_step_checks
from .fusion import FusedQuantity, fuse_grain_prep, fuse_ingredient_quantity, sum_split_quantities
from .lexicon import (
    SENSITIVITY_RANK,
    format_time,
    lang_code,
    native_name,
    slugify,
    strip_parenthetical,
    tokenize_text,
    unique_key,
)
from .resolver import get_resolver
from .speech_extractor import clean_dish_hint
from .timeline import (
    AdditionEvent,
    IngredientTrack,
    MergedTimeline,
    StepSegment,
    coerce_envelopes,
    detect_modality,
    merge_witnesses,
    transcript_from_text,
    usable,
)
from .tools import OrchestratorToolchain

if TYPE_CHECKING:
    from andaaz_catalog import CatalogStore
    from andaaz_common.bedrock import BedrockClient
    from andaaz_common.config import Settings
    from andaaz_common.router import JevRouter

log = logging.getLogger(__name__)

PIPELINE_VERSION = "0.1.0"
MAX_QUESTIONS = 3  # docs/mom-ux.md: at most 3 follow-ups
MAX_TOOL_TURNS = 4
MAX_ESCALATIONS = 4
STEP_ASSIGN_TOLERANCE_S = 1.5
STEP_NAME_PREFERENCE_S = 10.0
ORPHAN_WINDOW_S = 15.0

# "cups" alone is a measure ("1 1/2 cups of water"); it means serving only next to straining (see _step_kind).
_SERVE_WORDS = frozenset(["serve", "served", "serving", "strain", "strained", "plate", "plated", "pour_into"])
_PREP_WORDS = frozenset(
    ["chop", "chopped", "slice", "sliced", "grate", "grated", "rinse", "rinsed", "wash", "washed", "soak", "soaked", "crush", "crushed", "peel", "peeled", "measure", "cut", "dice", "diced", "mince", "minced", "knead", "grind", "ground"]
)
_COOK_WORDS = frozenset(
    ["add", "added", "heat", "heated", "boil", "boiled", "boiling", "saute", "sauteed", "fry", "fried", "cook", "cooked", "simmer", "simmered", "stir", "stirring", "roast", "roasted", "temper", "tempered", "splutter", "spluttered", "reduce", "reduction", "thick"]
)
_ASSEMBLE_WORDS = frozenset(["garnish", "toss", "tossed", "assemble", "mix", "mixed", "finish"])
_REST_WORDS = frozenset(["rest", "resting", "ferment", "fermented", "overnight"])
_HERB_CATEGORIES = frozenset({"herb", "herbs", "garnish", "leafy_green", "leaves", "aromatic_leaf"})
_FRACTIONS = {0.125: "⅛", 0.25: "¼", 0.5: "½", 0.75: "¾", 0.33: "⅓", 0.67: "⅔"}
_UNIT_LABELS = {
    "chammach": "chammach (spoon)", "tbsp": "tbsp", "tsp": "tsp", "katori": "katori", "cup": "cup", "l": "litre",
    "ml": "ml", "g": "g", "kg": "kg", "chutki": "pinch", "pinch": "pinch", "dhaar": "drizzle", "mutthi": "mutthi (fistful)",
    "inch": "inch", "glass": "glass", "karchi": "ladle", "piece": "", "kali": "", "to_taste": "to taste",
}


# ───────────────────────────── context ─────────────────────────────


class IngredientPlan(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    track: IngredientTrack
    ingredient_id: str
    parts: list[FusedQuantity] = Field(default_factory=list)
    fractions: list[float] = Field(default_factory=list)
    quantity: Quantity
    prep: Prep | None = None
    conflict: bool = False
    needs_question: bool = False
    question_reason: str | None = None
    question_t: float | None = None
    question_quote: str | None = None


class QuestionDraft(BaseModel):
    key: str
    question: str
    question_native: str | None = None
    field_path: str | None = None
    t: float | None = None
    priority: int = 3
    sensitivity_rank: int = 3
    conflict: bool = False
    ingredient_id: str | None = None
    reason: str | None = None


class BuildResult(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    graph: RecipeGraph
    draft: RecipeGraph
    timeline: MergedTimeline
    plans: list[IngredientPlan] = Field(default_factory=list)
    questions: list[QuestionDraft] = Field(default_factory=list)
    enrichment: dict[str, Any] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)


# ───────────────────────────── public API ─────────────────────────────


def build_recipe_graph(
    witnesses: Mapping[str, WitnessEnvelope | dict[str, Any]],
    *,
    catalog: CatalogStore,
    settings: Settings,
    bedrock: BedrockClient | None = None,
    router: JevRouter | None = None,
    prep: Any = None,
    dish_hint: str | None = None,
    servings_hint: float | None = None,
    languages: list[str] | None = None,
    offline: bool = False,
    modality: str | None = None,
    transcript_override: str | None = None,
) -> RecipeGraph:
    """Build a validated Recipe Graph from witness envelopes (see module docs for the 3 steps)."""
    return build_recipe_graph_with_context(
        witnesses, catalog=catalog, settings=settings, bedrock=bedrock, router=router, prep=prep,
        dish_hint=dish_hint, servings_hint=servings_hint, languages=languages, offline=offline,
        modality=modality, transcript_override=transcript_override,
    ).graph


def build_recipe_graph_with_context(
    witnesses: Mapping[str, WitnessEnvelope | dict[str, Any]],
    *,
    catalog: CatalogStore,
    settings: Settings,
    bedrock: BedrockClient | None = None,
    router: JevRouter | None = None,
    prep: Any = None,
    dish_hint: str | None = None,
    servings_hint: float | None = None,
    languages: list[str] | None = None,
    offline: bool = False,
    modality: str | None = None,
    transcript_override: str | None = None,
) -> BuildResult:
    envs = coerce_envelopes(witnesses)
    live = {n: e for n, e in envs.items() if usable(e)}
    capture_id = (
        getattr(prep, "capture_id", None)
        or next((e.capture_id for e in envs.values() if e.capture_id), None)
        or "c_unknown"
    )
    mode = modality or getattr(prep, "modality", None) or detect_modality(live)
    if mode not in ("video", "audio_only"):
        mode = detect_modality(live)
    transcript = transcript_from_text(transcript_override) if transcript_override else None
    timeline = merge_witnesses(
        live, catalog=catalog, transcript=transcript, dish_hint=dish_hint, servings_hint=servings_hint,
        modality=mode, languages=languages, router=router, capture_id=capture_id,
    )
    builder = _DeterministicBuilder(timeline, catalog=catalog, envs=envs, prep=prep, languages=languages,
                                    written=transcript_override is not None and not live)
    draft = builder.build()
    result = BuildResult(graph=draft, draft=draft, timeline=timeline, plans=builder.plans,
                         questions=builder.questions, warnings=list(timeline.warnings))

    online = not offline and bedrock is not None and not getattr(bedrock, "dry_run", True)
    graph = draft
    if online:
        try:
            graph, result.enrichment = _enrich(draft, builder, settings=settings, bedrock=bedrock, router=router)  # type: ignore[arg-type]
        except Exception as err:  # enrichment is best-effort; the draft is always valid
            log.warning("Nova enrichment failed, keeping deterministic draft: %s", err)
            result.enrichment = {"status": f"fallback_error:{type(err).__name__}"}
            result.warnings.append(f"nova enrichment failed: {err}"[:300])
            graph = draft
    graph = _finalize(graph, builder, envs=envs, enrichment=result.enrichment, bedrock=bedrock)
    errors = validate_recipe_graph(graph)
    if errors:
        result.warnings.append(f"final graph invalid, falling back to draft: {errors[:3]}")
        graph = _finalize(draft, builder, envs=envs, enrichment={"status": "fallback_invalid"}, bedrock=bedrock)
        errors = validate_recipe_graph(graph)
    if errors:  # pragma: no cover - the builder only emits schema-valid structures
        graph = _repair_or_minimal(graph, builder)
    assert not validate_recipe_graph(graph), "orchestrator produced an invalid Recipe Graph"
    result.graph = graph
    return result


# ───────────────────────────── formatting ─────────────────────────────


def fmt_number(value: float | None) -> str:
    if value is None:
        return ""
    whole = math.floor(value + 1e-9)
    frac = round(value - whole, 2)
    glyph = next((g for f, g in _FRACTIONS.items() if abs(frac - f) < 0.03), None)
    if glyph:
        return f"{whole}{glyph}" if whole else glyph
    if abs(value - round(value)) < 0.05:
        return str(int(round(value)))
    return f"{value:.1f}".rstrip("0").rstrip(".")


def fmt_quantity(q: Quantity) -> str:
    """Kitchen-readable amount, e.g. ``"1 cup (~240 ml)"``, ``"2"``, ``"to taste"``.

    Amounts snap to what a cook can actually measure (quarter/half spoons, crisp grams and
    ml) with :func:`round_kitchen_qty` -- the same rounding already used for the ingredient
    list's ``quantity.display`` -- rather than a plain decimal, which after a non-linear
    scale-up/down easily lands on something unmeasurable like "0.234 tsp" or "1.4 tbsp".
    """
    if q.value is None and q.ml is None and q.g is None and q.count is None:
        return "to taste" if q.to_taste else "some"
    unit = q.unit or ""
    if unit == "to_taste":
        return "to taste"
    if unit in ("piece", "kali", "") and (q.count or q.value):
        n = q.count or q.value
        return fmt_number(round(n) if n >= 2 else n)  # nobody adds 5.2 cardamom pods
    value = q.value
    if value is not None and unit in ("tsp", "tbsp", "chammach") and 0 < value < 0.09375:
        return "a pinch"  # too little for even an eighth-spoon
    if value is not None and value > 0 and unit in ("tsp", "tbsp"):
        # A big batch's spoon count steps up to a bigger unit a cook would actually reach
        # for ("40 tbsp" -> "2½ cups"); promote_spoon_unit's text already names whichever
        # unit that ends up being, so it is used as-is rather than rebuilt below under the
        # original (possibly now wrong) unit label.
        text = promote_spoon_unit(value, unit)[2]
        return f"{text} (~{fmt_number(q.ml)} ml)" if q.ml else text
    if value is not None and value > 0 and unit not in ("", "piece", "kali"):
        value = round_kitchen_qty(value, unit)[0]
    if unit in ("ml", "g"):
        return f"{fmt_number(value)} {unit}"
    label = _UNIT_LABELS.get(unit, unit)
    text = f"{fmt_number(value)} {label}".strip()
    if unit in ("chutki", "pinch", "dhaar"):
        return f"a {label}" if (value or 1) <= 1 else text
    if unit in ("inch", "cm", "kg") and q.g:
        text += f" (~{fmt_number(q.g)} g)"
    elif q.ml and unit not in ("l",):
        text += f" (~{fmt_number(q.ml)} ml)"
    return text


METRIC_UNIT = re.compile(r"\b(?:ml|g|gm|kg|l|grams?|litres?|liters?)\b", re.I)


def spoken_amount(q: Quantity) -> str:
    """``fmt_quantity`` without the "(~240 ml)" / "(~7 g)" conversions: mom's questions never show ml (docs/mom-ux.md)."""
    return re.sub(r" \(~[^)]*\)", "", fmt_quantity(q))


def input_amount(q: Quantity, fraction: float) -> str:
    """The amount a step uses of an ingredient, as written in its instruction (``fmt_quantity`` of the share)."""
    if fraction < 0.999 and (q.ml or q.g or q.count):
        q = q.model_copy(update={
            "value": None if q.value is None else q.value * fraction,
            "ml": None if q.ml is None else q.ml * fraction,
            "g": None if q.g is None else q.g * fraction,
            "count": None if q.count is None else q.count * fraction,
        })
    return fmt_quantity(q)


def short_name(name: str, ingredient_id: str | None = None) -> str:
    """Readable everyday name: "Fresh flat-leaf / curly parsley" -> "parsley"."""
    base = (strip_parenthetical(name) or name).strip()
    spoken_id = (ingredient_id or "").replace("_", " ").strip()
    base_words = base.lower().split()
    if spoken_id and (" / " in base or "/" in base or (
            len(base_words) > 2 and all(w in base_words for w in spoken_id.split()))):
        return spoken_id
    return base.split(" / ")[0].strip()


def _sentence(text: str) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    if not text:
        return ""
    text = text[0].upper() + text[1:]
    return text if text[-1] in ".!?" else text + "."


def _join(items: list[str]) -> str:
    items = [i for i in items if i]
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def _humanize(label: str) -> str:
    words = label.replace("_", " ").strip()
    return words[:1].upper() + words[1:] if words else "Step"


# ───────────────────────────── deterministic builder ─────────────────────────────


class _DeterministicBuilder:
    def __init__(
        self,
        tl: MergedTimeline,
        *,
        catalog: CatalogStore,
        envs: Mapping[str, WitnessEnvelope],
        prep: Any = None,
        languages: list[str] | None = None,
        written: bool = False,
    ) -> None:
        self.tl = tl
        self.written = written  # a pasted recipe page: no timestamps, nothing "said", no other witnesses
        self.catalog = catalog
        self.resolver = get_resolver(catalog)
        self.envs = envs
        self.prep = prep
        self.languages = self._languages(languages)
        self.plans: list[IngredientPlan] = []
        self.questions: list[QuestionDraft] = []
        self.step_of_event: dict[tuple[str, int], int] = {}
        self.ingredient_index: dict[str, int] = {}
        self.toolchain: OrchestratorToolchain | None = None

    # ── languages ──

    def _languages(self, languages: list[str] | None) -> list[str]:
        if languages:
            return [str(lang) for lang in languages if str(lang).strip()] or ["und"]
        mix = self.tl.speech.language_mix if self.tl.speech else "unknown"
        return {
            "hinglish": ["hi-IN", "en-IN"], "hi": ["hi-IN"], "mr": ["mr-IN", "hi-IN"], "en": ["en-IN"],
            "kanglish": ["kn-IN", "en-IN"], "kn": ["kn-IN"], "ta": ["ta-IN"], "te": ["te-IN"],
        }.get(mix, ["und"])

    @property
    def primary_lang(self) -> str:
        return lang_code(self.languages[0]) if self.languages else "und"

    # ── build ──

    def build(self) -> RecipeGraph:
        self._fuse_all()
        ingredients = self._ingredients()
        equipment = self._equipment()
        steps, intermediates, edges = self._steps(ingredients, equipment)
        self._collect_questions(ingredients)
        questions = self._open_questions()
        steps = compile_step_checks(steps, ingredients, self.catalog, sources=self._check_sources(ingredients))
        meta = self._meta(ingredients, questions)
        graph = RecipeGraph(
            meta=meta,
            ingredients=ingredients,
            equipment=equipment or None,
            intermediates=intermediates or None,
            steps=steps,
            edges=edges,
            open_questions=questions or None,
            provenance=Provenance(pipeline_version=PIPELINE_VERSION),
        )
        return graph

    # ── fusion ──

    def _fuse_event(self, track: IngredientTrack, event: AdditionEvent, *, with_prior: bool,
                    reference: dict[str, FusedQuantity] | None = None, relative_ref: str | None = None) -> FusedQuantity:
        cues = list(event.cues)
        if with_prior and track.prior_cue is not None:
            cues.append(track.prior_cue)
        typical_small = None
        unit = (self.catalog.get_unit(track.default_unit) if track.default_unit else None) or {}
        if unit.get("ml_nominal"):
            typical_small = float(unit["ml_nominal"])
        return fuse_ingredient_quantity(
            cues,
            density_g_per_ml=track.density,
            reference_ml=reference,  # type: ignore[arg-type]
            relative_ref=relative_ref,
            relative_factor=event.relative_factor or 1.0,
            typical_piece_g=track.piece_g,
            sensitivity=track.sensitivity,
            typical_small_ml=typical_small,
            ambiguous_unit=event.ambiguous_unit,
            prior_mid_ml=track.prior_mid_ml,
            display_mass=self._phase(track) == "solid" and track.density is not None,
        )

    def _fuse_all(self) -> None:
        used: set[str] = set()
        fused_by_key: dict[str, FusedQuantity] = {}
        pending_relative: list[tuple[IngredientPlan, int]] = []
        for track in self.tl.tracks:
            if not track.events:
                continue
            single = len(track.events) == 1
            parts = [self._fuse_event(track, event, with_prior=single) for event in track.events]
            plan = IngredientPlan(track=track, ingredient_id=unique_key(track.key, used), parts=parts,
                                  quantity=parts[0].quantity)
            self.plans.append(plan)
            relative = [i for i, event in enumerate(track.events) if event.relative_kind]
            pending_relative += [(plan, i) for i in relative]
            if not relative:
                fused_by_key[track.key] = parts[-1]

        # Second pass: "utna hi doodh" takes the latest compatible ingredient said before it.
        for plan, i in pending_relative:
            track = plan.track
            event = track.events[i]
            ref = self._relative_reference(track, event, fused_by_key)
            if ref is None:
                continue
            event.relative_ref = ref
            plan.parts[i] = self._fuse_event(track, event, with_prior=len(track.events) == 1,
                                             reference=fused_by_key, relative_ref=ref)
            quote = next((m.said_as for m in event.mentions if m.relative_kind), None)
            for ev in plan.parts[i].evidence:
                if ev.detail and ev.detail.get("relative_ref") == ref:
                    ev.t = max(0.0, event.t)
                    ev.quote = quote

        for plan in self.plans:
            self._settle_quantity(plan)

    @staticmethod
    def _phase(track: IngredientTrack) -> str:
        """Physical class for "utna hi" matching: liquid (water/milk), fat, or solid."""
        category = (track.category or "").lower()
        if category in ("liquid", "dairy") and (track.density is None or track.density >= 0.9):
            return "liquid"
        if category in ("fat", "oil"):
            return "fat"
        return "solid"

    def _relative_reference(self, track: IngredientTrack, event: AdditionEvent,
                            fused: dict[str, FusedQuantity]) -> str | None:
        rel_t = next((m.t for m in event.mentions if m.relative_kind), event.t)
        phase = self._phase(track)
        best: tuple[float, str] | None = None
        for other in self.tl.tracks:
            if other.key == track.key or other.key not in fused or self._phase(other) != phase:
                continue
            q = fused[other.key].quantity
            if q.ml is None and q.g is None:
                continue
            times = [m.t for m in other.mentions if m.t <= rel_t and not m.weak]
            if times and (best is None or max(times) > best[0]):
                best = (max(times), other.key)
        return best[1] if best else None

    def _settle_quantity(self, plan: IngredientPlan) -> None:
        track = plan.track
        parts = plan.parts
        if len(parts) == 1:
            plan.quantity, plan.fractions = parts[0].quantity.model_copy(deep=True), [1.0]
        else:
            plan.quantity, plan.fractions = sum_split_quantities(parts)
        plan.conflict = any(p.conflict for p in parts)
        reasons = [p.question_reason for p in parts if p.needs_question and p.question_reason]
        order = ["conflict", "prior_outlier", "ambiguous_unit", "vague_high_sensitivity", "low_confidence",
                 "missing_quantity"]
        plan.question_reason = min(reasons, key=order.index) if reasons else None
        # She said a precise amount ("2 tsp of sugar"): reading it back to her is noise, however noisy the ASR.
        stated = [m for e in track.events for m in e.mentions if m.channel == "speech" and m.has_quantity
                  and not m.vague_kind and not m.ambiguous_unit and not m.relative_kind and not m.weak]
        if plan.question_reason == "low_confidence" and stated and not plan.conflict:
            plan.question_reason = None
        plan.needs_question = plan.question_reason is not None
        q = plan.quantity
        # Garnish herbs said without an amount are cooked "by eye": to taste, not a question.
        if (q.value is None and q.ml is None and q.g is None and q.count is None and not q.to_taste
                and track.sensitivity == "low" and (track.category or "") in _HERB_CATEGORIES):
            plan.quantity = q.model_copy(update={"to_taste": True, "unit": "to_taste", "confidence": 0.5})
            plan.needs_question, plan.question_reason = False, None
        idx = next((i for i, p in enumerate(parts) if p.needs_question), 0)
        event = track.events[idx]
        spoken = [m for m in event.mentions if m.channel == "speech" and m.said_as and not m.detail.get("deictic")]
        # Quote the words the question is about: the vague claim in a conflict, else the first amount.
        quoted = next((m for m in spoken if m.vague_kind == "small"), None) if plan.conflict else None
        quoted = quoted or next((m for m in spoken if m.cues), None) or (spoken[0] if spoken else None)
        plan.question_t = quoted.t if quoted else event.primary_t
        plan.question_quote = quoted.said_as if quoted else None
        plan.prep = fuse_grain_prep(
            track.grain_items,
            speech_hints=track.prep_hints,
            catalog_record=track.record,
        )

    # ── ingredients ──

    def _ingredients(self) -> list[Ingredient]:
        out: list[Ingredient] = []
        for plan in self.plans:
            track = plan.track
            evidence: list[Evidence] = []
            seen: set[str] = set()
            for part in plan.parts:
                for ev in part.evidence:
                    key = json.dumps(ev.model_dump(exclude_none=True), sort_keys=True, default=str)
                    if key in seen:
                        continue
                    seen.add(key)
                    evidence.append(ev)
            for m in track.mentions:
                if m.cues:
                    continue
                key = f"{m.source}@{round(m.t, 2)}"
                if key in seen:
                    continue
                seen.add(key)
                detail: dict[str, Any] = {"channel": m.channel}
                if m.detail.get("deictic"):
                    detail["deictic"] = True
                if m.weak:
                    detail["weak"] = True
                for k in ("form", "container", "evidence"):
                    if k in m.detail:
                        detail[k] = m.detail[k]
                evidence.append(Evidence(
                    witness=m.source, t=max(0.0, m.t), t_end=max(m.t_end or m.t, m.t) if m.t_end else None,
                    quote=m.said_as or m.quote or None, confidence=max(0.0, min(1.0, m.confidence)), detail=detail,
                ))
            for g in track.grain_items:
                evidence.append(Evidence(witness="w7_geometry", t=max(0.0, float(g.get("t", 0.0))),
                                         confidence=max(0.0, min(1.0, float(g.get("confidence") or 0.5))),
                                         detail={"w7_kind": "grain", **{k: v for k, v in (g.get("data") or {}).items()
                                                                       if v is not None}}))
            # What mom said about the amount ("about 1 and 1/2 cups of water"), not every later "the water".
            spoken = [m for m in track.mentions if m.channel == "speech" and m.said_as and not m.detail.get("deictic")]
            said = []
            precise = [m for m in spoken if m.has_quantity and not m.vague_kind]
            for m in precise or [m for m in spoken if m.vague_kind or m.relative_kind] or spoken[:1]:
                if m.said_as not in said:
                    said.append(m.said_as)
            ingredient = Ingredient(
                id=plan.ingredient_id,
                catalog_ref=track.catalog_ref,
                name=track.name if track.catalog_ref else (track.name[:1].upper() + track.name[1:]),
                name_native=native_name(track.record, self.languages),
                said_as=" + ".join(said) or None,
                quantity=plan.quantity,
                prep=plan.prep,
                optional=False,
                evidence=evidence[:16] or None,
            )
            self.ingredient_index[plan.ingredient_id] = len(out)
            out.append(ingredient)
        return out

    # ── equipment ──

    def _equipment(self) -> list[Equipment]:
        out: list[Equipment] = []
        used: set[str] = set()
        for obs in self.tl.equipment:
            eid = unique_key(obs.utensil_ref or obs.name, used)
            out.append(Equipment(id=eid, utensil_ref=obs.utensil_ref, name=obs.name, capacity_ml=obs.capacity_ml,
                                 diameter_cm=obs.diameter_cm, measured=obs.measured))
        if any(t.technique == "chhanna_strain" for t in self.tl.techniques):
            beverage = (self.tl.dish_record or {}).get("category") == "beverage"
            ref = "tea_strainer" if beverage else "colander"
            rec = self.resolver.utensil(ref) or {"id": ref, "name": ref.replace("_", " ").capitalize()}
            if ref not in {e.utensil_ref for e in out}:
                out.append(Equipment(id=unique_key(ref, used), utensil_ref=rec.get("id"), name=str(rec.get("name")),
                                     measured=False))
        return out

    # ── steps ──

    def _segments(self) -> list[StepSegment]:
        segs = [s for s in self.tl.segments if s.t_end >= s.t]
        segs.sort(key=lambda s: (s.t, s.t_end))
        if segs:
            return segs
        # No segmentation witness at all: one step per cluster of additions.
        events = sorted(
            ((e.primary_t, plan.track.key) for plan in self.plans for e in plan.track.events), key=lambda x: x[0]
        )
        groups: list[list[tuple[float, str]]] = []
        for t, key in events:
            if groups and t - groups[-1][-1][0] <= 20.0:
                groups[-1].append((t, key))
            else:
                groups.append([(t, key)])
        out = []
        for i, group in enumerate(groups):
            names = [short_name(self.resolver.display_name(k)) if self.resolver.record(k) else k for _, k in group]
            out.append(StepSegment(label=f"add_{slugify(names[0])}", summary=f"Add {_join(names)}",
                                   t=group[0][0], t_end=group[-1][0] + 5.0, source="orchestrator", confidence=0.4,
                                   ingredient_refs=[k for _, k in group]))
            if i > 40:
                break
        return out

    @staticmethod
    def _prep_like(seg: StepSegment) -> bool:
        words = set(tokenize_text(f"{seg.label.replace('_', ' ')} {seg.summary}"))
        return bool(words & _PREP_WORDS) and not words & _COOK_WORDS

    def _assign(self, segs: list[StepSegment], key: str, t: float, *, added: bool = False) -> int | None:
        strict = [i for i, s in enumerate(segs) if s.t <= t < s.t_end]
        if added and not strict:
            # An addition spoken just after a prep step ("halad ek chimut daal") goes into the pot.
            following = [i for i, s in enumerate(segs) if s.t >= t and s.t - t <= ORPHAN_WINDOW_S
                         and not self._prep_like(s)]
            before = [i for i, s in enumerate(segs) if s.t_end <= t + STEP_ASSIGN_TOLERANCE_S and s.t_end > t - 3]
            if following and (not before or all(self._prep_like(segs[i]) for i in before)):
                return min(following, key=lambda i: segs[i].t)
        containing = [i for i, s in enumerate(segs)
                      if s.t - STEP_ASSIGN_TOLERANCE_S <= t < s.t_end + STEP_ASSIGN_TOLERANCE_S]
        if containing:
            best = max(containing, key=lambda i: (segs[i].t <= t < segs[i].t_end, segs[i].t))
            if key not in segs[best].ingredient_refs:
                named = [i for i, s in enumerate(segs) if key in s.ingredient_refs
                         and min(abs(s.t - t), abs(s.t_end - t)) <= STEP_NAME_PREFERENCE_S]
                if named:
                    return min(named, key=lambda i: min(abs(segs[i].t - t), abs(segs[i].t_end - t)))
            return best
        near = [(min(abs(s.t - t), abs(s.t_end - t)), i) for i, s in enumerate(segs)]
        near = [x for x in near if x[0] <= ORPHAN_WINDOW_S]
        return min(near)[1] if near else None

    def _steps(self, ingredients: list[Ingredient], equipment: list[Equipment]
               ) -> tuple[list[Step], list[Intermediate], list[Edge]]:
        segs = self._segments()
        assignments: dict[int, list[tuple[str, float]]] = {}
        orphans: list[tuple[float, str, float]] = []
        for plan in self.plans:
            for i, event in enumerate(plan.track.events):
                frac = plan.fractions[i] if i < len(plan.fractions) else 1.0
                added = any((m.add_verb or m.visual_add) and not m.weak for m in event.mentions)
                idx = self._assign(segs, plan.track.key, event.primary_t, added=added) if segs else None
                if idx is None:
                    orphans.append((event.primary_t, plan.ingredient_id, frac))
                else:
                    assignments.setdefault(idx, []).append((plan.ingredient_id, frac))
        # Additions outside every segment become their own steps, in time order.
        for t, ing_id, frac in sorted(orphans):
            name = short_name(ingredients[self.ingredient_index[ing_id]].name, ing_id)
            segs.append(StepSegment(label=f"add_{slugify(name)}", summary=f"Add {name.lower()}", t=t, t_end=t + 5.0,
                                    source="orchestrator", confidence=0.4, ingredient_refs=[ing_id]))
            assignments.setdefault(len(segs) - 1, []).append((ing_id, frac))
        order = sorted(range(len(segs)), key=lambda i: (segs[i].t, segs[i].t_end))
        if not order:
            return self._placeholder_step(), [], []

        pots = [e for e in equipment if e.utensil_ref and (e.utensil_ref in _POT_REFS or "pan" in e.utensil_ref
                                                           or "cooker" in e.utensil_ref)]
        windows = self._window_index(segs)
        cooking_started = False
        strainer = next((e for e in equipment if e.utensil_ref in ("tea_strainer", "colander")), None)
        used_ids: set[str] = set()
        steps: list[Step] = []
        for new_index, seg_i in enumerate(order):
            seg = segs[seg_i]
            inputs = [StepInput(ref=ref, amount_fraction=round(min(1.0, max(0.0, frac)), 4))
                      for ref, frac in assignments.get(seg_i, [])]
            step = self._step(new_index, seg, inputs, ingredients, pots, strainer, used_ids, windows[seg_i],
                              cooking_started=cooking_started)
            cooking_started = cooking_started or step.kind == "cook"
            steps.append(step)
        self._attach_colors(steps)
        intermediates, edges = self._dataflow(steps, segs, order, ingredients)
        return steps, intermediates, edges

    def _attach_colors(self, steps: list[Step]) -> None:
        """W7 Lab samples: "done"-like colours become the owning cook step's doneness reference."""
        for sample in sorted(self.tl.colors, key=lambda c: c.t):
            phase = (sample.phase or "done").lower()
            if phase in ("start", "initial", "raw", "before"):
                owner = next((s for s in steps if s.t and s.t.start is not None and s.t.end is not None
                              and s.t.start <= sample.t <= s.t.end), None)
                if owner is not None:
                    owner.evidence = [*(owner.evidence or []), Evidence(
                        witness=sample.source, t=max(0.0, sample.t), confidence=sample.confidence,
                        detail={"w7_kind": "color", "phase": phase, "lab": sample.lab})]
                continue
            cooks = [s for s in steps if s.kind == "cook" and s.t and s.t.start is not None and s.t.end is not None]
            owner = next((s for s in cooks if s.t.start <= sample.t <= s.t.end), None)  # type: ignore[union-attr]
            if owner is None:
                before = [s for s in cooks if s.t.end <= sample.t + 5.0 and sample.t - s.t.end <= 40.0]  # type: ignore[union-attr,operator]
                owner = max(before, key=lambda s: s.t.end) if before else None  # type: ignore[union-attr,return-value]
            if owner is None:
                continue
            # The learner compares against surround-balanced colour (AGENTS.md contract log); a self-balanced
            # sample washes out the food's hue, so it stays evidence only and never becomes the reference.
            if sample.white_balance != "self":
                done = owner.done_when or DoneWhen()
                done.color_ref_lab = [round(float(v), 2) for v in sample.lab]
                owner.done_when = done
            owner.evidence = [*(owner.evidence or []), Evidence(
                witness=sample.source, t=max(0.0, sample.t), confidence=sample.confidence,
                detail={"w7_kind": "color", "phase": phase, "lab": sample.lab,
                        "white_balance": sample.white_balance})]

    def _placeholder_step(self) -> list[Step]:
        return [Step(
            id="s1_unclear",
            index=0,
            kind="cook",
            title="Recipe unclear",
            instruction="The capture did not contain enough evidence to reconstruct the steps. "
                        "Please describe the recipe step by step.",
            evidence=[Evidence(witness="orchestrator", confidence=0.0, detail={"reason": "no_evidence"})],
        )]

    @staticmethod
    def _owner(segs: list[StepSegment], t: float, *, slack: float = 3.0) -> int | None:
        """The single step that owns an event at ``t`` (containing step, else nearest within slack)."""
        containing = [i for i, s in enumerate(segs) if s.t <= t < s.t_end]
        if containing:
            return max(containing, key=lambda i: segs[i].t)
        near = [(min(abs(s.t - t), abs(s.t_end - t)), i) for i, s in enumerate(segs)]
        near = [x for x in near if x[0] <= slack]
        return min(near)[1] if near else None

    def _window_index(self, segs: list[StepSegment]) -> dict[int, dict[str, list[Any]]]:
        index: dict[int, dict[str, list[Any]]] = {
            i: {"techniques": [], "cues": [], "tips": [], "clauses": []} for i in range(len(segs))
        }
        for field, events in (("techniques", self.tl.techniques), ("cues", self.tl.cues), ("tips", self.tl.tips)):
            for ev in events:
                owner = self._owner(segs, ev.t)
                if owner is not None:
                    index[owner][field].append(ev)
        clause_owner: dict[int, int] = {}
        for i, seg in enumerate(segs):
            for ci in seg.clause_indices:
                clause_owner[ci] = i
        for clause in self.tl.speech.clauses if self.tl.speech else []:
            owner = clause_owner.get(clause.index)
            if owner is None:
                owner = self._owner(segs, clause.start)
            if owner is not None:
                index[owner]["clauses"].append(clause)
        return index

    def _step_kind(self, seg: StepSegment, techniques: list[str], heat: str | None, *, cooking_started: bool) -> str:
        words = set(tokenize_text(f"{seg.label.replace('_', ' ')} {seg.summary}"))
        if words & _SERVE_WORDS or "chhanna_strain" in techniques and words & {"cups", "serve", "strain", "strained"}:
            return "serve"
        cooking = bool(words & _COOK_WORDS) or heat in ("low", "medium", "high")
        if words & _REST_WORDS and not cooking:
            return "rest"
        if words & _PREP_WORDS and not cooking:
            return "prep"
        if words & _ASSEMBLE_WORDS and not cooking:
            return "assemble"
        # Grinding/chopping before the pot is on is prep; once cooking started, it is an addition.
        if not cooking and not cooking_started and techniques and all(
                t in ("kaatna", "kaddukas", "kootna", "grind_paste", "bhigona_soak") for t in techniques):
            return "prep"
        return "cook"

    def _step(self, index: int, seg: StepSegment, inputs: list[StepInput], ingredients: list[Ingredient],
              pots: list[Equipment], strainer: Equipment | None, used_ids: set[str],
              window: dict[str, list[Any]], *, cooking_started: bool) -> Step:
        tech_ids: list[str] = []
        heats: list[str] = []
        for t in window["techniques"]:
            if t.technique and t.technique not in tech_ids:
                tech_ids.append(t.technique)
            if t.heat:
                heats.append(t.heat)
        heat = heats[-1] if heats else None
        kind = self._step_kind(seg, tech_ids, heat, cooking_started=cooking_started)
        names = [short_name(ingredients[self.ingredient_index[i.ref]].name, i.ref) for i in inputs
                 if i.ref in self.ingredient_index]
        if kind == "prep" and names and cooking_started:
            kind = "cook"  # "put the crushed spices in" once the pot is on is an addition, not prep
        if seg.from_speech or not seg.label or seg.source == "orchestrator":
            if seg.source == "orchestrator":
                title = _humanize(seg.label)
            else:
                verb = {"prep": "Prepare", "serve": "Serve", "rest": "Rest"}.get(kind, "Add" if names else "Cook")
                if "tadka" in tech_ids:
                    verb = "Temper"
                title = f"{verb} {_join([n.lower() for n in names[:3]])}".strip() or _humanize(seg.label)
        else:
            title = _humanize(seg.label)
        step_id = unique_key(f"s{index + 1}_{slugify(seg.label, fallback='step')[:40]}", used_ids)

        visual = list(dict.fromkeys(c.cue for c in window["cues"] if c.channel == "visual"))
        audio = list(dict.fromkeys(c.cue for c in window["cues"] if c.channel == "audio"))
        heat_tech = next((t for t in tech_ids if t in _COOKING_TECHNIQUES), None)
        if not visual and kind == "cook" and heat_tech:
            rec = self.resolver.technique(heat_tech) or {}
            cues = rec.get("visual_cues") or []
            if cues:
                visual = [str(cues[0])]
        duration = None
        span = seg.t_end - seg.t
        if kind in ("cook", "rest") and span >= 5:
            duration = Duration(expected_s=round(span, 1), range_s=[round(span * 0.7, 1), round(span * 1.4, 1)])
        done = None
        if visual or audio or duration:
            done = DoneWhen(visual=visual or None, audio=audio or None,
                            time_s=duration.expected_s if duration else None)

        instruction = self._instruction(seg, kind, inputs, ingredients, heat, visual + audio)
        quote_clauses = sorted(window["clauses"], key=lambda c: (not (c.is_tip or c.done_visual or c.heat),
                                                                 -len(c.tokens)))
        mom_quote = "; ".join(c.text for c in quote_clauses[:2])[:220] or None
        tips = [t.text for t in window["tips"] if t.kind in ("tip", "quote")][:4]
        warnings = [t.text for t in window["tips"] if t.kind == "warning"][:3]
        equipment_ids: list[str] = []
        if kind in ("cook", "rest", "assemble") and pots:
            equipment_ids.append(pots[0].id)
        if strainer is not None and ("chhanna_strain" in tech_ids or kind == "serve"):
            equipment_ids.append(strainer.id)
        evidence = [Evidence(witness=seg.source, t=max(0.0, seg.t), t_end=max(seg.t, seg.t_end),
                             quote=seg.summary[:300] or None, confidence=max(0.0, min(1.0, seg.confidence)))]
        return Step(
            id=step_id,
            index=index,
            kind=kind,  # type: ignore[arg-type]
            title=title[:120],
            instruction=instruction,
            mom_quote=mom_quote,
            t=TimeRange(start=round(seg.t, 2), end=round(max(seg.t, seg.t_end), 2)),
            duration=duration,
            heat=heat,  # type: ignore[arg-type]
            equipment=equipment_ids or None,
            inputs=inputs or None,
            techniques=tech_ids or None,
            done_when=done,
            tips=tips or None,
            warnings=warnings or None,
            evidence=evidence,
        )

    def _instruction(self, seg: StepSegment, kind: str, inputs: list[StepInput], ingredients: list[Ingredient],
                     heat: str | None, cues: list[str]) -> str:
        parts: list[str] = []
        if seg.summary and not seg.from_speech and seg.source != "orchestrator":
            parts.append(_sentence(seg.summary))
        items: list[str] = []
        for inp in inputs:
            ing = ingredients[self.ingredient_index[inp.ref]] if inp.ref in self.ingredient_index else None
            if ing is None:
                continue
            amount = input_amount(ing.quantity, inp.amount_fraction)
            name = short_name(ing.name, ing.id).lower()
            cut = (ing.prep.cut or "").replace("_", " ") if ing.prep else ""
            if amount in ("to taste", "some"):
                phrase = f"{name} ({amount})"
            elif amount.startswith("a ") and len(amount.split()) == 2:
                phrase = f"{amount} of {name}"  # "a pinch of hing"
            else:
                phrase = f"{amount} {name}".strip()
            items.append(f"{phrase}, {cut}" if cut and cut not in name else phrase)
        if items:
            verb = "Prepare" if kind == "prep" else "Add"
            parts.append(f"{verb} {_join(items)}.")
        if heat and kind != "prep":
            parts.append(f"Keep the heat {heat}.")
        if cues and kind != "prep":
            parts.append(f"Cook until {_join(cues)}.")
        if not parts:
            parts.append(_sentence(seg.summary) or "Continue cooking.")
        return " ".join(parts)[:900]

    def _dataflow(self, steps: list[Step], segs: list[StepSegment], order: list[int], ingredients: list[Ingredient]
                  ) -> tuple[list[Intermediate], list[Edge]]:
        used: set[str] = set()
        intermediates: list[Intermediate] = []
        edges: list[Edge] = []
        main = [i for i, s in enumerate(steps) if s.kind != "prep"]
        for a, b in zip(main, main[1:], strict=False):
            src = steps[a]
            iid = unique_key(f"{slugify(src.title or src.id)[:50]}_mix", used)
            intermediates.append(Intermediate(id=iid, name=f"{src.title or 'Cooked'} (in progress)", produced_by=src.id))
            src.outputs = [*(src.outputs or []), iid]
            steps[b].inputs = [*(steps[b].inputs or []), StepInput(ref=iid)]
        for i, step in enumerate(steps):
            if step.kind != "prep" or not step.inputs:
                continue
            refs = {inp.ref for inp in step.inputs}
            later = [j for j in main if j > i]
            consumer = next((j for j in later if refs & set(segs[order[j]].ingredient_refs)), None)
            if consumer is None:
                consumer = later[0] if later else None
            if consumer is None:
                continue
            names = [short_name(ingredients[self.ingredient_index[r]].name, r).lower() for r in refs
                     if r in self.ingredient_index]
            iid = unique_key(f"prepped_{'_'.join(sorted(slugify(r) for r in refs))[:50]}", used)
            intermediates.append(Intermediate(id=iid, name=f"Prepared {_join(sorted(names))}", produced_by=step.id))
            step.outputs = [*(step.outputs or []), iid]
            steps[consumer].inputs = [*(steps[consumer].inputs or []), StepInput(ref=iid)]
            if consumer != i + 1:
                edges.append(Edge(**{"from": step.id, "to": steps[consumer].id, "kind": "waits_for"}))
        for a in range(len(steps) - 1):
            kind = "parallel_ok" if steps[a].kind == "prep" and steps[a + 1].kind == "prep" else "sequence"
            edges.insert(a, Edge(**{"from": steps[a].id, "to": steps[a + 1].id, "kind": kind}))
        return intermediates, edges

    # ── questions ──

    def _collect_questions(self, ingredients: list[Ingredient]) -> None:
        dish_name = (self.tl.dish_record or {}).get("name") or "this dish"
        for plan in self.plans:
            if not plan.needs_question:
                continue
            idx = self.ingredient_index[plan.ingredient_id]
            ing = ingredients[idx]
            track = plan.track
            sens = track.sensitivity or "medium"
            name = short_name(ing.name, ing.id).lower()
            native_word = self._native_word(track) or name
            at = format_time(plan.question_t)
            said = plan.question_quote
            q = plan.quantity
            amount = spoken_amount(q)
            amount_of = amount if re.fullmatch(r"[\d.½¼¾⅓⅔ ]+", amount) else f"{amount} of"  # "1 ginger", "1 cup of milk"
            metric = bool(METRIC_UNIT.search(amount))  # only ever measured in g or ml: mom's side never shows those
            reason = plan.question_reason or "low_confidence"
            if reason == "low_confidence" and plan.track.unknown and not any(
                    m.channel == "visual" for m in track.mentions):
                reason = "unknown_identity"
            elif reason == "low_confidence" and any(e.ambiguous_unit for e in track.events):
                reason = "ambiguous_unit"
            if reason == "unknown_identity":
                text = (f"The recipe says '{said or name}'. Which {name} exactly do you use?" if self.written
                        else f"At {at} you said '{said or name}'. Which {name} exactly did you use?")
                priority = 4
                native = self._native("which", native_word, at, said)
                self.questions.append(QuestionDraft(
                    key=f"q_{plan.ingredient_id}"[:64], question=text, question_native=native,
                    field_path=f"/ingredients/{idx}/name", t=plan.question_t, priority=priority,
                    sensitivity_rank=3, conflict=False, ingredient_id=plan.ingredient_id, reason=reason,
                ))
                continue
            if reason == "conflict":
                meas = next((c for e in track.events for c in e.cues if c.source in ("geometry", "hand_pour")), None)
                meas_text = ""
                if meas is not None and meas.ml:
                    meas_text = "the camera saw a different amount"  # mom-ux: no ml on her side
                else:
                    meas_text = "something else suggests a different amount"
                if self.written:
                    text = f"The recipe gives two amounts for {name}. How much do you use?"
                elif meas is not None and meas.ml and said:
                    text = f"At {at} you said '{said}', but {meas_text} of {name}. How much {name} did you actually add?"
                else:
                    text = (f"At {at} you said '{said}', but {meas_text}. How much {name} did you actually add?"
                            if said else f"The {name} amount is unclear. How much {name} did you add?")
                priority = 1 if sens == "high" else 2
                native = self._native("conflict", native_word, at, said)
            elif reason == "prior_outlier":
                text = (f"The {name} amount looks unusual for {dish_name}. How much {name} did you use?" if metric
                        else f"{amount_of} {name} is unusual for {dish_name}. Can you confirm how much you used?")
                priority = 1 if sens == "high" else 2
                native = self._native("confirm", native_word, at, said)
            elif reason == "ambiguous_unit":
                text = (f"The recipe says '{said}'. Is that a small teaspoon or a big tablespoon of {name}?"
                        if self.written else f"At {at} you said '{said}'. Was that a small teaspoon or a big "
                        f"tablespoon of {name}?")
                priority = 2 if sens == "high" else (3 if sens == "medium" else 4)
                native = self._native("spoon", native_word, at, said)
            elif reason == "vague_high_sensitivity":
                text = (f"The recipe says '{said}' for {name}. Roughly how much do you use, in spoons or pinches?"
                        if self.written else
                        f"At {at} you said '{said}' for {name}. Roughly how much is that, in spoons or pinches?")
                priority = 2
                native = self._native("vague", native_word, at, said)
            elif reason == "missing_quantity":
                if track.silent:
                    text = (f"At {at} something was added without being named; it looked like {name}. "
                            f"How much did you add?")
                else:
                    text = (f"The recipe doesn't say how much {name}. How much do you use?" if self.written
                            else f"How much {name} did you use (at {at})?")
                priority = {"high": 3, "medium": 4}.get(sens, 5)
                native = self._native("missing", native_word, at, said)
            else:
                text = (f"How much {name} did you use?" if metric
                        else f"We estimated {amount_of} {name}. Is that about right?")
                priority = 3 if sens == "high" else 4
                native = self._native("confirm", native_word, at, said)
            self.questions.append(QuestionDraft(
                key=f"q_{plan.ingredient_id}"[:64], question=text, question_native=native,
                field_path=f"/ingredients/{idx}/quantity", t=plan.question_t, priority=priority,
                sensitivity_rank=SENSITIVITY_RANK.get(sens, 3), conflict=plan.conflict,
                ingredient_id=plan.ingredient_id, reason=reason,
            ))
        for d in self.tl.unresolved_deictic:
            at = format_time(d.t)
            self.questions.append(QuestionDraft(
                key=f"q_unnamed_{int(d.t)}", question=f"At {at} you said '{d.said_as or d.quote}'. What did you add?",
                question_native=self._native("what", "", at, d.said_as), t=d.t, priority=3, reason="deictic",
            ))
        if not self.plans and not self.tl.segments:
            self.questions.append(QuestionDraft(
                key="q_recipe", question="We could not make out the recipe from this capture. "
                                         "Can you tell us the ingredients and steps?", priority=1, reason="no_evidence"))

    def _native_word(self, track: IngredientTrack) -> str | None:
        """The cook's own word for an ingredient: what she said, else a romanized catalog synonym."""
        for m in track.mentions:
            if m.channel == "speech" and not m.detail.get("deictic") and m.said_as:
                surface = next((w for w in tokenize_text(m.said_as) if self.resolver.resolve_exact(w)), None)
                if surface:
                    return surface
        synonyms = (track.record or {}).get("synonyms") or {}
        for term in synonyms.get(self.primary_lang, []) if isinstance(synonyms, dict) else []:
            if isinstance(term, str) and term.isascii():
                return term
        return None

    def _native(self, kind: str, name: str, at: str, said: str | None) -> str | None:
        lang = self.primary_lang
        said = said or ""
        if lang in ("hi", "en") and "hi-IN" not in self.languages:
            return None
        if lang == "mr":
            templates = {
                "conflict": f"{at} la tumhi '{said}' mhanalat, pan maap vegla aala. {name} kiti ghatla?",
                "spoon": f"{at} la '{said}': lahan chamcha ki motha chamcha?",
                "vague": f"{at} la '{said}': saadharan kiti, chamche ki chimoot?",
                "missing": f"{name} kiti ghatla?",
                "confirm": f"{name} itka barobar aahe ka?",
                "what": f"{at} la '{said}': tumhi kay ghatla?",
                "which": f"{at} la '{said}': nakki konta {name} vaparla?",
            }
        else:
            templates = {
                "conflict": f"{at} par aapne '{said}' kaha, par naap kuch aur dikha. {name} asal mein kitna daala?",
                "spoon": f"{at} par '{said}' — chhota chammach (chai wala) ya bada chammach?",
                "vague": f"{at} par '{said}' — lagbhag kitna, chammach mein ya chutki mein?",
                "missing": f"{name} kitna daala tha?",
                "confirm": f"{name} itna sahi hai na?",
                "what": f"{at} par '{said}' — aapne kya daala tha?",
                "which": f"{at} par '{said}' — kaun si {name} daali thi?",
            }
        return templates.get(kind)

    def _open_questions(self) -> list[OpenQuestion]:
        ordered = sorted(self.questions, key=lambda q: (q.priority, q.sensitivity_rank, not q.conflict,
                                                        q.t if q.t is not None else math.inf))
        used: set[str] = set()
        out: list[OpenQuestion] = []
        for q in ordered[:MAX_QUESTIONS]:
            qid = unique_key(q.key, used)
            q.key = qid
            out.append(OpenQuestion(id=qid, question=q.question, question_native=q.question_native,
                                    field_path=q.field_path, t=None if q.t is None else round(max(0.0, q.t), 2),
                                    priority=q.priority, status="open"))
        return out

    def _check_sources(self, ingredients: list[Ingredient]) -> dict[str, str]:
        sources: dict[str, str] = {}
        warn_tips = [t for t in self.tl.tips if t.kind == "warning"]
        for ing in ingredients:
            words = set(tokenize_text(ing.said_as or "")) | set(tokenize_text(ing.name))
            match = next((t for t in warn_tips if words & set(tokenize_text(t.text))), None)
            if match:
                sources[ing.id] = f"mom: {match.text}"[:200]
        return sources

    # ── meta ──

    def _meta(self, ingredients: list[Ingredient], questions: list[OpenQuestion]) -> Meta:
        tl = self.tl
        dish = tl.dish_record or {}
        hint = clean_dish_hint(tl.dish_hint)
        if dish.get("name"):
            title = str(dish["name"])
        elif hint:
            title = hint[:1].upper() + hint[1:]
        elif tl.hypothesis and tl.hypothesis.get("title"):
            title = str(tl.hypothesis["title"])
        else:
            title = "Untitled recipe"
        confidences = [i.quantity.confidence for i in ingredients]
        confidence = round(sum(confidences) / len(confidences), 3) if confidences else 0.1
        source_type = getattr(self.prep, "source_type", None) or "recording"
        if source_type not in ("recording", "youtube", "web", "manual"):
            source_type = "recording"
        uri = getattr(self.prep, "source_uri", None)
        festival = [str(t) for t in (dish.get("festival_tags") or []) if str(t).strip()]
        return Meta(
            id=f"r_{slugify(tl.capture_id, fallback='capture')}",
            title=title,
            dish_ref=tl.dish_ref,
            cuisine=dish.get("cuisine"),
            region=dish.get("region"),
            festival_tags=festival or None,
            languages=self.languages,
            servings_base=max(0.5, float(tl.servings_base or 2.0)),
            total_time_s=round(tl.duration_s, 1) if tl.duration_s else None,
            source=Source(type=source_type, modality=tl.modality, capture_id=tl.capture_id, uri=uri or None),  # type: ignore[arg-type]
            status="needs_answers" if questions else "draft",
            confidence=confidence,
        )


_COOKING_TECHNIQUES = frozenset(
    ["ubaalna", "bhunna", "tadka", "kadhna", "simmer", "saute", "dry_roast", "talna", "shallow_fry", "stir_fry", "caramelize", "dheemi_aanch", "pressure_cook", "dum", "baghar"]
)
_POT_REFS = frozenset(
    ["patila", "kadhai", "saucepan_small", "saucepan_large", "degchi", "handi", "wok", "tawa", "frying_pan", "cast_iron_skillet", "uruli", "pressure_cooker_2l", "pressure_cooker_3l", "pressure_cooker_5l"]
)


# ───────────────────────────── Step 2: Nova enrichment ─────────────────────────────

_ENRICH_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "title_native": {"type": ["string", "null"]},
        "steps": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "title": {"type": "string"},
                    "instruction": {"type": "string"},
                    "instruction_native": {"type": ["string", "null"]},
                    "tips": {"type": "array", "items": {"type": "string"}},
                    "warnings": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["id"],
            },
        },
        "ingredients": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "name": {"type": "string"},
                    "name_native": {"type": ["string", "null"]},
                    "catalog_ref": {"type": ["string", "null"]},
                },
                "required": ["id"],
            },
        },
        "questions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "question": {"type": "string"},
                    "question_native": {"type": ["string", "null"]},
                },
                "required": ["id"],
            },
        },
    },
    "required": ["steps"],
}

_SYSTEM = (
    "You are the Andaaz capture orchestrator. You turn a home cook's recorded recipe into clear, faithful "
    "instructions. Rules: never invent ingredients, amounts or steps; keep every id exactly as given; keep "
    "the cook's own words where they carry meaning; quantities and structure are already decided and must "
    "not change. You may call tools to check evidence before writing. Write question_native in the cook's "
    "language (romanized is fine) when you can."
)


def _tier_model(settings: Settings, tier: str) -> tuple[str, str | None]:
    if tier == "nova_lite":
        return settings.model_nova_lite, None
    if tier == "nova_pro_high":
        return settings.model_nova_pro, "high"
    return settings.model_nova_pro, "low"


def _state_summary(graph: RecipeGraph, builder: _DeterministicBuilder) -> str:
    unsure = [p for p in builder.plans if p.needs_question]
    return (
        f"modality={builder.tl.modality}; dish={builder.tl.dish_ref or 'unknown'}; "
        f"ingredients={len(graph.ingredients)}; steps={len(graph.steps)}; uncertain={len(unsure)}; "
        f"conflicts={sum(1 for p in unsure if p.conflict)}; transcript_chars="
        f"{len(builder.tl.transcript.text) if builder.tl.transcript else 0}; "
        f"languages={','.join(builder.languages)}"
    )


def _enrich(
    draft: RecipeGraph,
    builder: _DeterministicBuilder,
    *,
    settings: Settings,
    bedrock: BedrockClient,
    router: JevRouter | None,
) -> tuple[RecipeGraph, dict[str, Any]]:
    tl = builder.tl
    capture_id = tl.capture_id
    if router is None:
        from andaaz_common.router import JevRouter

        router = JevRouter(settings, bedrock=bedrock, ledger=getattr(bedrock, "ledger", None))
    text_only = bool(getattr(settings, "nova_text_only", False))
    # In text-only mode, tell the toolchain and J5 the capture is audio_only: both already refuse
    # inspect_clip/second_opinion/inspect_frames/measure (VISUAL_TOOLS) and map those escalations to
    # ask_mom in that mode, so this alone keeps Nova off video without a second gate to keep in sync.
    escalation_modality = "audio_only" if text_only else tl.modality
    log_info: dict[str, Any] = {"status": "started", "probes": [], "tool_calls": [], "models": [],
                                 "nova_text_only": text_only}

    # J1: model tier.
    tier_decision = router.route_tier(_state_summary(draft, builder), needs_strict_schema=True, capture_id=capture_id)
    tier = str(tier_decision.answers.get("tier") or "nova_pro_low")
    model_id, effort = _tier_model(settings, tier)
    bedrock.assert_model_allowed(model_id)
    log_info.update(tier=tier, tier_provider=tier_decision.provider, model_id=model_id, reasoning_effort=effort)

    toolchain = OrchestratorToolchain(catalog=builder.catalog, timeline=tl, witnesses=builder.envs, settings=settings,
                                      bedrock=bedrock, router=router, prep=builder.prep,
                                      modality=escalation_modality, capture_id=capture_id)
    builder.toolchain = toolchain

    # J5: one targeted probe per uncertain ingredient.
    graph = draft.model_copy(deep=True)
    qmap = {q.field_path: q for q in graph.open_questions or [] if q.field_path}
    for plan in [p for p in builder.plans if p.needs_question][:MAX_ESCALATIONS]:
        idx = builder.ingredient_index[plan.ingredient_id]
        state = (f"ingredient={plan.track.name}; reason={plan.question_reason}; conflict={plan.conflict}; "
                 f"said={plan.question_quote!r}; amount={fmt_quantity(plan.quantity)}; "
                 f"sensitivity={plan.track.sensitivity}; quantity={plan.quantity.model_dump(exclude_none=True)}")
        decision = router.route_escalation(state, modality=escalation_modality, capture_id=capture_id)
        action = str(decision.answers.get("escalate") or "accept")
        t = plan.question_t or 0.0
        probe: dict[str, Any] = {"ingredient": plan.ingredient_id, "action": action, "provider": decision.provider}
        question_text = f"How much {short_name(plan.track.name, plan.track.key).lower()} is added here?"
        if action == "inspect_clip":
            probe["result"] = toolchain.dispatch("inspect_clip", {"t0": t - 4, "t1": t + 4, "question": question_text})
        elif action == "second_opinion":
            probe["result"] = toolchain.dispatch("second_opinion", {"t0": t - 4, "t1": t + 4, "question": question_text})
        elif action == "measure":
            probe["result"] = toolchain.dispatch("measure", {"t": t, "object": plan.track.name})
        question = qmap.get(f"/ingredients/{idx}/quantity")
        if question is not None:
            if action == "ask_mom" or plan.conflict:
                question.priority = min(question.priority or 3, 2 if not plan.conflict else question.priority or 1)
            elif action == "accept" and not plan.conflict:
                question.priority = min(5, (question.priority or 3) + 1)
        log_info["probes"].append(probe)

    # Bounded Nova tool loop, then one strict structured synthesis. Text-only mode has no visual
    # tools to call (see escalation_modality above), so one turn is enough to see that and stop;
    # this just keeps a slow or chatty model from burning the per-minute Bedrock quota regardless.
    max_tool_turns = 1 if text_only else MAX_TOOL_TURNS
    context = _nova_context(graph, builder, log_info["probes"])
    messages: list[dict[str, Any]] = [{"role": "user", "content": [{"text": context}]}]
    tool_log: list[dict[str, Any]] = []
    for _ in range(max_tool_turns):
        resp = bedrock.converse(messages=messages, model_id=model_id, system=_SYSTEM, purpose="orchestrator_tools",
                                capture_id=capture_id, reasoning_effort=effort,  # type: ignore[arg-type]
                                tools=toolchain.bedrock_tool_specs(), max_tokens=2048)
        log_info["models"].append(resp.model_id)
        if not resp.tool_uses:
            break
        content: list[dict[str, Any]] = [{"text": resp.text}] if resp.text else []
        content += [{"toolUse": tu} for tu in resp.tool_uses]
        messages.append({"role": "assistant", "content": content})
        results = []
        for tu in resp.tool_uses:
            out = toolchain.dispatch(str(tu.get("name")), tu.get("input") if isinstance(tu.get("input"), dict) else {})
            tool_log.append({"tool": tu.get("name"), "input": tu.get("input"), "ok": out.get("ok")})
            results.append({"toolResult": {"toolUseId": tu.get("toolUseId", ""), "content": [{"json": out}],
                                           "status": "success" if out.get("ok") else "error"}})
        messages.append({"role": "user", "content": results})
    log_info["tool_calls"] = tool_log

    final_prompt = (
        f"{context}\n\nTOOL RESULTS:\n{json.dumps(tool_log, ensure_ascii=False, default=str)[:6000]}\n\n"
        "Now emit the refined text fields. Only use ids that exist in the draft."
    )
    final = bedrock.converse(messages=[{"role": "user", "content": [{"text": final_prompt}]}], model_id=model_id,
                             system=_SYSTEM, purpose="orchestrator_synthesis", capture_id=capture_id,
                             reasoning_effort=effort, json_schema=_ENRICH_SCHEMA,  # type: ignore[arg-type]
                             schema_name="emit_recipe_enrichment", max_tokens=4096)
    log_info["models"].append(final.model_id)
    patch = final.data
    # "applied" means the *wording* patch below (_apply_patch) parsed and validated -- not that
    # Nova changed anything structural. _apply_patch only ever touches title/title_native, step
    # title/instruction/instruction_native/tips/warnings, ingredient name/name_native/catalog_ref
    # and question text: ingredients, step structure, quantities and the optional flag are never
    # in its scope, by design ("structure, numbers and evidence are untouchable" -- _apply_patch's
    # own docstring). So "applied" with an unchanged step/ingredient shape, as seen live
    # 2026-12-20, is not a bug: it means those fields had nothing Nova was allowed to change, not
    # that the patch failed to reach the graph. Logged here so a raw-reply mismatch is visible
    # without needing to re-run the capture.
    log.info("orchestrator_synthesis raw reply for %s: %s", capture_id, final.text[:2000])
    log_info["raw_reply"] = final.text[:2000]
    if not isinstance(patch, dict):
        log_info["status"] = "fallback_no_patch"
        return graph, log_info
    log_info["patch"] = patch
    candidate = _apply_patch(graph, patch, builder)
    for q in toolchain.questions:
        candidate = _append_question(candidate, q)
    errors = validate_recipe_graph(candidate)
    if errors:
        log_info["status"] = "fallback_invalid_patch"
        log_info["errors"] = errors[:5]
        return graph, log_info
    log_info["status"] = "applied"
    return candidate, log_info


def _nova_context(graph: RecipeGraph, builder: _DeterministicBuilder, probes: list[dict[str, Any]]) -> str:
    tl = builder.tl
    draft = {
        "title": graph.meta.title,
        "dish_ref": graph.meta.dish_ref,
        "modality": tl.modality,
        "languages": builder.languages,
        "ingredients": [{"id": i.id, "name": i.name, "said_as": i.said_as, "amount": fmt_quantity(i.quantity),
                         "to_taste": i.quantity.to_taste, "confidence": i.quantity.confidence} for i in graph.ingredients],
        "steps": [{"id": s.id, "kind": s.kind, "title": s.title, "instruction": s.instruction, "mom_quote": s.mom_quote,
                   "t": s.t.model_dump() if s.t else None} for s in graph.steps],
        "questions": [{"id": q.id, "question": q.question} for q in graph.open_questions or []],
    }
    unresolved = [{"ingredient": p.ingredient_id, "reason": p.question_reason, "said": p.question_quote}
                  for p in builder.plans if p.needs_question]
    transcript = tl.transcript.text[:6000] if tl.transcript else ""
    return json.dumps({"draft": draft, "transcript": transcript, "unresolved": unresolved,
                       "probes": probes}, ensure_ascii=False, default=str)[:30000]


def _clean_text(value: Any, limit: int = 600) -> str | None:
    if not isinstance(value, str):
        return None
    text = re.sub(r"\s+", " ", value).strip()
    return text[:limit] if text else None


def _apply_patch(graph: RecipeGraph, patch: dict[str, Any], builder: _DeterministicBuilder) -> RecipeGraph:
    """Text-only patch on existing ids; structure, numbers and evidence are untouchable."""
    out = graph.model_copy(deep=True)
    title = _clean_text(patch.get("title"), 120)
    if title:
        out.meta.title = title
    native = _clean_text(patch.get("title_native"), 160)
    if native:
        out.meta.title_native = native
    steps = {s.id: s for s in out.steps}
    for item in patch.get("steps") or []:
        if not isinstance(item, dict) or item.get("id") not in steps:
            continue
        step = steps[item["id"]]
        for field, limit in (("title", 120), ("instruction", 900), ("instruction_native", 900)):
            value = _clean_text(item.get(field), limit)
            if value:
                setattr(step, field, value)
        for field in ("tips", "warnings"):
            values = item.get(field)
            if isinstance(values, list):
                cleaned = [v for v in (_clean_text(x, 200) for x in values[:5]) if v]
                if cleaned:
                    setattr(step, field, cleaned)
    ingredients = {i.id: i for i in out.ingredients}
    for item in patch.get("ingredients") or []:
        if not isinstance(item, dict) or item.get("id") not in ingredients:
            continue
        ing = ingredients[item["id"]]
        name = _clean_text(item.get("name"), 120)
        if name:
            ing.name = name
        native = _clean_text(item.get("name_native"), 120)
        if native:
            ing.name_native = native
        ref = item.get("catalog_ref")
        if ing.catalog_ref is None and isinstance(ref, str) and builder.catalog.get_ingredient(ref):
            ing.catalog_ref = ref  # unknown-ingredient disambiguation, catalog-verified
    questions = {q.id: q for q in out.open_questions or []}
    for item in patch.get("questions") or []:
        if not isinstance(item, dict) or item.get("id") not in questions:
            continue
        q = questions[item["id"]]
        text = _clean_text(item.get("question"), 400)
        if text:
            q.question = text
        native = _clean_text(item.get("question_native"), 400)
        if native:
            q.question_native = native
    return out


def _append_question(graph: RecipeGraph, entry: dict[str, Any]) -> RecipeGraph:
    out = graph.model_copy(deep=True)
    existing = out.open_questions or []
    used = {q.id for q in existing}
    try:
        question = OpenQuestion(
            id=unique_key(str(entry.get("id") or "q_tool"), used),
            question=str(entry.get("question") or "")[:400] or "Please clarify.",
            question_native=entry.get("question_native"),
            field_path=entry.get("field_path"),
            t=entry.get("t"),
            asset=entry.get("asset"),
            priority=int(entry.get("priority") or 3),
            status="open",
        )
    except Exception:
        return graph
    pool = sorted([*existing, question], key=lambda q: (q.priority or 3, q.t if q.t is not None else math.inf))
    out.open_questions = pool[:MAX_QUESTIONS]
    return out


# ───────────────────────────── Step 3: finalize ─────────────────────────────


def _finalize(
    graph: RecipeGraph,
    builder: _DeterministicBuilder,
    *,
    envs: Mapping[str, WitnessEnvelope],
    enrichment: dict[str, Any],
    bedrock: Any,
) -> RecipeGraph:
    out = graph.model_copy(deep=True)
    tl = builder.tl
    if out.meta.source is None:
        out.meta.source = Source(type="recording", modality=tl.modality, capture_id=tl.capture_id)
    elif out.meta.source.modality is None:
        out.meta.source.modality = tl.modality
    _ensure_unique_ids(out)

    witnesses: list[WitnessProvenance] = []
    cost = 0.0
    for name, env in sorted(envs.items()):
        if not usable(env):
            continue
        uri = env.raw_uri if env.raw_uri and env.raw_uri.startswith("s3://") else None
        witnesses.append(WitnessProvenance(name=name, model_id=env.model_id or None,
                                           version=env.witness_version or None, s3_uri=uri))
        cost += max(0.0, float(env.usage.cost_usd or 0.0))
    status = str(enrichment.get("status") or "offline")
    models = list(dict.fromkeys(m for m in enrichment.get("models", []) if m))
    if enrichment:
        model = models[0] if models else enrichment.get("model_id")
        witnesses.append(WitnessProvenance(name="orchestrator_nova", model_id=model or None, version=status))
    ledger = getattr(bedrock, "ledger", None) if bedrock is not None else None
    if ledger is not None:
        with contextlib.suppress(Exception):
            cost += ledger.capture_cost(tl.capture_id)
    out.provenance = Provenance(
        pipeline_version=PIPELINE_VERSION if status in ("applied", "offline") else f"{PIPELINE_VERSION}+{slugify(status)}",
        witnesses=witnesses or None,
        cost_usd=round(cost, 6),
        created_at=datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z"),
    )
    open_q = [q for q in out.open_questions or [] if q.status == "open"]
    if out.meta.status != "verified_by_author":
        out.meta.status = "needs_answers" if open_q else "draft"
    return out


def _ensure_unique_ids(graph: RecipeGraph) -> None:
    for collection in (graph.ingredients, graph.equipment or [], graph.intermediates or [], graph.open_questions or []):
        used: set[str] = set()
        for item in collection:
            if item.id in used or not re.match(r"^[a-z0-9_]{1,64}$", item.id):
                item.id = unique_key(item.id, used)
            else:
                used.add(item.id)
    used_checks: set[str] = set()
    for step in graph.steps:
        for check in step.checks or []:
            if check.id in used_checks:
                check.id = unique_key(check.id, used_checks)
            else:
                used_checks.add(check.id)


def _repair_or_minimal(graph: RecipeGraph, builder: _DeterministicBuilder) -> RecipeGraph:
    """Last line of defence: drop fields the schema rejects, else emit a minimal valid graph."""
    doc = graph.to_json_dict()
    for _ in range(8):
        errors = validate_recipe_graph(doc)
        if not errors:
            try:
                return RecipeGraph.model_validate(doc)
            except Exception:
                break
        path = errors[0].split(":", 1)[0].strip("/").split("/")
        target: Any = doc
        try:
            for part in path[:-1]:
                target = target[int(part)] if isinstance(target, list) else target[part]
            last = path[-1]
            if isinstance(target, list):
                target.pop(int(last))
            elif isinstance(target, dict) and last in target:
                target.pop(last)
            else:
                break
        except (KeyError, IndexError, ValueError, TypeError):
            break
    tl = builder.tl
    return RecipeGraph(
        meta=Meta(id=f"r_{slugify(tl.capture_id)}", title="Untitled recipe", languages=["und"], servings_base=2,
                  source=Source(type="recording", modality=tl.modality, capture_id=tl.capture_id),
                  status="needs_answers"),
        ingredients=[],
        steps=builder._placeholder_step(),
        edges=[],
        open_questions=[OpenQuestion(id="q_recipe", question="Can you describe the recipe step by step?",
                                     priority=1, status="open")],
        provenance=Provenance(pipeline_version=f"{PIPELINE_VERSION}+minimal"),
    )


def graph_copy(graph: RecipeGraph) -> RecipeGraph:
    return RecipeGraph.model_validate(copy.deepcopy(graph.to_json_dict()))
