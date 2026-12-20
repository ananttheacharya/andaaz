"""Multi-witness timeline merge, W7 measurement association, and dish-prior scaling.

Every witness is folded into one time-ordered picture of the cooking session:

* **Speech** (W0/W4/W5/W6): ASR fused (``andaaz_capture.asr_fusion`` when present, a local
  confidence-weighted vote otherwise), then mined by :mod:`speech_extractor`.
* **Video** (W1 Pegasus, W2 hypothesis, W3 Nova): ingredient sightings, prep, techniques, state
  changes, tips, and step segments (``step_segment`` / ``segment``).
* **Geometry** (W7): pours and scoop containers become quantity cues for the ingredient they belong
  to (named, named in the notes, or the nearest sighting within +-6 s); the main pot is equipment
  and batch volume, never an ingredient amount; grain metrics become prep; colours become doneness.

Mentions of one ingredient are clustered in time (gap <= 20 s). Clusters that each carry their own
amount are **split additions** (2 tbsp ghee at 0:06 and 1 tbsp at 3:21); the rest corroborate the
nearest addition. Dish priors (``typical_ratios``) are rescaled by the batch factor ``k`` estimated
from the anchor ingredient or, robustly, from every measured ingredient.
"""

from __future__ import annotations

import logging
import math
import re
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, Field

from andaaz_common.models import FusedTranscript, FusedWord, WitnessEnvelope, WitnessItem

from .fusion import (
    QuantityCue,
    calibrate_hand_cue,
    calibrate_unit_cue,
    fuse_ingredient_quantity,
)
from .lexicon import (
    TECHNIQUE_STEMS,
    clean_token,
    cut_from_form,
    find_phrases,
    slugify,
    tokenize_text,
)
from .resolver import UNKNOWN_DISPLAY_NAMES, get_resolver, strict_ratio
from .speech_extractor import (
    SpeechExtraction,
    SpeechMention,
    _cue_from_parsed,
    augmented_units,
    clean_dish_hint,
    extract_speech,
    length_cue_to_grams,
    piece_cue_to_count,
    quantity_parser,
)

if TYPE_CHECKING:
    from andaaz_catalog import CatalogStore
    from andaaz_common.router import JevRouter

    from .resolver import IngredientResolver

log = logging.getLogger(__name__)

ASR_WITNESSES = ("w0_", "w4_saaras", "w5_deepgram", "w6_transcribe", "w10_whisper", "w11_gpu_asr")
VISUAL_PREFIXES = ("w1_", "w2_", "w3_", "w7_", "w8_", "w9_")
DEDUPE_WINDOW_S = 15.0
SPLIT_GAP_S = 20.0
W7_ASSOC_WINDOW_S = 6.0
DEICTIC_WINDOW_S = 10.0
POT_CLASSES = frozenset(
    ["patila", "kadhai", "kadai", "karahi", "saucepan", "saucepan_small", "saucepan_large", "pressure_cooker", "pressure_cooker_2l", "pressure_cooker_3l", "pressure_cooker_5l", "handi", "degchi", "wok", "tawa", "frying_pan", "cast_iron_skillet", "pan", "pot", "uruli", "bhagona"]
)
_ACTION_WORDS = frozenset(
    ["add", "added", "adding", "pour", "poured", "boil", "boiled", "boiling", "fry", "fried", "stir", "stirred", "stirring", "chop", "chopped", "cook", "cooked", "heat", "heated", "mix", "mixed", "saute", "sauteed", "strain", "strained", "serve", "served", "roast", "roasted", "grate", "grated", "slice", "sliced", "simmer", "simmered", "knead", "rinse", "rinsed", "soak", "soaked", "temper", "tempered", "garnish", "toss", "tossed"]
)

_PARTICIPLES = frozenset(["karke", "ke", "kar", "karun", "karkar", "karaycha"])

Channel = Literal["speech", "visual", "summary", "geometry", "hypothesis"]


# ───────────────────────────── models ─────────────────────────────


class ExtractedMention(BaseModel):
    source: str
    channel: Channel
    kind: Literal["ingredient", "deictic"] = "ingredient"
    key: str
    catalog_ref: str | None = None
    name: str
    t: float
    t_end: float | None = None
    confidence: float = 0.6
    quote: str | None = None
    said_as: str | None = None
    cues: list[QuantityCue] = Field(default_factory=list)
    prep_hints: list[str] = Field(default_factory=list)
    vague_kind: str | None = None
    relative_kind: str | None = None
    relative_factor: float | None = None
    ambiguous_unit: bool = False
    andaaz_unit: bool = False
    has_quantity: bool = False
    add_verb: bool = False
    measure_verb: bool = False
    visual_add: bool = False
    weak: bool = False
    unknown: bool = False
    detail: dict[str, Any] = Field(default_factory=dict)


class AdditionEvent(BaseModel):
    t: float
    t_end: float
    primary_t: float
    mentions: list[ExtractedMention] = Field(default_factory=list)
    relative_kind: str | None = None
    relative_factor: float | None = None
    relative_ref: str | None = None
    ambiguous_unit: bool = False

    @property
    def cues(self) -> list[QuantityCue]:
        return [c for m in self.mentions for c in m.cues]

    @property
    def has_quantity(self) -> bool:
        return any(m.has_quantity or m.cues for m in self.mentions) or self.relative_kind is not None


class IngredientTrack(BaseModel):
    key: str
    catalog_ref: str | None
    name: str
    record: dict[str, Any] | None = None
    sensitivity: str | None = None
    density: float | None = None
    piece_g: float | None = None
    category: str | None = None
    default_unit: str | None = None
    mentions: list[ExtractedMention] = Field(default_factory=list)
    events: list[AdditionEvent] = Field(default_factory=list)
    grain_items: list[dict[str, Any]] = Field(default_factory=list)
    prior_cue: QuantityCue | None = None
    prior_mid_ml: float | None = None
    unknown: bool = False

    @property
    def first_t(self) -> float:
        times = [e.primary_t for e in self.events] or [m.t for m in self.mentions] or [math.inf]
        return min(times)

    @property
    def silent(self) -> bool:
        return not any(
            m.channel == "speech" and m.kind == "ingredient" and not m.detail.get("deictic") for m in self.mentions
        )

    @property
    def prep_hints(self) -> list[str]:
        out: list[str] = []
        for m in self.mentions:
            for h in m.prep_hints:
                if h and h not in out:
                    out.append(h)
        return out


class StepSegment(BaseModel):
    label: str
    summary: str
    t: float
    t_end: float
    source: str
    confidence: float = 0.6
    ingredient_refs: list[str] = Field(default_factory=list)
    from_speech: bool = False
    clause_indices: list[int] = Field(default_factory=list)


class TechniqueEvent(BaseModel):
    t: float
    t_end: float | None = None
    technique: str | None = None
    name: str
    heat: str | None = None
    source: str


class CueEvent(BaseModel):
    t: float
    channel: Literal["visual", "audio"]
    cue: str
    source: str


class TipEvent(BaseModel):
    t: float
    t_end: float | None = None
    text: str
    kind: Literal["tip", "warning", "quote"]
    source: str


class ColorSample(BaseModel):
    t: float
    lab: list[float]
    phase: str | None = None
    confidence: float = 0.5
    source: str = "w7_geometry"
    white_balance: str | None = None  # "surround" | "self" (W7 white_balance_reference); None = not reported


class EquipmentObs(BaseModel):
    utensil_ref: str | None
    name: str
    capacity_ml: float | None = None
    diameter_cm: float | None = None
    measured: bool = False
    t: float | None = None
    role: Literal["pot", "tool"] = "pot"
    fill_ml: float | None = None
    source: str = ""


class PriorRange(BaseModel):
    ingredient_id: str
    prior_key: str
    dim: Literal["ml", "g", "count"]
    lo: float
    hi: float
    raw_lo: float
    raw_hi: float


class DishPrior(BaseModel):
    dish_id: str
    basis: str
    anchor_id: str | None = None
    anchor_dim: str | None = None
    anchor_amount: float | None = None
    servings_base_dish: float | None = None
    k: float = 1.0
    k_source: str = "default"
    ranges: dict[str, PriorRange] = Field(default_factory=dict)


class MergedTimeline(BaseModel):
    capture_id: str
    modality: Literal["video", "audio_only"]
    duration_s: float = 0.0
    transcript: FusedTranscript | None = None
    speech: SpeechExtraction | None = None
    tracks: list[IngredientTrack] = Field(default_factory=list)
    segments: list[StepSegment] = Field(default_factory=list)
    techniques: list[TechniqueEvent] = Field(default_factory=list)
    cues: list[CueEvent] = Field(default_factory=list)
    tips: list[TipEvent] = Field(default_factory=list)
    equipment: list[EquipmentObs] = Field(default_factory=list)
    colors: list[ColorSample] = Field(default_factory=list)
    unresolved_deictic: list[ExtractedMention] = Field(default_factory=list)
    hand_volume: dict[str, Any] | None = None
    scale: dict[str, Any] | None = None
    dish_ref: str | None = None
    dish_record: dict[str, Any] | None = None
    dish_score: float = 0.0
    dish_hint: str | None = None
    prior: DishPrior | None = None
    servings_base: float = 2.0
    servings_source: str = "default"
    hypothesis: dict[str, Any] | None = None
    witnesses_used: list[str] = Field(default_factory=list)
    languages: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

    def track(self, key: str) -> IngredientTrack | None:
        return next((t for t in self.tracks if t.key == key), None)


# ───────────────────────────── helpers ─────────────────────────────


def coerce_envelopes(witnesses: Mapping[str, Any] | None) -> dict[str, WitnessEnvelope]:
    """Validate envelopes; a malformed item is dropped, never its whole witness."""
    out: dict[str, WitnessEnvelope] = {}
    for name, env in (witnesses or {}).items():
        if isinstance(env, WitnessEnvelope):
            out[str(name)] = env
            continue
        try:
            out[str(name)] = WitnessEnvelope.model_validate(env)
            continue
        except Exception as err:
            salvaged = _salvage_envelope(str(name), env)
            if salvaged is None:
                log.warning("skipping malformed witness %s: %s", name, err)
                continue
            log.warning("witness %s salvaged (%d malformed item(s) dropped): %s", name, salvaged[1], err)
            out[str(name)] = salvaged[0]
    return out


def _salvage_envelope(name: str, env: Any) -> tuple[WitnessEnvelope, int] | None:
    if not isinstance(env, Mapping):
        return None
    items: list[WitnessItem] = []
    dropped = 0
    for raw in env.get("items") or []:
        try:
            if isinstance(raw, Mapping) and raw.get("data") is None:
                raw = {**raw, "data": {}}
            item = WitnessItem.model_validate(raw)
            if not math.isfinite(item.t):
                raise ValueError("non-finite t")
            items.append(item)
        except Exception:
            dropped += 1
    try:
        envelope = WitnessEnvelope.model_validate({**{k: v for k, v in env.items() if k != "items"},
                                                  "witness": env.get("witness") or name,
                                                  "capture_id": env.get("capture_id") or "c_unknown",
                                                  "items": []})
    except Exception:
        return None
    envelope.items = items
    return envelope, dropped


def usable(env: WitnessEnvelope) -> bool:
    return env.status == "done" and bool(env.items)


def is_asr_witness(name: str, env: WitnessEnvelope) -> bool:
    if name.startswith(ASR_WITNESSES):
        return True
    return bool(env.items) and all(i.kind in ("word", "token") for i in env.items[:20])


def is_visual_witness(name: str) -> bool:
    return name.startswith(VISUAL_PREFIXES)


def detect_modality(witnesses: Mapping[str, WitnessEnvelope]) -> Literal["video", "audio_only"]:
    for name, env in witnesses.items():
        if is_visual_witness(name) and usable(env) and not is_asr_witness(name, env):
            return "video"
    return "audio_only"


def _f(value: Any) -> float | None:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _item_conf(item: WitnessItem, default: float = 0.6) -> float:
    c = item.confidence if item.confidence is not None else _f(item.data.get("confidence"))
    return max(0.05, min(1.0, c if c is not None else default))


# ───────────────────────────── ASR fusion ─────────────────────────────


def _words_of(env: WitnessEnvelope) -> list[FusedWord]:
    words: list[FusedWord] = []
    for item in env.items:
        if item.kind in ("word", "token"):
            text = str(item.data.get("word") or item.data.get("text") or "").strip()
            if text:
                end = item.t_end if item.t_end is not None else item.t + 0.3
                words.append(FusedWord(word=text, start=item.t, end=max(end, item.t),
                                       confidence=_item_conf(item, 0.8), witnesses=[env.witness]))
        elif item.kind in ("utterance", "transcript", "sentence", "segment_text"):
            text = str(item.data.get("text") or item.data.get("transcript") or "")
            pieces = text.split()
            if not pieces:
                continue
            end = item.t_end if item.t_end is not None else item.t + 0.4 * len(pieces)
            step = max(0.05, (end - item.t) / len(pieces))
            for i, piece in enumerate(pieces):
                words.append(FusedWord(word=piece, start=item.t + i * step, end=item.t + (i + 1) * step,
                                       confidence=_item_conf(item, 0.75), witnesses=[env.witness]))
    words.sort(key=lambda w: w.start)
    return words


def fuse_asr(
    witnesses: Mapping[str, WitnessEnvelope],
    *,
    router: JevRouter | None = None,
    capture_id: str | None = None,
) -> FusedTranscript | None:
    """Fuse every ASR witness; prefers ``andaaz_capture.asr_fusion`` and degrades to a local vote."""
    asr = [env for name, env in witnesses.items() if usable(env) and is_asr_witness(name, env)]
    if not asr:
        return None
    try:
        from andaaz_capture.asr_fusion import fuse_transcripts  # type: ignore[import-not-found]
    except Exception:
        fuse_transcripts = None
    if fuse_transcripts is not None:
        try:
            fused = fuse_transcripts(asr, router=router, capture_id=capture_id)
            if isinstance(fused, FusedTranscript) and fused.words:
                return fused
        except Exception as err:
            log.warning("asr_fusion failed, using local vote: %s", err)
    return _local_asr_vote(asr)


def _local_asr_vote(envelopes: list[WitnessEnvelope]) -> FusedTranscript:
    """Backbone = the most confident witness; aligned words (|dt| < 0.3 s) vote by confidence."""
    streams = [w for w in (_words_of(env) for env in envelopes) if w]
    if not streams:
        return FusedTranscript(text="", words=[], conflicts=[])
    backbone = max(streams, key=lambda ws: sum(w.confidence for w in ws))
    others = [s for s in streams if s is not backbone]
    fused: list[FusedWord] = []
    conflicts: list[FusedWord] = []
    for word in backbone:
        votes: dict[str, float] = {clean_token(word.word): word.confidence}
        display = {clean_token(word.word): word.word}
        witnesses = list(word.witnesses)
        alternatives: list[dict[str, Any]] = []
        for stream in others:
            near = min(stream, key=lambda w: abs(w.start - word.start))
            if abs(near.start - word.start) < 0.3:
                tok = clean_token(near.word)
                votes[tok] = votes.get(tok, 0.0) + near.confidence
                display.setdefault(tok, near.word)
                witnesses.extend(near.witnesses)
                alternatives.append({"word": near.word, "confidence": near.confidence, "witness": near.witnesses})
        best = max(votes, key=lambda k: votes[k])
        total = sum(votes.values())
        fw = FusedWord(word=display[best], start=word.start, end=word.end,
                       confidence=round(min(1.0, votes[best] / max(total, 1e-6) * max(word.confidence, 0.5) + 0.1), 3)
                       if len(votes) > 1 else word.confidence,
                       witnesses=sorted(set(witnesses)), alternatives=alternatives, conflict=len(votes) > 1)
        fused.append(fw)
        if fw.conflict:
            conflicts.append(fw)
    return FusedTranscript(text=" ".join(w.word for w in fused), words=fused, conflicts=conflicts)


def transcript_from_text(text: str, *, duration_s: float | None = None) -> FusedTranscript:
    # A written recipe puts one ingredient or instruction per line: a line break ends a sentence, so
    # "2 inch cinnamon piece / 4 cloves" doesn't read as "piece 4 cloves".
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    text = " ".join(ln if ln[-1] in ".!?;:" else ln + "." for ln in lines)
    pieces = text.split()
    span = duration_s if duration_s and duration_s > 0 else 0.5 * len(pieces)
    step = span / max(1, len(pieces))
    words = [
        FusedWord(word=p, start=round(i * step, 3), end=round(i * step + step * 0.9, 3), confidence=0.85,
                  witnesses=["transcript_override"])
        for i, p in enumerate(pieces)
    ]
    return FusedTranscript(text=text, words=words, conflicts=[])


# ───────────────────────────── dish resolution ─────────────────────────────


def resolve_dish(
    catalog: CatalogStore,
    dish_hint: str | None,
    *,
    hypothesis_title: str | None = None,
    min_score: float = 82.0,
) -> tuple[str | None, float, dict[str, Any] | None]:
    """Snap to a catalog dish only on a close match; an unseen dish stays ``None``."""
    best: tuple[str | None, float, dict[str, Any] | None] = (None, 0.0, None)
    for raw in (dish_hint, hypothesis_title):
        query = clean_dish_hint(raw)
        if not query:
            continue
        try:
            hits = catalog.lookup_dish(query, limit=3, min_score=min_score)
        except Exception:
            hits = []
        for hit in hits:
            ratio = strict_ratio(query, hit.matched_term)
            # Near-exact phrasing, or a high fuzzy score that the whole-string ratio backs up.
            if hit.score >= 95 or (hit.score >= min_score and ratio >= 72):
                if hit.score > best[1]:
                    best = (hit.id, float(hit.score), catalog.get_dish(hit.id) or hit.record)
                break
    return best


def _prior_keys(dish_record: dict[str, Any] | None) -> dict[str, tuple[str, list[float]]]:
    """``typical_ratios`` keys -> (ingredient id, dim, [lo, hi])."""
    out: dict[str, tuple[str, list[float]]] = {}
    ratios = (dish_record or {}).get("typical_ratios") or {}
    if not isinstance(ratios, dict):
        return out
    for key, value in ratios.items():
        if key == "basis" or not isinstance(value, list | tuple) or len(value) != 2:
            continue
        m = re.match(r"^(.*)_(g|ml|count)$", str(key))
        if not m:
            continue
        lo, hi = _f(value[0]), _f(value[1])
        if lo is None or hi is None or hi <= 0:
            continue
        out[str(key)] = (m.group(1) + "|" + m.group(2), [max(0.0, lo), hi])
    return out


def prior_ingredient_ids(dish_record: dict[str, Any] | None) -> set[str]:
    return {v[0].split("|")[0] for v in _prior_keys(dish_record).values()}


def _family_match(track_ids: list[str], prior_id: str) -> str | None:
    if prior_id in track_ids:
        return prior_id
    p_tokens = set(prior_id.split("_"))
    matches = [t for t in track_ids if set(t.split("_")) <= p_tokens or p_tokens <= set(t.split("_"))]
    return matches[0] if len(matches) == 1 else None


# ───────────────────────────── merge ─────────────────────────────


def merge_witnesses(
    witnesses: Mapping[str, Any],
    *,
    catalog: CatalogStore,
    transcript: FusedTranscript | None = None,
    dish_hint: str | None = None,
    servings_hint: float | None = None,
    modality: str | None = "video",
    languages: list[str] | None = None,
    router: JevRouter | None = None,
    capture_id: str | None = None,
) -> MergedTimeline:
    """Unify every witness into a :class:`MergedTimeline` (deterministic, no model calls)."""
    envs = {name: env for name, env in coerce_envelopes(witnesses).items() if usable(env)}
    resolver = get_resolver(catalog)
    units = augmented_units(catalog)
    cid = capture_id or next((e.capture_id for e in envs.values() if e.capture_id), None) or "c_unknown"
    mode: Literal["video", "audio_only"] = (
        modality if modality in ("video", "audio_only") else detect_modality(envs)  # type: ignore[assignment]
    )
    if mode == "video" and detect_modality(envs) == "audio_only":
        mode = "audio_only"
    tl = MergedTimeline(capture_id=cid, modality=mode, dish_hint=dish_hint, languages=list(languages or []))
    tl.witnesses_used = sorted(envs)

    hypothesis = _hypothesis(envs)
    tl.hypothesis = hypothesis
    dish_ref, dish_score, dish_record = resolve_dish(
        catalog, dish_hint, hypothesis_title=(hypothesis or {}).get("title")
    )

    # Visual labels and dish-prior ingredients break ties for ambiguous spoken words.
    visual_labels = {
        hit.id
        for env in envs.values()
        for item in env.items
        if item.kind in ("ingredient_add", "ingredient_visual", "prep")
        and (hit := resolver.resolve_exact(str(item.data.get("ingredient") or "").replace("_", " ")))
    }
    prefer = frozenset(prior_ingredient_ids(dish_record) | visual_labels)

    tl.transcript = transcript or fuse_asr(envs, router=router, capture_id=cid)
    mentions: list[ExtractedMention] = []
    if tl.transcript is not None and (tl.transcript.words or tl.transcript.text):
        asr_names = [n for n, e in envs.items() if is_asr_witness(n, e)]
        witness = asr_names[0] if len(asr_names) == 1 else ("asr_fused" if asr_names else "transcript_override")
        tl.speech = extract_speech(tl.transcript, catalog=catalog, resolver=resolver, prefer=prefer,
                                   dish_hint=dish_hint, witness=witness, units=units)
        mentions += [_from_speech(m) for m in tl.speech.mentions]
        _speech_events(tl)
        if dish_ref is None:
            spoken = sorted((c for c in tl.speech.dish_candidates if c.get("source") in ("transcript", "transcript_mention")),
                            key=lambda c: c["source"] != "transcript")  # "we'll make X" beats a passing mention
            if spoken:
                dish_ref, dish_score = spoken[0]["id"], float(spoken[0]["score"])
                dish_record = catalog.get_dish(dish_ref)

    for name, env in envs.items():
        if is_asr_witness(name, env):
            continue
        if name.startswith("w7_"):
            continue
        mentions += _visual_items(tl, name, env, resolver, units)
    for name, env in envs.items():
        if name.startswith("w7_") and not is_asr_witness(name, env):
            mentions = _geometry_items(tl, name, env, mentions, resolver)
    mentions = _link_deictic(tl, mentions, resolver)
    mentions = _unify_unknowns(mentions)
    mentions = _merge_generic(mentions)
    tl.tracks = _build_tracks(mentions, resolver)
    _attach_hand_volume(tl)

    # Duration and segments.
    ends = [m.t_end or m.t for m in mentions] + [s.t_end for s in tl.segments] + [c.t for c in tl.colors]
    if tl.transcript is not None and tl.transcript.words:
        ends.append(tl.transcript.words[-1].end)
    tl.duration_s = round(max([0.0, *ends]), 2)
    tl.segments.sort(key=lambda s: (s.t, s.t_end))
    if not tl.segments:
        tl.segments = _speech_segments(tl) if tl.speech else _hypothesis_segments(tl)

    # Dish sanity: a weak dish match must share ingredients with what was actually cooked.
    if dish_ref is not None and dish_record is not None and dish_score < 95:
        prior_ids = prior_ingredient_ids(dish_record)
        if prior_ids:
            ids = [t.catalog_ref for t in tl.tracks if t.catalog_ref]
            overlap = sum(1 for p in prior_ids if _family_match(ids, p)) / len(prior_ids)
            if overlap < 0.25:
                tl.warnings.append(f"dish match {dish_ref} rejected: ingredient overlap {overlap:.2f}")
                dish_ref, dish_score, dish_record = None, 0.0, None
    tl.dish_ref, tl.dish_score, tl.dish_record = dish_ref, dish_score, dish_record
    tl.prior = _dish_prior(tl, catalog, units, servings_hint)
    _servings(tl, servings_hint)
    tl.tracks.sort(key=lambda t: (t.first_t, t.key))
    return tl


# ───────────────────────────── speech ─────────────────────────────


def _from_speech(m: SpeechMention) -> ExtractedMention:
    return ExtractedMention(
        source=m.witness,
        channel="speech",
        kind=m.kind,
        key=m.key,
        catalog_ref=m.catalog_ref,
        name=m.name,
        t=m.t,
        t_end=m.t_end,
        confidence=m.confidence,
        quote=m.quote,
        said_as=m.said_as,
        cues=list(m.cues),
        prep_hints=list(m.prep_hints),
        vague_kind=m.vague_kind,
        relative_kind=m.relative_kind,
        relative_factor=m.relative_factor,
        ambiguous_unit=m.ambiguous_unit,
        andaaz_unit=m.andaaz_unit,
        has_quantity=m.has_quantity,
        add_verb=m.add_verb,
        measure_verb=m.measure_verb,
        unknown=m.unknown,
    )


def _speech_events(tl: MergedTimeline) -> None:
    speech = tl.speech
    if speech is None:
        return
    for clause in speech.clauses:
        for i, tech in enumerate(clause.techniques):
            t = clause.technique_times[i] if i < len(clause.technique_times) else clause.start
            tl.techniques.append(TechniqueEvent(t=t, t_end=clause.end, technique=tech, name=tech,
                                                heat=None, source=speech.witness))
        if clause.heat:
            tl.techniques.append(TechniqueEvent(t=clause.heat_t if clause.heat_t is not None else clause.start,
                                                t_end=clause.end, technique=None, name=f"heat_{clause.heat}",
                                                heat=clause.heat, source=speech.witness))
        for cue in clause.done_visual:
            tl.cues.append(CueEvent(t=clause.cue_times.get(cue, clause.start), channel="visual", cue=cue,
                                    source=speech.witness))
        for cue in clause.done_audio:
            tl.cues.append(CueEvent(t=clause.cue_times.get(cue, clause.start), channel="audio", cue=cue,
                                    source=speech.witness))
        if clause.is_warning:
            tl.tips.append(TipEvent(t=clause.start, t_end=clause.end, text=clause.text, kind="warning",
                                    source=speech.witness))
        elif clause.is_tip:
            tl.tips.append(TipEvent(t=clause.start, t_end=clause.end, text=clause.text, kind="tip",
                                    source=speech.witness))


# ───────────────────────────── video witnesses ─────────────────────────────


def _resolve_label(resolver: IngredientResolver, label: str) -> tuple[str, str | None, str, bool]:
    """``(key, catalog_ref, display_name, unknown)`` for a visual ingredient label."""
    text = str(label or "").strip()
    spaced = text.replace("_", " ").strip()
    hit = resolver.resolve(spaced) if spaced else None
    if hit is not None:
        return hit.id, hit.id, hit.name, False
    display = UNKNOWN_DISPLAY_NAMES.get(spaced.lower()) or (spaced[:1].upper() + spaced[1:]) or "Unknown ingredient"
    return slugify(display, fallback="ingredient"), None, display, True


def _visual_items(
    tl: MergedTimeline,
    name: str,
    env: WitnessEnvelope,
    resolver: IngredientResolver,
    units: dict[str, dict[str, Any]],
) -> list[ExtractedMention]:
    out: list[ExtractedMention] = []
    parser = quantity_parser(units)
    for item in env.items:
        data = item.data or {}
        conf = _item_conf(item)
        kind = item.kind
        if kind in ("ingredient_add", "ingredient_visual") and data.get("ingredient"):
            key, ref, display, unknown = _resolve_label(resolver, str(data["ingredient"]))
            mention = ExtractedMention(
                source=name, channel="visual", key=key, catalog_ref=ref, name=display, t=item.t,
                t_end=item.t_end, confidence=conf, visual_add=True, unknown=unknown,
                quote=str(data.get("evidence") or data.get("label_text") or "") or None,
                detail={k: v for k, v in data.items() if k in ("form", "container", "label_text", "evidence")},
            )
            cut = cut_from_form(str(data.get("form") or ""))
            if cut:
                mention.prep_hints.append(cut)
            for field, source, scale in (("amount_spoken", "speech", 0.8), ("amount_visual", "vision", 0.7)):
                raw = data.get(field)
                if not raw:
                    continue
                parsed = parser.parse(str(raw))
                cue, ambiguous, andaaz = _cue_from_parsed(
                    parsed, witness=name, confidence=conf * scale, t=item.t, t_end=item.t_end or item.t,
                    quote=str(raw), approx=False,
                )
                if cue is not None:
                    cue = cue.model_copy(update={"source": source})
                    mention.cues.append(cue)
                    mention.has_quantity = True
                    mention.ambiguous_unit = mention.ambiguous_unit or ambiguous
                    mention.andaaz_unit = mention.andaaz_unit or andaaz
            out.append(mention)
        elif kind == "prep" and data.get("ingredient"):
            key, ref, display, unknown = _resolve_label(resolver, str(data["ingredient"]))
            hints = [str(v) for v in (data.get("action"), data.get("size_hint"), data.get("form")) if v]
            out.append(ExtractedMention(source=name, channel="visual", key=key, catalog_ref=ref, name=display,
                                        t=item.t, t_end=item.t_end, confidence=conf * 0.8, prep_hints=hints,
                                        unknown=unknown, weak=unknown, detail={"prep": data}))
        elif kind in ("step_segment", "segment"):
            seg = _segment(tl, name, item, conf, resolver)
            if seg is not None:
                tl.segments.append(seg)
                for ref in seg.ingredient_refs:
                    out.append(ExtractedMention(source=name, channel="summary", key=ref, catalog_ref=ref,
                                                name=resolver.display_name(ref), t=seg.t, t_end=seg.t_end,
                                                confidence=conf * 0.6, weak=True, quote=seg.summary))
            for utensil in resolver.scan_utensils(str(data.get("summary") or "")):
                _add_equipment(tl, utensil, t=item.t, source=name)
        elif kind == "technique":
            tname = str(data.get("name") or "")
            tech = _technique_id(resolver, tname)
            heat = str(data.get("heat") or "").lower() or None
            tl.techniques.append(TechniqueEvent(t=item.t, t_end=item.t_end, technique=tech, name=tname or (tech or ""),
                                                heat=heat if heat in ("off", "low", "medium", "high") else None,
                                                source=name))
            if data.get("utensil"):
                rec = resolver.utensil(str(data["utensil"]))
                if rec:
                    _add_equipment(tl, rec, t=item.t, source=name)
        elif kind == "state_change":
            cue = str(data.get("cue") or data.get("what") or "").strip()
            if cue:
                tl.cues.append(CueEvent(t=item.t, channel="visual", cue=cue, source=name))
        elif kind == "utterance_tip":
            quote = str(data.get("quote") or "").strip()
            meaning = str(data.get("meaning_en") or "").strip()
            if quote or meaning:
                text = f"{quote} ({meaning})" if quote and meaning else (quote or meaning)
                tl.tips.append(TipEvent(t=item.t, t_end=item.t_end, text=text, kind="quote", source=name))
    return out


def _segment(
    tl: MergedTimeline, name: str, item: WitnessItem, conf: float, resolver: IngredientResolver
) -> StepSegment | None:
    data = item.data or {}
    summary = str(data.get("summary") or data.get("description") or data.get("label") or "").strip()
    label = str(data.get("label") or "").strip()
    t_end = item.t_end if item.t_end is not None else item.t + 5.0
    if item.kind == "segment" and not set(tokenize_text(summary)) & _ACTION_WORDS:
        return None  # Nova scene descriptions ("steel patila on a gas burner") are context, not steps
    refs = []
    for _, _, hit in resolver.scan(f"{label.replace('_', ' ')} {summary}"):
        if hit.id not in refs:
            refs.append(hit.id)
    return StepSegment(label=label or slugify(summary, fallback="step")[:40], summary=summary, t=item.t,
                       t_end=max(t_end, item.t), source=name, confidence=conf, ingredient_refs=refs)


def _technique_id(resolver: IngredientResolver, name: str) -> str | None:
    if not name:
        return None
    direct = slugify(name, fallback="")
    if direct and resolver.technique(direct):
        return direct
    for _, _, tech in find_phrases(tokenize_text(name), TECHNIQUE_STEMS):
        if resolver.technique(tech):
            return tech
    return None


def _add_equipment(tl: MergedTimeline, record: dict[str, Any], *, t: float | None, source: str,
                   capacity_ml: float | None = None, diameter_cm: float | None = None, fill_ml: float | None = None,
                   measured: bool = False) -> None:
    ref = str(record.get("id") or "")
    if not ref:
        return
    role: Literal["pot", "tool"] = "pot" if ref in POT_CLASSES or "pan" in ref or "cooker" in ref else "tool"
    for obs in tl.equipment:
        if obs.utensil_ref == ref:
            if measured and not obs.measured:
                obs.capacity_ml, obs.diameter_cm, obs.measured, obs.fill_ml = capacity_ml, diameter_cm, True, fill_ml
            return
    tl.equipment.append(EquipmentObs(
        utensil_ref=ref, name=str(record.get("name") or ref.replace("_", " ").capitalize()),
        capacity_ml=capacity_ml if capacity_ml is not None else _f(record.get("nominal_capacity_ml")),
        diameter_cm=diameter_cm if diameter_cm is not None else _f(record.get("nominal_diameter_cm")),
        measured=measured, t=t, role=role, fill_ml=fill_ml, source=source,
    ))


def _hypothesis(envs: Mapping[str, WitnessEnvelope]) -> dict[str, Any] | None:
    for env in envs.values():
        for item in env.items:
            if item.kind == "recipe_hypothesis":
                data = dict(item.data or {})
                data.setdefault("_source", env.witness)
                data.setdefault("_confidence", _item_conf(item))
                return data
    return None


# ───────────────────────────── geometry (W7) ─────────────────────────────


def _nearest_mention(
    mentions: list[ExtractedMention], t: float, *, window: float = W7_ASSOC_WINDOW_S
) -> ExtractedMention | None:
    candidates = [m for m in mentions if m.kind == "ingredient" and not m.weak and abs(m.t - t) <= window]
    if not candidates:
        return None

    def rank(m: ExtractedMention) -> tuple[float, int]:
        priority = 0 if m.visual_add else (1 if m.add_verb else 2)
        return (abs(m.t - t) + 1.5 * priority, priority)

    return min(candidates, key=rank)


def _associate(
    data: dict[str, Any], t: float, mentions: list[ExtractedMention], resolver: IngredientResolver
) -> tuple[str | None, ExtractedMention | None]:
    """Which ingredient a W7 measurement belongs to: named, named in its notes, or nearest in time."""
    label = data.get("ingredient") or data.get("ingredient_hint")
    if label:
        key, _, _, _ = _resolve_label(resolver, str(label))
        near = [m for m in mentions if m.key == key and abs(m.t - t) <= 3 * W7_ASSOC_WINDOW_S]
        return key, (min(near, key=lambda m: abs(m.t - t)) if near else None)
    for field in ("notes", "object_prompt", "label"):
        text = str(data.get(field) or "")
        hits = resolver.scan(text) if text else []
        if hits:
            key = hits[0][2].id
            near = [m for m in mentions if m.key == key]
            return key, (min(near, key=lambda m: abs(m.t - t)) if near else None)
    near = _nearest_mention(mentions, t)
    return (near.key, near) if near else (None, None)


def _geometry_items(
    tl: MergedTimeline,
    name: str,
    env: WitnessEnvelope,
    mentions: list[ExtractedMention],
    resolver: IngredientResolver,
) -> list[ExtractedMention]:
    out = list(mentions)
    for item in env.items:
        data = dict(item.data or {})
        conf = _item_conf(item)
        kind = item.kind
        if kind == "scale":
            if tl.scale is None or conf > float(tl.scale.get("confidence", 0) or 0):
                tl.scale = {**data, "confidence": conf, "t": item.t}
        elif kind == "hand_volume":
            if _f(data.get("mutthi_ml")):
                tl.hand_volume = {**data, "confidence": conf, "t": item.t, "witness": name}
        elif kind == "color":
            lab = data.get("lab")
            if isinstance(lab, list | tuple) and len(lab) == 3 and all(_f(v) is not None for v in lab):
                tl.colors.append(ColorSample(t=item.t, lab=[float(v) for v in lab], phase=data.get("phase"),
                                             confidence=conf, source=name,
                                             white_balance=data.get("white_balance_reference")))
        elif kind == "container":
            utensil_class = str(data.get("utensil_class") or "").strip().lower()
            fill = _f(data.get("fill_ml"))
            if utensil_class in POT_CLASSES and not data.get("ingredient"):
                rec = resolver.utensil(utensil_class) or {"id": slugify(utensil_class), "name": utensil_class.title()}
                _add_equipment(tl, rec, t=item.t, source=name, capacity_ml=_f(data.get("capacity_ml")),
                               diameter_cm=_f(data.get("diameter_cm")), fill_ml=fill, measured=True)
                continue
            if fill is None or fill <= 0:
                continue
            key, anchor = _associate(data, item.t, out, resolver)
            if key is None:
                tl.warnings.append(f"{name} container at {item.t:.0f}s not associated with an ingredient")
                continue
            sigma = _f(data.get("sigma_ml"))
            detail = {"w7_kind": "container", "utensil_class": utensil_class, "fill_fraction": data.get("fill_fraction")}
            target = _mention_for(out, key, anchor, item.t, name, conf, resolver)
            spoken = next(
                (
                    c
                    for m in sorted(out, key=lambda x: abs(x.t - item.t))
                    if m.key == key and abs(m.t - item.t) <= W7_ASSOC_WINDOW_S
                    for c in m.cues
                    if c.source == "speech" and c.unit == utensil_class and c.value
                ),
                None,
            )
            if spoken is not None:
                # "don katori" x the measured fill of *this* katori.
                cue = calibrate_unit_cue(spoken, unit_ml=fill, sigma_ml=sigma, witness=name, confidence=conf)
            else:
                cue = QuantityCue(source="geometry", witness=name, ml=fill, sigma_ml=sigma, confidence=conf,
                                  t=item.t, detail=detail)
            if cue is not None:
                cue.detail.update(detail)
                target.cues.append(cue)
                target.has_quantity = True
        elif kind == "pour":
            ml = _f(data.get("ml"))
            if ml is None or ml <= 0:
                continue
            key, anchor = _associate(data, item.t, out, resolver)
            if key is None:
                tl.warnings.append(f"{name} pour at {item.t:.0f}s not associated with an ingredient")
                continue
            method = str(data.get("method") or "")
            source = "hand_pour" if any(w in method for w in ("scoop", "hand", "mutthi")) else "geometry"
            target = _mention_for(out, key, anchor, item.t, name, conf, resolver)
            target.cues.append(QuantityCue(
                source=source, witness=name, ml=ml, sigma_ml=_f(data.get("sigma_ml")), confidence=conf, t=item.t,
                detail={"w7_kind": "pour", "method": method or None, "duration_s": data.get("duration_s"),
                        "scoop_count": data.get("scoop_count")},
            ))
            target.has_quantity = True
        elif kind == "grain":
            key, anchor = _associate(data, item.t, out, resolver)
            if key is None:
                tl.warnings.append(f"{name} grain at {item.t:.0f}s not associated with an ingredient")
                continue
            target = _mention_for(out, key, anchor, item.t, name, conf, resolver)
            target.detail.setdefault("grain_items", []).append({"t": item.t, "data": data, "confidence": conf})
    return out


def _mention_for(
    mentions: list[ExtractedMention],
    key: str,
    anchor: ExtractedMention | None,
    t: float,
    witness: str,
    conf: float,
    resolver: IngredientResolver,
) -> ExtractedMention:
    """The mention a W7 measurement attaches to (a geometry-only mention if none exists)."""
    if anchor is not None and anchor.key == key:
        return anchor
    ref = key if resolver.record(key) else None
    mention = ExtractedMention(source=witness, channel="geometry", key=key, catalog_ref=ref,
                               name=resolver.display_name(key) if ref else key.replace("_", " ").capitalize(),
                               t=t, confidence=conf, visual_add=False, unknown=ref is None)
    mentions.append(mention)
    return mention


# ───────────────────────────── linking & tracks ─────────────────────────────


def _link_deictic(tl: MergedTimeline, mentions: list[ExtractedMention],
                  resolver: IngredientResolver | None = None) -> list[ExtractedMention]:
    """"ab ye daal do": attach the spoken addition to what the camera saw being added.

    Without a camera add, fall back to what she showed earlier ("I have two cloves ... now put these in"):
    "this leaves" / "these spices" take the shown items they name, "these things" the latest group shown.
    """
    out: list[ExtractedMention] = []
    linked: set[str] = set()
    for m in mentions:
        if m.kind != "deictic":
            out.append(m)
            continue
        visuals = [v for v in mentions if v.kind == "ingredient" and v.visual_add
                   and abs(v.t - m.t) <= DEICTIC_WINDOW_S]
        targets = visuals or _shown_targets(m, mentions, linked, resolver)
        if not targets:
            # Deferred intent, or "put this crushed spices in" for items already linked: nothing to ask.
            if targets is not None and not _names_linked(m, mentions, linked, resolver):
                tl.unresolved_deictic.append(m)
            continue
        for v in targets:
            linked.add(v.key)
            out.append(ExtractedMention(
                source=m.source, channel="speech", key=v.key, catalog_ref=v.catalog_ref, name=v.name, t=m.t,
                t_end=m.t_end, confidence=round(min(m.confidence, v.confidence), 3), quote=m.quote,
                said_as=m.said_as, add_verb=True, unknown=v.unknown,
                detail={"deictic": True, **({} if visuals else {"linked_to": "shown"})},
            ))
    return out


_DEICTIC_FILLER = frozenset({"this", "these", "that", "those", "ye", "yeh", "isko", "inko", "put", "in", "here",
                             "into", "it", "them", "all", "now", "add", "daal", "daalo", "do", "the", "crushed"})


def _deictic_words(m: ExtractedMention) -> set[str]:
    return {w.rstrip("s") for w in tokenize_text(m.said_as or m.quote or "")} - _DEICTIC_FILLER


def _deictic_names(m: ExtractedMention, x: ExtractedMention, resolver: IngredientResolver | None) -> bool:
    """Does "this leaves" / "these spices" name ingredient x (by a word of its name, or spices by category)?"""
    words = _deictic_words(m)
    record = (resolver.record(x.catalog_ref) if resolver and x.catalog_ref else None) or {}
    names = {w.rstrip("s") for w in tokenize_text(x.name)}
    return bool(words & names) or ("spice" in words and str(record.get("category", "")).startswith("spice"))


def _names_linked(m: ExtractedMention, mentions: list[ExtractedMention], linked: set[str],
                  resolver: IngredientResolver | None) -> bool:
    return bool(_deictic_words(m)) and any(
        x.kind == "ingredient" and x.key in linked and _deictic_names(m, x, resolver) for x in mentions)


def _shown_targets(m: ExtractedMention, mentions: list[ExtractedMention], linked: set[str],
                   resolver: IngredientResolver | None) -> list[ExtractedMention] | None:
    """Shown items a spoken "put these in" adds; ``None`` when it defers to a later, named add."""
    added_before = {x.key for x in mentions if x.kind == "ingredient" and x.add_verb and x.t < m.t}
    pool: dict[str, ExtractedMention] = {}
    for x in sorted(mentions, key=lambda x: x.t):
        if (x.kind == "ingredient" and x.channel == "speech" and x.measure_verb and not x.add_verb and x.t < m.t
                and x.key not in added_before and x.key not in linked):
            pool.setdefault(x.key, x)
    if not pool:
        return []
    words = _deictic_words(m)
    hits = [x for x in pool.values() if _deictic_names(m, x, resolver)]
    if hits or words - {"thing", "cheez", "saman", "sab"}:
        return hits  # it named something; only what it named
    # "we're going to put these things in" ... "now put this crushed spices in": the later, named one is the add.
    later = [d for d in mentions if d.kind == "deictic" and d.t > m.t]
    pool = {k: x for k, x in pool.items()
            if not any(_deictic_names(d, x, resolver) for d in later)}
    if not pool:
        return None  # only intent ("we're going to put these in"); the named adds come later
    group = sorted(pool.values(), key=lambda x: x.t)
    k = len(group) - 1
    while k > 0 and group[k].t - group[k - 1].t <= 4.0:  # the latest run of things shown together
        k -= 1
    return group[k:]


_NEVER_MERGE_GENERIC = frozenset({"water", "salt", "sugar", "milk"})  # "salt" after "black salt" is plain salt


def _merge_generic(mentions: list[ExtractedMention]) -> list[ExtractedMention]:
    """"1 1/2 cups basmati rice ... add the drained rice": a later generic name without an amount is the one
    specific ingredient it is part of (rice -> basmati_rice, oil -> mustard_oil), not a second ingredient."""
    refs = {m.catalog_ref for m in mentions if m.kind == "ingredient" and m.catalog_ref}
    out: list[ExtractedMention] = []
    for m in mentions:
        g = m.catalog_ref
        if m.kind == "ingredient" and g and g not in _NEVER_MERGE_GENERIC and not m.has_quantity and not m.cues:
            parts = set(g.split("_"))
            specific = {r for r in refs if r != g and parts < set(r.split("_"))}
            if len(specific) == 1:
                target = next(x for x in mentions if x.catalog_ref == next(iter(specific)))
                m = m.model_copy(update={"key": target.key, "catalog_ref": target.catalog_ref, "name": target.name})
        out.append(m)
    return out


def _unify_unknowns(mentions: list[ExtractedMention]) -> list[ExtractedMention]:
    """ASR "trifle oil" and a W3 "truffle_oil" sighting 1 s apart are the same unknown ingredient."""
    unknown = [m for m in mentions if m.unknown and m.kind == "ingredient"]
    for i, a in enumerate(unknown):
        for b in unknown[i + 1 :]:
            if a.key == b.key or abs(a.t - b.t) > DEDUPE_WINDOW_S:
                continue
            ratio = strict_ratio(a.name, b.name)
            same_head = tokenize_text(a.name)[-1:] == tokenize_text(b.name)[-1:]
            if ratio >= 75 or (same_head and abs(a.t - b.t) <= 5):
                # Vision labels are spelled; ASR guesses are not, so the visual name wins.
                keep, drop = (b, a) if b.channel == "visual" and a.channel != "visual" else (a, b)
                for m in mentions:
                    if m.key == drop.key:
                        m.key, m.name = keep.key, keep.name
    return mentions


def _build_tracks(mentions: list[ExtractedMention], resolver: IngredientResolver) -> list[IngredientTrack]:
    strong_exists = any(not m.weak for m in mentions if m.kind == "ingredient")
    tracks: dict[str, IngredientTrack] = {}
    for m in sorted(mentions, key=lambda x: x.t):
        if m.kind != "ingredient":
            continue
        if m.weak and strong_exists and m.key not in tracks:
            continue  # summaries corroborate; they never invent an ingredient
        track = tracks.get(m.key)
        if track is None:
            rec = resolver.record(m.catalog_ref)
            track = IngredientTrack(
                key=m.key,
                catalog_ref=m.catalog_ref if rec else None,
                name=resolver.display_name(m.catalog_ref) if rec else m.name,
                record=rec,
                sensitivity=(rec or {}).get("sensitivity"),
                density=_f((rec or {}).get("density_g_per_ml")),
                piece_g=_f((rec or {}).get("typical_piece_g")),
                category=(rec or {}).get("category"),
                default_unit=(rec or {}).get("default_unit"),
                unknown=rec is None,
            )
            tracks[m.key] = track
        track.mentions.append(m)
        for g in m.detail.get("grain_items", []):
            track.grain_items.append(g)
    for track in tracks.values():
        _normalize_cues(track)
        track.events = _cluster_events(track)
    return list(tracks.values())


def _normalize_cues(track: IngredientTrack) -> None:
    for m in track.mentions:
        m.cues = [piece_cue_to_count(length_cue_to_grams(c, track.piece_g)) for c in m.cues]


def _cluster_events(track: IngredientTrack) -> list[AdditionEvent]:
    strong = sorted((m for m in track.mentions if not m.weak), key=lambda m: m.t)
    weak = [m for m in track.mentions if m.weak]
    if not strong:
        strong, weak = sorted(weak, key=lambda m: m.t), []
    clusters: list[list[ExtractedMention]] = []
    for m in strong:
        if clusters and m.t - max(x.t_end or x.t for x in clusters[-1]) <= SPLIT_GAP_S:
            clusters[-1].append(m)
        else:
            clusters.append([m])

    def quantified(cluster: list[ExtractedMention]) -> bool:
        return any(m.has_quantity or m.cues or m.relative_kind for m in cluster)

    parts = [c for c in clusters if quantified(c)]
    if not parts:
        parts = [[m for c in clusters for m in c]]
    else:
        for c in clusters:
            if quantified(c):
                continue
            centre = sum(m.t for m in c) / len(c)
            nearest = min(parts, key=lambda p: abs(sum(x.t for x in p) / len(p) - centre))
            nearest.extend(c)
    for w in weak:
        nearest = min(parts, key=lambda p: min(abs(x.t - w.t) for x in p))
        nearest.append(w)

    events: list[AdditionEvent] = []
    for part in parts:
        part.sort(key=lambda m: m.t)
        adds = [m for m in part if (m.visual_add or m.add_verb) and not m.weak]
        strong_part = [m for m in part if not m.weak] or part
        primary = adds[0].t if adds else strong_part[0].t
        rel = next((m for m in part if m.relative_kind), None)
        events.append(AdditionEvent(
            t=part[0].t,
            t_end=max(m.t_end or m.t for m in part),
            primary_t=primary,
            mentions=part,
            relative_kind=rel.relative_kind if rel else None,
            relative_factor=rel.relative_factor if rel else None,
            ambiguous_unit=any(m.ambiguous_unit for m in part),
        ))
    events.sort(key=lambda e: e.primary_t)
    return events


def _attach_hand_volume(tl: MergedTimeline) -> None:
    hv = tl.hand_volume
    if not hv:
        return
    mutthi = _f(hv.get("mutthi_ml"))
    if not mutthi:
        return
    for track in tl.tracks:
        for m in track.mentions:
            m.cues = [
                calibrate_hand_cue(c, mutthi_ml=mutthi, sigma_ml=_f(hv.get("sigma_ml")),
                                   witness=str(hv.get("witness") or "w7_geometry"))
                if c.source == "speech" and c.unit == "mutthi" and not c.is_vague else c
                for c in m.cues
            ]


# ───────────────────────────── segments without video ─────────────────────────────


def _speech_segments(tl: MergedTimeline) -> list[StepSegment]:
    """Voice notes: one step per spoken instruction, merging fragments and seasonings."""
    speech = tl.speech
    if speech is None or not speech.clauses:
        return []
    by_sentence: dict[int, list[Any]] = {}
    for clause in speech.clauses:
        by_sentence.setdefault(clause.sentence, []).append(clause)
    mentions_by_clause: dict[int, list[SpeechMention]] = {}
    for m in speech.mentions:
        mentions_by_clause.setdefault(m.clause_index, []).append(m)

    segments: list[StepSegment] = []
    for sentence_clauses in by_sentence.values():
        text = " ".join(c.text for c in sentence_clauses)
        ms = [m for c in sentence_clauses for m in mentions_by_clause.get(c.index, []) if m.kind == "ingredient"]
        verbs = any(c.add_verb or c.techniques or c.heat for c in sentence_clauses)
        measure_only = ms and all(m.measure_verb and not m.add_verb for m in ms) and not any(
            c.techniques for c in sentence_clauses)
        if measure_only:
            continue  # "ek katori rava nikal lo" is measured here and added later
        seg = StepSegment(
            label=slugify(" ".join(c.text for c in sentence_clauses[:1]), fallback="step")[:40],
            summary=text, t=sentence_clauses[0].start, t_end=max(c.end for c in sentence_clauses),
            source=speech.witness, confidence=sum(c.word_conf for c in sentence_clauses) / len(sentence_clauses),
            ingredient_refs=[m.key for m in ms], from_speech=True,
            clause_indices=[c.index for c in sentence_clauses],
        )
        seasoning_only = ms and all(_is_seasoning(tl, m.catalog_ref) for m in ms) and not any(
            c.techniques for c in sentence_clauses)
        fragment = not verbs and not any(c.measure_verb for c in sentence_clauses)
        # "... adrak kaddu kas karke": a participle with no verb of its own continues the last step.
        continuation = (
            bool(sentence_clauses[-1].tokens)
            and sentence_clauses[-1].tokens[-1] in _PARTICIPLES
            and not any(c.add_verb for c in sentence_clauses)
        )
        if segments and (seasoning_only or fragment or continuation):
            prev = segments[-1]
            prev.summary = f"{prev.summary}; {seg.summary}"
            prev.t_end = max(prev.t_end, seg.t_end)
            prev.ingredient_refs += [r for r in seg.ingredient_refs if r not in prev.ingredient_refs]
            prev.clause_indices += seg.clause_indices
            continue
        if not ms and not verbs and not any(c.done_visual or c.done_audio or c.is_tip for c in sentence_clauses):
            continue
        segments.append(seg)
    deictic_t = [m.t for tr in tl.tracks for m in tr.mentions if m.detail.get("deictic")]
    deictic_t += [m.t for m in tl.unresolved_deictic]
    return _coalesce_narration(segments, speech, deictic_t)


_HEAT_TECHNIQUES = frozenset({
    "bhunna", "tadka", "baghar", "dum", "dhungar", "ubaalna", "kadhna", "dheemi_aanch", "pressure_cook", "bhaap_steam",
    "talna", "shallow_fry", "sekna_roast_tawa", "phulana_puff", "dry_roast", "saute", "stir_fry", "tandoor_roast",
    "bake", "grill", "broil", "simmer", "blanch", "poach", "braise", "temper_oil", "caramelize", "deglaze",
})


def _coalesce_narration(segments: list[StepSegment], speech: SpeechExtraction,
                        deictic_t: list[float]) -> list[StepSegment]:
    """Narrated videos repeat themselves ("let it boil ... now it's boiling") and chat between steps.

    A new step starts when something is first added (a new named or a "put these in" ingredient), when a prep technique
    the step doesn't have yet begins (crush, strain), or when a step that already has a heat technique gets a
    different one (fry, then simmer). Repeats, chatter and the first heat after an add ("add the milk ... let
    it boil") continue the current step.
    """
    clauses = {c.index: c for c in speech.clauses}
    out: list[StepSegment] = []
    heat: set[str] = set()
    prep: set[str] = set()
    seen: set[str] = set()
    for seg in segments:
        cs = [clauses[i] for i in seg.clause_indices if i in clauses]
        seg_tech = {t for c in cs for t in c.techniques}
        seg_heat, seg_prep = seg_tech & _HEAT_TECHNIQUES, seg_tech - _HEAT_TECHNIQUES
        # "now the water is boiling" names the water again; only a first mention is an addition.
        # A "put these in" counts only when it was linked to something (or will be asked about), not mere intent.
        adds = bool(set(seg.ingredient_refs) - seen) or any(seg.t - 0.5 <= t <= seg.t_end + 0.5 for t in deictic_t)
        seen |= set(seg.ingredient_refs)
        if out and not adds and seg_prep <= prep and (not heat or seg_heat <= heat):
            prev = out[-1]
            prev.summary = f"{prev.summary}; {seg.summary}"
            prev.t_end = max(prev.t_end, seg.t_end)
            prev.clause_indices += seg.clause_indices
            prev.ingredient_refs += [r for r in seg.ingredient_refs if r not in prev.ingredient_refs]
            heat |= seg_heat
            continue
        out.append(seg)
        heat, prep = set(seg_heat), set(seg_prep)
    return out


def _is_seasoning(tl: MergedTimeline, ref: str | None) -> bool:
    track = tl.track(ref) if ref else None
    rec = track.record if track else None
    return bool(rec) and rec.get("sensitivity") == "high" and rec.get("category") in ("seasoning", "spice")


def _hypothesis_segments(tl: MergedTimeline) -> list[StepSegment]:
    hyp = tl.hypothesis or {}
    steps = hyp.get("steps") or []
    out: list[StepSegment] = []
    for i, step in enumerate(steps if isinstance(steps, list) else []):
        if isinstance(step, str):
            text, t0, t1 = step, None, None
        elif isinstance(step, dict):
            text = str(step.get("text") or step.get("instruction") or step.get("summary") or "")
            t0, t1 = _f(step.get("t_start") or step.get("start")), _f(step.get("t_end") or step.get("end"))
        else:
            continue
        if not text:
            continue
        start = t0 if t0 is not None else float(i * 30)
        out.append(StepSegment(label=f"step_{i + 1}", summary=text, t=start, t_end=t1 if t1 is not None else start + 30,
                               source=str(hyp.get("_source", "w2_pegasus_recipe")),
                               confidence=float(hyp.get("_confidence", 0.5))))
    return out


# ───────────────────────────── dish prior scaling ─────────────────────────────


def _dish_prior(
    tl: MergedTimeline, catalog: CatalogStore, units: dict[str, dict[str, Any]], servings_hint: float | None
) -> DishPrior | None:
    record = tl.dish_record
    if not tl.dish_ref or not record:
        return None
    keys = _prior_keys(record)
    if not keys:
        return None
    ratios = record.get("typical_ratios") or {}
    basis = str(ratios.get("basis") or "")
    prior = DishPrior(dish_id=tl.dish_ref, basis=basis, servings_base_dish=_f(record.get("servings_base")))
    resolver = get_resolver(catalog)

    # Basis: "1 kg carrot", "200 g thick poha", "2 cups", "4 servings".
    parsed = quantity_parser(units).parse(basis)
    remainder = parsed.remainder_text.strip()
    anchor_hit = resolver.scan(remainder) if remainder else []
    if anchor_hit:
        prior.anchor_id = anchor_hit[0][2].id
        if parsed.g_nominal:
            prior.anchor_dim, prior.anchor_amount = "g", parsed.g_nominal
        elif parsed.ml_nominal:
            prior.anchor_dim, prior.anchor_amount = "ml", parsed.ml_nominal
        elif parsed.count or parsed.value:
            prior.anchor_dim, prior.anchor_amount = "count", parsed.count or parsed.value

    track_ids = [t.key for t in tl.tracks]
    for prior_key, (packed, (lo, hi)) in keys.items():
        ing_id, dim = packed.split("|")
        target = _family_match(track_ids, ing_id) or ing_id
        prior.ranges[target] = PriorRange(ingredient_id=target, prior_key=prior_key, dim=dim,  # type: ignore[arg-type]
                                          lo=lo, hi=hi, raw_lo=lo, raw_hi=hi)

    # Batch factor k: anchor ingredient first, else a robust weighted log-median over measured ones.
    first_pass: dict[str, Any] = {}
    for track in tl.tracks:
        cues = [c for e in track.events for c in e.cues if c.source != "prior"]
        numeric = [c for c in cues if not c.is_vague and not c.detail.get("andaaz_unit")]
        if not numeric:
            continue
        fused = fuse_ingredient_quantity(numeric, density_g_per_ml=track.density, typical_piece_g=track.piece_g,
                                         sensitivity=track.sensitivity)
        if fused.conflict or fused.median is None:
            continue
        first_pass[track.key] = fused
    estimates: list[tuple[float, float, str]] = []
    anchor_k: float | None = None
    for target, rng in prior.ranges.items():
        fused = first_pass.get(target)
        if fused is None:
            continue
        track = tl.track(target)
        q = fused.quantity
        observed = {"ml": q.ml, "g": q.g, "count": q.count}.get(rng.dim)
        if observed is None and rng.dim != "count" and track is not None and track.density:
            observed = q.ml * track.density if rng.dim == "g" and q.ml else (q.g / track.density if q.g else None)
        mid = math.sqrt(max(rng.lo, rng.hi * 0.1) * rng.hi)
        if not observed or observed <= 0 or mid <= 0:
            continue
        ratio = observed / mid
        if target == prior.anchor_id or (prior.anchor_id and _family_match([target], prior.anchor_id)):
            anchor_k = ratio
        weight = 1.0 / (fused.sigma_log ** 2 + 0.15 ** 2)
        estimates.append((math.log(ratio), weight, rng.dim))
    if anchor_k is not None:
        prior.k, prior.k_source = anchor_k, "anchor"
    elif estimates:
        # Liquid volume (water, milk, stock...) is the batch-size signal a cook actually goes
        # by -- "a cup of tea is 250-300 ml" -- and it is measured in amounts large enough that
        # a transcription slip moves it by a few percent, not by 10x. A spice or seasoning
        # measured in single-digit grams or a pod count has a narrow typical_ratios range, so
        # the same absolute ASR error (e.g. "dedh" 1.5 misheard as a bigger number) turns into a
        # huge ratio there; letting that alone set the whole dish's batch multiplier is how one
        # misheard spice amount turns a 2-serving chai into a 24-36 serving one. Prefer the ml
        # (liquid) estimates when there are any; fall back to everything otherwise.
        liquid = [(lr, w) for lr, w, dim in estimates if dim == "ml"]
        pool = liquid or [(lr, w) for lr, w, _ in estimates]
        pool.sort()
        total = sum(w for _, w in pool)
        acc = 0.0
        for log_ratio, w in pool:
            acc += w
            if acc >= total / 2:
                source = "weighted_median_ml" if liquid else "weighted_median_all"
                prior.k, prior.k_source = math.exp(log_ratio), f"{source}_{len(pool)}"
                break
    elif servings_hint and prior.servings_base_dish:
        prior.k, prior.k_source = servings_hint / prior.servings_base_dish, "servings_hint"
    # A home cook filming one demo is not batching for a hall; a 6x pot is already generous and
    # keeps one bad estimate from inflating "serves 2" into "serves 36" (see above).
    prior.k = max(0.1, min(6.0, prior.k))
    for rng in prior.ranges.values():
        rng.lo, rng.hi = rng.raw_lo * prior.k, rng.raw_hi * prior.k

    for track in tl.tracks:
        rng = prior.ranges.get(track.key)
        if rng is None:
            continue
        lo = rng.lo if rng.lo > 0 else rng.hi * 0.1
        conf = 0.4 if rng.raw_lo > 0 else 0.3
        cue = QuantityCue(source="prior", witness="catalog_prior", confidence=conf,
                          detail={"dish": tl.dish_ref, "prior_key": rng.prior_key, "k": round(prior.k, 4),
                                  "k_source": prior.k_source, "basis": basis})
        if rng.dim == "ml":
            cue.ml_lo, cue.ml_hi = lo, rng.hi
        elif rng.dim == "g":
            cue.g_lo, cue.g_hi = lo, rng.hi
        else:
            cue.count_lo, cue.count_hi = max(0.5, lo), rng.hi
        track.prior_cue = cue
        mid = math.sqrt(lo * rng.hi)
        if rng.dim == "ml":
            track.prior_mid_ml = mid
        elif rng.dim == "g" and track.density:
            track.prior_mid_ml = mid / track.density
    return prior


def _servings(tl: MergedTimeline, servings_hint: float | None) -> None:
    if servings_hint and servings_hint > 0:
        tl.servings_base, tl.servings_source = float(servings_hint), "hint"
        return
    if tl.speech and tl.speech.servings_hint:
        tl.servings_base, tl.servings_source = float(tl.speech.servings_hint), "speech"
        return
    if tl.prior and tl.prior.servings_base_dish:
        raw = tl.prior.servings_base_dish * tl.prior.k
        tl.servings_base, tl.servings_source = float(max(1, round(raw))), f"dish_prior_k={tl.prior.k:.2f}"
        return
    if tl.dish_record and _f(tl.dish_record.get("servings_base")):
        tl.servings_base, tl.servings_source = float(tl.dish_record["servings_base"]), "dish"
        return
    pot = next((e for e in tl.equipment if e.role == "pot" and e.fill_ml), None)
    if pot and pot.fill_ml:
        tl.servings_base, tl.servings_source = float(max(1, round(pot.fill_ml / 250.0))), "batch_volume"
        return
    tl.servings_base, tl.servings_source = 2.0, "default"
