"""Parser for how Indian home cooks state quantities ("andaaz"), plus unit conversion.

``parse_andaaz("dedh chammach cheeni")`` -> value 1.5, unit ``chammach``, remainder ``cheeni``.

Handles Devanagari/Indic digits, vulgar and ASCII fractions, ranges (``2-3``, ``do se teen``,
``ek-aad``), Hindi/Hinglish and Kannada/Tamil/Telugu/Marathi number words (``dedh``, ``dhai``,
``sawa``, ``paune do``, ``sadhe teen``), size/fill modifiers (``bhar ke``, ``heaped``, ``chhota``),
relative references (``utna hi``), vague amounts (``swaad anusaar``) and multi-word units matched
longest-first. The built-in unit table mirrors ``db/seeds/units.yaml`` so the parser works
without the catalog; pass a richer ``units`` mapping to override or extend it.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

from pydantic import BaseModel

# ───────────────────────────── result model ─────────────────────────────


class ParsedQuantity(BaseModel):
    raw: str
    value: float | None = None
    value_lo: float | None = None
    value_hi: float | None = None
    unit_code: str | None = None
    unit_raw: str | None = None
    modifier: str | None = None
    modifier_factor: float = 1.0
    ml_lo: float | None = None
    ml_nominal: float | None = None
    ml_hi: float | None = None
    g_lo: float | None = None
    g_nominal: float | None = None
    g_hi: float | None = None
    count: float | None = None
    sigma_ml: float | None = None
    is_vague: bool = False
    is_relative: bool = False
    relative_kind: str | None = None
    relative_factor: float | None = None
    remainder_text: str = ""


# ───────────────────────────── unit table ─────────────────────────────


def _unit(code: str, kind: str, synonyms: dict[str, list[str]] | None = None, **fields: Any) -> dict[str, Any]:
    return {"code": code, "kind": kind, "synonyms": synonyms or {}, **fields}


DEFAULT_UNITS: dict[str, dict[str, Any]] = {
    u["code"]: u
    for u in (
        _unit("ml", "volume", {"en": ["ml", "millilitre"]}, ml_lo=1, ml_nominal=1, ml_hi=1),
        _unit(
            "l", "volume", {"en": ["litre", "liter"], "hi": ["litre", "लीटर"]},
            ml_lo=1000, ml_nominal=1000, ml_hi=1000,
        ),
        _unit("g", "mass", {"en": ["g", "gram", "grams"], "hi": ["gram", "ग्राम"]}, g_nominal=1),
        _unit("kg", "mass", {"en": ["kg", "kilo"], "hi": ["kilo", "किलो"]}, g_nominal=1000),
        _unit(
            "tsp", "volume",
            {
                "en": ["teaspoon", "tsp", "small spoon", "chai spoon"],
                "hi": ["chhota chammach", "chai ka chammach", "छोटा चम्मच", "टीस्पून", "टी स्पून", "चाय का चम्मच"],
                "kn": ["chikka chamacha", "ಚಿಕ್ಕ ಚಮಚ"],
                "mr": ["chhota chamcha", "लहान चमचा"],
                "ta": ["thekkarandi", "தேக்கரண்டி"],
                "te": ["chinna chencha", "చిన్న చెంచా"],
            },
            ml_lo=4, ml_nominal=5, ml_hi=6,
        ),
        _unit(
            "chammach", "volume",
            {
                "hi": ["chammach", "chamach", "चम्मच"],
                "kn": ["chamacha", "ಚಮಚ"],
                "mr": ["chamcha", "चमचा"],
                "ta": ["spoon", "karandi", "கரண்டி"],
                "te": ["chencha", "చెంచా"],
            },
            ml_lo=7, ml_nominal=10, ml_hi=15,
        ),
        _unit(
            "tbsp", "volume",
            {
                "en": ["tablespoon", "tbsp", "big spoon"],
                "hi": ["bada chammach", "बड़ा चम्मच", "टेबलस्पून", "टेबल स्पून"],
                "kn": ["dodda chamacha", "ದೊಡ್ಡ ಚಮಚ"],
                "mr": ["motha chamcha", "मोठा चमचा"],
                "ta": ["mesaikarandi", "மேசைக்கரண்டி"],
                "te": ["pedda chencha", "పెద్ద చెంచా"],
            },
            ml_lo=12, ml_nominal=15, ml_hi=18,
        ),
        _unit(
            "karchi", "volume",
            {
                "hi": ["karchi", "kalchul", "करछी"],
                "kn": ["sautu", "ಸೌಟು"],
                "mr": ["pali", "पळी"],
                "ta": ["karandi", "கரண்டி"],
                "te": ["garite", "గరిటె"],
            },
            ml_lo=30, ml_nominal=45, ml_hi=60,
        ),
        _unit(
            "katori", "volume",
            {
                "hi": ["katori", "कटोरी"],
                "kn": ["batlu", "ಬಟ್ಟಲು"],
                "mr": ["vati", "वाटी"],
                "ta": ["kinnam", "கிண்ணம்"],
                "te": ["ginne", "గిన్నె"],
            },
            ml_lo=100, ml_nominal=150, ml_hi=200,
        ),
        _unit(
            "cup", "volume",
            {"en": ["cup"], "hi": ["cup", "कप"], "kn": ["cup", "ಕಪ್"], "mr": ["cup", "कप"],
             "ta": ["cup", "கப்"], "te": ["cup", "కప్పు"]},
            ml_lo=200, ml_nominal=240, ml_hi=250,
        ),
        _unit(
            "glass", "volume",
            {
                "hi": ["gilaas", "glass", "गिलास"],
                "kn": ["lota", "glass", "ಲೋಟ"],
                "mr": ["pela", "glass", "पेला"],
                "ta": ["tumbler", "டம்ளர்"],
                "te": ["glass", "గ్లాసు"],
            },
            ml_lo=200, ml_nominal=250, ml_hi=300,
        ),
        _unit(
            "chutki", "volume",
            {
                "hi": ["chutki", "चुटकी"],
                "kn": ["chitike", "ಚಿಟಿಕೆ"],
                "mr": ["chimoot", "चिमूट"],
                "ta": ["chitikai", "சிட்டிகை"],
                "te": ["chitikedu", "చిటికెడు"],
            },
            ml_lo=0.15, ml_nominal=0.3, ml_hi=0.6,
        ),
        _unit(
            "mutthi", "volume",
            {
                "hi": ["mutthi", "मुट्ठी"],
                "kn": ["hidi", "ಹಿಡಿ"],
                "mr": ["mooth", "मूठ"],
                "ta": ["kai pidi", "கைப்பிடி"],
                "te": ["guppedu", "గుప్పెడు"],
            },
            ml_lo=30, ml_nominal=50, ml_hi=80,
        ),
        _unit(
            "piece", "count",
            {"en": ["piece", "pieces", "pcs"], "hi": ["tukda", "dana", "टुकड़ा"], "kn": ["tunuku", "ತುಣುಕು"]},
        ),
        _unit("inch", "length", {"en": ["inch"], "hi": ["inch", "इंच"]}),
        _unit(
            "seeti", "event_count",
            {"hi": ["seeti", "सीटी"], "kn": ["vishal", "ವಿಸಿಲ್"], "mr": ["shitti", "शिट्टी"],
             "ta": ["visil", "விசில்"], "te": ["vizil", "విజిల్"]},
        ),
        _unit("minute", "time", {"en": ["minute", "min"], "hi": ["minute", "मिनट"]}),
        _unit(
            "to_taste", "vague",
            {
                "en": ["to taste", "a little", "some", "as needed"],
                "hi": ["swaad anusaar", "thoda sa", "zara sa", "andaaz se", "jitna chahiye",
                       "स्वादानुसार", "थोड़ा सा"],
                "kn": ["ruchige takkastu", "swalpa", "ರುಚಿಗೆ ತಕ್ಕಷ್ಟು", "ಸ್ವಲ್ಪ"],
                "mr": ["chavinusar", "thoda", "चवीनुसार", "थोडं"],
                "ta": ["thevaikku", "konjam", "தேவைக்கு", "கொஞ்சம்"],
                "te": ["ruchiki saripada", "konchem", "రుచికి సరిపడా", "కొంచెం"],
            },
        ),
        # Not in the seed file but commonly spoken; harmless when a richer table is supplied.
        _unit("boond", "volume", {"en": ["drop"], "hi": ["boond", "बूंद"]}, ml_lo=0.03, ml_nominal=0.05, ml_hi=0.08),
        _unit("dhaar", "volume", {"hi": ["dhaar", "धार"]}, ml_lo=6, ml_nominal=10, ml_hi=16),
        _unit("ubaal", "event_count", {"hi": ["ubaal", "उबाल"]}),
        _unit("sprig", "count", {"en": ["sprig"]}),
        _unit("bunch", "count", {"en": ["bunch"], "hi": ["gaddi", "गड्डी"]}),
    )
}

# Additional spoken/written variants layered on top of whatever unit table is in use.
_EXTRA_SYNONYMS: dict[str, tuple[str, ...]] = {
    "ml": ("mls", "millilitre", "milliliter", "millilitres", "milliliters"),
    "l": ("litres", "liters", "ltr", "lt"),
    "g": ("gm", "gms", "grm", "grams"),
    "kg": ("kgs", "kilos", "kilogram", "kilograms"),
    "tsp": ("teaspoons", "tsps", "tspn", "chota chammach", "chhote chammach", "chhoti chammach", "teaspoonful"),
    "tbsp": ("tablespoons", "tbsps", "tbs", "tbspn", "bade chammach", "bara chammach", "tablespoonful"),
    "chammach": ("chamche", "chammache", "chammche", "spoon", "spoons", "chamchi", "chamchaa"),
    "karchi": ("karchhi", "ladle", "ladleful"),
    "katori": ("katoris", "katoriyan", "katora", "katoree"),
    "cup": ("cups",),
    "glass": ("glasses", "gilas", "gilaas", "tumblers"),
    "chutki": ("pinch", "pinches", "chutki bhar", "chutki bhar ke", "chutkee"),
    "mutthi": ("handful", "handfuls", "fistful", "fistfuls", "mutthi bhar", "mutthi bhar ke", "muthi", "mutthee"),
    "piece": ("pc", "tukde", "dane", "kali", "clove", "cloves", "nag", "tukdi"),
    "inch": ("inches",),
    "seeti": ("seetiyan", "whistle", "whistles", "seetee"),
    "minute": ("mins", "minutes", "minit"),
    "boond": ("boondein", "drops", "bund"),
    "dhaar": ("dhar", "dhaara"),
    "ubaal": ("ubaale", "ubal", "boil", "boils"),
    "sprig": ("sprigs", "tehni", "tehniyan"),
    "bunch": ("bunches", "gaddhi", "gaddiyan"),
    "to_taste": (
        "swadanusar", "swaadanusaar", "swad anusar", "swaad anusar", "thoda", "thodi", "thode se",
        "zara", "thoda saa", "as per taste", "as required", "a bit", "a little bit", "little",
        "andaze se", "andaaze se", "jitna zaroori", "जरा सा", "ज़रा सा", "थोड़ा",
    ),
}

# Phrases that stand for a base unit with a fixed multiplier on the value or on the unit size.
# phrase -> (unit_code, value_scale, modifier_name, modifier_factor)
_ALIASES: dict[str, tuple[str, float, str | None, float]] = {
    "paav": ("kg", 0.25, None, 1.0),
    "pao": ("kg", 0.25, None, 1.0),
    "pav": ("kg", 0.25, None, 1.0),
    "पाव": ("kg", 0.25, None, 1.0),
    "masala dabba spoon": ("tsp", 1.0, "masala_dabba", 0.5),
    "masala dabba chammach": ("tsp", 1.0, "masala_dabba", 0.5),
    "masala dabba ka chammach": ("tsp", 1.0, "masala_dabba", 0.5),
}

# Units where "<unit> bhar" is the idiom for "one full <unit>" and carries no 1.25 factor.
_IDIOMATIC_BHAR_UNITS = frozenset({"mutthi", "chutki"})
# Units a bada/chhota size modifier is meaningless for (already a precise measure).
_SIZE_EXEMPT_UNITS = frozenset({"ml", "l", "g", "kg", "tsp", "tbsp"})
# A unit synonym that must not be read as a unit when followed by these words.
_UNIT_BLOCKERS: dict[str, frozenset[str]] = {
    "kali": frozenset({"mirch", "mirchi", "mirchein", "dal", "daal", "namak", "gajar", "gaajar"}),
    "dana": frozenset({"methi"}),
}

# ───────────────────────────── normalisation ─────────────────────────────


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text).lower()


def _expand_chars(text: str) -> str:
    """Indic digits -> ASCII, vulgar fractions -> `` a/b `` (so ``1½`` becomes ``1 1/2``)."""
    out: list[str] = []
    for ch in text:
        if ch.isascii():
            out.append(ch)
            continue
        if unicodedata.category(ch) == "Nd":
            out.append(str(unicodedata.digit(ch)))
            continue
        decomposition = unicodedata.decomposition(ch)
        if decomposition.startswith("<fraction>"):
            parts = (chr(int(code, 16)) for code in decomposition.split()[1:])
            out.append(f" {''.join(parts).replace(chr(0x2044), '/')} ")
            continue
        out.append(ch)
    return "".join(out)


def _tokenize(text: str) -> list[str]:
    text = _expand_chars(unicodedata.normalize("NFC", text)).lower()
    text = re.sub(r"\b[a-z]+['’](?:t|s|re|ve|ll|d|m)\b", " ", text)  # "don't" is not "don" (Marathi two)
    text = re.sub(r"(?<=\d)(?=[^\W\d_])", " ", text)  # 100g -> 100 g
    text = re.sub(r"[‐-―−]", "-", text)
    text = text.replace("~", " ")
    text = re.sub(r"\s*-\s*", " - ", text)
    text = re.sub(r"(?<!\d)\.|\.(?!\d)", " ", text)
    text = re.sub(r"[,;:()\[\]{}\"'“”‘’।|!?*_+]", " ", text)
    return text.split()


def _join(tokens: list[str]) -> str:
    return " ".join(tokens).replace(" - ", "-").strip(" -")


# ───────────────────────────── number words ─────────────────────────────

_NUMBER_WORDS: dict[str, float] = {
    # 1
    "ek": 1, "aik": 1, "ik": 1, "ondu": 1, "oru": 1, "okati": 1, "ondhu": 1, "one": 1, "एक": 1,
    # 2
    "do": 2, "dono": 2, "eradu": 2, "rendu": 2, "don": 2, "two": 2, "दो": 2, "दोन": 2,
    # 3
    "teen": 3, "tin": 3, "mooru": 3, "moodu": 3, "moonu": 3, "three": 3, "तीन": 3,
    # 4
    "char": 4, "chaar": 4, "naalku": 4, "nalku": 4, "naalugu": 4, "naalu": 4, "four": 4, "चार": 4,
    # 5
    "paanch": 5, "panch": 5, "paach": 5, "aidu": 5, "aindu": 5, "five": 5, "पांच": 5, "पाँच": 5, "पाच": 5,
    # 6
    "chheh": 6, "chhe": 6, "che": 6, "chah": 6, "cheh": 6, "chhah": 6, "aaru": 6, "six": 6, "छह": 6, "छः": 6,
    # 7
    "saat": 7, "sat": 7, "elu": 7, "yezhu": 7, "edu": 7, "seven": 7, "सात": 7,
    # 8
    "aath": 8, "ath": 8, "entu": 8, "ettu": 8, "enimidi": 8, "eight": 8, "आठ": 8,
    # 9
    "nau": 9, "nao": 9, "ombattu": 9, "onbadu": 9, "tommidi": 9, "nine": 9, "नौ": 9,
    # 10+
    "das": 10, "dus": 10, "hattu": 10, "pathu": 10, "padi": 10, "ten": 10, "दस": 10,
    "gyarah": 11, "barah": 12, "bara": 12, "terah": 13, "chaudah": 14, "pandrah": 15,
    "solah": 16, "satrah": 17, "atharah": 18, "unnis": 19, "bees": 20, "pachchis": 25,
    "pachis": 25, "tees": 30, "chalis": 40, "pachas": 50, "sau": 100,
    # fractions
    "aadha": 0.5, "aadhi": 0.5, "adha": 0.5, "adhi": 0.5, "adhe": 0.5, "aadhe": 0.5, "aadhaa": 0.5,
    "ardha": 0.5, "ardhi": 0.5, "arai": 0.5, "half": 0.5, "आधा": 0.5, "आधी": 0.5, "आधे": 0.5,
    "quarter": 0.25,
    "dedh": 1.5, "derh": 1.5, "dhedh": 1.5, "डेढ़": 1.5, "डेढ": 1.5,
    "dhai": 2.5, "dhaai": 2.5, "dhayi": 2.5, "ढाई": 2.5,
}
_NUMBER_WORDS = {_nfc(word): float(value) for word, value in _NUMBER_WORDS.items()}

# word -> (offset applied to the following whole number, default whole number if none follows)
_PREFIX_WORDS: dict[str, tuple[float, float | None]] = {
    "sawa": (0.25, 1.0), "sava": (0.25, 1.0), "सवा": (0.25, 1.0),
    "sadhe": (0.5, None), "saadhe": (0.5, None), "saade": (0.5, None), "sade": (0.5, None),
    "साढ़े": (0.5, None), "साढे": (0.5, None),
    "paune": (-0.25, 1.0), "pauna": (-0.25, 1.0), "paun": (-0.25, 1.0), "pona": (-0.25, 1.0),
    "पौने": (-0.25, 1.0), "पौना": (-0.25, 1.0), "पौन": (-0.25, 1.0),
}
_PREFIX_WORDS = {_nfc(word): value for word, value in _PREFIX_WORDS.items()}

_RANGE_SEPS = frozenset({"se", "to", "-", "or", "ya", "till", "से", "या"})
_AAD_WORDS = frozenset({"aad", "aadh", "ad", "आद"})
_QUARTER_WORDS = frozenset({"paav", "pao", "pav", "पाव"})
_LEADING_FILLERS = frozenset({"of", "ka", "ki", "ke", "ko"})
_POORI = frozenset({"poori", "poora", "puri"})
_SKIP_WORDS = frozenset(
    {"about", "approx", "approximately", "around", "roughly", "lagbhag", "kareeb", "qareeb", "takriban", "almost"}
)

_RE_DECIMAL = re.compile(r"^(?:\d+(?:\.\d+)?|\.\d+)$")
_RE_FRACTION = re.compile(r"^(\d+)/(\d+)$")

# ───────────────────────────── modifiers ─────────────────────────────

# (phrase, name, factor); matched longest-first, before or after the unit.
_MODIFIER_SPECS: tuple[tuple[str, str, float], ...] = (
    ("poori bhar ke", "bhar_ke", 1.25), ("poora bhar ke", "bhar_ke", 1.25),
    ("puri bhar ke", "bhar_ke", 1.25), ("poori bhar kar", "bhar_ke", 1.25),
    ("bhar ke", "bhar_ke", 1.25), ("bhar kar", "bhar_ke", 1.25), ("bharke", "bhar_ke", 1.25),
    ("bhar", "bhar_ke", 1.25), ("भर के", "bhar_ke", 1.25), ("भरके", "bhar_ke", 1.25),
    ("heaped", "heaped", 1.25), ("heaping", "heaped", 1.25), ("heap", "heaped", 1.25),
    ("full", "full", 1.25),
    ("thoda zyada", "rounded", 1.15), ("thoda jyada", "rounded", 1.15),
    ("packed", "packed", 1.15), ("dabake", "packed", 1.15), ("daba ke", "packed", 1.15),
    ("dabaa ke", "packed", 1.15), ("pressed", "packed", 1.15),
    ("rounded", "rounded", 1.15),
    ("level", "level", 1.0), ("sapaat", "level", 1.0), ("sapat", "level", 1.0), ("leveled", "level", 1.0),
    ("scant", "scant", 0.8), ("halka sa", "scant", 0.8), ("halka", "scant", 0.8),
    ("thoda kam", "scant", 0.8), ("thodi kam", "scant", 0.8),
    ("chhota", "chhota", 0.75), ("chhoti", "chhota", 0.75), ("chhote", "chhota", 0.75),
    ("chota", "chhota", 0.75), ("choti", "chhota", 0.75), ("small", "chhota", 0.75),
    ("chikka", "chhota", 0.75), ("chinna", "chhota", 0.75), ("lahan", "chhota", 0.75),
    ("bada", "bada", 1.4), ("badi", "bada", 1.4), ("bade", "bada", 1.4), ("big", "bada", 1.4),
    ("large", "bada", 1.4), ("dodda", "bada", 1.4), ("pedda", "bada", 1.4), ("motha", "bada", 1.4),
    ("double", "double", 2.0),
)
_SIZE_MODIFIERS = frozenset({"chhota", "bada"})
_GUARDED_VAGUE_STARTS = frozenset({"thoda", "thodi", "zara"})
_GUARD_FOLLOWERS = frozenset({"kam", "zyada", "jyada"})

# ───────────────────────────── relative references ─────────────────────────────

_NB, _NE = r"(?<!\S)", r"(?!\S)"
_RELATIVE_PATTERNS: tuple[tuple[str, float, re.Pattern[str]], ...] = tuple(
    (kind, factor, re.compile(pattern))
    for kind, factor, pattern in (
        (
            "half_of_previous", 0.5,
            _NB + r"(?:(?:uska|iska|uski|iski|uske|iske)\s+(?:aadha|aadhi|adha|adhi|aadhe|adhe)"
            r"|half\s+(?:of\s+)?(?:that|it|the\s+(?:amount|quantity|previous))"
            r"|उसका\s+आधा|इसका\s+आधा)" + _NE,
        ),
        (
            "double_of_previous", 2.0,
            _NB + r"(?:(?:uska|iska|uski|iski)\s+(?:dugna|dugni|double|do\s+guna)"
            r"|double\s+(?:of\s+)?(?:that|it|the\s+(?:amount|quantity|previous))"
            r"|twice\s+(?:that|as\s+much|the\s+amount)|dugna|dugni"
            r"|उसका\s+(?:दुगना|दुगुना|दोगुना)|दुगना)" + _NE,
        ),
        (
            "same_as_previous", 1.0,
            _NB + r"(?:(?:utna|utni|utne|itna|itni|itne)\s+hi|barabar(?:\s+matra)?"
            r"|same\s+(?:amount|quantity|as)(?:\s+(?:before|previous|that))?|as\s+much|equal\s+amount"
            r"|उतना\s+ही|इतना\s+ही|बराबर)" + _NE,
        ),
    )
)

# ───────────────────────────── unit index ─────────────────────────────


@dataclass(frozen=True)
class _UnitHit:
    code: str
    value_scale: float = 1.0
    modifier: str | None = None
    modifier_factor: float = 1.0


@dataclass(frozen=True)
class _Index:
    units: dict[str, _UnitHit]  # phrase (space joined tokens) -> hit
    vague: frozenset[str]
    max_units: int
    max_vague: int
    table: dict[str, dict[str, Any]]


def _all_synonyms(code: str, unit: dict[str, Any]) -> list[str]:
    phrases = [code]
    synonyms = unit.get("synonyms") or {}
    if isinstance(synonyms, dict):
        for values in synonyms.values():
            phrases.extend(values or [])
    elif isinstance(synonyms, list | tuple):
        phrases.extend(synonyms)
    phrases.extend(_EXTRA_SYNONYMS.get(code, ()))
    return phrases


def _build_index(table: dict[str, dict[str, Any]]) -> _Index:
    units: dict[str, _UnitHit] = {}
    vague: set[str] = set()
    for code, unit in table.items():
        is_vague = unit.get("kind") == "vague"
        for phrase in _all_synonyms(code, unit):
            key = " ".join(_tokenize(str(phrase)))
            if not key:
                continue
            if is_vague:
                vague.add(key)
            else:
                units.setdefault(key, _UnitHit(code))
    for phrase, (code, scale, modifier, factor) in _ALIASES.items():
        if code in table:
            units[" ".join(_tokenize(phrase))] = _UnitHit(code, scale, modifier, factor)
    return _Index(
        units=units,
        vague=frozenset(vague),
        max_units=max((k.count(" ") + 1 for k in units), default=1),
        max_vague=max((k.count(" ") + 1 for k in vague), default=1),
        table=table,
    )


@lru_cache(maxsize=1)
def _default_index() -> _Index:
    return _build_index(DEFAULT_UNITS)


def _index_for(units: dict[str, dict[str, Any]] | None) -> _Index:
    if not units:
        return _default_index()
    merged = {**DEFAULT_UNITS}
    for code, unit in units.items():
        merged[str(code)] = unit
    return _build_index(merged)


@lru_cache(maxsize=1)
def _modifier_table() -> tuple[dict[str, tuple[str, float]], int]:
    table = {" ".join(_tokenize(p)): (name, factor) for p, name, factor in _MODIFIER_SPECS}
    return table, max(k.count(" ") + 1 for k in table)


def _singular(phrase: list[str]) -> list[str] | None:
    last = phrase[-1]
    if len(last) > 2 and last.endswith("s") and last.isascii():
        return [*phrase[:-1], last[:-1]]
    return None


def _match_unit(toks: list[str], i: int, index: _Index) -> tuple[_UnitHit, int] | None:
    """Longest-first unit match at ``i``; returns the hit and the token count consumed."""
    for length in range(min(index.max_units, len(toks) - i), 0, -1):
        window = toks[i : i + length]
        for candidate in (window, _singular(window)):
            if candidate is None:
                continue
            hit = index.units.get(" ".join(candidate))
            if hit is None:
                continue
            blockers = _UNIT_BLOCKERS.get(candidate[0])
            if length == 1 and blockers and i + 1 < len(toks) and toks[i + 1] in blockers:
                continue
            return hit, length
    return None


def _match_modifier(toks: list[str], i: int) -> tuple[str, float, int] | None:
    table, longest = _modifier_table()
    for length in range(min(longest, len(toks) - i), 0, -1):
        found = table.get(" ".join(toks[i : i + length]))
        if found:
            return found[0], found[1], length
    return None


# ───────────────────────────── number parsing ─────────────────────────────


def _atom(toks: list[str], i: int, index: _Index) -> tuple[float, int] | None:
    if i >= len(toks):
        return None
    tok = toks[i]
    if _RE_DECIMAL.match(tok):
        return float(tok), i + 1
    frac = _RE_FRACTION.match(tok)
    if frac and int(frac.group(2)) != 0:
        return int(frac.group(1)) / int(frac.group(2)), i + 1
    if tok in _NUMBER_WORDS:
        return _NUMBER_WORDS[tok], i + 1
    if tok in _QUARTER_WORDS and _match_unit(toks, i + 1, index) is not None:
        return 0.25, i + 1  # "paav kilo" / "paav katori": a quarter of the following unit
    return None


def _is_whole(value: float) -> bool:
    return value >= 1 and float(value).is_integer()


def _single(toks: list[str], i: int, index: _Index) -> tuple[float, int] | None:
    """One number: digits, a word, a ``sawa/paune/sadhe`` composite, optionally a mixed fraction."""
    if i >= len(toks):
        return None
    prefix = _PREFIX_WORDS.get(toks[i])
    if prefix is not None:
        offset, default = prefix
        follow = i + 1
        if follow < len(toks) and toks[follow] == "-":
            follow += 1
        nxt = _atom(toks, follow, index)
        if nxt is not None and _is_whole(nxt[0]):
            return nxt[0] + offset, nxt[1]
        if default is None:
            return None
        return default + offset, i + 1
    atom = _atom(toks, i, index)
    if atom is None:
        return None
    value, end = atom
    if _is_whole(value) and end < len(toks):
        frac = _RE_FRACTION.match(toks[end])
        if frac and int(frac.group(2)) and int(frac.group(1)) < int(frac.group(2)):
            return value + int(frac.group(1)) / int(frac.group(2)), end + 1
        if toks[end] in ("and", "aur", "&") and end + 1 < len(toks):  # "1 and 1/2", "one and a half"
            k = end + 2 if toks[end + 1] in ("a", "an", "ek") else end + 1
            part = _atom(toks, k, index)
            if part is not None and 0 < part[0] < 1:
                return value + part[0], part[1]
    return value, end


def _parse_number(toks: list[str], i: int, index: _Index) -> tuple[float, float | None, int] | None:
    """Return ``(lo, hi_or_None, end)``; ``hi`` is set only for ranges."""
    if i >= len(toks):
        return None
    if toks[i] in ("ek", "एक", "aik"):  # "ek-aad": one or two
        j = i + 1
        if j < len(toks) and toks[j] == "-":
            j += 1
        if j < len(toks) and toks[j] in _AAD_WORDS:
            return 1.0, 2.0, j + 1
    first = _single(toks, i, index)
    if first is None:
        return None
    value, j = first
    if j < len(toks) and toks[j] in _RANGE_SEPS:
        second = _single(toks, j + 1, index)
        if second is not None:
            hi, end = second
            if hi > value:
                return value, hi, end
            if toks[j] == "-" and _RE_FRACTION.match(toks[j + 1]) and hi < 1 and _is_whole(value):
                return value + hi, None, end  # "1-1/2" is one and a half, not a range
    elif j < len(toks) and toks[i] in _NUMBER_WORDS and toks[j] in _NUMBER_WORDS:
        second = _single(toks, j, index)
        if second is not None and _is_whole(value) and 0 < second[0] - value <= 3 and _is_whole(second[0]):
            return value, second[0], second[1]  # "do teen" -> 2-3
    return value, None, j


# ───────────────────────────── parsing core ─────────────────────────────


@dataclass
class _Hit:
    start: int
    end: int
    lo: float | None
    hi: float | None
    hit: _UnitHit | None
    unit_raw: str | None
    mods: list[tuple[str, float]] = field(default_factory=list)


def _take_modifiers(
    toks: list[str], i: int, index: _Index, mods: list[tuple[str, float, tuple[str, ...]]]
) -> int:
    while i < len(toks):
        found = _match_modifier(toks, i)
        if found is None:
            break
        name, factor, length = found
        unit = _match_unit(toks, i, index)
        if unit is not None and unit[1] > length:
            break  # e.g. "chhota chammach" is one unit, not a modifier plus a unit
        mods.append((name, factor, tuple(toks[i : i + length])))
        i += length
    return i


def _parse_at(toks: list[str], start: int, index: _Index) -> _Hit | None:
    raw_mods: list[tuple[str, float, tuple[str, ...]]] = []
    i = _take_modifiers(toks, start, index, raw_mods)
    number = _parse_number(toks, i, index)
    lo = hi = None
    if number is not None:
        lo, hi, i = number
    i = _take_modifiers(toks, i, index, raw_mods)
    unit = _match_unit(toks, i, index)
    unit_hit: _UnitHit | None = None
    unit_raw: str | None = None
    if unit is not None:
        unit_hit, length = unit
        unit_raw = " ".join(toks[i : i + length])
        i += length
        if (  # "1 inch ka tukda adrak"
            unit_hit.code == "inch"
            and i + 1 < len(toks)
            and toks[i] in ("ka", "ki", "ke", "of")
            and toks[i + 1] in ("tukda", "tukde", "piece", "stick")
        ):
            i += 2
        i = _take_modifiers(toks, i, index, raw_mods)
    if number is None and unit_hit is None:
        return None

    mods: list[tuple[str, float]] = []
    idiomatic = unit_hit is not None and unit_hit.code in _IDIOMATIC_BHAR_UNITS
    for name, factor, phrase in raw_mods:
        if idiomatic and (name == "bhar_ke" and phrase[0] not in _POORI or phrase == ("full",)):
            continue  # "mutthi bhar" is one full fistful, not 1.25 (only "poori bhar ke" is)
        if name in _SIZE_MODIFIERS and unit_hit is not None and unit_hit.code in _SIZE_EXEMPT_UNITS:
            factor = 1.0
        mods.append((name, factor))
    return _Hit(start, i, lo, hi, unit_hit, unit_raw, mods)


def _clean_remainder(tokens: list[str]) -> str:
    kept = [t for t in tokens if t not in _SKIP_WORDS]
    while kept and (kept[0] in _LEADING_FILLERS or kept[0] == "-"):
        kept = kept[1:]
    return _join(kept)


def _strip_vague(toks: list[str], index: _Index) -> tuple[list[str], bool]:
    out: list[str] = []
    found = False
    i = 0
    while i < len(toks):
        matched = 0
        for length in range(min(index.max_vague, len(toks) - i), 0, -1):
            phrase = toks[i : i + length]
            if " ".join(phrase) not in index.vague:
                continue
            nxt = toks[i + length] if i + length < len(toks) else None
            if phrase[0] in _GUARDED_VAGUE_STARTS and nxt in _GUARD_FOLLOWERS:
                continue
            matched = length
            break
        if matched:
            found = True
            i += matched
        else:
            out.append(toks[i])
            i += 1
    return out, found


def parse_andaaz(
    text: str,
    *,
    units: dict[str, dict[str, Any]] | None = None,
    density_g_per_ml: float | None = None,
) -> ParsedQuantity:
    """Parse a spoken/written amount such as ``"dedh chammach cheeni"`` or ``"do se teen katori"``."""
    index = _index_for(units)
    toks = _tokenize(text)
    joined = " ".join(toks)

    for kind, factor, pattern in _RELATIVE_PATTERNS:
        match = pattern.search(joined)
        if match:
            rest = (joined[: match.start()] + " " + joined[match.end() :]).split()
            return ParsedQuantity(
                raw=text,
                is_relative=True,
                relative_kind=kind,
                relative_factor=factor,
                remainder_text=_clean_remainder(rest),
            )

    toks, vague = _strip_vague(toks, index)
    hit: _Hit | None = None
    for start in range(len(toks)):
        hit = _parse_at(toks, start, index)
        if hit is not None:
            break

    if hit is None:
        result = ParsedQuantity(raw=text, remainder_text=_clean_remainder(toks))
        if vague:
            result.is_vague = True
            result.unit_code = "to_taste"
        return result

    remainder = _clean_remainder(toks[: hit.start] + toks[hit.end :])
    value_lo, value_hi = hit.lo, hit.hi
    scale = hit.hit.value_scale if hit.hit else 1.0
    unit_code = hit.hit.code if hit.hit else None

    if value_lo is None:  # unit without a number: "katori bhar cheeni" -> one katori
        value_lo = 1.0
    value_lo *= scale
    if value_hi is not None:
        value_hi *= scale
    nominal = value_lo if value_hi is None else (value_lo + value_hi) / 2

    factor = hit.hit.modifier_factor if hit.hit else 1.0
    names: list[str] = [hit.hit.modifier] if hit.hit and hit.hit.modifier else []
    for name, mod_factor in hit.mods:
        names.append(name)
        factor *= mod_factor

    result = ParsedQuantity(
        raw=text,
        value=nominal,
        value_lo=value_lo if value_hi is not None else None,
        value_hi=value_hi,
        unit_code=unit_code,
        unit_raw=hit.unit_raw,
        modifier="+".join(names) or None,
        modifier_factor=factor,
        remainder_text=remainder,
    )
    if unit_code is None:
        result.count = nominal
        return result
    conv = _convert(
        value_lo,
        nominal,
        value_hi if value_hi is not None else value_lo,
        unit_code,
        index.table,
        density_g_per_ml,
        None,
        factor,
    )
    for key, number in conv.items():
        setattr(result, key, number)
    return result


# ───────────────────────────── conversion ─────────────────────────────

_CONVERSION_KEYS = ("ml_lo", "ml_nominal", "ml_hi", "g_lo", "g_nominal", "g_hi", "count", "sigma_ml")
_SIGMA_DIVISOR = 3.29  # a 90% interval spans +/-1.645 sigma


def _number(value: Any) -> float | None:
    return None if value is None or isinstance(value, bool) else float(value)


def _spread(unit: dict[str, Any], lo_key: str, nominal_key: str, hi_key: str) -> tuple[float, float, float] | None:
    nominal = _number(unit.get(nominal_key))
    lo, hi = _number(unit.get(lo_key)), _number(unit.get(hi_key))
    if nominal is None:
        if lo is None or hi is None:
            return None
        nominal = (lo + hi) / 2
    return (nominal if lo is None else lo, nominal, nominal if hi is None else hi)


def _convert(
    lo: float,
    nominal: float,
    hi: float,
    unit_code: str,
    table: dict[str, dict[str, Any]],
    density: float | None,
    typical_piece_g: float | None,
    factor: float,
) -> dict[str, float | None]:
    out: dict[str, float | None] = dict.fromkeys(_CONVERSION_KEYS)
    unit = table.get(unit_code)
    if unit is None:
        return out
    kind = unit.get("kind")
    ml: tuple[float, float, float] | None = None
    grams: tuple[float, float, float] | None = None

    if kind == "volume":
        spread = _spread(unit, "ml_lo", "ml_nominal", "ml_hi")
        if spread:
            ml = (lo * spread[0] * factor, nominal * spread[1] * factor, hi * spread[2] * factor)
    elif kind == "mass":
        spread = _spread(unit, "g_lo", "g_nominal", "g_hi")
        if spread:
            grams = (lo * spread[0] * factor, nominal * spread[1] * factor, hi * spread[2] * factor)
    elif kind in ("count", "event_count"):
        out["count"] = nominal
        if kind == "count" and typical_piece_g:
            grams = (lo * typical_piece_g * factor, nominal * typical_piece_g * factor, hi * typical_piece_g * factor)
    elif kind == "length" and typical_piece_g:
        grams = (lo * typical_piece_g * factor, nominal * typical_piece_g * factor, hi * typical_piece_g * factor)

    if density and density > 0:
        if ml is not None and grams is None:
            grams = tuple(v * density for v in ml)  # type: ignore[assignment]
        elif grams is not None and ml is None and kind == "mass":
            ml = tuple(v / density for v in grams)  # type: ignore[assignment]
    if ml is not None:
        out["ml_lo"], out["ml_nominal"], out["ml_hi"] = ml
        out["sigma_ml"] = (ml[2] - ml[0]) / _SIGMA_DIVISOR
    if grams is not None:
        out["g_lo"], out["g_nominal"], out["g_hi"] = grams
    return out


def convert_to_ml_g(
    value: float,
    unit_code: str,
    *,
    units: dict[str, dict[str, Any]] | None = None,
    density_g_per_ml: float | None = None,
    typical_piece_g: float | None = None,
    modifier_factor: float = 1.0,
) -> dict[str, float | None]:
    """Convert ``value`` of ``unit_code`` to volume/mass with uncertainty.

    Volume units give ``ml_lo/ml_nominal/ml_hi`` (and grams when ``density_g_per_ml`` is known),
    mass units give grams (and ml via density), count/length units give grams through
    ``typical_piece_g`` (grams per piece or per inch). ``sigma_ml`` is
    ``(ml_hi - ml_lo) / 3.29``. Unknown units yield all-``None`` values.
    """
    return _convert(
        value,
        value,
        value,
        unit_code,
        _index_for(units).table,
        density_g_per_ml,
        typical_piece_g,
        modifier_factor,
    )
