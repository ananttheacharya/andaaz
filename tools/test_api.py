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
    assert any("sample data" in w for w in item["warnings"]), "a mock recipe must say it is not this video's"
    assert item["final_photo"] == f"/assets/{cid}/final.jpg"
    graph = item["graph"]
    assert graph["ingredients"] and graph["steps"]
    assert client.get(item["final_photo"]).content == b"\xff\xd8jpeg"
    assert item["video"] == f"/assets/{cid}/video.mp4"

    # Classic mode: the learner's servings go through the autoscaler.
    base = graph["meta"]["servings_base"]
    scaled = client.get(f"/recipes/{cid}", params={"servings": base * 2}).json()["graph"]
    assert scaled["meta"]["servings_base"] == base * 2
    # Step text follows the scaled amounts, not mom's original ones.
    for b, a in zip(graph["steps"], scaled["steps"], strict=True):
        if any(i["amount_fraction"] > 0 for i in b.get("inputs") or []) and "Add " in b["instruction"]:
            changed = [i for i in graph["ingredients"] if not i["quantity"].get("to_taste")
                       and any(x["ref"] == i["id"] for x in b["inputs"])]
            if changed:
                assert a["instruction"] != b["instruction"], (b["instruction"], a["instruction"])
    assert client.get(f"/recipes/{cid}", params={"servings": 0}).status_code == 422

    open_qs = [q for q in graph.get("open_questions") or [] if q["status"] == "open"]
    if open_qs:
        after = client.post(f"/recipes/{cid}/answers",
                            json={"answers": [{"question_id": open_qs[0]["id"], "text": "do chhote chammach"}]}).json()
        q = next(q for q in after["graph"]["open_questions"] if q["id"] == open_qs[0]["id"])
        assert q["status"] != "open"


def test_rejects_path_tricks(client):
    assert client.get("/recipes/..%2F..").status_code in (400, 404)
    assert client.get("/assets/c1/capture.json").status_code == 404


CHAI_PAGE = """<html><head><title>Masala Chai | Some Blog</title>
<script type="application/ld+json">{"@context": "https://schema.org", "@graph": [{"@type": "WebPage"},
 {"@type": "Recipe", "name": "Masala Chai", "recipeIngredient": ["1 cup water", "1 cup milk", "2 teaspoons sugar",
  "2 teaspoons tea leaves", "1 inch ginger"],
  "recipeInstructions": [{"@type": "HowToStep", "text": "Boil water with crushed ginger."},
   {"@type": "HowToStep", "text": "Add tea leaves and sugar, then milk, and boil twice."}]}]}</script>
</head><body>Lots of blog text</body></html>"""


def test_recipe_website_link(client, monkeypatch):
    import tools.api

    monkeypatch.setattr(tools.api, "_fetch_page", lambda url: CHAI_PAGE)
    cid = client.post("/captures", json={"capture_id": "w1", "source_url": "https://example.com/chai"}).json()["capture_id"]
    assert client.post(f"/captures/{cid}/start").json() == {"status": "processing"}
    item = client.get(f"/recipes/{cid}").json()
    assert item["status"] == "ready", item
    refs = {i.get("catalog_ref") for i in item["graph"]["ingredients"]}
    assert {"milk", "sugar"} <= refs, refs


def test_link_rules():
    import tools.api as api

    assert api._is_video_link("https://youtu.be/abc") and api._is_video_link("https://www.youtube.com/watch?v=x")
    assert not api._is_video_link("https://www.indianhealthyrecipes.com/masala-chai/")
    with pytest.raises(ValueError):
        api._fetch_page("http://127.0.0.1:8000/recipes")  # never fetch inward
    assert api._recipe_text("<title>T</title><p>2 cups rice</p>") == ("T", " T 2 cups rice ")


def test_rejects_non_http_links(client):
    assert client.post("/captures", json={"source_url": "file:///etc/passwd"}).status_code == 400


def test_silent_video_then_mom_tells_the_recipe(client, tmp_path, monkeypatch):
    """Offline, a video with no speech gives one question; her spoken answer becomes the recipe."""
    from tools import api

    monkeypatch.setattr(api, "MODE", "offline")
    monkeypatch.setattr(api, "MOCK", False)
    clip = tmp_path / "silent.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=d=4:s=320x240:r=15",
                    "-f", "lavfi", "-i", "anullsrc=d=4", "-shortest", str(clip)], check=True)
    cid = client.post("/captures", json={"capture_id": "silent1", "dish_hint": "masala chai", "servings": "2"}).json()["capture_id"]
    client.post(f"/captures/{cid}/video", content=clip.read_bytes())
    client.post(f"/captures/{cid}/start")
    first = client.get(f"/recipes/{cid}").json()
    assert first["status"] == "ready" and not first["graph"]["ingredients"]
    assert any("no speech or video witness" in w for w in first["warnings"])
    [q] = first["graph"]["open_questions"]
    told = ("ek cup paani ubaalo. usme do chammach chai patti daalo. phir ek cup doodh daalo. "
            "do chammach cheeni daalo aur ubaal aane do.")
    after = client.post(f"/recipes/{cid}/answers", json={"answers": [{"question_id": q["id"], "text": told}]}).json()
    refs = {i["catalog_ref"] for i in after["graph"]["ingredients"]}
    assert {"water", "tea_leaves", "milk", "sugar"} <= refs, refs
    assert after["video"] == f"/assets/{cid}/video.mp4"  # her video stays with the recipe
