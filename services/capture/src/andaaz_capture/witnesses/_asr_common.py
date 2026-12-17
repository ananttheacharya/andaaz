"""Helpers shared by the ASR witnesses (Saaras, Deepgram, Transcribe)."""

from __future__ import annotations

import re
from typing import Any

from andaaz_capture.preprocess import AudioChunk, PreprocessResult
from andaaz_common import WitnessItem

LANG_BASE = {
    "hi": "hi-IN",
    "en": "en-IN",
    "kn": "kn-IN",
    "mr": "mr-IN",
    "ta": "ta-IN",
    "te": "te-IN",
    "hinglish": "hi-IN",
    "kanglish": "kn-IN",
}


def normalize_language(code: str) -> str | None:
    """``hi`` / ``hi_IN`` / ``hi-in`` -> ``hi-IN``; unknown codes return ``None``."""
    base = re.split(r"[-_]", code.strip().lower())[0]
    return LANG_BASE.get(base)


def normalize_languages(codes: list[str] | None) -> list[str]:
    seen: list[str] = []
    for code in codes or []:
        normalized = normalize_language(code)
        if normalized and normalized not in seen:
            seen.append(normalized)
    return seen


def chunks_of(prep: PreprocessResult) -> list[AudioChunk]:
    return list(prep.audio_chunks)


def word_item(
    word: str,
    start: float,
    end: float,
    confidence: float | None,
    speaker: str | None = None,
) -> WitnessItem:
    data: dict[str, Any] = {"word": word}
    if speaker is not None:
        data["speaker"] = speaker
    return WitnessItem(
        t=round(start, 3), t_end=round(max(end, start), 3), kind="word", data=data, confidence=confidence
    )


def spread_words(text: str, start: float, end: float, confidence: float) -> list[WitnessItem]:
    """Evenly spread whitespace tokens of ``text`` across ``[start, end]``."""
    tokens = text.split()
    if not tokens:
        return []
    step = max(end - start, 0.0) / len(tokens)
    return [
        word_item(tok, start + i * step, start + (i + 1) * step, confidence)
        for i, tok in enumerate(tokens)
    ]
