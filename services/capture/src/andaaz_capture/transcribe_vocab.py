"""Amazon Transcribe custom vocabularies (hi-IN, en-IN) built from the catalog's ingredient and unit synonyms.

Romanized Hindi terms ("jeera", "chammach") go into the en-IN list, because Hinglish speech that the
multi-language job labels English is where they get misheard; Devanagari terms go into hi-IN.

    uv run python -m andaaz_capture.transcribe_vocab --out-dir /tmp/vocab        # write the lists, no AWS
    uv run python -m andaaz_capture.transcribe_vocab --create                     # create or update in AWS
Then set ANDAAZ_TRANSCRIBE_VOCABULARY=andaaz-cooking so W6 jobs use them.
"""

from __future__ import annotations

import argparse
import re
import time
import unicodedata
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import yaml

DEFAULT_PREFIX = "andaaz-cooking"
VOCAB_LANGUAGES = ("hi-IN", "en-IN")
MAX_BYTES = 50 * 1024  # Transcribe's limit on one vocabulary
MAX_PHRASE_CHARS = 256
_LATIN = re.compile(r"^[a-z]+(?:'[a-z]+)?$")
_DEVANAGARI_WORD = re.compile(r"^[\u0900-\u0963\u0966-\u097F]+$")  # no danda punctuation
_SPLIT = re.compile(r"[\s/,()\-]+")


def _seeds_dir() -> Path:
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "db" / "seeds" / "ingredients.yaml").is_file():
            return parent / "db" / "seeds"
    raise FileNotFoundError("db/seeds/ingredients.yaml not found above " + str(here))


def _terms(records: Iterable[dict[str, Any]]) -> Iterable[tuple[str, str]]:
    """(source language, term) for every synonym in the records."""
    for rec in records:
        for lang, terms in (rec.get("synonyms") or {}).items():
            for term in terms or []:
                yield str(lang), str(term)


def to_phrase(term: str, language: str) -> str | None:
    """Transcribe phrase for a term (words joined with hyphens), or None if it can't go in that language."""
    text = unicodedata.normalize("NFC", term).strip()
    if language == "en-IN":
        text = text.casefold().replace("’", "'")
    words = [w for w in _SPLIT.split(text) if w]
    if not words or any(ch.isdigit() for ch in text):
        return None
    pattern = _LATIN if language == "en-IN" else _DEVANAGARI_WORD
    if not all(pattern.match(w) for w in words):
        return None
    phrase = "-".join(words)
    if len(phrase) < 3 or len(phrase) > MAX_PHRASE_CHARS:
        return None
    return phrase


def build_phrases(language: str, seeds_dir: Path | None = None) -> list[str]:
    """Phrases for one language: Hindi/English ingredients first, then units, deduplicated, under 50 KB."""
    if language not in VOCAB_LANGUAGES:
        raise ValueError(f"no vocabulary for {language}; supported: {VOCAB_LANGUAGES}")
    seeds = seeds_dir or _seeds_dir()
    ingredients = yaml.safe_load((seeds / "ingredients.yaml").read_text(encoding="utf-8"))[
        "ingredients"
    ]
    units = yaml.safe_load((seeds / "units.yaml").read_text(encoding="utf-8"))["units"]
    wanted = {"hi"} if language == "hi-IN" else {"en", "hi"}
    phrases: list[str] = []
    seen: set[str] = set()
    size = 0
    for lang, term in [*_terms(ingredients), *_terms(units)]:
        if lang not in wanted:
            continue
        phrase = to_phrase(term, language)
        if phrase is None or phrase in seen:
            continue
        cost = len(phrase.encode("utf-8")) + 1
        if size + cost > MAX_BYTES:
            break
        seen.add(phrase)
        phrases.append(phrase)
        size += cost
    return phrases


def vocabulary_name(prefix: str, language: str) -> str:
    return f"{prefix}-{language}"


def upsert_vocabularies(
    client: Any, prefix: str = DEFAULT_PREFIX, *, wait_s: float = 600.0
) -> dict[str, str]:
    """Create or update each vocabulary and wait until it is READY. Returns name -> final state."""
    states: dict[str, str] = {}
    for language in VOCAB_LANGUAGES:
        name = vocabulary_name(prefix, language)
        args = {
            "VocabularyName": name,
            "LanguageCode": language,
            "Phrases": build_phrases(language),
        }
        try:
            client.create_vocabulary(**args)
        except client.exceptions.ConflictException:
            client.update_vocabulary(**args)
        states[name] = "PENDING"
    deadline = time.monotonic() + wait_s
    while any(s == "PENDING" for s in states.values()) and time.monotonic() < deadline:
        time.sleep(10)
        for name in states:
            states[name] = client.get_vocabulary(VocabularyName=name)["VocabularyState"]
    return states


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--out-dir", type=Path, help="write <language>.txt phrase lists here")
    parser.add_argument(
        "--create", action="store_true", help="create or update the vocabularies in AWS"
    )
    parser.add_argument("--prefix", default=DEFAULT_PREFIX)
    args = parser.parse_args(argv)
    for language in VOCAB_LANGUAGES:
        phrases = build_phrases(language)
        size = sum(len(p.encode("utf-8")) + 1 for p in phrases)
        print(
            f"{vocabulary_name(args.prefix, language)}: {len(phrases)} phrases, {size / 1024:.1f} KB"
        )
        if args.out_dir:
            args.out_dir.mkdir(parents=True, exist_ok=True)
            (args.out_dir / f"{language}.txt").write_text(
                "\n".join(phrases) + "\n", encoding="utf-8"
            )
    if args.create:
        import boto3

        for name, state in upsert_vocabularies(boto3.client("transcribe"), args.prefix).items():
            print(f"{name}: {state}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
