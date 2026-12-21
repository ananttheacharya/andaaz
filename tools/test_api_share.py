"""Recipe privacy (docs/share-links.md step 1): owners see and change their own recipes, others don't."""

from __future__ import annotations

import importlib
import json

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDAAZ_API_DIR", str(tmp_path / "api"))
    monkeypatch.setenv("ANDAAZ_API_MODE", "offline")
    import tools.api

    module = importlib.reload(tools.api)
    # Stand-in for Cognito: the caller's sub comes from a test header.
    monkeypatch.setattr(module, "_user", lambda request: request.headers.get("x-test-user"))
    for cid, owner in (("mine", "alice"), ("theirs", "bob"), ("legacy", None)):
        folder = module.DATA / cid
        folder.mkdir(parents=True)
        record = {"capture_id": cid, "status": "ready", "dish_hint": cid}
        if owner:
            record["created_by"] = owner
        (folder / "capture.json").write_text(json.dumps(record), "utf-8")
    return module


def as_(user):
    return {"x-test-user": user}


def test_owner_sees_own_recipes_and_not_others(api):
    client = TestClient(api.app)
    ids = {r["id"] for r in client.get("/recipes", headers=as_("alice")).json()}
    assert ids == {"mine", "legacy"}, "bob's recipe is private; old recipes without an owner stay visible"
    assert client.get("/recipes/mine", headers=as_("alice")).status_code == 200
    assert client.get("/recipes/theirs", headers=as_("alice")).status_code == 404, "404, so ids aren't confirmed"
    assert client.get("/recipes/theirs/voice", headers=as_("alice")).status_code == 404


def test_only_the_owner_can_change_a_recipe(api):
    client = TestClient(api.app)
    for method, path, kw in (("post", "/recipes/theirs/answers", {"json": {"answers": []}}),
                             ("post", "/recipes/theirs/finalize", {}),
                             ("post", "/captures/theirs/start", {}),
                             ("post", "/captures/theirs/video", {"content": b"x"}),
                             ("post", "/captures/theirs/page", {"content": b"x"}),
                             ("post", "/captures/theirs/final_photo", {"content": b"x"})):
        assert getattr(client, method)(path, headers=as_("alice"), **kw).status_code == 404, path
    # someone it's shared with can see it but still can't change it
    record = json.loads((api.DATA / "theirs" / "capture.json").read_text("utf-8"))
    record["shared_with"] = ["alice"]
    (api.DATA / "theirs" / "capture.json").write_text(json.dumps(record), "utf-8")
    assert client.get("/recipes/theirs", headers=as_("alice")).status_code == 200
    assert client.post("/recipes/theirs/answers", headers=as_("alice"), json={"answers": []}).status_code == 403
    assert client.post("/captures/theirs/video", headers=as_("alice"), content=b"x").status_code == 403


def test_legacy_recipe_is_visible_but_not_changeable(api):
    client = TestClient(api.app)
    assert client.get("/recipes/legacy", headers=as_("alice")).status_code == 200
    assert client.post("/recipes/legacy/answers", headers=as_("alice"), json={"answers": []}).status_code == 403


def test_sample_recipe_is_visible_to_everyone_but_only_owner_changes_it(api):
    record = json.loads((api.DATA / "theirs" / "capture.json").read_text("utf-8"))
    (api.DATA / "theirs" / "capture.json").write_text(json.dumps({**record, "sample": True}), "utf-8")
    client = TestClient(api.app)
    listed = {r["id"]: r["role"] for r in client.get("/recipes", headers=as_("carol")).json()}
    assert listed == {"theirs": "shared", "legacy": "shared"}
    assert client.get("/recipes/theirs", headers=as_("carol")).status_code == 200
    assert client.post("/recipes/theirs/answers", headers=as_("carol"), json={"answers": []}).status_code == 403
    assert client.post("/recipes/theirs/share", headers=as_("carol")).status_code == 403


def test_sign_in_off_keeps_everything_open(api, monkeypatch):
    monkeypatch.setattr(api, "_user", lambda request: None)
    client = TestClient(api.app)
    assert {r["id"] for r in client.get("/recipes").json()} == {"mine", "theirs", "legacy"}


# ───────────────────────────── step 2: links ─────────────────────────────


def test_share_link_is_made_once_and_reused(api):
    client = TestClient(api.app)
    first = client.post("/recipes/mine/share", headers=as_("alice")).json()
    again = client.post("/recipes/mine/share", headers=as_("alice")).json()
    assert first == again and first["url"].endswith("/r/" + first["token"]) and len(first["token"]) >= 40
    assert client.post("/recipes/theirs/share", headers=as_("alice")).status_code == 404
    assert client.post("/recipes/legacy/share", headers=as_("alice")).status_code == 403


def test_accept_adds_you_once_and_owner_is_unchanged(api):
    client = TestClient(api.app)
    token = client.post("/recipes/mine/share", headers=as_("alice")).json()["token"]
    for _ in range(2):
        assert client.post(f"/shares/{token}/accept", headers=as_("carol")).json()["id"] == "mine"
    client.post(f"/shares/{token}/accept", headers=as_("alice"))
    record = json.loads((api.DATA / "mine" / "capture.json").read_text("utf-8"))
    assert record["shared_with"] == ["carol"]
    roles = {r["id"]: r["role"] for r in client.get("/recipes", headers=as_("carol")).json()}
    assert roles["mine"] == "shared" and roles["legacy"] == "shared"
    assert {r["id"]: r["role"] for r in client.get("/recipes", headers=as_("alice")).json()}["mine"] == "owner"
    assert "mine" in {r["id"] for r in client.get("/recipes", headers=as_("carol")).json()}
    assert client.get("/recipes/mine/voice", headers=as_("carol")).status_code != 404
    assert client.post("/recipes/mine/answers", headers=as_("carol"), json={"answers": []}).status_code == 403


def test_turned_off_and_unknown_links(api):
    client = TestClient(api.app)
    token = client.post("/recipes/mine/share", headers=as_("alice")).json()["token"]
    client.post(f"/shares/{token}/accept", headers=as_("carol"))
    assert client.delete("/recipes/mine/share", headers=as_("alice")).json() == {"status": "off"}
    assert client.delete("/recipes/mine/share", headers=as_("alice")).status_code == 200, "idempotent"
    assert client.post(f"/shares/{token}/accept", headers=as_("dave")).status_code == 410
    assert client.post("/shares/nope/accept", headers=as_("dave")).status_code == 404
    assert "mine" in {r["id"] for r in client.get("/recipes", headers=as_("carol")).json()}, "carol keeps it"
    new = client.post("/recipes/mine/share", headers=as_("alice")).json()["token"]
    assert new != token


def test_remove_member_by_owner_or_self(api):
    client = TestClient(api.app)
    token = client.post("/recipes/mine/share", headers=as_("alice")).json()["token"]
    for who in ("carol", "dave"):
        client.post(f"/shares/{token}/accept", headers=as_(who))
    assert client.delete("/recipes/mine/shared_with/dave", headers=as_("carol")).status_code == 403
    client.delete("/recipes/mine/shared_with/carol", headers=as_("alice"))
    client.delete("/recipes/mine/shared_with/dave", headers=as_("dave"))
    assert client.get("/recipes/mine", headers=as_("carol")).status_code == 404
    assert client.get("/recipes/mine", headers=as_("dave")).status_code == 404


def test_many_accepts_at_once(api):
    import threading
    from types import SimpleNamespace

    token = TestClient(api.app).post("/recipes/mine/share", headers=as_("alice")).json()["token"]
    threads = [threading.Thread(target=api.accept_share, args=(token, SimpleNamespace(headers=as_(f"u{i}"))))
               for i in range(20)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    record = json.loads((api.DATA / "mine" / "capture.json").read_text("utf-8"))
    assert sorted(record["shared_with"]) == sorted(f"u{i}" for i in range(20))


def test_links_survive_a_restart(api):
    client = TestClient(api.app)
    token = client.post("/recipes/mine/share", headers=as_("alice")).json()["token"]
    client.post("/recipes/theirs/share", headers=as_("bob"))
    client.delete("/recipes/theirs/share", headers=as_("bob"))
    api._shares = None  # what a restart does
    assert client.post(f"/shares/{token}/accept", headers=as_("carol")).status_code == 200
    old = json.loads((api.DATA / "theirs" / "capture.json").read_text("utf-8"))["revoked_tokens"][0]
    assert client.post(f"/shares/{old}/accept", headers=as_("carol")).status_code == 410


def test_recipe_still_processing_cannot_be_shared(api):
    record = json.loads((api.DATA / "mine" / "capture.json").read_text("utf-8"))
    record["status"] = "processing"
    (api.DATA / "mine" / "capture.json").write_text(json.dumps(record), "utf-8")
    assert TestClient(api.app).post("/recipes/mine/share", headers=as_("alice")).status_code == 409


# ───────────────────────────── step 3: the page behind the link ─────────────────────────────


def test_shared_page_without_sign_in(api):
    import shutil
    from pathlib import Path

    fixture = Path(__file__).resolve().parents[1] / "services/agents/capture_orchestrator/tests/fixtures"
    shutil.copy(fixture / "paratha_rules_graph.json", api.DATA / "mine" / "graph.json")
    client = TestClient(api.app)
    token = client.post("/recipes/mine/share", headers=as_("alice")).json()["token"]
    page = client.get(f"/r/{token}")  # no user header: the page needs no account
    assert page.status_code == 200 and page.headers["cache-control"] == "no-store"
    assert "tawa paratha" in page.text and "Open in Andaaz" in page.text and "package=app.andaaz" in page.text
    assert "<li>" in page.text and "alice" not in page.text, "no owner details on the page"
    assert client.get("/r/not-a-token").status_code == 404
    client.delete("/recipes/mine/share", headers=as_("alice"))
    gone = client.get(f"/r/{token}")
    assert gone.status_code == 410 and "turned off" in gone.text


def test_shared_page_for_a_recipe_still_being_written(api):
    client = TestClient(api.app)
    token = client.post("/recipes/mine/share", headers=as_("alice")).json()["token"]
    record = json.loads((api.DATA / "mine" / "capture.json").read_text("utf-8"))
    record["status"] = "processing"
    (api.DATA / "mine" / "capture.json").write_text(json.dumps(record), "utf-8")
    page = client.get(f"/r/{token}")
    assert page.status_code == 200 and "Still being written" in page.text


def test_accept_is_not_open_like_the_page():
    from tools.auth import OPEN_PREFIXES

    assert "/r/" in OPEN_PREFIXES and not "/shares/x/accept".startswith(OPEN_PREFIXES)


@pytest.mark.parametrize("status", ["uploading", "failed", "ready"])
@pytest.mark.parametrize("cid", ["theirs", "legacy"])
def test_post_captures_cannot_take_over_someone_elses_id(api, cid, status):
    path = api.DATA / cid / "capture.json"
    path.write_text(json.dumps({**json.loads(path.read_text("utf-8")), "status": status}), "utf-8")
    before = path.read_text("utf-8")
    client = TestClient(api.app)
    r = client.post("/captures", headers=as_("alice"), json={"capture_id": cid, "dish_hint": "hijack"})
    assert r.status_code == 404 and r.json() == {"detail": "no such capture"}, "same answer whatever the status"
    assert path.read_text("utf-8") == before


def test_owner_can_retry_their_own_capture(api):
    path = api.DATA / "mine" / "capture.json"
    path.write_text(json.dumps({**json.loads(path.read_text("utf-8")), "status": "failed"}), "utf-8")
    client = TestClient(api.app)
    assert client.post("/captures", headers=as_("alice"), json={"capture_id": "mine", "dish_hint": "chai"}).status_code == 200
    record = json.loads(path.read_text("utf-8"))
    assert record["status"] == "uploading" and record["dish_hint"] == "chai" and record["created_by"] == "alice"
    assert client.post("/captures", headers=as_("bob"), json={"capture_id": "fresh"}).status_code == 200
    assert json.loads((api.DATA / "fresh" / "capture.json").read_text("utf-8"))["created_by"] == "bob"


@pytest.mark.parametrize("junk", ["{not json", "[]", "\xff\xfe"])
def test_one_corrupt_record_breaks_nothing_else(api, junk):
    record = json.loads((api.DATA / "theirs" / "capture.json").read_text("utf-8"))
    record["share"] = {"token": "tok-theirs"}
    (api.DATA / "theirs" / "capture.json").write_text(json.dumps(record), "utf-8")
    for name in ("aaa-broken", "zzz-broken"):  # before and after the good ones, whatever the folder order
        (api.DATA / name).mkdir()
        (api.DATA / name / "capture.json").write_bytes(junk.encode("latin-1"))
    api._shares = None
    client = TestClient(api.app)
    r = client.get("/recipes", headers=as_("alice"))
    assert r.status_code == 200 and {x["id"] for x in r.json()} == {"mine", "legacy"}
    assert client.post("/shares/tok-theirs/accept", headers=as_("alice")).status_code == 200


def test_a_failed_run_keeps_what_changed_while_it_ran(api, monkeypatch):
    import andaaz_orchestrator.pipeline as pipeline

    record = json.loads((api.DATA / "mine" / "capture.json").read_text("utf-8"))
    (api.DATA / "mine" / "capture.json").write_text(json.dumps({**record, "status": "processing", "source_url": "x"}))

    def boom(source, **kw):  # someone was added while the pipeline ran, then it failed
        r = api._record("mine")
        api._save("mine", {**r, "shared_with": ["bob"], "share": {"token": "t1"}})
        raise RuntimeError("model down")

    monkeypatch.setattr(pipeline, "run_capture_pipeline", boom)
    monkeypatch.setattr(api, "_is_video_link", lambda url: True)
    monkeypatch.setattr(api, "_check_public", lambda url: None)
    monkeypatch.setattr(api, "_on_video_host", lambda url: True)
    api._run("mine")
    after = api._record("mine")
    assert after["status"] == "failed" and "model down" in after["error"]
    assert after["shared_with"] == ["bob"] and after["share"] == {"token": "t1"} and after["created_by"] == "alice"
