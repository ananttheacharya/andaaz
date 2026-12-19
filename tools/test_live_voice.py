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
    monkeypatch.setattr(api, "recipe", lambda rid, servings=None: {"graph": GRAPH} if rid == "chai" else
                        (_ for _ in ()).throw(api.HTTPException(404, "no such capture")))
    return TestClient(api.app)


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
