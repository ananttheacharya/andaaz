"""Deterministic multilingual transcript mining: ingredients, amounts, prep, heat, cues and tips.

Works on a fused ASR transcript (word timestamps) or plain text and needs no model call, so it
powers voice notes, the offline/ablation configurations and the worst-case fixtures.

Pipeline per transcript:

1. **Sentences** on pauses (gap > 0.7 s) and punctuation; **clauses** on conjunctions
   (``aur``, ``phir``, ``uske baad``, ``aani``, ``mag``, ``then``) and after action verbs
   (``daal do``, ``ghalun``, ``nikal lo``, ``karun``) so ``"daal do | do elaichi"`` splits right.
2. Per clause, longest-first spans for prep (``kootke``, ``kaddu kas``, ``mota``), vague amounts
   (``thoda sa``, ``chavinusar``, ``andaaz se``), relative amounts (``utna hi``), heat, techniques
   and done-when cues are consumed *before* ingredient matching, so ``kaddu`` in ``kaddu kas`` is
   never read as pumpkin.
3. Ingredient n-grams (4 -> 1) through the high-precision :class:`IngredientResolver`; unknown
   ingredients are kept when a quantity introduces them (``"ek chammach truffle oil"``).
4. Each ingredient takes the quantity phrase before it; a trailing phrase belongs to it only when
   no later ingredient claims it, except post-nominal "to taste" words (``meeth chavinusar``).
"""

from __future__ import annotations

import re
import weakref
from functools import lru_cache
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, Field

from andaaz_common.models import FusedTranscript, FusedWord
from andaaz_common.quantities import ParsedQuantity, parse_andaaz

from .fusion import QuantityCue
from .lexicon import (
    ADD_VERBS,
    ANDAAZ_UNITS,
    APPROX_WORDS,
    AUX_AFTER_VERB,
    CLAUSE_CONJUNCTION_PHRASES,
    CLAUSE_CONJUNCTIONS,
    COMPOUND_HEADS,
    COORDINATORS,
    DEICTIC_WORDS,
    DONE_CUES,
    EN_LEADING_VERBS,
    HEAT_PHRASES,
    MEASURE_VERBS,
    PREP_PHRASES,
    RINSE_WORDS,
    SEASON_WORDS,
    SERVING_SUGGESTION_RE,
    STOPWORDS,
    TECHNIQUE_STEMS,
    TIP_MARKERS,
    VAGUE_PHRASES,
    WARNING_MARKERS,
    classify_vague,
    clean_token,
    contains_phrase,
    ends_clause,
    find_phrases,
    slugify,
    strip_parenthetical,
    tokenize_text,
)
from .resolver import UNKNOWN_DISPLAY_NAMES, get_resolver, long_enough, strict_ratio

if TYPE_CHECKING:
    from andaaz_catalog import CatalogStore

    from .resolver import IngredientResolver

PAUSE_GAP_S = 0.7
DISH_MIN_SCORE = 82.0

_CLAUSE_END_VERBS: frozenset[str] = ADD_VERBS | MEASURE_VERBS | frozenset(
    ["karo", "karun", "karke", "karna", "karaychi", "karaycha", "karayche", "lagao", "lagaiye", "raho", "rahiye", "rakho", "bhoono", "bhuno", "bhajun", "bhuniye", "pakao"]
)
_QTY_MODIFIERS: frozenset[str] = frozenset(
    ["bhar", "bharke", "heaped", "heaping", "level", "bada", "badi", "bade", "chhota", "chhoti", "chhote", "chota", "choti", "small", "big", "large", "full", "poori", "poora", "puri", "packed", "scant", "halka", "sapaat", "sapat", "rounded", "double"]
)
_QTY_FILLERS: frozenset[str] = frozenset(["of", "ka", "ki", "ke", "a", "an"])
# Function words the unit table happens to contain ("in" = inch, "can" = tin).
_NOT_UNIT_TOKENS: frozenset[str] = frozenset(["in", "can", "tin", "to", "on", "at", "is", "it"])
_RELATIVE_PHRASES: tuple[tuple[str, ...], ...] = tuple(
    sorted(
        {
            tuple(p.split())
            for p in (
                "utna hi", "utni hi", "utne hi", "itna hi", "itni hi", "itne hi", "uska aadha", "uski aadhi",
                "iska aadha", "iski aadhi", "uske aadhe", "uska adha", "iska adha", "uska double",
                "uska dugna", "dugna", "dugni", "barabar", "same amount", "same quantity", "as much",
                "equal amount", "half of that", "double that", "twice that",
            )
        },
        key=len,
        reverse=True,
    )
)
_SERVING_WORDS = frozenset(
    ["log", "logon", "logo", "logo_ke", "people", "persons", "person", "servings", "serving", "serves", "jan", "janon", "jano", "lokanchi", "lokansathi", "lokan", "members", "bande"]
)
_CLAUSE_END_AUX = frozenset(["karo", "karna", "kar", "karke", "karun", "kiya", "kijiye"])
_DISH_TRIGGERS = frozenset(["banayenge", "banaenge", "banate", "banana", "bana", "banane", "recipe", "making", "make",
                            "banvuya", "karuya", "enjoy"])
_SIZE_WORDS = frozenset(["chhota", "chhote", "chhoti", "chota", "choti", "bada", "bade", "badi", "tea", "table", "khane", "chai"])
_EXTRA_UNIT_SYNONYMS: dict[str, list[str]] = {
    "chutki": ["chimut", "chimuth", "chimutbhar", "chimtibhar", "chimti"],
    "mutthi": ["muthi", "mutthi bhar", "muthi bhar"],
    "chammach": ["chamach", "chammuch", "chamchaa"],
}


# ───────────────────────────── models ─────────────────────────────


class SpeechWord(BaseModel):
    text: str
    tok: str
    start: float
    end: float
    confidence: float = 0.8
    punct_end: bool = False


class ClauseInfo(BaseModel):
    index: int
    sentence: int
    coordinated_next: bool = False
    start: float
    end: float
    text: str
    tokens: list[str]
    word_conf: float = 0.8
    add_verb: bool = False
    measure_verb: bool = False
    rinse: bool = False
    season: bool = False
    deictic: bool = False
    techniques: list[str] = Field(default_factory=list)
    technique_times: list[float] = Field(default_factory=list)
    heat: str | None = None
    heat_t: float | None = None
    done_visual: list[str] = Field(default_factory=list)
    done_audio: list[str] = Field(default_factory=list)
    cue_times: dict[str, float] = Field(default_factory=dict)
    is_tip: bool = False
    is_warning: bool = False
    n_ingredients: int = 0


class SpeechMention(BaseModel):
    kind: Literal["ingredient", "deictic"] = "ingredient"
    key: str
    catalog_ref: str | None = None
    name: str
    surface: str
    said_as: str
    t: float
    t_end: float
    clause_index: int
    sentence: int
    quantity_text: str | None = None
    cues: list[QuantityCue] = Field(default_factory=list)
    relative_kind: str | None = None
    relative_factor: float | None = None
    vague_kind: str | None = None
    ambiguous_unit: bool = False
    andaaz_unit: bool = False
    has_quantity: bool = False
    prep_hints: list[str] = Field(default_factory=list)
    add_verb: bool = False
    measure_verb: bool = False
    season: bool = False
    confidence: float = 0.7
    catalog_score: float = 0.0
    unknown: bool = False
    quote: str = ""
    witness: str = "speech"


class SpeechExtraction(BaseModel):
    text: str = ""
    words: list[SpeechWord] = Field(default_factory=list)
    clauses: list[ClauseInfo] = Field(default_factory=list)
    mentions: list[SpeechMention] = Field(default_factory=list)
    servings_hint: float | None = None
    dish_candidates: list[dict[str, Any]] = Field(default_factory=list)
    language_mix: str = "unknown"
    witness: str = "speech"


# ───────────────────────────── units / tokens ─────────────────────────────


_AUGMENTED: weakref.WeakKeyDictionary[Any, dict[str, dict[str, Any]]] = weakref.WeakKeyDictionary()


def augmented_units(catalog: CatalogStore | None) -> dict[str, dict[str, Any]]:
    """Catalog unit table plus regional spellings the seeds miss (``chimut`` = pinch); cached."""
    if catalog is not None:
        cached = _AUGMENTED.get(catalog)
        if cached is not None:
            return cached
    table = _build_augmented_units(catalog)
    if catalog is not None:
        _AUGMENTED[catalog] = table
    return table


def _build_augmented_units(catalog: CatalogStore | None) -> dict[str, dict[str, Any]]:
    base: dict[str, dict[str, Any]] = {}
    if catalog is not None:
        try:
            base = catalog.all_units_map()
        except Exception:
            base = {}
    out = {code: dict(unit) for code, unit in base.items()}
    for code, extra in _EXTRA_UNIT_SYNONYMS.items():
        if code not in out:
            continue
        synonyms = out[code].get("synonyms") or {}
        synonyms = dict(synonyms) if isinstance(synonyms, dict) else {"x": list(synonyms)}
        synonyms["x_orch"] = list(extra)
        out[code]["synonyms"] = synonyms
    return out


class QuantityParser:
    """Memoized ``parse_andaaz`` that keeps the catalog unit table authoritative.

    ``parse_andaaz(units=...)`` rebuilds its unit index on every call (~40 ms), so phrases are parsed
    with the built-in (cached) table first and only fall back to the full catalog table when a
    token is a catalog-only unit word (``chimut``, ``drizzle``). Volumes and masses are then
    recomputed from the catalog unit record, so the seeds remain the single source of truth.
    """

    def __init__(self, units: dict[str, dict[str, Any]]) -> None:
        self.units = units
        self._cache: dict[tuple[str, float | None], ParsedQuantity] = {}
        self.unit_tokens: dict[str, str] = {}
        for code, unit in units.items():
            synonyms = unit.get("synonyms") or {}
            values = (
                [v for vs in synonyms.values() for v in (vs or [])]
                if isinstance(synonyms, dict)
                else list(synonyms)
            )
            for phrase in [code, *values]:
                toks = tokenize_text(str(phrase))
                if len(toks) == 1 and unit.get("kind") != "vague":
                    self.unit_tokens.setdefault(toks[0], code)

    def parse(self, text: str, density: float | None = None) -> ParsedQuantity:
        key = (text, density)
        if key in self._cache:
            return self._cache[key]
        parsed = parse_andaaz(text)
        toks = tokenize_text(text)
        if parsed.unit_code is None and any(t in self.unit_tokens for t in toks):
            parsed = parse_andaaz(text, units=self.units)
        parsed = self._recompute(parsed, density)
        self._cache[key] = parsed
        return parsed

    def _recompute(self, parsed: ParsedQuantity, density: float | None) -> ParsedQuantity:
        unit = self.units.get(parsed.unit_code or "")
        if not unit or parsed.value is None:
            if density and parsed.ml_nominal is not None and parsed.g_nominal is None:
                return parsed.model_copy(update={
                    "g_lo": (parsed.ml_lo or parsed.ml_nominal) * density,
                    "g_nominal": parsed.ml_nominal * density,
                    "g_hi": (parsed.ml_hi or parsed.ml_nominal) * density,
                })
            return parsed
        lo_v = parsed.value_lo if parsed.value_lo is not None else parsed.value
        hi_v = parsed.value_hi if parsed.value_hi is not None else parsed.value
        f = parsed.modifier_factor or 1.0
        update: dict[str, Any] = {}
        kind = unit.get("kind")
        if kind == "volume" and unit.get("ml_nominal") is not None:
            nom = float(unit["ml_nominal"])
            lo = float(unit.get("ml_lo") or nom)
            hi = float(unit.get("ml_hi") or nom)
            update.update(ml_lo=lo_v * lo * f, ml_nominal=parsed.value * nom * f, ml_hi=hi_v * hi * f)
            update["sigma_ml"] = (update["ml_hi"] - update["ml_lo"]) / 3.29
            if density:
                update.update(g_lo=update["ml_lo"] * density, g_nominal=update["ml_nominal"] * density,
                              g_hi=update["ml_hi"] * density)
        elif kind == "mass" and unit.get("g_nominal") is not None:
            nom = float(unit["g_nominal"])
            update.update(g_lo=lo_v * nom * f, g_nominal=parsed.value * nom * f, g_hi=hi_v * nom * f)
        return parsed.model_copy(update=update) if update else parsed

    def is_qty_token(self, tok: str) -> bool:
        if not tok or tok in _QTY_FILLERS or tok in _NOT_UNIT_TOKENS:
            return False
        if re.fullmatch(r"\d+(?:[./]\d+)?", tok) or tok in self.unit_tokens:
            return True
        parsed = parse_andaaz(tok)
        return parsed.value is not None or (parsed.unit_code is not None and parsed.unit_code != "to_taste")


_PARSERS: dict[int, tuple[dict[str, dict[str, Any]], QuantityParser]] = {}


def quantity_parser(units: dict[str, dict[str, Any]]) -> QuantityParser:
    entry = _PARSERS.get(id(units))
    if entry is None or entry[0] is not units:
        entry = (units, QuantityParser(units))
        _PARSERS[id(units)] = entry
    return entry[1]


def _parse(text: str, units: dict[str, dict[str, Any]], density: float | None = None) -> ParsedQuantity:
    return quantity_parser(units).parse(text, density)


def _is_qty_token(tok: str, units: dict[str, dict[str, Any]]) -> bool:
    return quantity_parser(units).is_qty_token(tok)


_PREP_TOKENS_SET: frozenset[str] = frozenset(t for p, _, _ in PREP_PHRASES for t in p)


@lru_cache(maxsize=1)
def _vague_phrase_list() -> tuple[tuple[tuple[str, ...], str], ...]:
    return tuple((p, kind) for kind, phrases in VAGUE_PHRASES.items() for p in phrases)


# ───────────────────────────── words / clauses ─────────────────────────────


def _words_from(transcript: FusedTranscript | str | None, words: list[Any] | None) -> list[SpeechWord]:
    out: list[SpeechWord] = []
    source: list[Any] = list(words or [])
    if not source and isinstance(transcript, FusedTranscript):
        source = list(transcript.words)
    if source:
        for w in source:
            if isinstance(w, FusedWord):
                text, start, end, conf = w.word, w.start, w.end, w.confidence
            elif isinstance(w, dict):
                text = str(w.get("word") or w.get("text") or "")
                start = float(w.get("start", w.get("t", 0.0)) or 0.0)
                end = float(w.get("end", w.get("t_end", start)) or start)
                conf = float(w.get("confidence", 0.8) or 0.8)
            else:
                text, start, end, conf = str(getattr(w, "word", "")), float(getattr(w, "start", 0.0)), \
                    float(getattr(w, "end", 0.0)), float(getattr(w, "confidence", 0.8))
            for piece in str(text).split():
                tok = clean_token(piece)
                if tok:
                    out.append(SpeechWord(text=piece, tok=tok, start=start, end=max(end, start),
                                          confidence=conf, punct_end=ends_clause(piece)))
        out.sort(key=lambda w: w.start)
        return out
    text = transcript.text if isinstance(transcript, FusedTranscript) else (transcript or "")
    pieces = [p for p in str(text).split() if clean_token(p)]
    for i, piece in enumerate(pieces):  # untimed text: 0.5 s per word
        out.append(SpeechWord(text=piece, tok=clean_token(piece), start=i * 0.5, end=i * 0.5 + 0.45,
                              confidence=0.75, punct_end=ends_clause(piece)))
    return out


def _sentences(words: list[SpeechWord]) -> list[list[SpeechWord]]:
    sentences: list[list[SpeechWord]] = []
    current: list[SpeechWord] = []
    for i, w in enumerate(words):
        if current and (w.start - current[-1].end > PAUSE_GAP_S):
            sentences.append(current)
            current = []
        current.append(w)
        if w.punct_end and i + 1 < len(words):
            sentences.append(current)
            current = []
    if current:
        sentences.append(current)
    return sentences


_MIXED_NUMBER_RE = re.compile(r"\d+(?:/\d+)?|one|two|three|four|five|ek|do|teen|char|paanch")


_VESSEL_WORDS = frozenset({"pan", "pot", "kadai", "kadhai", "karahi", "cooker", "patila", "tawa", "saucepan", "vessel"})


def _shows_ingredients(toks: list[str]) -> bool:
    """"I have 3 tsp of tea here", "we need two cloves": mise en place, added later (like "nikal lo")."""
    if any(t in _VESSEL_WORDS for t in toks):  # "I have in this pan 1.5 cups of water": already in the pot
        return False
    return any(a in ("i", "we", "you") and b in ("have", "need", "will", "ll") and (b != "will" or c == "need")
               for a, b, c in zip(toks, toks[1:], [*toks[2:], ""], strict=False))


def _clauses(sentence: list[SpeechWord]) -> list[tuple[list[SpeechWord], bool]]:
    """Split a sentence into ``(clause_words, coordinated_with_next)`` pairs."""
    clauses: list[tuple[list[SpeechWord], bool]] = []
    current: list[SpeechWord] = []
    toks = [w.tok for w in sentence]
    i = 0
    while i < len(sentence):
        phrase_len = 0
        for phrase in CLAUSE_CONJUNCTION_PHRASES:
            if tuple(toks[i : i + len(phrase)]) == phrase:
                phrase_len = len(phrase)
                break
        mixed_number = (toks[i] in ("and", "aur") and current and _MIXED_NUMBER_RE.fullmatch(toks[i - 1])
                        and i + 1 < len(toks) and (toks[i + 1] in ("a", "an", "half", "aadha", "adha")
                                                   or re.fullmatch(r"\d+/\d+", toks[i + 1])))
        if (phrase_len or toks[i] in CLAUSE_CONJUNCTIONS) and not mixed_number:  # "1 and 1/2 cups" is one amount
            if current:
                clauses.append((current, not phrase_len and toks[i] in COORDINATORS))
                current = []
            i += phrase_len or 1
            continue
        if (
            toks[i] in EN_LEADING_VERBS
            and current
            and not current[-1].tok.endswith("ly")  # "thinly slice", "finely chop"
            and not (i + 1 < len(toks) and toks[i + 1] in _CLAUSE_END_AUX)
        ):
            clauses.append((current, False))
            current = []
        current.append(sentence[i])
        noun_use = i + 1 < len(toks) and toks[i + 1] == "of"  # "a drizzle of oil" is a unit, not a verb
        if toks[i] in _CLAUSE_END_VERBS and toks[i] not in EN_LEADING_VERBS and not noun_use:
            j = i + 1
            while j < len(sentence) and toks[j] in AUX_AFTER_VERB and j - i <= 2:
                # "daal do do elaichi": only the first "do" is the auxiliary.
                if toks[j] == "do" and toks[j - 1] == "do":
                    break
                current.append(sentence[j])
                j += 1
            clauses.append((current, False))
            current = []
            i = j
            continue
        i += 1
    if current:
        clauses.append((current, False))
    return [(c, coord) for c, coord in clauses if c]


def _language_mix(tokens: list[str]) -> str:
    if not tokens:
        return "unknown"
    marathi = {"ghya", "karun", "ghalun", "aani", "chavinusar", "karaychi", "ghala", "aahe", "mag", "nantar"}
    hindi = {"hai", "daalo", "daal", "aur", "karo", "mein", "ko", "ka", "ki", "se", "thoda", "phir", "ab"}
    kannada = {"haaki", "maadi", "swalpa", "ondu", "mele"}
    english = {"the", "and", "with", "add", "of", "in", "a", "heat", "cook", "then"}
    scores = {
        "mr": sum(t in marathi for t in tokens),
        "hinglish": sum(t in hindi for t in tokens),
        "kanglish": sum(t in kannada for t in tokens),
        "en": sum(t in english for t in tokens),
    }
    best = max(scores, key=lambda k: scores[k])
    if scores[best] < 2:
        return "unknown"
    if best == "mr" and scores["hinglish"] >= 2:
        return "mr"  # Marathi-Hinglish mix is still primarily Marathi phrasing
    return best


# ───────────────────────────── quantity helpers ─────────────────────────────


def _cue_from_parsed(
    parsed: ParsedQuantity,
    *,
    witness: str,
    confidence: float,
    t: float,
    t_end: float,
    quote: str,
    approx: bool,
) -> tuple[QuantityCue | None, bool, bool]:
    """``(cue, ambiguous_unit, andaaz_unit)`` for a parsed spoken amount."""
    unit = parsed.unit_code
    if unit in (None,) and parsed.count is None:
        return None, False, False
    if unit in ("minute", "hour", "second", "seeti", "ubaal"):
        return None, False, False
    detail: dict[str, Any] = {"parsed_unit": unit, "unit_raw": parsed.unit_raw}
    if parsed.modifier:
        detail["modifier"] = parsed.modifier
    ambiguous = False
    andaaz = unit in ANDAAZ_UNITS
    if andaaz:
        detail["andaaz_unit"] = True
    ml_lo, ml_nom, ml_hi = parsed.ml_lo, parsed.ml_nominal, parsed.ml_hi
    if unit == "chammach":
        raw_tokens = set(tokenize_text(parsed.unit_raw or ""))
        modifier = parsed.modifier or ""
        if not (raw_tokens & _SIZE_WORDS) and not any(m in modifier for m in ("chhota", "bada")):
            # A household "chammach" spans teaspoon to tablespoon; keep that ambiguity honest.
            ambiguous = True
            lo_v = parsed.value_lo if parsed.value_lo is not None else parsed.value or 1.0
            hi_v = parsed.value_hi if parsed.value_hi is not None else parsed.value or 1.0
            ml_lo, ml_hi = lo_v * 4.5 * parsed.modifier_factor, hi_v * 18.0 * parsed.modifier_factor
            detail["ambiguous_unit"] = "chammach: tsp..tbsp"
    if approx and ml_nom and ml_lo and ml_hi and ml_hi / ml_lo < 1.5:
        ml_lo, ml_hi = min(ml_lo, ml_nom / 1.22), max(ml_hi, ml_nom * 1.22)
    cue = QuantityCue(
        source="speech",
        witness=witness,
        ml=ml_nom,
        ml_lo=ml_lo,
        ml_hi=ml_hi,
        g=parsed.g_nominal if ml_nom is None else None,
        g_lo=parsed.g_lo if ml_nom is None else None,
        g_hi=parsed.g_hi if ml_nom is None else None,
        count=parsed.count if ml_nom is None and parsed.g_nominal is None else None,
        count_lo=parsed.value_lo if parsed.count is not None and parsed.value_hi is not None else None,
        count_hi=parsed.value_hi if parsed.count is not None and parsed.value_hi is not None else None,
        value=parsed.value,
        unit=unit or ("piece" if parsed.count is not None else None),
        confidence=confidence,
        t=t,
        t_end=t_end,
        quote=quote,
        detail=detail,
    )
    return cue, ambiguous, andaaz


def length_cue_to_grams(cue: QuantityCue, typical_piece_g: float | None) -> QuantityCue:
    """"ek inch adrak": inch/length units become grams through the catalog's per-piece weight."""
    if cue.unit not in ("inch", "cm") or not typical_piece_g or cue.value is None:
        return cue
    per_unit = typical_piece_g if cue.unit == "inch" else typical_piece_g / 2.54
    g = cue.value * per_unit
    return cue.model_copy(update={"g": g, "g_lo": g / 1.6, "g_hi": g * 1.6,
                                  "detail": {**cue.detail, "per_unit_g": per_unit}})


def piece_cue_to_count(cue: QuantityCue) -> QuantityCue:
    if cue.unit in ("piece", "kali", "clove", "dana") and cue.count is None and cue.value is not None:
        return cue.model_copy(update={"count": cue.value, "ml": None, "ml_lo": None, "ml_hi": None})
    return cue


# ───────────────────────────── extraction ─────────────────────────────


class _Span(BaseModel):
    start: int
    end: int
    key: str
    catalog_ref: str | None
    name: str
    score: float
    unknown: bool = False


def extract_speech(
    transcript: FusedTranscript | str | None,
    *,
    catalog: CatalogStore,
    words: list[Any] | None = None,
    resolver: IngredientResolver | None = None,
    prefer: frozenset[str] | set[str] = frozenset(),
    dish_hint: str | None = None,
    witness: str = "speech",
    units: dict[str, dict[str, Any]] | None = None,
) -> SpeechExtraction:
    """Mine a transcript into timed ingredient mentions, clause cues and dish hints."""
    resolver = resolver or get_resolver(catalog)
    units = units or augmented_units(catalog)
    all_words = _words_from(transcript, words)
    text = " ".join(w.text for w in all_words)
    result = SpeechExtraction(text=text, words=all_words, witness=witness)
    if isinstance(transcript, FusedTranscript) and transcript.language_mix not in ("", "unknown"):
        result.language_mix = transcript.language_mix
    else:
        result.language_mix = _language_mix([w.tok for w in all_words])

    clause_index = 0
    for s_index, sentence in enumerate(_sentences(all_words)):
        for clause_words, coordinated in _clauses(sentence):
            info, mentions = _process_clause(
                clause_words, clause_index, s_index, resolver=resolver, prefer=prefer, units=units,
                witness=witness,
            )
            info.coordinated_next = coordinated
            result.clauses.append(info)
            result.mentions.extend(mentions)
            clause_index += 1

    _propagate_verbs(result)
    result.servings_hint = _servings_hint(all_words, units)
    result.dish_candidates = _dish_candidates(catalog, dish_hint, all_words)
    result.mentions = [m for m in result.mentions if not (m.unknown and _is_dish_name(catalog, m.name))]
    result.mentions = _drop_dish_name_words(catalog, result)
    result.mentions = _drop_serving_suggestions(result)
    return result


_SOAK_WORDS = frozenset({"soak", "soaked", "soaking", "bhigo", "bhigoyein", "bhigoya", "bhigokar", "bhijvun"})


def _propagate_verbs(result: SpeechExtraction) -> None:
    """Share verbs across clause boundaries the splitter introduced.

    * a short verb-only clause ("thoda sa cheeni | aur daal do") applies to the clause before it;
    * coordinated clauses ("do elaichi | aur do laung bhi daalo") share the later verb;
    * rinse words ("pani ghalun | dhuwa") mark the neighbouring clause's water as process water.
    """
    by_clause: dict[int, list[SpeechMention]] = {}
    for m in result.mentions:
        by_clause.setdefault(m.clause_index, []).append(m)

    def _share(dst: ClauseInfo, src: ClauseInfo) -> None:
        dst.add_verb = dst.add_verb or src.add_verb
        dst.measure_verb = (dst.measure_verb or src.measure_verb) and not dst.add_verb
        for m in by_clause.get(dst.index, []):
            m.add_verb = m.add_verb or src.add_verb
            m.measure_verb = (m.measure_verb or src.measure_verb) and not m.add_verb

    clauses = result.clauses
    for i, clause in enumerate(clauses):
        if i == 0 or clauses[i - 1].sentence != clause.sentence:
            continue
        prev = clauses[i - 1]
        verb_only = not clause.n_ingredients and not clause.deictic and len(clause.tokens) <= 3
        if verb_only and (clause.add_verb or clause.measure_verb):
            _share(prev, clause)
    for i in range(len(clauses) - 2, -1, -1):
        clause, nxt = clauses[i], clauses[i + 1]
        if clause.coordinated_next and nxt.sentence == clause.sentence and not (clause.add_verb or clause.measure_verb):
            _share(clause, nxt)
    # "I have a cinnamon stick here, two cloves and some cardamom": the list after "I have" is shown, not added.
    for i in range(1, len(clauses)):
        clause, prev = clauses[i], clauses[i - 1]
        if (prev.measure_verb and clause.n_ingredients and clause.start - prev.end <= 3.0  # commas may split it
                and not (clause.add_verb or clause.measure_verb or clause.techniques or clause.deictic)):
            _share(clause, prev)
    drop: set[int] = set()
    # "soak the rice in 3 cups water, then drain": soaking water is drained away, even with an amount.
    for clause in clauses:
        if any(t in _SOAK_WORDS for t in clause.tokens):
            drop.update(id(m) for m in by_clause.get(clause.index, []) if m.catalog_ref == "water")
    for i, clause in enumerate(clauses):
        if not clause.rinse:
            continue
        for j in (i - 1, i, i + 1):
            if 0 <= j < len(clauses) and clauses[j].sentence == clause.sentence:
                for m in by_clause.get(clauses[j].index, []):
                    if m.catalog_ref == "water" and not m.has_quantity:
                        drop.add(id(m))
    if drop:
        result.mentions = [m for m in result.mentions if id(m) not in drop]


def _process_clause(
    cw: list[SpeechWord],
    index: int,
    sentence: int,
    *,
    resolver: IngredientResolver,
    prefer: frozenset[str] | set[str],
    units: dict[str, dict[str, Any]],
    witness: str,
) -> tuple[ClauseInfo, list[SpeechMention]]:
    toks = [w.tok for w in cw]
    n = len(toks)
    consumed = [False] * n
    info = ClauseInfo(
        index=index,
        sentence=sentence,
        start=cw[0].start,
        end=max(w.end for w in cw),
        text=" ".join(w.text for w in cw).strip(" ,.;"),
        tokens=toks,
        word_conf=sum(w.confidence for w in cw) / n,
        add_verb=any(t in ADD_VERBS for t in toks),
        measure_verb=(any(t in MEASURE_VERBS for t in toks) or _shows_ingredients(toks))
        and not any(t in ADD_VERBS for t in toks),
        rinse=any(t in RINSE_WORDS for t in toks),
        season=any(t in SEASON_WORDS for t in toks),
    )

    prep_hits = find_phrases(toks, [(p, (f, v)) for p, f, v in PREP_PHRASES])
    vague_hits = find_phrases(toks, _vague_phrase_list())
    relative_hits = find_phrases(toks, [(p, "relative") for p in _RELATIVE_PHRASES])
    for a, b, _ in (*prep_hits, *vague_hits, *relative_hits):
        for k in range(a, b):
            consumed[k] = True
    for a, _, heat in find_phrases(toks, HEAT_PHRASES):
        if info.heat is None:
            info.heat, info.heat_t = heat, cw[a].start
    seen_tech: set[str] = set()
    for a, _, tech in find_phrases(toks, TECHNIQUE_STEMS):
        if tech not in seen_tech and resolver.technique(tech) is not None:
            seen_tech.add(tech)
            info.techniques.append(tech)
            info.technique_times.append(cw[a].start)
    for a, _, (channel, cue) in find_phrases(toks, [(p, (c, v)) for p, c, v in DONE_CUES]):
        target = info.done_visual if channel == "visual" else info.done_audio
        if cue not in target:
            target.append(cue)
            info.cue_times[cue] = cw[a].start
    info.is_warning = contains_phrase(toks, WARNING_MARKERS)
    info.is_tip = contains_phrase(toks, TIP_MARKERS) or bool(info.done_visual or info.done_audio)

    # Auxiliaries after a verb ("daal *do*", "daal *ke*") are never amounts.
    aux = [False] * n
    for k, t in enumerate(toks):
        if t in _CLAUSE_END_VERBS:
            j = k + 1
            while j < n and toks[j] in AUX_AFTER_VERB and j - k <= 2:
                if toks[j] == "do" and toks[j - 1] == "do":
                    break
                aux[j] = True
                j += 1
    qty_flags = [
        (_is_qty_token(t, units) or t in APPROX_WORDS) and not consumed[k] and not aux[k]
        for k, t in enumerate(toks)
    ]
    for k in range(n):
        if aux[k]:
            consumed[k] = True
    spans = _ingredient_spans(toks, consumed, qty_flags, resolver, prefer)
    spans = _compound_spans(spans, toks, consumed, qty_flags, resolver)
    spans += _unknown_spans(toks, consumed, qty_flags, spans, relative_hits, vague_hits, units)
    spans.sort(key=lambda s: s.start)
    info.deictic = not spans and any(t in DEICTIC_WORDS for t in toks) and info.add_verb

    mentions: list[SpeechMention] = []
    if info.deictic:
        mentions.append(
            SpeechMention(
                kind="deictic", key="__deictic__", name="(unnamed addition)", surface=info.text,
                said_as=info.text, t=info.start, t_end=info.end, clause_index=index, sentence=sentence,
                add_verb=True, confidence=round(info.word_conf * 0.8, 3), quote=info.text, witness=witness,
            )
        )
    by_key: dict[str, SpeechMention] = {}
    for si, span in enumerate(spans):
        prev_end = spans[si - 1].end if si else 0
        next_start = spans[si + 1].start if si + 1 < len(spans) else n
        mention = _mention_for_span(
            span, si, spans, cw, toks, prev_end, next_start, vague_hits, relative_hits, qty_flags,
            info, units=units, witness=witness,
        )
        if mention is None:
            continue
        if mention.key in by_key:  # "khoya ya mawa": one ingredient said twice
            existing = by_key[mention.key]
            existing.surface = f"{existing.surface} / {mention.surface}"
            if not existing.cues:
                existing.cues = mention.cues
            existing.has_quantity = existing.has_quantity or mention.has_quantity
            existing.vague_kind = existing.vague_kind or mention.vague_kind
            existing.t_end = max(existing.t_end, mention.t_end)
            continue
        by_key[mention.key] = mention
        mentions.append(mention)

    _assign_prep(prep_hits, spans, mentions, toks, qty_flags)
    info.n_ingredients = sum(1 for m in mentions if m.kind == "ingredient")
    return info, mentions


def _content(tok: str, consumed: bool, qty: bool) -> bool:
    return (
        not consumed
        and not qty
        and tok not in STOPWORDS
        and tok not in _QTY_MODIFIERS
        and long_enough(tok)
        and not tok.isdigit()
    )


def _ingredient_spans(
    toks: list[str],
    consumed: list[bool],
    qty_flags: list[bool],
    resolver: IngredientResolver,
    prefer: frozenset[str] | set[str],
) -> list[_Span]:
    spans: list[_Span] = []
    i = 0
    n = len(toks)
    while i < n:
        hit: _Span | None = None
        for size in range(min(resolver.max_tokens, n - i), 0, -1):
            window = toks[i : i + size]
            if any(consumed[i : i + size]):
                continue
            phrase = " ".join(window)
            if size >= 2:
                if qty_flags[i] and not resolver.resolve_exact(phrase, prefer=prefer):
                    continue
                res = resolver.resolve_exact(phrase, prefer=prefer)
                if res is None and size == 2 and all(
                    _content(t, False, q) for t, q in zip(window, qty_flags[i : i + size], strict=True)
                ):
                    res = resolver.resolve(phrase, prefer=prefer)
            else:
                tok = window[0]
                if not _content(tok, consumed[i], qty_flags[i]):
                    exact = (resolver.resolve_exact(tok, prefer=prefer)
                             if qty_flags[i] and tok not in _DURATION_WORDS else None)  # "1 min" is not meen (fish)
                    # A unit word that is also an exact ingredient ("cloves") is the ingredient
                    # only when nothing after it could be the noun it measures.
                    if exact is None or (i + 1 < n and _content(toks[i + 1], consumed[i + 1], qty_flags[i + 1])):
                        continue
                    res = exact
                else:
                    res = resolver.resolve(tok, prefer=prefer, allow_fuzzy=len(tok) >= 4)
            if res is not None:
                hit = _Span(start=i, end=i + size, key=res.id, catalog_ref=res.id, name=res.name,
                            score=res.score)
                break
        if hit is not None:
            spans.append(hit)
            i = hit.end
        else:
            i += 1
    return spans


def _compound_spans(
    spans: list[_Span],
    toks: list[str],
    consumed: list[bool],
    qty_flags: list[bool],
    resolver: IngredientResolver,
) -> list[_Span]:
    """"pasta water" -> water named "Pasta water"; "trifle oil" -> unknown "Trifle oil"."""
    out: list[_Span] = []
    for span in spans:
        head_tok = toks[span.start] if span.end - span.start == 1 else None
        prev = out[-1] if out else None
        if head_tok in COMPOUND_HEADS and span.start > 0:
            if prev is not None and prev.end == span.start and head_tok in ("water", "paani", "pani"):
                rec = resolver.record(prev.catalog_ref) or {}
                if str(rec.get("category", "")) in ("grain", "pasta_noodles", "vegetable", "legume", "pulse", "dal"):
                    spoken = " ".join(toks[prev.start : span.end])
                    out[-1] = _Span(start=prev.start, end=span.end, key=span.key, catalog_ref=span.catalog_ref,
                                    name=spoken.capitalize(), score=min(prev.score, span.score))
                    continue
            j = span.start - 1
            if (prev is None or prev.end <= j) and _content(toks[j], consumed[j], qty_flags[j]) \
                    and head_tok not in ("water", "paani", "pani"):
                phrase = f"{toks[j]} {head_tok}"
                out.append(_Span(start=j, end=span.end, key=slugify(phrase), catalog_ref=None,
                                 name=phrase.capitalize(), score=0.0, unknown=True))
                continue
        out.append(span)
    return out


_DURATION_WORDS = frozenset({"minute", "minutes", "min", "mins", "second", "seconds", "secs", "hour", "hours",
                             "minit", "minat", "ghanta", "ghante", "whistle", "whistles", "seeti"})


def _is_number(tok: str, units: dict[str, dict[str, Any]]) -> bool:
    """'2', '1/2', 'do', 'paune', but not a bare unit like 'spoon' (which parses as one spoon)."""
    parsed = _parse(tok, units)
    return parsed.value is not None and parsed.unit_code is None


def _unknown_spans(
    toks: list[str],
    consumed: list[bool],
    qty_flags: list[bool],
    spans: list[_Span],
    relative_hits: list[tuple[int, int, Any]],
    vague_hits: list[tuple[int, int, Any]],
    units: dict[str, dict[str, Any]],
) -> list[_Span]:
    """Unseen ingredients introduced by an amount ("paune katori sabzi", "thoda parsley")."""
    taken = [False] * len(toks)
    for s in spans:
        for k in range(s.start, s.end):
            taken[k] = True
    amount_end = {b for _, b, _ in (*relative_hits, *vague_hits)}
    out: list[_Span] = []
    i = 0
    while i < len(toks):
        if taken[i] or not _content(toks[i], consumed[i], qty_flags[i]) or not toks[i].isalpha():
            i += 1
            continue
        k = i - 1
        while k >= 0 and toks[k] in ("of", "ka", "ki", "ke", "a", "an") and not taken[k]:
            k -= 1
        # Introduced by an amount: a number ("2 sabzi"), a number + unit ("1 katori sabzi") or a vague amount
        # ("thoda parsley"). A unit alone ("a long spoon (moving ...", "drops completely") or a duration
        # ("17 mins) turn off") introduces nothing.
        numbered = k >= 0 and qty_flags[k] and (_is_number(toks[k], units) or (k > 0 and _is_number(toks[k - 1], units)))
        introduced = k >= 0 and not taken[k] and (numbered or (k + 1) in amount_end) and toks[k] not in _DURATION_WORDS
        if not introduced or any(t in _DURATION_WORDS for t in toks[i + 1 : i + 3]):  # "couple three minutes"
            i += 1
            continue
        j = i + 1
        while j < len(toks) and j - i < 2 and not taken[j] and _content(toks[j], consumed[j], qty_flags[j]) \
                and toks[j].isalpha():
            j += 1
        phrase = " ".join(toks[i:j])
        display = UNKNOWN_DISPLAY_NAMES.get(phrase) or UNKNOWN_DISPLAY_NAMES.get(toks[i]) or phrase.capitalize()
        out.append(_Span(start=i, end=j, key=slugify(display), catalog_ref=None, name=display, score=0.0,
                         unknown=True))
        for m in range(i, j):
            taken[m] = True
        i = j
    return out


def _mention_for_span(
    span: _Span,
    si: int,
    spans: list[_Span],
    cw: list[SpeechWord],
    toks: list[str],
    prev_end: int,
    next_start: int,
    vague_hits: list[tuple[int, int, Any]],
    relative_hits: list[tuple[int, int, Any]],
    qty_flags: list[bool],
    info: ClauseInfo,
    *,
    units: dict[str, dict[str, Any]],
    witness: str,
) -> SpeechMention | None:
    is_last = si == len(spans) - 1
    amount_idx: list[int] = []
    in_amount_phrase = {k for a, b, _ in (*vague_hits, *relative_hits) for k in range(a, b)}
    prep_consumed = {k for k in range(len(toks)) if toks[k] in _PREP_TOKENS_SET}

    def _amountish(k: int) -> bool:
        return qty_flags[k] or toks[k] in _QTY_MODIFIERS or k in in_amount_phrase

    def _strong(k: int) -> bool:
        return qty_flags[k] or k in in_amount_phrase

    # "meeth chavinusar | ek chimut mirchi": a to-taste phrase right after the previous ingredient
    # is that ingredient's, never the next one's.
    claimed_by_prev: set[int] = set()
    if si > 0:
        for a, b, kind in vague_hits:
            if kind == "to_taste" and prev_end <= a <= prev_end + 1 and b <= span.start:
                claimed_by_prev.update(range(a, b))
    # Pre-nominal amount: the contiguous amount run just before the ingredient (fillers and prep
    # words such as "mota" are transparent).
    k = span.start - 1
    while k >= prev_end and k not in claimed_by_prev and (
        _amountish(k) or toks[k] in _QTY_FILLERS or k in prep_consumed
        or (toks[k] in ("and", "aur") and k > prev_end and qty_flags[k - 1])  # "1 and 1/2 cups"
    ):
        if _amountish(k):
            amount_idx.append(k)
        k -= 1
    if not any(_strong(k) for k in amount_idx):
        amount_idx = []
    # Post-nominal: "to taste" words always stick to this ingredient; any other trailing amount only
    # when no later ingredient follows ("ghee ek tablespoon", "halad ek chimut").
    post: list[int] = []
    for a, b, kind in vague_hits:
        if a >= span.end and (a < next_start or is_last) and kind == "to_taste" and a - span.end <= 1:
            post.extend(range(a, b))
    if is_last:
        trailing = [k for k in range(span.end, len(toks)) if _amountish(k) and k not in post]
        if any(_strong(k) for k in trailing):
            post.extend(trailing)
    idx = sorted(set(amount_idx + post))

    t0 = min(cw[span.start].start, *(cw[k].start for k in idx)) if idx else cw[span.start].start
    t1 = max(cw[span.end - 1].end, *(cw[k].end for k in idx)) if idx else cw[span.end - 1].end
    words_used = [cw[k] for k in range(span.start, span.end)] + [cw[k] for k in idx]
    conf = sum(w.confidence for w in words_used) / len(words_used)
    surface = " ".join(cw[k].text for k in range(span.start, span.end)).strip(" ,.;")
    said_lo = min([span.start, *idx])
    said_hi = max([span.end - 1, *idx])
    said_as = " ".join(cw[k].text for k in range(said_lo, said_hi + 1)).strip(" ,.;")
    approx = any(t in APPROX_WORDS for t in toks[max(0, said_lo - 1) : said_hi + 1])

    mention = SpeechMention(
        key=span.key,
        catalog_ref=span.catalog_ref,
        name=span.name,
        surface=surface,
        said_as=said_as,
        t=round(t0, 3),
        t_end=round(t1, 3),
        clause_index=info.index,
        sentence=info.sentence,
        add_verb=info.add_verb,
        measure_verb=info.measure_verb,
        season=info.season,
        catalog_score=span.score,
        unknown=span.unknown,
        quote=info.text,
        witness=witness,
    )
    score_factor = 1.0 if span.score >= 95 else (0.85 if span.catalog_ref else 0.6)
    mention.confidence = round(max(0.05, min(1.0, conf * score_factor)), 3)

    qty_tokens = [toks[k] for k in idx]
    if qty_tokens:
        mention.quantity_text = " ".join(cw[k].text for k in idx)
        vague = classify_vague(qty_tokens)
        rel = next(((a, b) for a, b, _ in relative_hits if a in idx), None)
        if rel is not None:
            parsed = _parse(" ".join(toks[rel[0] : rel[1]]), units)
            mention.relative_kind = parsed.relative_kind
            mention.relative_factor = parsed.relative_factor or 1.0
            mention.has_quantity = True
        numeric_tokens = [t for t in qty_tokens if t not in {tt for a, b, _ in vague_hits for tt in toks[a:b]}]
        parsed = _parse(" ".join(numeric_tokens), units) if numeric_tokens and rel is None else None
        if parsed is not None and (parsed.unit_code or parsed.count is not None) and parsed.unit_code != "to_taste":
            cue, ambiguous, andaaz = _cue_from_parsed(
                parsed, witness=witness, confidence=mention.confidence, t=mention.t, t_end=mention.t_end,
                quote=said_as, approx=approx,
            )
            if cue is not None:
                mention.cues.append(cue)
                mention.has_quantity = True
                mention.ambiguous_unit = ambiguous
                mention.andaaz_unit = andaaz
        if vague:
            mention.vague_kind = vague
            mention.cues.append(
                QuantityCue(source="speech", witness=witness, is_vague=True, vague_kind=vague,
                            confidence=mention.confidence, t=mention.t, t_end=mention.t_end, quote=said_as)
            )
    if mention.season and not mention.has_quantity and not mention.vague_kind:
        mention.vague_kind = "to_taste"
        mention.cues.append(
            QuantityCue(source="speech", witness=witness, is_vague=True, vague_kind="to_taste",
                        confidence=mention.confidence, t=mention.t, t_end=mention.t_end, quote=info.text,
                        detail={"implied_by": "season"})
        )
    return mention


def _assign_prep(
    prep_hits: list[tuple[int, int, Any]],
    spans: list[_Span],
    mentions: list[SpeechMention],
    toks: list[str],
    qty_flags: list[bool],
) -> None:
    by_key = {m.key: m for m in mentions if m.kind == "ingredient"}
    if not by_key or not spans:
        return
    for a, b, _ in prep_hits:
        phrase = " ".join(toks[a:b])
        following = next((s for s in spans if s.start >= b), None)
        preceding = next((s for s in reversed(spans) if s.end <= a), None)
        target: _Span | None = None
        if following is not None:
            between = [k for k in range(b, following.start) if not qty_flags[k] and toks[k] not in ("of", "a", "an")]
            if not between:
                target = following
        if target is None:
            target = preceding or following
        if target is not None and target.key in by_key and phrase not in by_key[target.key].prep_hints:
            by_key[target.key].prep_hints.append(phrase)


def _servings_hint(words: list[SpeechWord], units: dict[str, dict[str, Any]]) -> float | None:
    toks = [w.tok for w in words]
    for i, tok in enumerate(toks):
        if tok in _SERVING_WORDS and i > 0:
            parsed = _parse(toks[i - 1], units)
            if parsed.value and parsed.unit_code is None and 0 < parsed.value <= 50:
                return float(parsed.value)
        if tok == "serves" and i + 1 < len(toks):
            parsed = _parse(toks[i + 1], units)
            if parsed.value and 0 < parsed.value <= 50:
                return float(parsed.value)
        if tok in ("cup", "cups") and i > 0 and i + 1 < len(toks) and toks[i + 1] in ("chai", "coffee", "tea"):
            parsed = _parse(toks[i - 1], units)
            if parsed.value and parsed.unit_code is None and 0 < parsed.value <= 20:
                return float(parsed.value)
    return None


def clean_dish_hint(hint: str | None) -> str:
    text = strip_parenthetical(hint or "")
    text = re.sub(r"\b(voice note|recipe|video|mom'?s|my|homemade|style)\b", " ", text, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", text).strip(" -,.")


def _drop_dish_name_words(catalog: CatalogStore, result: SpeechExtraction) -> list[SpeechMention]:
    """"Option 1 - Jeera rice in a pot", "gajar ka halwa banayenge": words of a dish's name are not additions."""
    clauses = {c.index: c for c in result.clauses}
    spans: dict[int, list[set[str]]] = {}
    for idx, clause in clauses.items():
        toks = clause.tokens
        found: list[set[str]] = []
        for size in (3, 2):
            for i in range(len(toks) - size + 1):
                phrase = " ".join(toks[i : i + size])
                try:
                    hits = catalog.lookup_dish(phrase, limit=1, min_score=99.0)
                except Exception:
                    hits = []
                if hits and strict_ratio(phrase, hits[0].matched_term) >= 99:
                    found.append(set(toks[i : i + size]))
        spans[idx] = found
    kept = []
    for m in result.mentions:
        words = set(tokenize_text(m.surface or m.name))
        if words and any(words <= dish for dish in spans.get(m.clause_index, [])):
            continue
        kept.append(m)
    return kept


_SERVING_LIST_LOOKAHEAD = 6


def _drop_serving_suggestions(result: SpeechExtraction) -> list[SpeechMention]:
    """"These go well with curd or raita": what a dish is served alongside is not an ingredient.

    Reproduced live, 2026-12-20: a paratha recipe's closing "these go very very well with any
    curries, dal, vegetables, curd or just a simple raita" resolved "curd" as a real catalog
    ingredient (it is one) and added it to the recipe, even though nothing was ever added. The
    comma-separated list that follows the trigger phrase is split into its own one- or two-word
    clauses (_sentences() splits on commas too, by design, so this can't be matched at the
    "sentence" level either) -- so once a clause matches, every clause right after it is also
    covered, up to the next real action (an add/measure verb, a technique or a heat cue) or a
    bounded number of clauses, whichever comes first, so an unrelated later instruction with its
    own ingredient is never swept in. Only mentions that were never actually added or measured are
    dropped.
    """
    clauses = result.clauses
    drop_idx: set[int] = set()
    for i, c in enumerate(clauses):
        if not SERVING_SUGGESTION_RE.search(" ".join(c.tokens)):
            continue
        drop_idx.add(c.index)
        for nxt in clauses[i + 1 : i + 1 + _SERVING_LIST_LOOKAHEAD]:
            if nxt.add_verb or nxt.measure_verb or nxt.techniques or nxt.heat:
                break
            drop_idx.add(nxt.index)
    if not drop_idx:
        return result.mentions
    return [m for m in result.mentions if not (m.clause_index in drop_idx and not m.add_verb
                                                and not m.has_quantity)]


def _is_dish_name(catalog: CatalogStore, name: str) -> bool:
    """"some masala tea" at the end of a video is the dish, not an ingredient.

    85, not 95: a plain English plural of the dish name ("parathas" vs. "paratha", 93.3;
    "pohas" vs. "poha", 88.9) scored just under the old 95 floor and slipped through as an
    unresolved "ingredient" (confirmed live, 2026-12-20). Real ingredient words score far
    below this even for their closest dish match (checked against this catalog: "aloo" 60.0,
    "ghee" 66.7, "wheat flour" 78.6, "water" 47.6) -- 85 catches the former without risking
    the latter. This only ever prunes a mention the ingredient resolver already failed to
    resolve (see its one caller), so a genuine, resolved ingredient that happens to share the
    dish's name (kanda poha's own "poha") is never touched by this at any threshold.
    """
    try:
        hits = catalog.lookup_dish(name, limit=1, min_score=85.0)
    except Exception:
        return False
    return bool(hits) and strict_ratio(name, hits[0].matched_term) >= 85


def _dish_candidates(catalog: CatalogStore, dish_hint: str | None, words: list[SpeechWord]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    hint = clean_dish_hint(dish_hint)
    if hint:
        try:
            hits = catalog.lookup_dish(hint, limit=3, min_score=DISH_MIN_SCORE)
        except Exception:
            hits = []
        for h in hits:
            out.append({"id": h.id, "score": h.score, "matched": h.matched_term, "source": "dish_hint",
                        "ratio": strict_ratio(hint, h.matched_term)})
    toks = [w.tok for w in words]
    skip = ("ki", "ka", "ke", "hum", "aaj", "we", "a", "the", "your", "my", "this", "perfect", "authentic", "indian")

    def lookup(phrase: str, min_ratio: float) -> Any:
        try:
            hits = catalog.lookup_dish(phrase, limit=1, min_score=90.0)
        except Exception:
            return None
        return hits[0] if hits and strict_ratio(phrase, hits[0].matched_term) >= min_ratio else None

    for i, tok in enumerate(toks):
        if tok not in _DISH_TRIGGERS:
            continue
        # Hindi names the dish before the verb ("chai banayenge"); English after it ("make masala chai").
        windows = [toks[i - size : i] for size in range(min(4, i), 0, -1)]
        windows += [toks[i + 1 : i + 1 + size] for size in range(min(5, len(toks) - i - 1), 0, -1)]
        for window in windows:
            phrase = " ".join(t for t in window if t not in skip)
            hit = lookup(phrase, 88) if phrase else None
            if hit is not None:
                out.append({"id": hit.id, "score": hit.score, "matched": hit.matched_term,
                            "source": "transcript", "ratio": 100.0})
                break
    # A multi-word dish name said anywhere ("enjoy your masala chai") is evidence too.
    seen: dict[str, Any] = {}
    for i in range(len(toks) - 1):
        for size in (3, 2):
            hit = lookup(" ".join(toks[i : i + size]), 100) if i + size <= len(toks) else None
            if hit is not None:
                seen.setdefault(hit.id, hit)
                break
    out += [{"id": h.id, "score": h.score, "matched": h.matched_term, "source": "transcript_mention", "ratio": 100.0}
            for h in seen.values()]
    return out
