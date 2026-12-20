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


def test_sign_in_off_keeps_everything_open(api, monkeypatch):
    monkeypatch.setattr(api, "_user", lambda request: None)
    client = TestClient(api.app)
    assert {r["id"] for r in client.get("/recipes").json()} == {"mine", "theirs", "legacy"}
