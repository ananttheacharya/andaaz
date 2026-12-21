"""Source links never point the server inward: every hop of every link is checked before anything fetches it."""

from __future__ import annotations

import importlib
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient


def _resolve(host, port, *a, **k):  # IP literals resolve to themselves, names to a public address
    ip = host if host[0].isdigit() or ":" in host else "93.184.216.34"
    return [(0, 0, 0, "", (ip, 0))]


class _Resp:
    def __init__(self, status, location=None, body=b""):
        self.status_code, self.headers, self.body = status, {"location": location} if location else {}, body
        self.is_redirect = location is not None

    def raise_for_status(self):
        pass

    def iter_bytes(self):
        yield self.body


@pytest.fixture()
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDAAZ_API_DIR", str(tmp_path / "api"))
    monkeypatch.setenv("ANDAAZ_API_MOCK", "1")
    import andaaz_orchestrator.pipeline as pipeline
    import tools.api

    api = importlib.reload(tools.api)
    monkeypatch.setattr(api.socket, "getaddrinfo", _resolve)
    api.fetched, api.piped = [], []
    replies = {"http://cdn.example/a.mp4": _Resp(200, body=b"MP4"),
               "http://cdn.example/hop.mp4": _Resp(302, location="http://10.0.0.5/inner.mp4")}

    @contextmanager
    def stream(method, url, **kw):
        api.fetched.append(url)
        yield replies[url]

    monkeypatch.setattr(api.httpx, "stream", stream)
    monkeypatch.setattr(pipeline, "run_capture_pipeline", lambda source, **kw: api.piped.append(source) or 1 / 0)
    return api


@pytest.mark.parametrize("url", [
    "http://127.0.0.1:8000/a.mp4",
    "http://169.254.169.254/latest/meta-data.mp4",
    "http://[::1]/a.mp4",
    "http://[::ffff:127.0.0.1]/a.mp4",
    "http://user:pw@cdn.example/a.mp4",
])
def test_inward_mp4_links_never_reach_ytdlp(api, url):
    client = TestClient(api.app)
    cid = client.post("/captures", json={"capture_id": "s1", "source_url": url}).json()["capture_id"]
    client.post(f"/captures/{cid}/start")
    assert api._record(cid)["status"] == "failed"
    assert api.piped == [] and api.fetched == []


def test_public_mp4_redirecting_inward_is_refused(api):
    client = TestClient(api.app)
    client.post("/captures", json={"capture_id": "s2", "source_url": "http://cdn.example/hop.mp4"})
    client.post("/captures/s2/start")
    assert api._record("s2")["status"] == "failed" and "non-public" in api._record("s2")["error"]
    assert api.fetched == ["http://cdn.example/hop.mp4"] and api.piped == []


def test_public_mp4_is_downloaded_here_and_ytdlp_gets_a_file(api):
    client = TestClient(api.app)
    client.post("/captures", json={"capture_id": "s3", "source_url": "http://cdn.example/a.mp4"})
    client.post("/captures/s3/start")
    assert [str(p) for p in api.piped] == [str(api._dir("s3") / "video.mp4")]
    assert (api._dir("s3") / "video.mp4").read_bytes() == b"MP4"


def test_video_download_has_a_size_cap(api, tmp_path):
    with pytest.raises(ValueError, match="too large"):
        api._fetch_video("http://cdn.example/a.mp4", tmp_path / "v.mp4", limit=2)
    assert not (tmp_path / "v.mp4").exists() and not (tmp_path / "v.part").exists()
