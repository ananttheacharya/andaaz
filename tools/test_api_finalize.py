"""The API's finalize pass: when it runs, what it keeps, and that it never costs mom her recipe."""

from __future__ import annotations

import importlib
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

FIXTURES = Path(__file__).resolve().parents[1] / "services/agents/capture_orchestrator/tests/fixtures"


@pytest.fixture()
def api(tmp_path, monkeypatch):
    monkeypatch.delenv("ANDAAZ_API_MODE", raising=False)
    monkeypatch.setenv("ANDAAZ_API_DIR", str(tmp_path / "api"))
    monkeypatch.setenv("ANDAAZ_API_MOCK", "0")
    monkeypatch.setenv("ANDAAZ_API_NO_BEDROCK", "0")
    monkeypatch.setenv("ANDAAZ_NOVA_TEXT_ONLY", "1")
    import tools.api

    module = importlib.reload(tools.api)
    folder = module.DATA / "r1"
    folder.mkdir(parents=True)
    (folder / "capture.json").write_text(json.dumps({"capture_id": "r1", "status": "ready"}), "utf-8")
    (folder / "graph.json").write_text((FIXTURES / "paratha_rules_graph.json").read_text("utf-8"), "utf-8")
    (folder / "transcript.json").write_text((FIXTURES / "paratha_transcript.json").read_text("utf-8"), "utf-8")
    return module


@pytest.fixture()
def fake_nova(api, monkeypatch):
    """Stand in for the Nova call: finalize_recipe returns the graph with a new title and the provenance mark."""
    import andaaz_orchestrator.finalize as fin
    from andaaz_common.models import WitnessProvenance

    calls = []

    def fake(graph, segments, *, catalog, bedrock):
        calls.append({"segments": len(segments), "open": [q.id for q in graph.open_questions if q.status == "open"]})
        out = graph.model_copy(deep=True)
        out.meta.title = "Finalized"
        out.provenance.witnesses = [*out.provenance.witnesses, WitnessProvenance(name=fin.PROVENANCE_NAME)]
        return fin.FinalizeResult(out, "applied", model_id="fake")

    monkeypatch.setattr(fin, "finalize_recipe", fake)
    monkeypatch.setattr("andaaz_common.bedrock.BedrockClient", lambda *a, **k: object())
    return calls


def test_finalize_waits_for_the_last_answer_then_runs_once(api, fake_nova, monkeypatch):
    import andaaz_orchestrator.clarify as clarify

    # Rules only for the answers (no Bedrock in tests).
    real = clarify.apply_answers
    monkeypatch.setattr(clarify, "apply_answers", lambda g, a, **k: real(g, a, catalog=k["catalog"], offline=True))
    client = TestClient(api.app)
    first = client.post("/recipes/r1/answers", json={"answers": [{"question_id": "q_ajwain", "text": "half a teaspoon"}]})
    assert first.json()["graph"]["meta"]["title"] != "Finalized"
    assert fake_nova == [], "q_water is still open: no finalize yet"

    # Her words are kept on the question even when no rule turns them into an amount; it was the last one.
    last = client.post("/recipes/r1/answers", json={"answers": [{"question_id": "q_water", "text": "jitna aata maange"}]})
    assert last.status_code == 200
    q_water = next(q for q in last.json()["graph"]["open_questions"] if q["id"] == "q_water")
    assert q_water["status"] != "open" and q_water["answer"] == "jitna aata maange"
    assert fake_nova == [{"segments": 39, "open": []}]
    item = client.get("/recipes/r1").json()
    assert item["graph"]["meta"]["title"] == "Finalized"
    assert item["finalize"]["status"] == "applied"
    rules = json.loads((api.DATA / "r1" / "graph.rules.json").read_text("utf-8"))
    assert rules["meta"]["title"] != "Finalized", "the rule-built recipe is kept beside it"

    # Answering again does not re-run it; asking explicitly does, from the rule-built recipe.
    client.post("/recipes/r1/answers", json={"answers": [{"question_id": "q_water", "text": "aadha cup"}]})
    assert len(fake_nova) == 1
    assert client.post("/recipes/r1/finalize", params={"again": True}).json()["status"] == "finalizing"
    assert len(fake_nova) == 2


def test_a_failed_finalize_leaves_the_recipe_alone(api, monkeypatch):
    import andaaz_orchestrator.finalize as fin

    def boom(*a, **k):
        raise RuntimeError("Nova is down")

    monkeypatch.setattr(fin, "finalize_recipe", boom)
    monkeypatch.setattr("andaaz_common.bedrock.BedrockClient", lambda *a, **k: object())
    graph_path = api.DATA / "r1" / "graph.json"
    data = json.loads(graph_path.read_text("utf-8"))
    for q in data["open_questions"]:
        q.update(status="answered", answer=q.get("answer") or "ek chammach")
    graph_path.write_text(json.dumps(data), "utf-8")
    before = graph_path.read_text("utf-8")
    api._finalize_if_due("r1")
    assert graph_path.read_text("utf-8") == before
    assert api._record("r1")["finalize"]["status"] == "failed"
    assert not (api.DATA / "r1" / "graph.rules.json").exists()
    assert api._finalizing == set()


def test_a_recipe_that_changed_meanwhile_is_not_overwritten(api, fake_nova, monkeypatch):
    import andaaz_orchestrator.finalize as fin

    graph_path = api.DATA / "r1" / "graph.json"
    data = json.loads(graph_path.read_text("utf-8"))
    for q in data["open_questions"]:
        q.update(status="answered", answer=q.get("answer") or "ek chammach")
    graph_path.write_text(json.dumps(data), "utf-8")
    real = fin.finalize_recipe

    def slow(graph, segments, **kw):
        changed = json.loads(graph_path.read_text("utf-8"))
        changed["meta"]["title"] = "edited while Nova was thinking"
        graph_path.write_text(json.dumps(changed), "utf-8")
        return real(graph, segments, **kw)

    monkeypatch.setattr(fin, "finalize_recipe", slow)
    api._finalize_if_due("r1")
    assert json.loads(graph_path.read_text("utf-8"))["meta"]["title"] == "edited while Nova was thinking"
    assert api._record("r1")["finalize"]["status"] == "stale"


def test_no_bedrock_means_no_finalize(tmp_path, monkeypatch):
    monkeypatch.delenv("ANDAAZ_API_MODE", raising=False)
    monkeypatch.setenv("ANDAAZ_API_DIR", str(tmp_path / "api"))
    monkeypatch.setenv("ANDAAZ_API_MOCK", "0")
    monkeypatch.setenv("ANDAAZ_API_NO_BEDROCK", "1")
    import tools.api

    api = importlib.reload(tools.api)
    folder = api.DATA / "r2"
    folder.mkdir(parents=True)
    (folder / "capture.json").write_text(json.dumps({"capture_id": "r2", "status": "ready"}), "utf-8")
    (folder / "graph.json").write_text((FIXTURES / "paratha_rules_graph.json").read_text("utf-8"), "utf-8")
    client = TestClient(api.app)
    assert client.post("/recipes/r2/finalize").status_code == 409
    api._finalize_if_due("r2")
    assert "finalize" not in api._record("r2")
