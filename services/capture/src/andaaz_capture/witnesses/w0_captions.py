"""W0: WebVTT / SRT captions (YouTube) parsed into word-level witness items."""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from pathlib import Path

from andaaz_capture.preprocess import PreprocessResult
from andaaz_common import WitnessEnvelope, WitnessItem

from ._cache import skipped_envelope
from ._context import WitnessContext

WITNESS = "w0_captions"
VERSION = "1"
CAPTION_CONFIDENCE = 0.65

_TIMING = re.compile(
    r"((?:\d{1,2}:)?\d{1,2}:\d{2}[.,]\d{1,3})\s*-->\s*((?:\d{1,2}:)?\d{1,2}:\d{2}[.,]\d{1,3})"
)
_INLINE_TS = re.compile(r"(<(?:\d{1,2}:)?\d{1,2}:\d{2}[.,]\d{1,3}>)")
_TAG = re.compile(r"<[^>]*>|\{\\[^}]*\}")
_SOUND_CUE = re.compile(r"\[[^\]]*\]|\([A-Za-z ]{2,20}\)|[♪♫]")


@dataclass
class _Cue:
    start: float
    end: float
    lines: list[str]


def _seconds(stamp: str) -> float:
    parts = stamp.replace(",", ".").split(":")
    total = 0.0
    for part in parts:
        total = total * 60 + float(part)
    return total


def _clean(text: str) -> str:
    text = _SOUND_CUE.sub(" ", html.unescape(_TAG.sub("", text)))
    return re.sub(r"\s+", " ", text).strip()


def _parse_cues(text: str) -> list[_Cue]:
    """Cues from VTT/SRT text. A whitespace-only line *before* the payload (YouTube emits one)
    is skipped; after the payload has started, any blank line ends the cue."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    cues: list[_Cue] = []
    i = 0
    while i < len(lines):
        match = _TIMING.search(lines[i]) if "-->" in lines[i] else None
        if match is None:
            i += 1
            continue
        payload: list[str] = []
        j = i + 1
        while j < len(lines):
            line = lines[j]
            if line == "" or "-->" in line:
                break
            if not line.strip():
                if payload:
                    break
                j += 1
                continue
            payload.append(line)
            j += 1
        cues.append(_Cue(_seconds(match.group(1)), _seconds(match.group(2)), payload))
        i = max(j, i + 1)
    return cues


def _dedupe_rolling(cues: list[_Cue]) -> list[_Cue]:
    """Drop lines a cue merely repeats from the previous one (YouTube rolling captions)."""
    result: list[_Cue] = []
    previous: list[str] = []
    for cue in cues:
        plain = [_clean(line) for line in cue.lines]
        fresh = [raw for raw, clean in zip(cue.lines, plain, strict=True) if clean and clean not in previous]
        previous = [clean for clean in plain if clean]
        if fresh:
            result.append(_Cue(cue.start, cue.end, fresh))
    return result


def _line_words(line: str, cue_start: float, cue_end: float) -> list[tuple[str, float, float, bool]]:
    """Words of one cue line with times: inline ``<00:01.200>`` stamps win, else spread by length."""
    segments: list[tuple[float | None, str]] = []
    current: float | None = None
    for part in _INLINE_TS.split(line):
        if _INLINE_TS.fullmatch(part):
            current = _seconds(part.strip("<>"))
        else:
            text = _clean(part)
            if text:
                segments.append((current, text))
    words: list[tuple[str, float, float, bool]] = []
    for index, (stamp, text) in enumerate(segments):
        seg_start = cue_start if stamp is None else stamp
        seg_end = segments[index + 1][0] if index + 1 < len(segments) and segments[index + 1][0] else cue_end
        seg_end = max(seg_end, seg_start + 0.05)
        tokens = text.split()
        weights = [max(len(tok), 1) for tok in tokens]
        total = sum(weights)
        cursor = seg_start
        for token, weight in zip(tokens, weights, strict=True):
            span = (seg_end - seg_start) * weight / total
            words.append((token, cursor, cursor + span, stamp is not None))
            cursor += span
    return words


def parse_captions(path: Path) -> list[WitnessItem]:
    """Parse a ``.vtt`` / ``.srt`` file into word items (``kind="word"``, estimated timings)."""
    text = Path(path).read_text(encoding="utf-8", errors="replace").lstrip("﻿")
    items: list[WitnessItem] = []
    for cue in _dedupe_rolling(_parse_cues(text)):
        if cue.end - cue.start < 0.02 and len(cue.lines) == 1:
            continue
        for line in cue.lines:
            for word, start, end, inline in _line_words(line, cue.start, cue.end):
                items.append(
                    WitnessItem(
                        t=round(start, 3),
                        t_end=round(end, 3),
                        kind="word",
                        data={"word": word, "timing": "inline" if inline else "estimated"},
                        confidence=CAPTION_CONFIDENCE,
                    )
                )
    items.sort(key=lambda item: item.t)
    return items


def run(prep: PreprocessResult, ctx: WitnessContext) -> WitnessEnvelope:
    path = prep.captions_path
    if path is None or not Path(path).is_file():
        return skipped_envelope(WITNESS, prep.capture_id, "no captions available", VERSION)
    items = parse_captions(Path(path))
    if not items:
        return skipped_envelope(WITNESS, prep.capture_id, "captions file contained no words", VERSION)
    return WitnessEnvelope(
        witness=WITNESS,
        witness_version=VERSION,
        capture_id=prep.capture_id,
        model_id="captions",
        input={"captions": Path(path).name, "sha256": prep.sha256},
        items=items,
    )
