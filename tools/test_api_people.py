"""Profiles, finding family among the phone's contacts, sharing straight to a person, account deletion."""

from __future__ import annotations

import importlib
import json

import pytest
from fastapi.testclient import TestClient

JPEG = b"\xff\xd8\xff\xe0" + b"0" * 200


@pytest.fixture()
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDAAZ_API_DIR", str(tmp_path / "api"))
    monkeypatch.setenv("ANDAAZ_API_MODE", "offline")
    import tools.api

    module = importlib.reload(tools.api)
    # Stand-in for Cognito: the caller's sub and email come from test headers.
    monkeypatch.setattr(module, "_user", lambda request: request.headers.get("x-test-user"))
    monkeypatch.setattr(module, "_claims", lambda request: {
        "sub": request.headers.get("x-test-user"), "email": request.headers.get("x-test-email"), "email_verified": "true"})
    for cid, owner, status in (("dal", "alice", "ready"), ("chai", "bob", "ready"), ("wip", "alice", "processing")):
        folder = module.DATA / cid
        folder.mkdir(parents=True)
        (folder / "capture.json").write_text(json.dumps(
            {"capture_id": cid, "status": status, "dish_hint": cid, "created_by": owner}), "utf-8")
    return module


def as_(user, email=None):
    return {"x-test-user": user, "x-test-email": email or f"{user}@example.com"}


def test_me_makes_a_profile_from_the_token_and_saves_edits(api):
    client = TestClient(api.app)
    me = client.get("/me", headers=as_("alice", "Alice.K@Example.com")).json()["user"]
    assert me["name"] == "Alice.K" and me["email"] == "Alice.K@Example.com" and me["photo_url"] is None
    me = client.put("/me", headers=as_("alice"), json={"name": "  Alice   Kapoor ", "phone": "+91 98765-43210"}).json()["user"]
    assert me["name"] == "Alice Kapoor" and me["phone"] == "+919876543210"
    assert client.put("/me", headers=as_("alice"), json={"name": "   "}).status_code == 422
    assert client.put("/me", headers=as_("alice"), json={"phone": "12"}).status_code == 422
    assert client.put("/me", headers=as_("alice"), json={"phone": ""}).json()["user"]["phone"] == ""


def test_photo_upload_is_checked_served_and_replaced(api):
    client = TestClient(api.app)
    assert client.put("/me/photo", headers=as_("alice"), content=b"not a picture at all").status_code == 415
    first = client.put("/me/photo", headers=as_("alice"), content=JPEG).json()["user"]["photo_url"]
    assert first.startswith("/avatars/")
    assert client.get(first).content == JPEG, "photos load without sign-in, by their unguessable name"
    second = client.put("/me/photo", headers=as_("alice"), content=JPEG).json()["user"]["photo_url"]
    assert second != first and client.get(first).status_code == 404, "the old photo is gone"
    assert client.put("/me/photo", headers=as_("alice"), content=b"\xff\xd8\xff" + b"0" * 4_000_001).status_code == 413
    assert client.delete("/me/photo", headers=as_("alice")).json()["user"]["photo_url"] is None
    assert client.get(second).status_code == 404
    assert client.get("/avatars/..%2F..%2Fdal%2Fcapture.json").status_code == 404


def test_contacts_match_by_hashed_email_or_phone_never_self_or_hidden(api):
    client = TestClient(api.app)
    client.put("/me", headers=as_("bob"), json={"name": "Bob", "phone": "098765 43210"})
    client.get("/me", headers=as_("carol"))
    client.put("/me", headers=as_("dave"), json={"discoverable": False})
    hashes = [api.contact_hash("phone", "+91 98765 43210"), api.contact_hash("email", "CAROL@example.com"),
              api.contact_hash("email", "dave@example.com"), api.contact_hash("email", "alice@example.com"), "junk"]
    client.get("/me", headers=as_("alice"))
    found = {p["id"]: p for p in client.post("/people/match", headers=as_("alice"), json={"hashes": hashes}).json()["people"]}
    assert set(found) == {"bob", "carol"}, "dave hid himself; alice doesn't find herself"
    assert found["bob"]["matched"] == [hashes[0]] and found["bob"]["name"] == "Bob"
    assert "email" not in found["carol"] and "phone" not in found["bob"], "never reveals contact details"
    assert client.post("/people/match", headers=as_("alice"), json={"hashes": ["0" * 64] * 5001}).status_code == 413


def test_share_straight_to_a_person_shows_in_their_list_with_the_owner(api):
    client = TestClient(api.app)
    client.put("/me", headers=as_("alice"), json={"name": "Alice"})
    client.get("/me", headers=as_("bob"))
    assert client.post("/recipes/dal/shared_with", headers=as_("bob"), json={"people": ["bob"]}).status_code == 404
    assert client.post("/recipes/wip/shared_with", headers=as_("alice"), json={"people": ["bob"]}).status_code == 409
    assert client.post("/recipes/dal/shared_with", headers=as_("alice"), json={"people": ["nobody"]}).status_code == 404
    people = client.post("/recipes/dal/shared_with", headers=as_("alice"), json={"people": ["bob", "bob"]}).json()["people"]
    assert [p["id"] for p in people] == ["bob"]
    listed = {r["id"]: r for r in client.get("/recipes", headers=as_("bob")).json()}
    assert listed["dal"]["role"] == "shared" and listed["dal"]["owner"]["name"] == "Alice"
    assert listed["chai"]["role"] == "owner" and listed["chai"]["shared_count"] == 0
    assert client.get("/recipes/dal/people", headers=as_("alice")).json()["people"][0]["id"] == "bob"
    assert client.get("/recipes/dal/people", headers=as_("bob")).status_code == 403


def test_delete_account_removes_profile_photo_recipes_and_memberships(api):
    client = TestClient(api.app)
    client.get("/me", headers=as_("bob"))
    client.put("/me/photo", headers=as_("alice"), content=JPEG)
    client.post("/recipes/dal/shared_with", headers=as_("alice"), json={"people": ["bob"]})
    chai = json.loads((api.DATA / "chai" / "capture.json").read_text("utf-8"))
    (api.DATA / "chai" / "capture.json").write_text(json.dumps({**chai, "shared_with": ["alice"]}), "utf-8")
    assert client.delete("/me", headers=as_("alice")).json() == {"status": "deleted", "recipes_removed": 2}
    assert not (api.DATA / "dal").exists() and not (api.DATA / "wip").exists()
    assert json.loads((api.DATA / "chai" / "capture.json").read_text("utf-8"))["shared_with"] == []
    assert not list((api.PEOPLE / "avatars").iterdir()) and not (api.PEOPLE / "alice.json").exists()
    assert [r["id"] for r in client.get("/recipes", headers=as_("bob")).json()] == ["chai"]


def test_people_folder_is_never_a_capture(api):
    client = TestClient(api.app)
    client.get("/me", headers=as_("alice"))
    assert client.get("/recipes/_people", headers=as_("alice")).status_code == 400
    assert all(not r["id"].startswith("_") for r in client.get("/recipes", headers=as_("alice")).json())


def test_uploads_stop_at_their_cap(api, monkeypatch):
    monkeypatch.setattr(api, "MAX_PHOTO_BYTES", 10)
    client = TestClient(api.app)
    client.post("/captures", headers=as_("alice"), json={"capture_id": "new"})
    assert client.post("/captures/new/final_photo", headers=as_("alice"), content=b"x" * 11).status_code == 413
    assert not list((api.DATA / "new").glob("final*")), "nothing half-written is left behind"
    assert client.post("/captures/new/final_photo", headers=as_("alice"), content=b"x" * 10).status_code == 200


def test_shared_page_has_a_link_preview(api):
    client = TestClient(api.app)
    graph = {"meta": {"title": "Moong dal", "servings_base": 2}, "ingredients": [], "steps": []}
    (api.DATA / "dal" / "graph.json").write_text(json.dumps(graph), "utf-8")
    (api.DATA / "dal" / "final.jpg").write_bytes(JPEG)
    token = client.post("/recipes/dal/share", headers=as_("alice")).json()["token"]
    page = client.get(f"/r/{token}").text
    assert '<meta property="og:title" content="Moong dal">' in page
    assert 'og:image" content="http://testserver/assets/dal/final.jpg"' in page
