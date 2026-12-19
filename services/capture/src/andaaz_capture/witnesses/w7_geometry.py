"""W7: kitchen metrology at the moments the other witnesses found (CPU, HTTP/Colab or SageMaker)."""

from __future__ import annotations

import base64
import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from andaaz_capture.preprocess import PreprocessResult, extract_sharpest_frame
from andaaz_common import WitnessEnvelope, WitnessItem, WitnessUsage
from andaaz_metrology.schemas import GeometryRequest, GeometryResponse

from ._cache import skipped_envelope
from ._context import WitnessContext

_LOG = logging.getLogger(__name__)

WITNESS = "w7_geometry"
VERSION = "1"
MAX_PROBES = 20
MAX_POUR_PROBES = 3
DEDUP_S = 2.0
CLIP_FRAMES = 5
CLIP_SPAN_S = (-1.0, 2.0)
HTTP_TIMEOUT_S = 60.0
PROBE_KINDS = ("ingredient_add", "ingredient_visual", "prep", "state_change")
_PRIORITY = {"ingredient_add": 0, "prep": 1, "ingredient_visual": 2, "state_change": 3}
_TASK = {
    "ingredient_add": "all",
    "ingredient_visual": "all",
    "prep": "grain",
    "state_change": "color",
}
_VISCOSITY = (
    ("ghee", "ghee"),
    ("butter", "ghee"),
    ("oil", "oil"),
    ("milk", "milk"),
    ("cream", "milk"),
    ("honey", "honey"),
    ("syrup", "honey"),
    ("jaggery", "honey"),
    ("batter", "batter"),
)
_LIQUIDS = ("water", "milk", "oil", "ghee", "cream", "curd", "buttermilk", "stock", "juice", "batter")


@dataclass
class Probe:
    t: float
    kind: str
    ingredient: str | None = None
    container: str | None = None
    form: str | None = None
    phase: str | None = None
    confidence: float = 0.0

    @property
    def is_pour(self) -> bool:
        if self.kind != "ingredient_add":
            return False
        name = (self.ingredient or "").casefold()
        return (self.form or "").casefold() == "liquid" or any(liq in name for liq in _LIQUIDS)


def viscosity_for(ingredient: str | None) -> str:
    name = (ingredient or "").casefold()
    return next((cls for key, cls in _VISCOSITY if key in name), "water")


def collect_probes(
    upstream: dict[str, WitnessEnvelope], duration_s: float, max_probes: int = MAX_PROBES
) -> list[Probe]:
    """Moments worth measuring, de-duplicated within 2 s and capped at ``max_probes``."""
    found: list[Probe] = []
    for env in upstream.values():
        if env.status != "done":
            continue
        for item in env.items:
            if item.kind not in PROBE_KINDS:
                continue
            data = item.data
            found.append(
                Probe(
                    t=float(item.t),
                    kind=item.kind,
                    ingredient=str(data.get("ingredient") or data.get("what") or "") or None,
                    container=str(data.get("container") or data.get("utensil") or "") or None,
                    form=str(data.get("form") or "") or None,
                    confidence=float(item.confidence or 0.0),
                )
            )
    found.sort(key=lambda p: (p.t, _PRIORITY.get(p.kind, 9), -p.confidence))
    kept: list[Probe] = []
    for probe in found:
        if kept and probe.t - kept[-1].t < DEDUP_S:
            if _PRIORITY.get(probe.kind, 9) < _PRIORITY.get(kept[-1].kind, 9):
                kept[-1] = probe
            continue
        kept.append(probe)
    if len(kept) > max_probes:
        ranked = sorted(kept, key=lambda p: (_PRIORITY.get(p.kind, 9), -p.confidence, p.t))[:max_probes]
        kept = sorted(ranked, key=lambda p: p.t)
    if duration_s > 0:
        kept.extend(
            Probe(t=round(duration_s * frac, 3), kind="color", phase=phase)
            for phase, frac in (("start", 0.1), ("mid", 0.5), ("done", 0.9))
        )
    return kept


def _b64(path: Path) -> str:
    return base64.b64encode(path.read_bytes()).decode("ascii")


class GeometryClient:
    """The three interchangeable geometry backends behind one ``measure`` call."""

    def __init__(self, ctx: WitnessContext) -> None:
        self.ctx = ctx
        self.backend = ctx.settings.geometry_backend
        if self.backend == "http":
            url = ctx.settings.geometry_url.strip()
            if not url.startswith(("http://", "https://")):
                raise ValueError("ANDAAZ_GEOMETRY_URL must start with http:// or https://")
            self.url = url.rstrip("/") + "/invocations"

    def measure(self, request: GeometryRequest) -> GeometryResponse:
        if self.backend == "local":
            from andaaz_metrology.measure import measure_request

            return measure_request(request)
        payload = request.model_dump(mode="json", exclude_none=True)
        if self.backend == "http":
            return self._http(payload)
        return self._sagemaker(payload)

    def _http(self, payload: dict[str, Any]) -> GeometryResponse:
        headers = {"Content-Type": "application/json"}
        if self.ctx.settings.geometry_token:
            headers["Authorization"] = f"Bearer {self.ctx.settings.geometry_token}"
        client = self.ctx.http_client or httpx.Client()
        try:
            response = client.post(self.url, json=payload, headers=headers, timeout=HTTP_TIMEOUT_S)
        finally:
            if self.ctx.http_client is None:
                client.close()
        response.raise_for_status()
        return GeometryResponse.model_validate(response.json())

    def _sagemaker(self, payload: dict[str, Any]) -> GeometryResponse:
        client = self.ctx.client("sagemaker-runtime")
        raw = client.invoke_endpoint(
            EndpointName=self.ctx.settings.sm_geometry_endpoint,
            ContentType="application/json",
            Accept="application/json",
            Body=json.dumps(payload),
        )
        body = raw["Body"]
        return GeometryResponse.model_validate(json.loads(body.read() if hasattr(body, "read") else body))


def response_items(
    response: GeometryResponse, t: float, *, frame_t: float, hints: dict[str, Any], phase: str | None
) -> list[WitnessItem]:
    """One witness item per populated metric, shaped like ``eval/fixtures/*.json``."""

    def make(kind: str, data: dict[str, Any], confidence: float | None) -> WitnessItem:
        merged = {**{k: v for k, v in hints.items() if v}, **data, "frame_t": round(frame_t, 3)}
        return WitnessItem(t=round(t, 3), kind=kind, data=merged, confidence=confidence)

    items: list[WitnessItem] = []
    if response.scale is not None:
        items.append(
            make(
                "scale",
                {
                    "mm_per_px": response.scale.mm_per_px,
                    "sigma_mm_per_px": response.scale.sigma_mm_per_px,
                    "anchors_used": [a.name for a in response.scale.anchors_used],
                },
                response.scale.confidence,
            )
        )
    if response.container is not None:
        c = response.container
        items.append(
            make(
                "container",
                {
                    "utensil_class": c.utensil_class,
                    "diameter_cm": c.diameter_cm,
                    "height_cm": c.height_cm,
                    "capacity_ml": c.capacity_ml,
                    "fill_fraction": c.fill_fraction,
                    "fill_ml": c.fill_ml,
                    "sigma_ml": c.sigma_ml,
                },
                c.confidence,
            )
        )
    if response.hand_volume is not None:
        h = response.hand_volume
        items.append(
            make(
                "hand_volume",
                {"mutthi_ml": h.mutthi_ml, "sigma_ml": h.sigma_ml, "palm_width_mm": h.palm_width_mm},
                h.confidence,
            )
        )
    if response.grain is not None:
        g = response.grain
        items.append(
            make(
                "grain",
                g.model_dump(mode="json", exclude_none=True, exclude={"p50_px", "count", "aspect_ratio"}),
                g.confidence,
            )
        )
    if response.pour is not None:
        p = response.pour
        items.append(
            make(
                "pour",
                {
                    "ml": p.ml,
                    "sigma_ml": p.sigma_ml,
                    "method": p.method,
                    "scoop_count": p.scoop_count,
                    "duration_s": p.duration_s,
                },
                p.confidence,
            )
        )
    if response.color is not None:
        data: dict[str, Any] = {
            "lab": response.color.lab,
            "white_balance_gains": response.color.white_balance_gains,
            "white_balance_reference": response.color.white_balance_reference,
            "specular_fraction": response.color.specular_fraction,
        }
        if phase:
            data["phase"] = phase
        items.append(make("color", data, 0.6))
    return items


def _utensil_hint(ctx: WitnessContext, container: str | None) -> str | None:
    if not container:
        return None
    if ctx.catalog is not None:
        try:
            hits = ctx.catalog.lookup_utensil(container, limit=1, min_score=70.0)
            if hits:
                return str(hits[0].id)
        except Exception as err:  # catalog hints are best effort
            _LOG.debug("utensil lookup failed for %r: %s", container, err)
    return container


def _build_request(
    prep: PreprocessResult, ctx: WitnessContext, probe: Probe
) -> tuple[GeometryRequest, float]:
    frame_t, frame = extract_sharpest_frame(prep, probe.t, use_raw=True)
    utensil = _utensil_hint(ctx, probe.container)
    prompt = " with ".join(p for p in (probe.container, probe.ingredient) if p) or None
    clip_frames: list[str] = []
    clip_ts: list[float] = []
    task = "color" if probe.phase else _TASK.get(probe.kind, "all")
    if probe.is_pour:
        lo, hi = CLIP_SPAN_S
        for i in range(CLIP_FRAMES):
            target = max(probe.t + lo + (hi - lo) * i / (CLIP_FRAMES - 1), 0.0)
            ts, path = extract_sharpest_frame(prep, target, window_s=0.3, use_raw=True)
            clip_frames.append(_b64(path))
            clip_ts.append(round(ts, 3))
    request = GeometryRequest(
        image_b64=_b64(frame),
        clip_frames_b64=clip_frames,
        clip_timestamps=clip_ts,
        task=task,
        object_prompt=prompt,
        ingredient_hint=probe.ingredient,
        utensil_hint=utensil,
        viscosity_class=viscosity_for(probe.ingredient),
    )
    return request, frame_t


def run(
    prep: PreprocessResult,
    ctx: WitnessContext,
    *,
    upstream: dict[str, WitnessEnvelope] | None = None,
    max_probes: int = MAX_PROBES,
) -> WitnessEnvelope:
    if prep.modality == "audio_only":
        return skipped_envelope(WITNESS, prep.capture_id, "audio_only capture has no video", VERSION)
    if prep.raw_video_path is None:
        return skipped_envelope(WITNESS, prep.capture_id, "no raw video available", VERSION)
    client = GeometryClient(ctx)
    probes = collect_probes(upstream or {}, prep.duration_s, max_probes)
    pour_budget = MAX_POUR_PROBES
    items: list[WitnessItem] = []
    errors: list[str] = []
    backend = "cpu"
    for probe in probes:
        if probe.is_pour:
            if pour_budget <= 0:
                probe.kind = "ingredient_visual"  # still measured, without clip frames
            pour_budget -= 1
        try:
            request, frame_t = _build_request(prep, ctx, probe)
            response = client.measure(request)
        except Exception as err:
            errors.append(f"t={probe.t:.1f}s {probe.kind}: {type(err).__name__}: {err}"[:300])
            _LOG.warning("geometry probe failed at t=%.1f: %s", probe.t, err)
            continue
        backend = response.backend
        hints = {"ingredient": probe.ingredient, "utensil": request.utensil_hint, "probe_kind": probe.kind}
        items.extend(response_items(response, probe.t, frame_t=frame_t, hints=hints, phase=probe.phase))
    if probes and not items and errors:
        raise RuntimeError(f"all {len(errors)} geometry probes failed; first: {errors[0]}")
    items.sort(key=lambda i: i.t)
    return WitnessEnvelope(
        witness=WITNESS,
        witness_version=VERSION,
        capture_id=prep.capture_id,
        model_id=f"andaaz_metrology:{backend}",
        input={"backend": ctx.settings.geometry_backend, "probes": len(probes), "errors": errors, "sha256": prep.sha256},
        items=items,
        usage=WitnessUsage(),
    )
