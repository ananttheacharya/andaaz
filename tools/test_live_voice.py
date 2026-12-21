"""The /live/voice WebSocket and the Companion, driven by the offline mock engine."""

from __future__ import annotations

import json
import struct

import pytest
from fastapi.testclient import TestClient

from tools import api
from tools.live_voice import (
    Companion,
    MockSession,
    NovaSonicSession,
    VoiceUnavailable,
    system_prompt,
)

GRAPH = {
    "meta": {"title": "Masala chai", "servings_base": 2},
    "ingredients": [{"id": "milk", "name": "Milk", "quantity": {"value": 0.5, "unit": "cup", "ml": 120},
                     "said_as": "half a cup of whole milk"}],
    "steps": [{"index": 0, "instruction": "Boil the water."}, {"index": 1, "instruction": "Add the milk."},
              {"index": 2, "instruction": "Strain."}],
}


class Unavailable(MockSession):
    async def start(self, cfg):  # noqa: ANN001
        raise VoiceUnavailable("no access")


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "VOICE_FACTORIES", {"nova": Unavailable, "gemini": MockSession, "mock": MockSession})
    # Recipes as stored: chai is alice's and shared with bob; secret is carol's own. Sign-in off unless a test sets AUTH.
    records = {"chai": {"created_by": "alice", "shared_with": ["bob"]}, "secret": {"created_by": "carol"}}

    def record(rid):
        if rid not in records:
            raise api.HTTPException(404, "no such capture")
        return records[rid]

    monkeypatch.setattr(api, "_record", record)
    monkeypatch.setattr(api, "_recipe_view", lambda rid, servings=None: {"graph": GRAPH})
    monkeypatch.setattr(api, "AUTH", None)
    return TestClient(api.app)


class FakeVerifier:
    """Stands in for Cognito: "token-<sub>" is valid for that sub, anything else is refused."""

    def verify(self, token: str) -> dict:
        if not token.startswith("token-"):
            raise ValueError("bad signature")
        return {"sub": token[len("token-"):]}


def _start(client, recipe_id: str, token: str | None = None) -> dict:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    with client.websocket_connect("/live/voice", headers=headers) as ws:
        ws.send_json({"type": "start", "recipe_id": recipe_id})
        return ws.receive_json()


def test_sign_in_is_checked_before_the_companion_starts(client, monkeypatch):
    monkeypatch.setattr(api, "AUTH", FakeVerifier())
    started = []
    monkeypatch.setattr(api, "VOICE_FACTORIES", {"nova": Unavailable, "gemini": MockSession,
                                                 "mock": lambda *a, **k: started.append(1) or MockSession(*a, **k)})
    with client.websocket_connect("/live/voice") as ws:  # no token
        assert ws.receive_json() == {"type": "error", "code": "unauthorized", "message": "sign in first"}
    with client.websocket_connect("/live/voice", headers={"Authorization": "Bearer forged"}) as ws:
        assert ws.receive_json()["code"] == "unauthorized"
    assert started == []
    assert _start(client, "chai", "token-alice")["type"] == "ready"  # owner
    assert _start(client, "chai", "token-bob")["type"] == "ready"  # shared with bob
    # someone else's private recipe and a missing one look the same: no hint the id exists
    assert _start(client, "secret", "token-alice") == {"type": "error", "code": "no_recipe", "message": "no such recipe"}
    assert _start(client, "nope", "token-alice") == {"type": "error", "code": "no_recipe", "message": "no such recipe"}


def test_http_recipe_route_and_voice_share_one_check(monkeypatch):
    monkeypatch.setattr(api, "_record", lambda rid: {"created_by": "carol"})
    monkeypatch.setattr(api, "_recipe_view", lambda rid, servings=None: {"graph": GRAPH, "servings": servings})
    assert api._recipe_for("carol", "x", 4.0)["servings"] == 4.0
    assert api._recipe_for(None, "x")["graph"] == GRAPH  # sign-in off: open, as in local dev
    with pytest.raises(api.HTTPException) as err:
        api._recipe_for("alice", "x")
    assert err.value.status_code == 404


def _loud(seconds: float) -> bytes:
    n = int(16000 * seconds)
    return struct.pack(f"<{n}h", *([4000, -4000] * (n // 2)))


def _until(ws, kind: str, contains: str = "", limit: int = 20) -> dict:
    for _ in range(limit):
        msg = ws.receive()
        if msg.get("text"):
            data = json.loads(msg["text"])
            if data["type"] == kind and contains in data.get("text", ""):
                return data
    raise AssertionError(f"no {kind} {contains!r}")


def test_falls_back_and_drives_steps_and_timers(client):
    with client.websocket_connect("/live/voice") as ws:
        ws.send_json({"type": "start", "recipe_id": "chai", "lang": "hi-IN", "engine": "nova"})
        ready = ws.receive_json()
        assert ready["type"] == "ready" and ready["engine"] == "mock" and ready["fallbacks"][0].startswith("nova")
        ws.send_json({"type": "text", "text": "ho gaya, next"})
        assert _until(ws, "step_update")["index"] == 1
        ws.send_json({"type": "text", "text": "set a timer"})
        timer = _until(ws, "timer")
        assert timer["seconds"] == 120
        ws.send_json({"type": "narrate", "text": "Step 2. Add the milk."})
        said = _until(ws, "transcript", "Add the milk")
        assert said["role"] == "assistant"  # the narration instruction itself never shows as the cook's words
        ws.send_bytes(_loud(1.1))
        _until(ws, "transcript", "heard")
        assert len(ws.receive_bytes()) > 0  # 24 kHz speech comes back as binary frames
        ws.send_json({"type": "stop"})


def test_errors_are_messages_not_crashes(client, monkeypatch):
    with client.websocket_connect("/live/voice") as ws:
        ws.send_json({"type": "start", "recipe_id": "nope"})
        assert ws.receive_json()["code"] == "no_recipe"
    with client.websocket_connect("/live/voice") as ws:
        ws.send_json({"hello": 1})
        assert ws.receive_json()["code"] == "bad_start"
    monkeypatch.setattr(api, "VOICE_FACTORIES", {"nova": Unavailable, "gemini": Unavailable})
    with client.websocket_connect("/live/voice") as ws:
        ws.send_json({"type": "start", "recipe_id": "chai"})
        err = ws.receive_json()
        assert err["code"] == "voice_unavailable" and "nova" in err["message"] and "gemini" in err["message"]


def test_languages_nova_cannot_speak_go_to_gemini_first():
    assert Companion(GRAPH, lang="ta-IN", engine="nova").order[0] == "gemini"
    assert Companion(GRAPH, lang="hi-IN", engine="nova").order[0] == "nova"


def test_tools_clamp_and_prompt_is_grounded():
    c = Companion(GRAPH, step=2)
    msg, result = c.on_tool("next_step", {})
    assert msg == {"type": "step_update", "index": 2} and result["say"] == "Strain."  # can't run past the end
    msg, _ = c.on_tool("set_timer", {"seconds": 10**9})
    assert msg["seconds"] == 4 * 3600
    prompt = system_prompt(GRAPH, 1, "hi-IN", "arjun")
    assert "half a cup of whole milk" in prompt and "step 2 of 3: Add the milk." in prompt
    assert "masculine" in prompt and "feminine" in system_prompt(GRAPH, 1, "hi-IN", "kiara")


def test_nova_refuses_the_forbidden_profile():
    with pytest.raises(VoiceUnavailable):
        NovaSonicSession(profile="lear-deploy")._client()


def test_nova_sonic_off_goes_straight_to_gemini(monkeypatch):
    import tools.live_voice as lv

    monkeypatch.setattr(lv, "NOVA_SONIC_OFF", True)
    companion = lv.Companion({"steps": []}, engine="nova", factories={"nova": object, "gemini": object})
    assert companion.order == ["gemini"], "no 8 s wait on a Nova that can't answer in this region"
    monkeypatch.setattr(lv, "NOVA_SONIC_OFF", False)
    assert lv.Companion({"steps": []}, engine="nova", factories={"nova": object, "gemini": object}).order == ["nova", "gemini"]
