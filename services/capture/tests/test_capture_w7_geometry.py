from __future__ import annotations

import io
import json
from pathlib import Path
from unittest.mock import MagicMock

import httpx
import pytest
from andaaz_capture_helpers import fake_prep

from andaaz_capture import preprocess_input
from andaaz_capture.witnesses import w7_geometry as w7
from andaaz_capture.witnesses._context import WitnessContext
from andaaz_common import Settings, WitnessEnvelope, WitnessItem
from andaaz_metrology.schemas import GeometryRequest

RESPONSE = {
    "backend": "gpu_sam_da3",
    "scale": {"mm_per_px": 0.42, "sigma_mm_per_px": 0.06, "confidence": 0.72, "anchors_used": [{"name": "steel_katori_rim", "mm_per_px": 0.42, "sigma_mm_per_px": 0.05}]},
    "container": {"utensil_class": "katori", "diameter_cm": 10.1, "height_cm": 4.4, "capacity_ml": 152.0, "fill_fraction": 0.5, "fill_ml": 72.0, "sigma_ml": 14.0, "confidence": 0.75},
    "hand_volume": {"mutthi_ml": 52.0, "sigma_ml": 11.0, "palm_width_mm": 82.0, "confidence": 0.7},
    "grain": {"mode": "nyquist_limited", "p50_mm": 0.65, "nyquist_min_mm": 1.05, "nyquist_limited": True, "sharpness_laplacian": 180.0, "coarseness": "fine", "confidence": 0.25, "notes": "too fine"},
    "pour": {"ml": 18.0, "sigma_ml": 7.0, "duration_s": 2.4, "method": "stream_integration", "confidence": 0.45},
    "color": {"lab": [62.1, 11.8, 27.4], "white_balance_gains": [1.02, 1.0, 0.96], "specular_fraction": 0.04},
    "warnings": [],
}  # fmt: skip


def _upstream() -> dict[str, WitnessEnvelope]:
    return {
        "w3_nova_video": WitnessEnvelope(
            witness="w3_nova_video",
            capture_id="c_fake",
            items=[
                WitnessItem(t=1.0, kind="ingredient_add", data={"ingredient": "milk", "container": "steel katori", "form": "liquid"}, confidence=0.9),
                WitnessItem(t=1.8, kind="prep", data={"ingredient": "ginger", "action": "crush"}, confidence=0.7),  # within 2 s of the add
                WitnessItem(t=3.5, kind="state_change", data={"what": "milk", "cue": "rises"}, confidence=0.6),
                WitnessItem(t=4.0, kind="segment", data={"summary": "ignored"}),
            ],
        ),
        "w1_pegasus_segments": WitnessEnvelope(
            witness="w1_pegasus_segments",
            capture_id="c_fake",
            items=[WitnessItem(t=5.9, kind="ingredient_visual", data={"ingredient": "sugar"}, confidence=0.5)],
        ),
        "w6_transcribe": WitnessEnvelope(witness="w6_transcribe", capture_id="c_fake", status="skipped"),
    }  # fmt: skip


def _scene_prep(tmp_path: Path, scene_clip: Path):  # type: ignore[no-untyped-def]
    return preprocess_input(scene_clip, tmp_path / "w", stabilize=False, frame_sample_fps=2.0)


def test_collect_probes_dedups_and_adds_colour_phases() -> None:
    probes = w7.collect_probes(_upstream(), duration_s=6.0)
    kinds = [(p.t, p.kind) for p in probes if p.phase is None]
    assert kinds == [(1.0, "ingredient_add"), (3.5, "state_change"), (5.9, "ingredient_visual")]  # prep@1.8 merged into the add
    phases = {p.phase: p.t for p in probes if p.phase}
    assert phases == {"start": 0.6, "mid": 3.0, "done": 5.4}
    assert probes[0].is_pour and not probes[2].is_pour


def test_collect_probes_caps_at_max_and_prefers_ingredient_adds() -> None:
    items = [WitnessItem(t=float(i * 3), kind="state_change", data={"what": "x"}) for i in range(30)]
    items += [WitnessItem(t=float(i * 3 + 1.5), kind="ingredient_add", data={"ingredient": f"i{i}"}) for i in range(5)]
    env = WitnessEnvelope(witness="w3_nova_video", capture_id="c", items=items)
    probes = [p for p in w7.collect_probes({"w3": env}, 100.0, max_probes=10) if p.phase is None]
    assert len(probes) == 10
    assert sum(p.kind == "ingredient_add" for p in probes) == 5
    assert [p.t for p in probes] == sorted(p.t for p in probes)


def test_viscosity_mapping() -> None:
    assert [w7.viscosity_for(x) for x in ("ghee", "mustard oil", "milk", "honey", "dosa batter", "water", None)] == [
        "ghee", "oil", "milk", "honey", "batter", "water", "water",
    ]  # fmt: skip


def test_local_backend_runs_real_cpu_metrology(tmp_path: Path, settings, storage, scene_clip: Path) -> None:  # type: ignore[no-untyped-def]
    prep = _scene_prep(tmp_path, scene_clip)
    ctx = WitnessContext(settings=settings, storage=storage, work_dir=tmp_path / "w")
    env = w7.run(prep, ctx, upstream=_upstream())
    assert env.status == "done" and env.model_id == "andaaz_metrology:cpu"
    assert env.input["backend"] == "local" and env.input["errors"] == []
    colors = [i for i in env.items if i.kind == "color"]
    assert {c.data["phase"] for c in colors if "phase" in c.data} == {"start", "mid", "done"}
    for item in colors:
        assert len(item.data["lab"]) == 3 and 0 <= item.data["lab"][0] <= 100
        assert item.confidence == 0.6
    add_items = [i for i in env.items if i.t == 1.0]
    assert add_items, "the ingredient_add probe produced measurements"
    assert all(i.data["ingredient"] == "milk" for i in add_items)
    assert all(i.data["probe_kind"] == "ingredient_add" for i in add_items)
    assert all(i.kind in {"scale", "container", "hand_volume", "grain", "pour", "color"} for i in env.items)
    assert [i.t for i in env.items] == sorted(i.t for i in env.items)


def _http_ctx(handler, tmp_path: Path, storage, **kw) -> WitnessContext:  # type: ignore[no-untyped-def]
    cfg = Settings(_env_file=None, geometry_backend="http", geometry_url="https://colab.example.test/", geometry_token="tok-123", **kw)
    return WitnessContext(
        settings=cfg, storage=storage, work_dir=tmp_path / "w",
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )  # fmt: skip


def test_http_backend_sends_bearer_token_and_converts_response(tmp_path: Path, storage, scene_clip: Path) -> None:  # type: ignore[no-untyped-def]
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=RESPONSE)

    prep = _scene_prep(tmp_path, scene_clip)
    env = w7.run(prep, _http_ctx(handler, tmp_path, storage), upstream=_upstream())

    assert requests and all(r.url == "https://colab.example.test/invocations" for r in requests)
    assert all(r.headers["authorization"] == "Bearer tok-123" for r in requests)
    bodies = [json.loads(r.content) for r in requests]
    assert all(GeometryRequest.model_validate(b) for b in bodies)
    pour = next(b for b in bodies if b.get("ingredient_hint") == "milk")
    assert len(pour["clip_frames_b64"]) == 5 and len(pour["clip_timestamps"]) == 5  # [t-1, t+2] clip frames
    assert pour["viscosity_class"] == "milk" and pour["task"] == "all"
    assert "steel" in pour["object_prompt"]

    assert env.model_id == "andaaz_metrology:gpu_sam_da3"
    by_kind = {i.kind: i for i in env.items if i.t == 1.0}
    assert set(by_kind) == {"scale", "container", "hand_volume", "grain", "pour", "color"}
    assert by_kind["scale"].data["anchors_used"] == ["steel_katori_rim"]
    assert by_kind["scale"].data["mm_per_px"] == 0.42 and by_kind["scale"].confidence == 0.72
    assert by_kind["container"].data["fill_ml"] == 72.0 and by_kind["container"].confidence == 0.75
    assert by_kind["container"].data["utensil_class"] == "katori"
    assert by_kind["pour"].data["method"] == "stream_integration" and by_kind["pour"].data["scoop_count"] is None
    assert by_kind["grain"].data["nyquist_limited"] is True
    assert by_kind["hand_volume"].data["mutthi_ml"] == 52.0
    assert all(i.data["ingredient"] == "milk" for i in by_kind.values())
    assert by_kind["container"].data["utensil"]  # utensil hint carried from the container text


def test_http_backend_validates_url(tmp_path: Path, storage, scene_clip: Path) -> None:  # type: ignore[no-untyped-def]
    for bad in ("ftp://colab.example", "file:///tmp/x", "", "colab.example"):
        cfg = Settings(_env_file=None, geometry_backend="http", geometry_url=bad)
        ctx = WitnessContext(settings=cfg, storage=storage, work_dir=tmp_path)
        with pytest.raises(ValueError, match="http"):
            w7.run(fake_prep(tmp_path, video=scene_clip), ctx, upstream={})


def test_http_errors_become_a_failed_run_only_when_every_probe_fails(tmp_path: Path, storage, scene_clip: Path) -> None:  # type: ignore[no-untyped-def]
    prep = _scene_prep(tmp_path, scene_clip)
    ctx = _http_ctx(lambda r: httpx.Response(503, text="busy"), tmp_path, storage)
    with pytest.raises(RuntimeError, match="all .* geometry probes failed"):
        w7.run(prep, ctx, upstream=_upstream())

    calls = {"n": 0}

    def flaky(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(503) if calls["n"] == 1 else httpx.Response(200, json=RESPONSE)

    env = w7.run(prep, _http_ctx(flaky, tmp_path, storage), upstream=_upstream())
    assert env.status == "done" and len(env.input["errors"]) == 1 and env.items


def test_sagemaker_backend(tmp_path: Path, storage, scene_clip: Path) -> None:  # type: ignore[no-untyped-def]
    cfg = Settings(_env_file=None, geometry_backend="sagemaker", sm_geometry_endpoint="geo-ep")
    client = MagicMock()
    client.invoke_endpoint.side_effect = lambda **kw: {"Body": io.BytesIO(json.dumps(RESPONSE).encode())}
    ctx = WitnessContext(settings=cfg, storage=storage, work_dir=tmp_path / "w")
    ctx.clients["sagemaker-runtime"] = client
    env = w7.run(_scene_prep(tmp_path, scene_clip), ctx, upstream={}, max_probes=3)
    assert client.invoke_endpoint.call_args.kwargs["EndpointName"] == "geo-ep"
    assert client.invoke_endpoint.call_args.kwargs["ContentType"] == "application/json"
    assert {c.data["phase"] for c in env.items if c.kind == "color"} == {"start", "mid", "done"}


def test_audio_only_is_skipped(tmp_path: Path, settings, storage) -> None:  # type: ignore[no-untyped-def]
    ctx = WitnessContext(settings=settings, storage=storage, work_dir=tmp_path)
    env = w7.run(fake_prep(tmp_path, modality="audio_only"), ctx, upstream=_upstream())
    assert env.status == "skipped" and "audio_only" in (env.skip_reason or "")
