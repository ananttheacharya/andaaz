from __future__ import annotations

import io
import json
from pathlib import Path
from unittest.mock import MagicMock

from andaaz_common import voice as v
from andaaz_common.config import REPO_ROOT
from andaaz_common.models import RecipeGraph


def _graph() -> RecipeGraph:
    from andaaz_catalog import CatalogStore
    from andaaz_common.config import Settings
    from andaaz_orchestrator.orchestrator import build_recipe_graph

    fx = json.loads((REPO_ROOT / "eval/fixtures/chai_hinglish.json").read_text(encoding="utf-8"))
    settings = Settings(_env_file=None, enable_astra=False, enable_jev=False, jev_api_key="")
    return build_recipe_graph(
        fx["witnesses"],
        catalog=CatalogStore(),
        settings=settings,
        dish_hint="masala chai",
        servings_hint=2,
        languages=fx["languages"],
        offline=True,
    )


def _fake_polly() -> MagicMock:
    client = MagicMock()
    client.synthesize_speech.side_effect = lambda **kw: {
        "AudioStream": io.BytesIO(b"ID3" + kw["Text"].encode())
    }
    return client


def test_speakable_text() -> None:
    assert (
        v.speakable("Add 1½ chammach (spoon) (~13.4 ml) tea leaves.")
        == "Add 1 and a half chammach spoon tea leaves."
    )
    assert (
        v.speakable("chhota chammach (chai wala) ya bada?") == "chhota chammach chai wala ya bada?"
    )
    assert v.speakable("Add ½ cup  milk, ~2 min") == "Add a half cup milk, about 2 min"
    assert v.speakable("x" * 5000) == "x" * v.MAX_CHARS


def test_language_follows_script() -> None:
    assert v.language_of("चाय पत्ती डालो") == "hi-IN"
    assert v.language_of("do chammach cheeni") == "en-IN"


def test_recipe_lines_cover_steps_and_open_questions() -> None:
    graph = _graph()
    lines = v.recipe_lines(graph)
    steps = [line for line in lines if line.kind == "step"]
    questions = [line for line in lines if line.kind == "question"]
    assert [line.ref for line in steps] == [s.id for s in graph.steps]
    assert {line.ref for line in questions} == {
        q.id for q in graph.open_questions if q.status == "open"
    }
    assert all("(" not in line.text and "~" not in line.text for line in lines)
    assert "chai wala" in questions[0].text
    assert questions and "chammach" in questions[0].text  # mom hears her own Hinglish version


def test_render_caches_and_falls_back(tmp_path: Path) -> None:
    lines = v.recipe_lines(_graph())
    assert set(v.render(lines, tmp_path, None).values()) == {None}  # voice off, nothing cached

    client = _fake_polly()
    names = v.render(lines, tmp_path, lambda: client)
    assert all(names.values()) and client.synthesize_speech.call_count == len(lines)
    kwargs = client.synthesize_speech.call_args.kwargs
    assert (
        kwargs["VoiceId"] == "Kajal"
        and kwargs["Engine"] == "neural"
        and kwargs["LanguageCode"] == "en-IN"
    )
    assert (tmp_path / names[lines[0].key]).read_bytes().startswith(b"ID3")

    assert v.render(lines, tmp_path, lambda: client) == names  # cached: no new calls
    assert client.synthesize_speech.call_count == len(lines)
    assert v.render(lines, tmp_path, None) == names  # cached audio is served even with voice off

    broken = MagicMock()
    broken.synthesize_speech.side_effect = RuntimeError("AccessDenied")
    new = v.Line("step:x", "step", "x", "naya line", "en-IN")
    assert v.render([new], tmp_path, lambda: broken) == {"step:x": None}
    assert not list(tmp_path.glob("*.tmp"))


def test_audio_names() -> None:
    line = v.Line("step:a", "step", "a", "hello", "en-IN")
    name = v.audio_name(line)
    assert v.is_audio_name(name) and name != v.audio_name(line, "Aditi")
    assert not v.is_audio_name("../capture.json") and not v.is_audio_name("x.mp3")
