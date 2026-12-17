"""Pydantic v2 models: Recipe Graph (JSON Schema v1.0), witness envelopes, ASR and scaling types.

The Recipe Graph models mirror ``schemas/recipe_graph.schema.json`` exactly. Dump them with
``model_dump(mode="json", by_alias=True, exclude_none=True)`` to get a schema-valid document.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from functools import lru_cache
from typing import Annotated, Any, Literal

from jsonschema import Draft202012Validator
from pydantic import BaseModel, ConfigDict, Field

from .config import REPO_ROOT

SCHEMA_PATH = REPO_ROOT / "schemas" / "recipe_graph.schema.json"
SCHEMA_VERSION = "1.0"
MAX_OPEN_QUESTIONS = 5

Key = Annotated[str, Field(pattern=r"^[a-z0-9_]{1,64}$")]
Confidence = Annotated[float, Field(ge=0.0, le=1.0)]
Range = Annotated[list[float], Field(min_length=2, max_length=2)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


# ───────────────────────────── Recipe Graph v1.0 ─────────────────────────────


class Evidence(_Strict):
    witness: str
    t: float | None = Field(default=None, ge=0)
    t_end: float | None = Field(default=None, ge=0)
    asset: str | None = None
    quote: str | None = None
    confidence: Confidence | None = None
    detail: dict[str, Any] | None = None


class Quantity(_Strict):
    value: float | None = None
    unit: str | None = None
    ml: float | None = None
    g: float | None = None
    count: float | None = None
    range: Range | None = None
    range_unit: Literal["ml", "g", "count", "unit"] | None = None
    to_taste: bool = False
    display: str | None = None
    confidence: Confidence
    method: Literal["speech", "geometry", "vision", "prior", "author", "import"]


class Author(_Strict):
    user_id: str | None = None
    display_name: str | None = None
    relation: str | None = None


class Source(_Strict):
    type: Literal["recording", "youtube", "web", "manual"]
    modality: Literal["video", "audio_only"] | None = None
    capture_id: str | None = None
    uri: str | None = None


class Meta(_Strict):
    id: str
    title: str
    title_native: str | None = None
    dish_ref: str | None = None
    cuisine: str | None = None
    region: str | None = None
    festival_tags: list[str] | None = None
    author: Author | None = None
    languages: list[str] = Field(min_length=1)
    servings_base: float = Field(gt=0)
    total_time_s: float | None = None
    source: Source | None = None
    status: Literal["draft", "needs_answers", "verified_by_author"]
    confidence: Confidence | None = None


Coarseness = Literal["powder", "fine", "medium", "coarse", "whole", "paste", "liquid", "unknown"]


class Prep(_Strict):
    cut: str | None = None
    size_mm: float | None = None
    size_range_mm: Range | None = None
    coarseness: Coarseness | None = None
    nyquist_limited: bool | None = None
    notes: str | None = None


class Ingredient(_Strict):
    id: Key
    catalog_ref: str | None = None
    name: str
    name_native: str | None = None
    said_as: str | None = None
    quantity: Quantity
    prep: Prep | None = None
    optional: bool = False
    evidence: list[Evidence] | None = None


class Equipment(_Strict):
    id: Key
    utensil_ref: str | None = None
    name: str
    capacity_ml: float | None = None
    diameter_cm: float | None = None
    measured: bool = False


class Intermediate(_Strict):
    id: Key
    name: str
    produced_by: Key | None = None


class Check(_Strict):
    id: Key
    kind: Literal["portion", "cut_size", "doneness", "order", "timing", "heat", "safety"]
    target: dict[str, Any] | None = None
    tolerance: dict[str, Any] | None = None
    severity: Literal["info", "nudge", "warn", "urgent"]
    source: str | None = None


class TimeRange(_Strict):
    start: float | None = None
    end: float | None = None


class Duration(_Strict):
    expected_s: float | None = None
    range_s: Range | None = None


class StepInput(_Strict):
    ref: Key
    amount_fraction: float = Field(default=1.0, ge=0.0, le=1.0)


class DoneWhen(_Strict):
    visual: list[str] | None = None
    audio: list[str] | None = None
    time_s: float | None = None
    color_ref_lab: Annotated[list[float], Field(min_length=3, max_length=3)] | None = None
    color_ref_asset: str | None = None


class StepReference(_Strict):
    start: str | None = None
    done: str | None = None
    texture: str | None = None
    portion: dict[str, str] | None = None


class Step(_Strict):
    id: Key
    index: int = Field(ge=0)
    kind: Literal["prep", "cook", "rest", "assemble", "serve"]
    title: str | None = None
    instruction: str
    instruction_native: str | None = None
    mom_quote: str | None = None
    mom_clip: str | None = None
    t: TimeRange | None = None
    duration: Duration | None = None
    heat: Literal["off", "low", "medium", "high", "variable"] | None = None
    equipment: list[Key] | None = None
    inputs: list[StepInput] | None = None
    outputs: list[Key] | None = None
    techniques: list[str] | None = None
    done_when: DoneWhen | None = None
    reference: StepReference | None = None
    checks: list[Check] | None = None
    tips: list[str] | None = None
    warnings: list[str] | None = None
    evidence: list[Evidence] | None = None


class Edge(_Strict):
    from_: Key = Field(alias="from")
    to: Key
    kind: Literal["sequence", "parallel_ok", "waits_for"]


class OpenQuestion(_Strict):
    id: Key
    question: str
    question_native: str | None = None
    field_path: str | None = None
    t: float | None = None
    asset: str | None = None
    priority: int | None = Field(default=None, ge=1, le=5)
    status: Literal["open", "answered", "dismissed"]
    answer: str | None = None


class WitnessProvenance(_Strict):
    name: str
    model_id: str | None = None
    version: str | None = None
    s3_uri: str | None = None


class Provenance(_Strict):
    pipeline_version: str | None = None
    witnesses: list[WitnessProvenance] | None = None
    cost_usd: float | None = Field(default=None, ge=0)
    created_at: str | None = None


class RecipeGraph(_Strict):
    schema_version: Literal["1.0"] = "1.0"
    meta: Meta
    ingredients: list[Ingredient]
    equipment: list[Equipment] | None = None
    intermediates: list[Intermediate] | None = None
    steps: list[Step] = Field(min_length=1)
    edges: list[Edge]
    open_questions: list[OpenQuestion] | None = None
    provenance: Provenance | None = None

    def to_json_dict(self) -> dict[str, Any]:
        """Schema-valid JSON document (aliases applied, ``None`` fields dropped)."""
        return self.model_dump(mode="json", by_alias=True, exclude_none=True)


@lru_cache(maxsize=1)
def load_recipe_graph_schema() -> dict[str, Any]:
    """The canonical JSON Schema, parsed once. Treat the result as read-only."""
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _validator() -> Draft202012Validator:
    return Draft202012Validator(load_recipe_graph_schema())


def validate_recipe_graph(graph: dict[str, Any] | RecipeGraph) -> list[str]:
    """Validate against JSON Schema Draft 2020-12. Returns error strings; empty means valid."""
    document = graph.to_json_dict() if isinstance(graph, RecipeGraph) else graph
    errors = sorted(_validator().iter_errors(document), key=lambda e: [str(p) for p in e.absolute_path])
    return [f"/{'/'.join(str(p) for p in err.absolute_path)}: {err.message}" for err in errors]


# ───────────────────────────── Witnesses ─────────────────────────────


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


class WitnessUsage(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0
    media_seconds: float = 0.0
    cost_usd: float = 0.0


class WitnessItem(BaseModel):
    t: float
    t_end: float | None = None
    kind: str
    data: dict[str, Any] = Field(default_factory=dict)
    confidence: float | None = None


class WitnessEnvelope(BaseModel):
    witness: str
    witness_version: str = "1"
    capture_id: str
    model_id: str = ""
    input: dict[str, Any] = Field(default_factory=dict)
    items: list[WitnessItem] = Field(default_factory=list)
    raw_uri: str | None = None
    status: Literal["done", "skipped", "failed"] = "done"
    skip_reason: str | None = None
    usage: WitnessUsage = Field(default_factory=WitnessUsage)
    created_at: str = Field(default_factory=_utc_now_iso)


# ───────────────────────────── ASR ─────────────────────────────


class WordToken(BaseModel):
    word: str
    start: float
    end: float
    confidence: float = 0.8
    speaker: str | None = None
    witness: str = ""


class FusedWord(BaseModel):
    word: str
    start: float
    end: float
    confidence: float
    witnesses: list[str]
    alternatives: list[dict[str, Any]] = Field(default_factory=list)
    conflict: bool = False


class FusedTranscript(BaseModel):
    text: str
    words: list[FusedWord]
    conflicts: list[FusedWord]
    language_mix: str = "unknown"


# ───────────────────────────── Utensils & scaling ─────────────────────────────


class UserUtensil(BaseModel):
    utensil_class: str
    label: str
    capacity_ml: float
    diameter_cm: float | None = None
    depth_cm: float | None = None


class ScaledIngredientNote(BaseModel):
    ingredient_id: str
    factor_raw: float
    factor_effective: float
    scale_class: str
    original_display: str
    scaled_display: str
    utensil_display: str | None = None


class ScalingReport(BaseModel):
    base_servings: float
    target_servings: float
    raw_ratio: float
    graph: RecipeGraph
    notes: list[ScaledIngredientNote]
    warnings: list[str] = Field(default_factory=list)


# ───────────────────────────── Jev ─────────────────────────────


class JevDecision(BaseModel):
    point: str
    answers: dict[str, Any]
    confidences: dict[str, float]
    min_confidence: float
    provider: Literal["jev", "nova_fallback", "static_rule"]
    latency_ms: int
    raw: dict[str, Any] = Field(default_factory=dict)
