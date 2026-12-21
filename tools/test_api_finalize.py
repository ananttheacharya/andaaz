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

    def fake(graph, segments, *, catalog, bedrock, written=False):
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

    # A correction after finalize goes into the rule-built recipe and Nova rebuilds from it; so does asking again.
    client.post("/recipes/r1/answers", json={"answers": [{"question_id": "q_water", "text": "aadha cup"}]})
    assert len(fake_nova) == 2
    rules = json.loads((api.DATA / "r1" / "graph.rules.json").read_text("utf-8"))
    assert next(q for q in rules["open_questions"] if q["id"] == "q_water")["answer"] == "aadha cup"
    item = client.get("/recipes/r1").json()["graph"]
    assert item["meta"]["title"] == "Finalized"
    assert next(q for q in item["open_questions"] if q["id"] == "q_water")["answer"] == "aadha cup"
    assert client.post("/recipes/r1/finalize", params={"again": True}).json()["status"] == "finalizing"
    assert len(fake_nova) == 3
    item = client.get("/recipes/r1").json()["graph"]
    assert next(q for q in item["open_questions"] if q["id"] == "q_water")["answer"] == "aadha cup", "again keeps it"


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


PAGE = """<html><head><title>Taco Bake | Site</title>
<script type="application/ld+json">{"@context": "https://schema.org", "@type": "Recipe", "name": "Taco Bake",
"recipeIngredient": ["1 pound ground beef", "1 cup salsa", "2 cups shredded cheese"],
"recipeInstructions": [{"@type": "HowToStep", "text": "Brown the beef in a skillet."},
{"@type": "HowToStep", "text": "Stir in the salsa and top with cheese."},
{"@type": "HowToStep", "text": "Bake at 350 degrees F for 20 minutes."}]}</script></head>
<body>Taco Bake</body></html>"""


def test_a_page_from_the_phone_is_read_instead_of_fetched(tmp_path, monkeypatch):
    """Sites that refuse servers (403) still open on her phone: the app sends the page it showed."""
    monkeypatch.setenv("ANDAAZ_API_DIR", str(tmp_path / "api"))
    monkeypatch.setenv("ANDAAZ_API_MODE", "offline")
    import tools.api

    api = importlib.reload(tools.api)

    def no_fetch(url):
        raise AssertionError("the server must not fetch a page the phone already sent")

    monkeypatch.setattr(api, "_fetch_page", no_fetch)
    client = TestClient(api.app)
    url = "https://www.example-recipes.com/recipe/1/taco-bake/"
    cid = client.post("/captures", json={"capture_id": "web1", "source_url": url}).json()["capture_id"]
    assert client.post(f"/captures/{cid}/page", content=b"").status_code == 400
    assert client.post(f"/captures/{cid}/page", content=PAGE.encode()).json() == {"status": "ok"}
    assert client.post(f"/captures/{cid}/start").json() == {"status": "processing"}
    item = client.get(f"/recipes/{cid}").json()
    assert item["status"] == "ready", item
    names = " ".join(i["name"].lower() for i in item["graph"]["ingredients"])
    assert "salsa" in names and "cheese" in names, "built from the page the phone sent"
    assert (api.DATA / cid / "transcript.json").exists()
    assert all(q["status"] != "open" for q in item["graph"].get("open_questions") or []), "no questions about a website"


def test_a_page_is_enough_to_start_and_big_pages_are_refused(api, monkeypatch):
    client = TestClient(api.app)
    cid = client.post("/captures", json={"capture_id": "web2"}).json()["capture_id"]
    monkeypatch.setattr(api, "MAX_PAGE_BYTES", 10)
    assert client.post(f"/captures/{cid}/page", content=b"x" * 11).status_code == 413
    assert not (api.DATA / cid / "page.html").exists()
    assert client.post(f"/captures/{cid}/start").status_code == 409


def test_finalize_is_told_a_page_is_written_text(api, fake_nova, monkeypatch):
    import andaaz_orchestrator.finalize as fin

    seen = {}
    real = fin.finalize_recipe

    def spy(graph, segments, **kw):
        seen.update(kw)
        return real(graph, segments, **kw)

    monkeypatch.setattr(fin, "finalize_recipe", spy)
    folder = api.DATA / "r1"
    record = json.loads((folder / "capture.json").read_text("utf-8"))
    record["source_url"] = "https://www.example-recipes.com/recipe/1/"
    (folder / "capture.json").write_text(json.dumps(record), "utf-8")
    # The rules' open questions don't hold a page import: nobody can answer them about a website.
    api._finalize_if_due("r1")
    assert seen["written"] is True
    assert fake_nova == [{"segments": 39, "open": []}]


def test_the_page_gives_the_dish_name_and_servings(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDAAZ_API_DIR", str(tmp_path / "api"))
    monkeypatch.setenv("ANDAAZ_API_MODE", "offline")
    import tools.api

    api = importlib.reload(tools.api)
    page = PAGE.replace('"name": "Taco Bake",', '"name": "Taco Bake", "recipeYield": ["8", "8 servings"],')
    client = TestClient(api.app)
    cid = client.post("/captures", json={"capture_id": "web3", "source_url": "https://e.com/r/1"}).json()["capture_id"]
    client.post(f"/captures/{cid}/page", content=page.encode())
    client.post(f"/captures/{cid}/start")
    item = client.get(f"/recipes/{cid}").json()
    assert item["status"] == "ready" and item["dish_hint"] == "Taco Bake"
    assert item["graph"]["meta"]["servings_base"] == 8


def test_recipe_yield_forms():
    import tools.api as api

    ld = '<script type="application/ld+json">{"@type": "Recipe", "recipeYield": %s}</script>'
    assert api._recipe_yield(ld % '"4 servings"') == "4 servings"
    assert api._recipe_yield(ld % '["Serves many", "6"]') == "6"
    assert api._recipe_yield(ld % "null") is None
    assert api._recipe_yield("<html>no data</html>") is None


def test_an_answer_during_finalize_runs_it_again_with_that_answer(api, monkeypatch):
    import andaaz_orchestrator.clarify as clarify
    import andaaz_orchestrator.finalize as fin
    from andaaz_common.models import WitnessProvenance

    real = clarify.apply_answers
    monkeypatch.setattr(clarify, "apply_answers", lambda g, a, **k: real(g, a, catalog=k["catalog"], offline=True))
    monkeypatch.setattr("andaaz_common.bedrock.BedrockClient", lambda *a, **k: object())
    client = TestClient(api.app)
    seen = []

    def fake(graph, segments, *, catalog, bedrock, written=False):
        seen.append(next(q.answer for q in graph.open_questions if q.id == "q_ajwain"))
        if len(seen) == 1:  # she corrects an answer while Nova is still writing the first version
            client.post("/recipes/r1/answers", json={"answers": [{"question_id": "q_ajwain", "text": "ek chammach"}]})
        out = graph.model_copy(deep=True)
        out.meta.title = "Finalized"
        out.provenance.witnesses = [*out.provenance.witnesses, WitnessProvenance(name=fin.PROVENANCE_NAME)]
        return fin.FinalizeResult(out, "applied", model_id="fake")

    monkeypatch.setattr(fin, "finalize_recipe", fake)
    client.post("/recipes/r1/answers", json={"answers": [{"question_id": "q_ajwain", "text": "half a teaspoon"},
                                                        {"question_id": "q_water", "text": "aadha cup"}]})
    assert seen == ["half a teaspoon", "ek chammach"], "the first run went stale and ran again with her correction"
    item = client.get("/recipes/r1").json()
    assert item["finalize"]["status"] == "applied" and item["graph"]["meta"]["title"] == "Finalized"
    assert next(q for q in item["graph"]["open_questions"] if q["id"] == "q_ajwain")["answer"] == "ek chammach"
