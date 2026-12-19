from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from andaaz_capture import transcribe_vocab as tv


def test_to_phrase_rules() -> None:
    assert tv.to_phrase("Kala Namak", "en-IN") == "kala-namak"
    assert tv.to_phrase("bishop's weed", "en-IN") == "bishop's-weed"
    assert tv.to_phrase("काला नमक", "hi-IN") == "काला-नमक"
    assert tv.to_phrase("काला नमक", "en-IN") is None  # wrong script for the language
    assert tv.to_phrase("namak", "hi-IN") is None
    assert tv.to_phrase("1/2 cup", "en-IN") is None  # no digits
    assert tv.to_phrase("ml", "en-IN") is None  # too short
    assert tv.to_phrase("dal (split)", "en-IN") == "dal-split"


def test_build_phrases_from_catalog() -> None:
    en, hi = tv.build_phrases("en-IN"), tv.build_phrases("hi-IN")
    assert {"jeera", "haldi", "chammach", "katori", "namak"} <= set(en)
    assert {"जीरा", "हल्दी", "नमक"} <= set(hi)
    for phrases in (en, hi):
        assert len(phrases) == len(set(phrases))
        assert sum(len(p.encode("utf-8")) + 1 for p in phrases) <= tv.MAX_BYTES
    with pytest.raises(ValueError):
        tv.build_phrases("kn-IN")


def test_size_cap(tmp_path: Path) -> None:
    seeds = tmp_path / "seeds"
    seeds.mkdir()
    words = [
        f"term{chr(97 + i % 26)}{chr(97 + i // 26 % 26)}{chr(97 + i // 676 % 26)}"
        for i in range(9000)
    ]
    words = ["".join(c for c in w if not c.isdigit()) for w in words]
    (seeds / "ingredients.yaml").write_text(
        "ingredients:\n- id: x\n  synonyms:\n    en:\n" + "".join(f"    - {w}\n" for w in words),
        encoding="utf-8",
    )
    (seeds / "units.yaml").write_text("units: []\n", encoding="utf-8")
    phrases = tv.build_phrases("en-IN", seeds)
    assert 0 < len(phrases) < 9000
    assert sum(len(p) + 1 for p in phrases) <= tv.MAX_BYTES


def test_upsert_creates_then_updates_and_waits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tv.time, "sleep", lambda _: None)
    client = MagicMock()
    client.exceptions.ConflictException = type("ConflictException", (Exception,), {})
    client.create_vocabulary.side_effect = [None, client.exceptions.ConflictException()]
    client.get_vocabulary.return_value = {"VocabularyState": "READY"}
    states = tv.upsert_vocabularies(client, "voc")
    assert states == {"voc-hi-IN": "READY", "voc-en-IN": "READY"}
    assert client.update_vocabulary.call_args.kwargs["VocabularyName"] == "voc-en-IN"
    assert client.create_vocabulary.call_args_list[0].kwargs["LanguageCode"] == "hi-IN"
