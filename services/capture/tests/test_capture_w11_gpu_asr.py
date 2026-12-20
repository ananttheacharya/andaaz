from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest
from andaaz_capture_helpers import fake_prep

from andaaz_capture.witnesses import ALL_WITNESSES
from andaaz_capture.witnesses import w11_gpu_asr as w11
from andaaz_capture.witnesses._context import WitnessContext
from andaaz_common import Settings


def _ctx(storage, **kw: Any) -> WitnessContext:  # type: ignore[no-untyped-def]
    return WitnessContext(settings=Settings(_env_file=None, **kw), storage=storage, languages=["hi-IN", "en-IN"])


def test_registered_as_a_speech_witness() -> None:
    from andaaz_orchestrator.timeline import ASR_WITNESSES, VISUAL_PREFIXES

    assert "w11_gpu_asr" in ALL_WITNESSES
    assert "w11_gpu_asr".startswith(ASR_WITNESSES) and not "w11_gpu_asr".startswith(VISUAL_PREFIXES)


def test_off_without_flag_or_url(tmp_path: Path, storage) -> None:  # type: ignore[no-untyped-def]
    assert w11.run(fake_prep(tmp_path), _ctx(storage)).status == "skipped"
    assert w11.run(fake_prep(tmp_path), _ctx(storage, enable_gpu_asr=True)).status == "skipped"


def test_posts_flac_and_uses_word_times(tmp_path: Path, storage, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    calls: list[dict[str, Any]] = []

    def post(url: str, **kw: Any) -> httpx.Response:
        calls.append({"url": url, **kw})
        body = {"text": "ek cup paani", "model": "Oriserve/Whisper-Hindi2Hinglish-Prime",
                "chunks": [{"text": " ek", "timestamp": [0.0, 0.3]}, {"text": " cup", "timestamp": [0.3, 0.6]},
                           {"text": " paani", "timestamp": [0.6, 1.0]}]}
        return httpx.Response(200, json=body)

    monkeypatch.setattr(httpx, "post", post)
    ctx = _ctx(storage, enable_gpu_asr=True, gpu_asr_url="https://abc.trycloudflare.com/")
    env = w11.run(fake_prep(tmp_path, duration=8.0), ctx)
    assert [(i.data["word"], i.t) for i in env.items] == [("ek", 0.0), ("cup", 0.3), ("paani", 0.6)]
    assert env.model_id == "Oriserve/Whisper-Hindi2Hinglish-Prime"
    assert calls[0]["url"] == "https://abc.trycloudflare.com/transcribe" and calls[0]["params"] is None
    assert calls[0]["headers"] == {"Content-Type": "audio/flac"}


def test_server_errors_fail_with_the_reason(tmp_path: Path, storage, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(httpx, "post", lambda url, **kw: httpx.Response(502, text="tunnel down"))
    ctx = _ctx(storage, enable_gpu_asr=True, gpu_asr_url="https://x")
    with pytest.raises(RuntimeError, match="GPU ASR 502: tunnel down"):
        w11.run(fake_prep(tmp_path, duration=8.0), ctx)
