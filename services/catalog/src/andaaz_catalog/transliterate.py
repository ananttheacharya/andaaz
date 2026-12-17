"""Indic Romanization normalizer and phonetic key generator for multilingual culinary lookup."""

from __future__ import annotations

import re
import unicodedata

# Devanagari & Indic combining normalization for phonetic equivalence
# (e.g. प्याज़ == प्याज, बूँद == बूंद) while preserving exact script in normalize_indic_roman.
_INDIC_NUKTA = "\u093c"
_DEVANAGARI_CHANDRABINDU = "\u0901"
_DEVANAGARI_ANUSVARA = "\u0902"

_NON_WORD_RE = re.compile(r"[^\w\u0900-\u0d7f]+", flags=re.UNICODE)
_UNDERSCORE_RE = re.compile(r"_+")
_MULTI_SPACE_RE = re.compile(r"\s+")
_ASCII_TOKEN_RE = re.compile(r"^[a-z0-9]+$")
_DUP_CONSONANT_RE = re.compile(r"([bcdfgjklmnpqrstvwxz])\1+")


def _strip_latin_accents(text: str) -> str:
    """Strip diacritics from Latin characters while keeping Indic scripts & matras intact."""
    out: list[str] = []
    for ch in unicodedata.normalize("NFC", text):
        code = ord(ch)
        # Indic blocks (Devanagari through Malayalam: U+0900..U+0D7F) and ASCII fast-path
        if 0x0900 <= code <= 0x0D7F or code < 0x0080:
            out.append(ch)
            continue
        name = unicodedata.name(ch, "")
        if "LATIN" in name:
            decomposed = unicodedata.normalize("NFD", ch)
            for sub in decomposed:
                if unicodedata.category(sub) != "Mn":
                    out.append(sub)
        else:
            out.append(ch)
    return unicodedata.normalize("NFC", "".join(out))


def _fold_roman_vowels(token: str) -> str:
    """Fold long Romanized Indic vowel digraphs on purely ASCII tokens."""
    t = token
    t = re.sub(r"aa+", "a", t)
    t = re.sub(r"(?:ee+|ii+)", "i", t)
    t = re.sub(r"(?:oo+|uu+)", "u", t)
    return t


def normalize_indic_roman(text: str) -> str:
    """Normalize punctuation, case, Latin accents, and Romanized long vowels.

    Preserves native Indic Unicode scripts (Devanagari, Kannada, Tamil, Telugu,
    Bengali, Gujarati, Gurmukhi, Malayalam) intact for exact script matching.
    """
    if not text:
        return ""
    cleaned = _strip_latin_accents(text).lower()
    cleaned = _UNDERSCORE_RE.sub(" ", cleaned)
    cleaned = _NON_WORD_RE.sub(" ", cleaned)
    cleaned = _MULTI_SPACE_RE.sub(" ", cleaned).strip()
    if not cleaned:
        return ""

    tokens: list[str] = []
    for tok in cleaned.split(" "):
        if _ASCII_TOKEN_RE.match(tok) and not tok.isdigit():
            tokens.append(_fold_roman_vowels(tok))
        else:
            tokens.append(tok)
    return " ".join(tokens)


def _phonetic_fold_latin_token(token: str) -> str:
    """Fold Romanized Indic consonant aspirates, sibilants, glides, and geminates."""
    t = _fold_roman_vowels(token)

    # Protect chh -> ch using a placeholder so c->k does not corrupt 'ch'
    t = t.replace("chh", "\x00")
    t = t.replace("ch", "\x00")

    # Aspirated stops & labials
    t = t.replace("ph", "f")
    t = t.replace("bh", "b")
    t = t.replace("kh", "k")
    t = t.replace("gh", "g")
    t = t.replace("jh", "j")
    t = t.replace("th", "t")
    t = t.replace("dh", "d")
    t = t.replace("sh", "s")

    # Context-sensitive c -> s before i/e/y, otherwise c -> k
    t = re.sub(r"c(?=[iey])", "s", t)
    t = t.replace("c", "k")

    # Restore 'ch'
    t = t.replace("\x00", "ch")

    # Voiced fricative / glide / uvular / x variants common in Hinglish/Urdu/regional spellings
    t = t.replace("z", "j")
    t = t.replace("w", "v")
    t = t.replace("q", "k")
    t = t.replace("x", "ks")

    # Glide vowel endings & medial variants (dhaniya -> dania, seviyan -> sevian)
    t = t.replace("iy", "i")
    t = t.replace("ey", "i")

    # Re-fold any newly adjacent vowels (e.g. ii -> i)
    t = _fold_roman_vowels(t)

    # Collapse geminate consonants (chammach -> chamach, gajjar -> gajar, mutthi -> muti)
    t = _DUP_CONSONANT_RE.sub(r"\1", t)
    return t


def _phonetic_fold_indic_token(token: str) -> str:
    """Lightly fold optional Devanagari nukta and chandrabindu variants."""
    t = token.replace(_INDIC_NUKTA, "")
    t = t.replace(_DEVANAGARI_CHANDRABINDU, _DEVANAGARI_ANUSVARA)
    return unicodedata.normalize("NFC", t)


def phonetic_key(text: str) -> str:
    """Produce a canonical phonetic lookup key for Romanized Indic, English, or native scripts."""
    norm = normalize_indic_roman(text)
    if not norm:
        return ""

    out: list[str] = []
    for tok in norm.split(" "):
        if _ASCII_TOKEN_RE.match(tok) and not tok.isdigit():
            out.append(_phonetic_fold_latin_token(tok))
        else:
            out.append(_phonetic_fold_indic_token(tok))
    return " ".join(out)
