from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml
from andaaz_capture_helpers import ffprobe_json, make_video

from andaaz_capture import (
    persist_recipe_bundle,
    preprocess_input,
    render_mermaid_dag,
    render_recipe_markdown,
)
from andaaz_common import REPO_ROOT, Prep, RecipeGraph, validate_recipe_graph

EXAMPLE = REPO_ROOT / "schemas" / "examples" / "recipe_graph.chai.example.json"


@pytest.fixture
def graph() -> RecipeGraph:
    return RecipeGraph.model_validate(json.loads(EXAMPLE.read_text(encoding="utf-8")))


def test_bundle_files_are_valid_and_equivalent(tmp_path: Path, graph: RecipeGraph) -> None:
    paths = persist_recipe_bundle(graph, tmp_path / "out")
    assert set(paths) == {"graph.json", "graph.yaml", "graph.mmd", "recipe.md"}
    assert all(p.is_file() and p.stat().st_size > 0 for p in paths.values())

    document = json.loads(paths["graph.json"].read_text(encoding="utf-8"))
    assert document == graph.model_dump(mode="json", by_alias=True, exclude_none=True)
    assert validate_recipe_graph(document) == []
    assert "from" in document["edges"][0] and "from_" not in document["edges"][0]  # alias applied
    assert "null" not in paths["graph.json"].read_text(encoding="utf-8")  # exclude_none
    assert "मम्मी" in paths["graph.json"].read_text(encoding="utf-8")  # unicode kept readable

    assert yaml.safe_load(paths["graph.yaml"].read_text(encoding="utf-8")) == document
    assert RecipeGraph.model_validate(document) == graph


def test_mermaid_dag_is_clean_and_labels_edge_kinds(graph: RecipeGraph) -> None:
    mermaid = render_mermaid_dag(graph)
    lines = mermaid.splitlines()
    assert lines[0] == "flowchart TD"
    assert '    s1["1. Crush the spices"]' in lines
    assert "    s1 --> s2" in lines and "    s4 --> s5" in lines
    assert "<" not in mermaid and "</" not in mermaid and "<br" not in mermaid
    assert "classDef cook" in mermaid and "class s2,s3,s4 cook;" in mermaid

    mutated = graph.model_copy(deep=True)
    mutated.steps[1].title = 'Boil "hard" <b>now</b>'
    mutated.steps[2].id = "end"
    mutated.edges[1].to = "end"
    mutated.edges[2].from_ = "end"
    mutated.edges[0].kind = "parallel_ok"
    mutated.edges[3].kind = "waits_for"
    out = render_mermaid_dag(mutated)
    assert 's2["2. Boil #quot;hard#quot; now"]' in out
    assert "n_end[" in out and "    end[" not in out and "--> end" not in out
    assert "s1 -. parallel_ok .-> s2" in out
    assert "s4 == waits_for ==> s5" in out


def test_recipe_card_content(graph: RecipeGraph) -> None:
    md = render_recipe_markdown(graph)
    assert md.startswith("# Mom's Masala Chai\n")
    assert "*मम्मी की मसाला चाय*" in md
    assert "Serves 2" in md and "7 min" in md and "hi-IN, en-IN" in md
    assert "🟢 High confidence (88%)" in md and "verified by author" in md
    assert "| Ingredient | Amount | Metric | Range | Said as | Prep | Method |" in md
    assert "“ek cup paani”" in md and "`speech` 85%" in md and "`geometry` 80%" in md
    assert "247 g · 240 ml" in md and "200–260 ml" in md
    assert "## Equipment" in md and "Small saucepan (patila)" in md and "1000 ml" in md
    assert "### 2. Boil water with spices" in md and "⏱ 0:50–1:50" in md and "🔥 high heat" in md
    assert "> “Paani ko achhe se ubaal aane do, tab adrak daalna.”" in md
    assert "**Done when:** rolling boil; boiling; about 1 min 30 s" in md
    assert "💡 Lower the flame" in md
    assert "## Open questions" in md and "- [x] At 0:35 you crushed ginger" in md and "*ek inch*" in md
    assert "### Provenance" in md and "`w4_saaras`" in md and "cost $1.42" in md
    assert "<" not in md.replace("<br>", "")  # no stray HTML


def test_recipe_card_flags_nyquist_limited_prep_and_low_confidence(graph: RecipeGraph) -> None:
    g = graph.model_copy(deep=True)
    g.meta.confidence = 0.42
    g.ingredients[3].prep = Prep(
        cut="fine", size_mm=0.6, coarseness="fine", nyquist_limited=True, notes="rava | semolina"
    )
    md = render_recipe_markdown(g)
    assert "🔴 Low confidence (42%)" in md
    assert "Piece size too fine to measure" in md and "Sugar" in md
    assert "0.6 mm" in md and "rava \\| semolina" in md  # pipes escaped inside the table


def test_assets_are_extracted_when_prep_is_given(tmp_path: Path, graph: RecipeGraph) -> None:
    clip = make_video(tmp_path / "chai.mp4", width=320, height=180, duration=8.0, fps=10)
    prep = preprocess_input(clip, tmp_path / "w", stabilize=False)
    g = graph.model_copy(deep=True)
    for i, step in enumerate(g.steps):
        step.t.start, step.t.end = i * 1.5, i * 1.5 + 1.4  # type: ignore[union-attr]
    paths = persist_recipe_bundle(g, tmp_path / "out", prep=prep)

    for step in g.steps:
        frame_start = paths[f"assets/frames/{step.id}_start.jpg"]
        frame_done = paths[f"assets/frames/{step.id}_done.jpg"]
        voice = paths[f"assets/clips/{step.id}.m4a"]
        assert frame_start.is_file() and frame_done.is_file() and voice.is_file()
        assert frame_start.parent == tmp_path / "out" / "assets" / "frames"
        assert ffprobe_json(voice)["streams"][0]["codec_name"] == "aac"
    # the graph itself is not rewritten by asset extraction
    assert json.loads(paths["graph.json"].read_text(encoding="utf-8")) == g.model_dump(mode="json", by_alias=True, exclude_none=True)


def test_assets_can_be_disabled_and_audio_only_skips_frames(tmp_path: Path, graph: RecipeGraph) -> None:
    from andaaz_capture_helpers import write_speechlike_wav

    clip = make_video(tmp_path / "chai.mp4", duration=4.0)
    prep = preprocess_input(clip, tmp_path / "w", stabilize=False)
    assert set(persist_recipe_bundle(graph, tmp_path / "a", prep=prep, extract_assets=False)) == {
        "graph.json", "graph.yaml", "graph.mmd", "recipe.md",
    }  # fmt: skip

    wav = tmp_path / "note.wav"
    write_speechlike_wav(wav, [(6.0, True)])
    audio_prep = preprocess_input(wav, tmp_path / "w2")
    g = graph.model_copy(deep=True)
    for i, step in enumerate(g.steps):
        step.t.start, step.t.end = i * 1.0, i * 1.0 + 0.9  # type: ignore[union-attr]
    paths = persist_recipe_bundle(g, tmp_path / "b", prep=audio_prep)
    assert not any(k.startswith("assets/frames") for k in paths)
    assert all(paths[f"assets/clips/{s.id}.m4a"].is_file() for s in g.steps)
