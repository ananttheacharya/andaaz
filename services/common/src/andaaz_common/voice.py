"""Spoken lines for a recipe (each step, each open question to mom), synthesised with Amazon Polly Kajal.

Kajal is bilingual: Devanagari text is read as hi-IN, everything else (English, romanized Hinglish)
as en-IN. Audio is cached by a hash of voice, language and text, so a line is paid for once.
"""

from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .models import RecipeGraph

_LOG = logging.getLogger(__name__)

VOICE = "Kajal"
ENGINE = "neural"
MAX_CHARS = 2900  # Polly's limit is 3000 billed characters per request
_DEVANAGARI = re.compile(r"[\u0900-\u097F]")
_APPROX = re.compile(r"\s*\(~[^()]*\)")
_FRACTIONS = {"½": " and a half", "¼": " and a quarter", "¾": " and three quarters",
              "⅓": " and a third", "⅔": " and two thirds"}  # fmt: skip
_FILE = re.compile(r"^[0-9a-f]{16}\.mp3$")


@dataclass(frozen=True)
class Line:
    key: str
    kind: str  # "step" | "question"
    ref: str
    text: str
    language: str


def speakable(text: str) -> str:
    """Text as Kajal should say it: no "(~13.4 ml)" asides, other brackets read as words, fractions in words."""
    out = _APPROX.sub("", text).replace("(", " ").replace(")", " ")
    for symbol, words in _FRACTIONS.items():
        out = re.sub(rf"(\d){symbol}", rf"\1{words}", out)
        out = out.replace(symbol, words.removeprefix(" and "))
    out = out.replace("~", "about ")
    return re.sub(r"\s+", " ", out).strip()[:MAX_CHARS]


def language_of(text: str) -> str:
    return "hi-IN" if _DEVANAGARI.search(text) else "en-IN"


def recipe_lines(graph: RecipeGraph) -> list[Line]:
    """One line per step (native text if there is one) and per open question (mom's language first)."""
    lines: list[Line] = []
    for step in graph.steps:
        text = speakable(step.instruction_native or step.instruction)
        if text:
            lines.append(Line(f"step:{step.id}", "step", step.id, text, language_of(text)))
    for q in graph.open_questions or []:
        if q.status != "open":
            continue
        text = speakable(q.question_native or q.question)
        if text:
            lines.append(Line(f"question:{q.id}", "question", q.id, text, language_of(text)))
    return lines


def audio_name(line: Line, voice: str = VOICE) -> str:
    digest = hashlib.sha256(f"{voice}|{ENGINE}|{line.language}|{line.text}".encode()).hexdigest()
    return f"{digest[:16]}.mp3"


def is_audio_name(name: str) -> bool:
    return bool(_FILE.match(name))


def polly_client(region: str, profile: str | None = None) -> Any:
    import boto3

    known = boto3.Session().available_profiles
    return boto3.Session(
        profile_name=profile if profile in known else None, region_name=region
    ).client("polly")


def synthesize(client: Any, line: Line, voice: str = VOICE) -> bytes:
    resp = client.synthesize_speech(
        Text=line.text, OutputFormat="mp3", VoiceId=voice, Engine=ENGINE, LanguageCode=line.language
    )
    return resp["AudioStream"].read()


def render(
    lines: list[Line], out_dir: Path, client_factory: Callable[[], Any] | None, voice: str = VOICE
) -> dict[str, str | None]:
    """key -> audio file name in ``out_dir`` (synthesised if missing), or None when there is no audio.

    ``client_factory`` None means voice is off: only lines already cached get audio.
    """
    out: dict[str, str | None] = {}
    client = None
    for line in lines:
        name = audio_name(line, voice)
        path = out_dir / name
        if not path.exists() and client_factory is not None:
            try:
                client = client or client_factory()
                audio = synthesize(client, line, voice)
                out_dir.mkdir(parents=True, exist_ok=True)
                tmp = path.with_suffix(".tmp")
                tmp.write_bytes(audio)
                tmp.replace(path)
            except Exception as exc:  # noqa: BLE001 -- the app falls back to on-device speech
                _LOG.warning("Polly failed for %s: %s", line.key, exc)
        out[line.key] = name if path.exists() else None
    return out
