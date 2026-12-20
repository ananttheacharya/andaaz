from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest
from andaaz_capture_helpers import fake_prep

from andaaz_capture.witnesses import w4_saaras as w4
from andaaz_capture.witnesses._context import WitnessContext
from andaaz_common import Settings


def _ctx(storage, **kw: Any) -> WitnessContext:  # type: ignore[no-untyped-def]
    settings = Settings(_env_file=None, enable_saaras=True, saaras_backend="api", sarvam_api_key="k", **kw)
    return WitnessContext(settings=settings, storage=storage, languages=["hi-IN", "en-IN"])


def test_api_backend_posts_each_chunk_with_the_key(tmp_path: Path, storage, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    calls: list[dict[str, Any]] = []

    def post(url: str, **kw: Any) -> httpx.Response:
        calls.append({"url": url, **kw})
        index = int(kw["files"]["file"][1].decode().rsplit("-", 1)[-1])
        words = [["ek", "cup"], ["paani", "daalo"]][index]
        body = {"transcript": " ".join(words), "timestamps": {"words": words, "start_time_seconds": [0.1, 0.6], "end_time_seconds": [0.5, 1.0]}}
        return httpx.Response(200, json=body)

    monkeypatch.setattr(httpx, "post", post)
    env = w4.run(fake_prep(tmp_path, duration=40.0, chunks=2), _ctx(storage))
    assert env.status == "done"
    assert [(i.data["word"], i.t) for i in env.items] == [("ek", 0.1), ("cup", 0.6), ("paani", 20.1), ("daalo", 20.6)]
    assert {c["url"] for c in calls} == {"https://api.sarvam.ai/speech-to-text"}
    assert calls[0]["headers"] == {"api-subscription-key": "k"}
    assert calls[0]["data"] == {"model": "saaras:v3", "mode": "codemix", "with_timestamps": "true", "language_code": "unknown"}
    assert env.input["endpoint"] == "https://api.sarvam.ai/speech-to-text"


def test_api_errors_fail_the_witness_with_the_reason(tmp_path: Path, storage, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(httpx, "post", lambda url, **kw: httpx.Response(403, text="invalid api key"))
    with pytest.raises(RuntimeError, match="Sarvam API 403: invalid api key"):
        w4.run(fake_prep(tmp_path, duration=8.0), _ctx(storage))


def test_phrase_timestamps_are_split_into_words() -> None:
    from andaaz_capture.preprocess import AudioChunk

    chunk = AudioChunk(index=1, path=Path("c.flac"), start_s=30.0, end_s=40.0, size_bytes=1)
    body = {"transcript": "1 कप पानी डालो", "timestamps": {"words": ["1 कप पानी डालो"], "start_time_seconds": [0.0], "end_time_seconds": [4.0]}}
    items = w4.parse_response(body, chunk)
    assert [i.data["word"] for i in items] == ["1", "कप", "पानी", "डालो"]
    assert items[0].t == pytest.approx(30.0) and items[-1].t_end == pytest.approx(34.0)
