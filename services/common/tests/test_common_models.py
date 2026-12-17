from __future__ import annotations

import copy
import json
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from andaaz_common import (
    Edge,
    FusedTranscript,
    FusedWord,
    JevDecision,
    Prep,
    RecipeGraph,
    Source,
    WitnessEnvelope,
    WitnessItem,
    WitnessUsage,
    WordToken,
    load_recipe_graph_schema,
    validate_recipe_graph,
)
from andaaz_common.models import Evidence


def test_schema_loads_and_is_valid_draft_2020_12() -> None:
    schema = load_recipe_graph_schema()
    Draft202012Validator.check_schema(schema)
    assert schema["properties"]["schema_version"]["const"] == "1.0"


def test_chai_example_round_trips_and_stays_schema_valid(
    chai_example: dict[str, Any], chai_graph: RecipeGraph
) -> None:
    assert validate_recipe_graph(chai_example) == []
    dumped = chai_graph.model_dump(mode="json", by_alias=True, exclude_none=True)
    assert validate_recipe_graph(dumped) == []
    assert validate_recipe_graph(chai_graph) == []
    assert [e["from"] for e in dumped["edges"]] == ["s1", "s2", "s3", "s4"]
    assert dumped["meta"]["servings_base"] == 2
    again = RecipeGraph.model_validate(dumped)
    assert again.model_dump(mode="json", by_alias=True, exclude_none=True) == dumped
    assert chai_graph.to_json_dict() == dumped


def test_edge_alias_and_populate_by_name() -> None:
    by_alias = Edge.model_validate({"from": "a", "to": "b", "kind": "sequence"})
    by_name = Edge(from_="a", to="b", kind="sequence")
    assert by_alias == by_name
    assert by_alias.model_dump(by_alias=True) == {"from": "a", "to": "b", "kind": "sequence"}
    assert "from_" in by_alias.model_dump()


def test_extra_fields_are_forbidden(chai_example: dict[str, Any]) -> None:
    bad = copy.deepcopy(chai_example)
    bad["ingredients"][0]["surprise"] = 1
    with pytest.raises(ValidationError):
        RecipeGraph.model_validate(bad)
    with pytest.raises(ValidationError):
        Source.model_validate({"type": "web", "bogus": True})


def test_new_optional_v1_fields_validate_and_round_trip(chai_example: dict[str, Any]) -> None:
    doc = copy.deepcopy(chai_example)
    doc["meta"]["source"]["modality"] = "audio_only"
    doc["ingredients"][4]["prep"] = {
        "cut": "crushed",
        "size_range_mm": [3, 8],
        "coarseness": "coarse",
        "nyquist_limited": True,
        "notes": None,
    }
    doc["ingredients"][0]["evidence"][0]["detail"] = {"ml": 240, "sigma_ml": 20}
    assert validate_recipe_graph(doc) == []
    graph = RecipeGraph.model_validate(doc)
    assert graph.meta.source is not None and graph.meta.source.modality == "audio_only"
    out = graph.to_json_dict()
    assert out["ingredients"][4]["prep"]["size_range_mm"] == [3, 8]
    assert out["ingredients"][4]["prep"]["nyquist_limited"] is True
    assert out["ingredients"][0]["evidence"][0]["detail"] == {"ml": 240, "sigma_ml": 20}
    assert validate_recipe_graph(out) == []


def test_enum_and_pattern_constraints(chai_example: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        Prep(coarseness="chunky")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        Evidence(witness="w", confidence=1.5)
    bad = copy.deepcopy(chai_example)
    bad["ingredients"][0]["quantity"]["method"] = "telepathy"
    with pytest.raises(ValidationError):
        RecipeGraph.model_validate(bad)
    bad = copy.deepcopy(chai_example)
    bad["ingredients"][0]["id"] = "Not A Key"
    with pytest.raises(ValidationError):
        RecipeGraph.model_validate(bad)
    bad = copy.deepcopy(chai_example)
    bad["steps"] = []
    with pytest.raises(ValidationError):
        RecipeGraph.model_validate(bad)


def test_validate_recipe_graph_reports_errors(chai_example: dict[str, Any]) -> None:
    bad = copy.deepcopy(chai_example)
    bad["meta"]["servings_base"] = 0
    bad["ingredients"][0]["quantity"]["method"] = "magic"
    del bad["edges"]
    errors = validate_recipe_graph(bad)
    assert len(errors) >= 3
    assert any("servings_base" in e for e in errors)
    assert any("method" in e for e in errors)
    assert any("edges" in e for e in errors)


def test_recipe_graph_survives_json_serialisation(chai_graph: RecipeGraph) -> None:
    text = json.dumps(chai_graph.to_json_dict(), ensure_ascii=False)
    assert validate_recipe_graph(json.loads(text)) == []


def test_witness_models_defaults() -> None:
    envelope = WitnessEnvelope(witness="w4_saaras", capture_id="c1")
    assert envelope.witness_version == "1"
    assert envelope.status == "done"
    assert envelope.usage == WitnessUsage()
    assert envelope.created_at.endswith("Z")
    assert WitnessEnvelope(witness="a", capture_id="c").usage is not envelope.usage
    item = WitnessItem(t=1.0, kind="segment")
    assert item.data == {} and item.t_end is None
    envelope.items.append(item)
    assert WitnessEnvelope(witness="a", capture_id="c").items == []
    with pytest.raises(ValidationError):
        WitnessEnvelope(witness="a", capture_id="c", status="weird")  # type: ignore[arg-type]


def test_asr_and_decision_models() -> None:
    token = WordToken(word="dedh", start=0.0, end=0.4)
    assert token.confidence == 0.8 and token.speaker is None
    word = FusedWord(word="dedh", start=0.0, end=0.4, confidence=0.9, witnesses=["a", "b"])
    transcript = FusedTranscript(text="dedh", words=[word], conflicts=[])
    assert transcript.language_mix == "unknown" and word.conflict is False
    decision = JevDecision(
        point="J1", answers={"tier": "nova_lite"}, confidences={"tier": 0.9},
        min_confidence=0.9, provider="static_rule", latency_ms=3,
    )  # fmt: skip
    assert decision.raw == {}
    with pytest.raises(ValidationError):
        JevDecision(
            point="J1", answers={}, confidences={}, min_confidence=0.0,
            provider="gpt", latency_ms=1,
        )  # type: ignore[arg-type]  # fmt: skip
