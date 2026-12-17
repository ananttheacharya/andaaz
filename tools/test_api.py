"""End-to-end check of the mom API in mock mode: upload a clip, get a recipe, answer a question."""

from __future__ import annotations

import importlib
import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDAAZ_API_DIR", str(tmp_path / "api"))
    monkeypatch.setenv("ANDAAZ_API_MOCK", "1")
    import tools.api

    return TestClient(importlib.reload(tools.api).app)


def test_capture_to_recipe_to_answer(client, tmp_path):
    clip = tmp_path / "clip.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=d=6:s=320x240:r=15",
                    "-f", "lavfi", "-i", "sine=d=6", "-shortest", str(clip)], check=True)

    cid = client.post("/captures", json={"capture_id": "c1", "dish_hint": "masala chai", "servings": "3–4"}).json()["capture_id"]
    assert client.post(f"/captures/{cid}/start").status_code == 409  # no video yet
    assert client.post(f"/captures/{cid}/video", content=clip.read_bytes()).status_code == 200
    assert client.post(f"/captures/{cid}/final_photo", content=b"\xff\xd8jpeg").status_code == 200
    assert client.post(f"/captures/{cid}/start").json() == {"status": "processing"}

    [item] = client.get("/recipes").json()  # TestClient runs the background pipeline before returning
    assert item["status"] == "ready", item
    assert item["final_photo"] == f"/assets/{cid}/final.jpg"
    graph = item["graph"]
    assert graph["ingredients"] and graph["steps"]
    assert client.get(item["final_photo"]).content == b"\xff\xd8jpeg"

    open_qs = [q for q in graph.get("open_questions") or [] if q["status"] == "open"]
    if open_qs:
        after = client.post(f"/recipes/{cid}/answers",
                            json={"answers": [{"question_id": open_qs[0]["id"], "text": "do chhote chammach"}]}).json()
        q = next(q for q in after["graph"]["open_questions"] if q["id"] == open_qs[0]["id"])
        assert q["status"] != "open"


def test_rejects_path_tricks(client):
    assert client.get("/recipes/..%2F..").status_code in (400, 404)
    assert client.get("/assets/c1/capture.json").status_code == 404
