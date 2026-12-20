"""High-precision ingredient / utensil / technique resolution on top of ``CatalogStore``.

The catalog's fuzzy lookup is tuned for recall (``"karo"`` scores 90 against *carrot*), so the
orchestrator never trusts a raw fuzzy hit. Resolution order:

1. exact catalog id (``tea_leaves``);
2. a local exact index over every id, canonical name and synonym, keyed by the catalog's own
   ``normalize_indic_roman`` and ``phonetic_key`` folds (handles ``kothimbeer`` vs ``kothimbir``);
3. a curated generic map for words the catalog leaves ambiguous (``mirchi``);
4. the catalog's fuzzy lookup at ``min_score >= 82`` *and* a strict whole-string ratio
   ``>= 85`` against the matched term, never for stopwords or very short tokens.

Ties between ids sharing a key (``sarson`` = mustard seeds or greens) are broken by a caller
``prefer`` set (dish-prior ingredients, visual sightings), then canonical terms, then id length.
"""

from __future__ import annotations

import re
import threading
import weakref
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from rapidfuzz import fuzz

from andaaz_catalog.transliterate import normalize_indic_roman, phonetic_key

from .lexicon import STOPWORDS, slugify, strip_parenthetical, tokenize_text

if TYPE_CHECKING:
    from andaaz_catalog import CatalogStore

MIN_CATALOG_SCORE = 82.0
MIN_STRICT_RATIO = 85.0
# Everyday English words a speech model writes when it renders Hinglish in English. They are a letter or
# two from an ingredient ("turn" ~ "toor", "dine" ~ "dhaniya"?), so never fuzzy-match them.
NO_FUZZY_WORDS = frozenset(
    ["turn", "turns", "then", "than", "them", "they", "this", "that", "these", "those", "when", "what", "with", "till", "until", "into", "onto", "over", "make", "made", "take", "keep", "kept", "just", "very", "nice", "good", "well", "done", "side", "time", "also", "once", "more", "less", "same", "each", "both", "much", "some", "till", "heat", "high", "flame", "boil", "boils", "stir", "mix", "pour", "cook", "cooks", "serve", "wash", "dish", "bowl", "plate", "spoon", "cups", "glass", "lid", "water", "from", "your", "here", "there", "gets", "come", "comes", "goes", "look", "looks", "fine",
     # YouTube outro boilerplate ("hit the bell icon", "subscribe", "comment below") and bare
     # qualifier words from a catalog canonical_name's parenthetical ("Breadcrumbs (plain / panko)",
     # "Curd / plain yogurt"): real on their own, but only ever spoken as part of a longer phrase
     # that already resolves correctly ("plain flour", "plain yogurt", "bell pepper").
     "bell", "bells", "plain", "subscribe", "channel", "comment", "comments", "below", "icon", "notification", "notifications"]
)

# Generic words the catalog cannot settle on its own -> candidate ids in preference order.
_GENERIC_INGREDIENTS: dict[str, tuple[str, ...]] = {
    "mirchi": ("green_chilli", "red_chilli_powder"),
    "mirch": ("green_chilli", "red_chilli_powder"),
    "chilli": ("green_chilli", "red_chilli_powder"),
    "chili": ("green_chilli", "red_chilli_powder"),
    "chillies": ("green_chilli", "red_chilli_powder"),
    "chilies": ("green_chilli", "red_chilli_powder"),
    "pepper": ("black_pepper",),  # Indian home kitchens: "pepper" is kali mirch, not capsicum
    "loose tea": ("tea_leaves",),
    "loose leaf tea": ("tea_leaves",),
    "tea leaf": ("tea_leaves",),
}
# Unknown-but-common phrases -> a readable display name (catalog_ref stays None).
UNKNOWN_DISPLAY_NAMES: dict[str, str] = {
    "sabzi": "Mixed vegetables",
    "sabji": "Mixed vegetables",
    "subzi": "Mixed vegetables",
    "sabziyan": "Mixed vegetables",
    "sabjiyan": "Mixed vegetables",
    "veggies": "Mixed vegetables",
    "vegetables": "Mixed vegetables",
}


@dataclass(frozen=True)
class Resolution:
    id: str
    name: str
    score: float
    matched: str
    exact: bool
    record: dict[str, Any]


def long_enough(token: str) -> bool:
    """At least 3 letters, or 2 in an Indic script, where a vowel sign is its own code point ("घी" is ghee)."""
    if len(token) >= 3:
        return True
    return len(token) == 2 and any("\u0900" <= ch <= "\u0dff" for ch in token)


def _keys(term: str) -> tuple[str, str]:
    return normalize_indic_roman(term), phonetic_key(term)


def strict_ratio(a: str, b: str) -> float:
    """Whole-string similarity (0-100): the normalized fold, or the phonetic fold discounted.

    The phonetic fold collapses aspirates and geminates, which makes short words collide
    (``mota`` ~ ``moth``), so it only counts when it is near-identical.
    """
    na, pa = _keys(a)
    nb, pb = _keys(b)
    if not na or not nb:
        return 0.0
    phonetic = fuzz.ratio(pa, pb) if pa and pb else 0.0
    return max(fuzz.ratio(na, nb), phonetic - 7.0)


_SOUND_CLASSES = ("aeiou", "jz", "vw", "kqc", "fp")
_ENGLISH_SUFFIXES = ("y", "ly", "er", "ed", "ing", "ish", "ness")
STRONG_FUZZY_RATIO = 90.0


def _sound(ch: str) -> str:
    return next((cls for cls in _SOUND_CLASSES if ch in cls), ch)


def _skeleton(word: str) -> str:
    return re.sub(r"[aeiou\s]+", "", word)


def plausible_variant(spoken: str, term: str, ratio: float) -> bool:
    """A fuzzy hit must be a spelling of the term, not a different (often English) word.

    Romanized variants fold to the same phonetic key (heeng = hing, haldee = haldi, pyaaz = pyaz) or
    differ only in vowels (namk = namak).
    Anything else needs a strong match that starts with the same sound and is not the term plus an
    English suffix: "thing" is not hing, "lower" is not flower, "creamy" is not cream.
    """
    (ns, ps), (nt, pt) = _keys(spoken), _keys(term)
    if (ps and ps == pt) or (ns.startswith(nt) and ns[len(nt):] in ("s", "es")):
        return True
    if _skeleton(ns) and _skeleton(ns) == _skeleton(nt) and ns[0] == nt[0]:  # schwa deletion: namk = namak
        return True
    if ratio < STRONG_FUZZY_RATIO or not ns or not nt or _sound(ns[0]) != _sound(nt[0]):
        return False
    return not (ns.startswith(nt) and ns[len(nt):] in _ENGLISH_SUFFIXES)


class _AliasIndex:
    """Exact normalized/phonetic alias map for one catalog entity kind."""

    def __init__(self, records: dict[str, dict[str, Any]], *, name_key: str) -> None:
        self.records = records
        self.norm: dict[str, list[tuple[str, int]]] = {}
        self.phon: dict[str, list[tuple[str, int]]] = {}
        self.max_tokens = 1
        for entity_id, record in records.items():
            for term, rank in self._terms(entity_id, record, name_key):
                norm, phon = _keys(term)
                if not norm:
                    continue
                self.max_tokens = max(self.max_tokens, norm.count(" ") + 1)
                self.norm.setdefault(norm, []).append((entity_id, rank))
                if phon:
                    self.phon.setdefault(phon, []).append((entity_id, rank))

    @staticmethod
    def _terms(entity_id: str, record: dict[str, Any], name_key: str) -> list[tuple[str, int]]:
        terms: list[tuple[str, int]] = [(entity_id.replace("_", " "), 0)]
        name = str(record.get(name_key) or record.get("name") or "")
        if name:
            terms.append((name, 0))
            base = strip_parenthetical(name)
            if base and base != name:
                terms.append((base, 1))
        synonyms = record.get("synonyms") or {}
        if isinstance(synonyms, dict):
            for lang, values in synonyms.items():
                for value in values or []:
                    if isinstance(value, str) and value.strip():
                        terms.append((value, 1 if lang == "en" else 2))
        elif isinstance(synonyms, list | tuple):
            terms.extend((str(v), 2) for v in synonyms if str(v).strip())
        return terms

    def candidates(self, phrase: str) -> list[tuple[str, int]]:
        norm, phon = _keys(phrase)
        found = list(self.norm.get(norm, ()))
        if not found and phon:
            found = list(self.phon.get(phon, ()))
        if not found and norm.endswith("s") and len(norm) > 4:
            found = list(self.norm.get(norm[:-1], ()))
        return found


class IngredientResolver:
    """Catalog-backed, false-positive-averse resolver (one instance per ``CatalogStore``)."""

    def __init__(self, catalog: CatalogStore) -> None:
        self.catalog = catalog
        self.records = catalog.ingredient_meta_map()
        self._ingredients = _AliasIndex(self.records, name_key="canonical_name")
        self._utensil_cache: dict[str, dict[str, Any] | None] = {}
        self._technique_cache: dict[str, dict[str, Any] | None] = {}
        self._fuzzy_cache: dict[str, Resolution | None] = {}
        self._lock = threading.Lock()

    @property
    def max_tokens(self) -> int:
        return min(4, self._ingredients.max_tokens)

    def record(self, ingredient_id: str | None) -> dict[str, Any] | None:
        if not ingredient_id:
            return None
        return self.records.get(ingredient_id)

    def display_name(self, ingredient_id: str) -> str:
        rec = self.records.get(ingredient_id) or {}
        return str(rec.get("canonical_name") or ingredient_id.replace("_", " ").capitalize())

    # ── ingredients ──

    @staticmethod
    def _pick(found: list[tuple[str, int]], prefer: frozenset[str] | set[str]) -> str | None:
        if not found:
            return None
        ranked = sorted(set(found), key=lambda c: (c[0] not in prefer, c[1], len(c[0]), c[0]))
        return ranked[0][0]

    def resolve_exact(self, phrase: str, *, prefer: frozenset[str] | set[str] = frozenset()) -> Resolution | None:
        text = phrase.strip().lower()
        if not text:
            return None
        if text in self.records:
            return self._make(text, 100.0, text, exact=True)
        slug = slugify(text, fallback="")
        if slug in self.records:
            return self._make(slug, 100.0, text, exact=True)
        generic = _GENERIC_INGREDIENTS.get(text)
        if generic:
            options = [g for g in generic if g in self.records]
            chosen = next((g for g in options if g in prefer), options[0] if options else None)
            if chosen:
                return self._make(chosen, 90.0, text, exact=True)
        chosen = self._pick(self._ingredients.candidates(text), prefer)
        if chosen is None:
            return None
        return self._make(chosen, 99.0, text, exact=True)

    def resolve(
        self,
        phrase: str,
        *,
        prefer: frozenset[str] | set[str] = frozenset(),
        allow_fuzzy: bool = True,
    ) -> Resolution | None:
        """Resolve a spoken/visual phrase to a catalog ingredient, or ``None`` when unsure."""
        hit = self.resolve_exact(phrase, prefer=prefer)
        if hit is not None or not allow_fuzzy:
            return hit
        tokens = tokenize_text(phrase)
        if not tokens or len(tokens) > 3:
            return None
        if all(t in STOPWORDS for t in tokens) or (len(tokens) == 1 and len(tokens[0]) < 4):
            return None
        if len(tokens) == 1 and tokens[0] in NO_FUZZY_WORDS:
            return None
        key = " ".join(tokens)
        with self._lock:
            if key in self._fuzzy_cache:
                return self._fuzzy_cache[key]
        result = self._fuzzy(key, prefer)
        with self._lock:
            self._fuzzy_cache[key] = result
        return result

    def _fuzzy(self, key: str, prefer: frozenset[str] | set[str]) -> Resolution | None:
        try:
            hits = self.catalog.lookup_ingredient(key, limit=4, min_score=MIN_CATALOG_SCORE)
        except Exception:  # catalog errors must never break extraction
            return None
        verified = [
            (h, strict_ratio(key, h.matched_term)) for h in hits if h.id in self.records
        ]
        verified = [(h, r) for h, r in verified if r >= MIN_STRICT_RATIO and plausible_variant(key, h.matched_term, r)]
        if not verified:
            return None
        verified.sort(key=lambda hr: (hr[0].id not in prefer, -hr[1], -hr[0].score, len(hr[0].id)))
        best, ratio = verified[0]
        return self._make(best.id, min(best.score, ratio), best.matched_term, exact=False)

    def _make(self, ingredient_id: str, score: float, matched: str, *, exact: bool) -> Resolution:
        return Resolution(
            id=ingredient_id,
            name=self.display_name(ingredient_id),
            score=float(score),
            matched=matched,
            exact=exact,
            record=self.records[ingredient_id],
        )

    def scan(
        self, text: str, *, prefer: frozenset[str] | set[str] = frozenset(), allow_fuzzy: bool = False
    ) -> list[tuple[int, int, Resolution]]:
        """Longest-first non-overlapping ingredient spans in free text (e.g. W1 summaries, W7 notes)."""
        tokens = tokenize_text(text)
        out: list[tuple[int, int, Resolution]] = []
        i = 0
        while i < len(tokens):
            matched = False
            for n in range(min(self.max_tokens, len(tokens) - i), 0, -1):
                window = tokens[i : i + n]
                if n == 1 and (window[0] in STOPWORDS or not long_enough(window[0])):
                    continue
                phrase = " ".join(window)
                hit = self.resolve_exact(phrase, prefer=prefer)
                if hit is None and allow_fuzzy and n <= 2:
                    hit = self.resolve(phrase, prefer=prefer)
                if hit is not None:
                    out.append((i, i + n, hit))
                    i += n
                    matched = True
                    break
            if not matched:
                i += 1
        return out

    def density(self, ingredient_id: str | None, form: str | None = None) -> float | None:
        if not ingredient_id or ingredient_id not in self.records:
            return None
        try:
            value = self.catalog.get_density(ingredient_id, form)
        except Exception:
            value = self.records[ingredient_id].get("density_g_per_ml")
        return float(value) if value else None

    # ── utensils & techniques ──

    def utensil(self, phrase: str) -> dict[str, Any] | None:
        """Utensil record for a class id or spoken name (``patila``, ``kadhai``, ``steel katori``)."""
        text = phrase.strip().lower()
        if not text:
            return None
        with self._lock:
            if text in self._utensil_cache:
                return self._utensil_cache[text]
        record = _safe(lambda: self.catalog.get_utensil(slugify(text, fallback="")))
        if record is None:
            hits = _safe(lambda: self.catalog.lookup_utensil(text, limit=3, min_score=88.0)) or []
            for hit in hits:
                if strict_ratio(text, hit.matched_term) >= 88.0:
                    record = hit.record
                    break
        with self._lock:
            self._utensil_cache[text] = record
        return record

    def scan_utensils(self, text: str) -> list[dict[str, Any]]:
        """Utensils named in free text, restricted to known vessel words to stay precise."""
        tokens = tokenize_text(text)
        found: list[dict[str, Any]] = []
        seen: set[str] = set()
        for i, tok in enumerate(tokens):
            if tok not in UTENSIL_WORDS:
                continue
            phrase_options = [" ".join(tokens[max(0, i - 1) : i + 1]), tok] if i else [tok]
            for phrase in phrase_options:
                record = self.utensil(phrase)
                if record and record.get("id") not in seen:
                    seen.add(str(record["id"]))
                    found.append(record)
                    break
        return found

    def technique(self, technique_id: str) -> dict[str, Any] | None:
        with self._lock:
            if technique_id in self._technique_cache:
                return self._technique_cache[technique_id]
        record = _safe(lambda: self.catalog.get_technique(technique_id))
        with self._lock:
            self._technique_cache[technique_id] = record
        return record


UTENSIL_WORDS: frozenset[str] = frozenset(
    ["patila", "bhagona", "kadhai", "kadai", "karahi", "kadahi", "tawa", "tava", "saucepan", "cooker", "kukar", "handi", "degchi", "wok", "skillet", "katori", "strainer", "chhanni", "chhalni", "chalni", "colander", "grater", "kaddukas", "belan", "chakla", "mixie", "blender", "tumbler", "uruli", "parat", "donga"]
)


def _safe(fn: Any) -> Any:
    try:
        return fn()
    except Exception:
        return None


_RESOLVERS: weakref.WeakKeyDictionary[Any, IngredientResolver] = weakref.WeakKeyDictionary()
_RESOLVERS_LOCK = threading.Lock()


def get_resolver(catalog: CatalogStore) -> IngredientResolver:
    """Shared resolver per catalog instance (index build is ~100 ms, so it is cached)."""
    with _RESOLVERS_LOCK:
        resolver = _RESOLVERS.get(catalog)
        if resolver is None:
            resolver = IngredientResolver(catalog)
            _RESOLVERS[catalog] = resolver
        return resolver
