"""AI bowl measurement for the learner's live mode (docs/learner-bowl-ai.md).

The phone scans the empty bowl with ARCore and sends 4-12 views: a JPEG, the camera intrinsics and the camera's
world pose for each, plus the rim circle it already fitted in metres (MultiViewBowl.rim). Here SAM outlines the
bowl in every view and a solver finds the bowl's radius at 8 heights so that the 3D shape, projected through each
camera, matches every outline. No flat foot is needed, so rounded katoris work.

Run (separate GPU env, see AGENTS.md):
    D:\\andaaz-ml\\.venv\\Scripts\\python -m uvicorn tools.bowl_ai:app --host 127.0.0.1 --port 8001
and on the phone: adb reverse tcp:8001 tcp:8001

Nothing leaves the laptop. Overlays of each scan are written to ANDAAZ_BOWL_SCANS (default D:/andaaz-ml/scans)
for checking the fit; keep that folder private.
"""
from __future__ import annotations

import base64
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from fastapi import FastAPI, HTTPException, Request

K = 8  # profile slices from rim to floor; matches BowlGeometry.BINS on the phone


@dataclass
class View:
    image: np.ndarray | None  # BGR, sensor orientation
    fx: float
    fy: float
    cx: float
    cy: float
    width: int
    height: int
    pose: np.ndarray  # 4x4 camera-to-world, ARCore physical camera (+X right, +Y up, looking -Z)
    mask: np.ndarray | None = None  # bool, sensor orientation


@dataclass
class Rim:
    cx: float  # world X of the rim centre, metres
    cz: float  # world Z
    h: float  # world Y of the rim plane
    r: float  # rim radius, metres
    plane: float | None = None  # world Y of the surface the bowl stands on (ARCore plane), if the phone found one


def project(points: np.ndarray, v: View) -> np.ndarray:
    """World points (N, 3) to sensor pixels (N, 2)."""
    rot, t = v.pose[:3, :3], v.pose[:3, 3]
    pc = (points - t) @ rot
    z = np.maximum(-pc[:, 2], 1e-4)
    return np.stack([v.cx + v.fx * pc[:, 0] / z, v.cy - v.fy * pc[:, 1] / z], axis=1)


_T = np.linspace(0, 2 * np.pi, 32, endpoint=False)


def rings(rim: Rim, radii: np.ndarray, height: float) -> list[np.ndarray]:
    """Circles of the given radii from the rim plane (index 0) down to the floor (last), world coordinates."""
    out = []
    for k, r in enumerate(radii):
        y = rim.h - height * k / (len(radii) - 1)
        out.append(np.stack([rim.cx + r * np.cos(_T), np.full_like(_T, y), rim.cz + r * np.sin(_T)], axis=1))
    return out


def silhouette(rim: Rim, radii: np.ndarray, height: float, v: View, scale: float = 1.0) -> np.ndarray:
    """The bowl's outside outline in one view: each slice between two rings is a convex frustum, so its image is
    the convex hull of the two projected rings."""
    w, h = int(round(v.width * scale)), int(round(v.height * scale))
    mask = np.zeros((h, w), np.uint8)
    pts = [project(p, v) * scale for p in rings(rim, radii, height)]
    for a, b in zip(pts, pts[1:], strict=False):
        hull = cv2.convexHull(np.vstack([a, b]).astype(np.float32))
        cv2.fillConvexPoly(mask, np.round(hull).astype(np.int32), 1)
    return mask.astype(bool)


def radii_for(r0: float, base: float, power: float) -> np.ndarray:
    """Radius at K+1 heights from rim to floor: r0 * (1 - (1 - base) * f**power). power 1 is a straight-walled
    katori, about 2 a rounded one, base the floor-to-rim radius ratio."""
    f = np.linspace(0, 1, K + 1)
    return r0 * (1 - (1 - base) * f ** power)


def profile(params: np.ndarray, rim: Rim, eye: np.ndarray) -> tuple[Rim, np.ndarray, float]:
    """params: log of the size correction, centre/height nudges, height/rim, floor ratio, roundness. The phone's
    metric rim can be off by 2x, so the size is re-solved here: scaling the bowl about the mean camera centre [eye]
    keeps it looking the same from there, and the other views' parallax decides the true size."""
    ls, dx, dz, dh, hr, base, power = params
    k = float(np.exp(ls))
    r0 = rim.r * k
    moved = Rim(eye[0] + k * (rim.cx - eye[0]) + dx, eye[2] + k * (rim.cz - eye[2]) + dz,
                eye[1] + k * (rim.h - eye[1]) + dh, r0, rim.plane)
    # Standing on a known surface, the bowl's height is fixed by where its rim is: this is what pins the size.
    height = moved.h - rim.plane if rim.plane is not None else r0 * hr
    return moved, radii_for(r0, base, power), height


def iou(a: np.ndarray, b: np.ndarray) -> float:
    union = np.count_nonzero(a | b)
    return np.count_nonzero(a & b) / union if union else 0.0


def outline_points(rim: Rim, radii: np.ndarray, height: float, v: View) -> np.ndarray:
    """The bowl's outside outline in one view, as a convex polygon. A bowl that narrows towards its floor without
    bulging is a convex solid, so its image is the convex hull of its projected rings."""
    return cv2.convexHull(np.vstack([project(p, v) for p in rings(rim, radii, height)]).astype(np.float32))[:, 0]


def _edge_samples(poly: np.ndarray, n: int = 100) -> np.ndarray:
    seg = np.roll(poly, -1, axis=0) - poly
    length = np.linalg.norm(seg, axis=1)
    pos = np.linspace(0, length.sum(), n, endpoint=False)
    idx = np.minimum(np.searchsorted(np.cumsum(length), pos, side="right"), len(poly) - 1)
    start = np.concatenate([[0], np.cumsum(length)])[idx]
    frac = (pos - start) / np.maximum(length[idx], 1e-9)
    return poly[idx] + seg[idx] * frac[:, None]


# Outline points farther than this from the model count as a fixed penalty: a shadow or a hand that SAM joined to
# the bowl then can't stretch the fit.
TRUNC_PX = 6.0


class Target:
    """One view's outline from SAM, ready for distance lookups."""

    def __init__(self, mask: np.ndarray):
        m = mask.astype(np.uint8)
        contours, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        c = max(contours, key=len)[:, 0].astype(np.float32)
        self.points = c[np.linspace(0, len(c) - 1, min(len(c), 100)).astype(int)]
        edge = np.full(m.shape, 255, np.uint8)
        cv2.drawContours(edge, [c.astype(np.int32)], -1, 0, 1)
        self.dist = cv2.distanceTransform(edge, cv2.DIST_L2, 5)

    def error(self, poly: np.ndarray) -> float:
        """Mean pixel distance between the predicted outline and SAM's, both ways (symmetric chamfer)."""
        pts = _edge_samples(poly)
        h, w = self.dist.shape
        x = np.clip(pts[:, 0], 0, w - 1).astype(np.float32)
        y = np.clip(pts[:, 1], 0, h - 1).astype(np.float32)
        a = np.minimum(cv2.remap(self.dist, x[None, :], y[None, :], cv2.INTER_LINEAR)[0], TRUNC_PX).mean()
        p0, seg = poly, np.roll(poly, -1, axis=0) - poly
        rel = self.points[:, None, :] - p0[None]
        t = np.clip((rel * seg[None]).sum(-1) / np.maximum((seg * seg).sum(-1), 1e-9)[None], 0, 1)
        b = np.minimum(np.linalg.norm(rel - t[..., None] * seg[None], axis=-1).min(1), TRUNC_PX).mean()
        return float(a + b) / 2


def fit_profile(rim: Rim, views: list[View]) -> dict:
    """Bowl whose projected outline best matches every view. Returns the fitted rim, radii (m, rim to floor),
    height (m), and per view the outline IoU and mean pixel error."""
    from scipy.optimize import minimize

    targets = [Target(v.mask) for v in views]
    eye = np.mean([v.pose[:3, 3] for v in views], axis=0)
    bounds = [(-0.75, 0.75), (-0.015, 0.015), (-0.015, 0.015), (-0.02, 0.02), (0.25, 1.6), (0.3, 1.0), (0.6, 4.0)]

    def loss(x: np.ndarray) -> float:
        r, radii, height = profile(x, rim, eye)
        if not 0.01 <= height <= 0.25:
            return 1e3
        return float(np.mean([t.error(outline_points(r, radii, height, v)) for v, t in zip(views, targets, strict=True)]))

    # Start from the best of a coarse grid of sizes and bowl shapes, then refine once.
    sizes = (-0.6, -0.4, -0.2, 0.0, 0.2, 0.4, 0.6) if rim.plane is not None else (-0.5, 0.0, 0.5)
    starts = [np.array([ls, 0, 0, 0, hr, base, power], float) for ls in sizes
              for hr in (0.5, 0.75, 1.0) for base in (0.5, 0.7) for power in (1.0, 2.0)]
    x0 = min(starts, key=loss)
    best = minimize(loss, x0, method="Powell", bounds=bounds, options={"xtol": 1e-3, "ftol": 1e-4, "maxfev": 2500})
    r, radii, height = profile(best.x, rim, eye)
    ious = [iou(silhouette(r, radii, height, v, scale=1.0), v.mask) for v in views]
    errors = [t.error(outline_points(r, radii, height, v)) for v, t in zip(views, targets, strict=True)]
    return {"rim": r, "radii": radii, "height": height, "ious": ious, "px": errors, "size_fix": float(np.exp(best.x[0]))}


# shortcut: outside silhouette treated as the inside of thin steel (1 mm wall, 2 mm floor and foot); thick ceramic
# reads large. Upgrade with inner-lip and floor evidence (docs/learner-bowl-ai.md §6.7).
WALL_M, FLOOR_M = 0.001, 0.002


def capacity_ml(radii_m: np.ndarray, depth_m: float) -> float:
    r = radii_m * 100
    dh = depth_m * 100 / (len(r) - 1)
    return float(sum(np.pi * dh / 3 * (a * a + a * b + b * b) for a, b in zip(r, r[1:], strict=False)))


def measure(rim: Rim, views: list[View]) -> dict:
    """Fit, drop views SAM got wrong, refit. A result is accepted only when the outlines agree with one bowl."""
    usable = [v for v in views if v.mask is not None]
    if len(usable) < 4:
        return {"status": "retry", "reason": "too_few_outlines", "views": len(usable)}
    fit = fit_profile(rim, usable)
    keep = [v for v, q in zip(usable, fit["ious"], strict=True) if q >= 0.75]
    if len(keep) < len(usable) and len(keep) >= 4:
        fit = fit_profile(rim, keep)
        usable = keep
    quality = float(np.median(fit["ious"]))
    if len(usable) < 4 or quality < 0.85 or float(np.median(fit["px"])) > 6:
        return {"status": "retry", "reason": "inconsistent_outlines", "views": len(usable), "iou": quality}
    radii = np.maximum(fit["radii"] - WALL_M, 0.001)
    depth = max(fit["height"] - FLOOR_M, 0.005)
    return {
        "status": "accepted",
        "method": "sam_silhouette_profile",
        "rim_cm": round(float(radii[0]) * 100, 3),
        "rim_world": [fit["rim"].cx, fit["rim"].cz, fit["rim"].h],
        "depth_cm": round(depth * 100, 3),
        "profile_cm": [round(float(r) * 100, 3) for r in radii],
        "capacity_ml": round(capacity_ml(radii, depth), 1),
        "views": len(usable),
        "iou": round(quality, 3),
        "ious": [round(q, 3) for q in fit["ious"]],
        "px_error": [round(e, 2) for e in fit["px"]],
        "size_fix": round(fit["size_fix"], 3),  # fitted size / the phone's rim size
        "used_plane": rim.plane is not None,
    }


# ---- SAM ------------------------------------------------------------------------------------------------------

_sam = None


def sam():
    """SAM 2.1 tiny through Ultralytics; ~40 MB, fits the laptop's 4 GB GPU with room to spare."""
    global _sam
    if _sam is None:
        from ultralytics import SAM
        _sam = SAM(os.environ.get("ANDAAZ_SAM_MODEL", "sam2.1_t.pt"))
    return _sam


def outline(v: View, rim: Rim) -> np.ndarray | None:
    """SAM's mask of the bowl, prompted with a box around where the bowl must be and a point at the rim centre."""
    body = rings(rim, np.full(5, rim.r * 1.15), rim.r * 1.3)
    px = np.vstack([project(p, v) for p in body])
    x0, y0 = np.clip(px.min(0), 0, [v.width - 1, v.height - 1])
    x1, y1 = np.clip(px.max(0), 0, [v.width - 1, v.height - 1])
    centre = project(np.array([[rim.cx, rim.h - rim.r * 0.3, rim.cz]]), v)[0]
    result = sam()(v.image, bboxes=[[float(x0), float(y0), float(x1), float(y1)]], points=[centre.tolist()],
                   labels=[1], verbose=False)[0]
    if result.masks is None or len(result.masks.data) == 0:
        return None
    m = result.masks.data[0].cpu().numpy() > 0.5
    if m.shape != (v.height, v.width):
        m = cv2.resize(m.astype(np.uint8), (v.width, v.height), interpolation=cv2.INTER_NEAREST) > 0
    # Largest piece, holes filled: the silhouette, not the shiny patches inside it.
    n, labels, stats, _ = cv2.connectedComponentsWithStats(m.astype(np.uint8))
    if n < 2:
        return None
    m = (labels == 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))).astype(np.uint8)
    contours, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    filled = np.zeros_like(m)
    cv2.drawContours(filled, contours, -1, 1, cv2.FILLED)
    ys, xs = np.nonzero(filled)
    if xs.min() <= 1 or ys.min() <= 1 or xs.max() >= v.width - 2 or ys.max() >= v.height - 2:
        return None  # the bowl runs off the frame: its outline is cut
    return filled.astype(bool)


def save_overlays(scan_id: str, rim: Rim, views: list[View], result: dict) -> None:
    out = Path(os.environ.get("ANDAAZ_BOWL_SCANS", "D:/andaaz-ml/scans")) / scan_id
    out.mkdir(parents=True, exist_ok=True)
    (out / "result.json").write_text(json.dumps(result, indent=2))
    fitted = None
    if result.get("status") == "accepted":
        c = result["rim_world"]
        fitted = (Rim(c[0], c[1], c[2], result["profile_cm"][0] / 100), np.array(result["profile_cm"]) / 100,
                  result["depth_cm"] / 100)
    for i, v in enumerate(views):
        img = v.image.copy()
        if v.mask is not None:
            cs, _ = cv2.findContours(v.mask.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
            cv2.drawContours(img, cs, -1, (0, 200, 255), 2)  # SAM outline: orange
        if fitted:
            m = silhouette(*fitted, v, scale=1.0).astype(np.uint8)
            cs, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
            cv2.drawContours(img, cs, -1, (80, 255, 80), 1)  # fitted bowl: green
        cv2.imwrite(str(out / f"view{i:02d}.jpg"), img)


# ---- HTTP ------------------------------------------------------------------------------------------------------

def parse(body: dict) -> tuple[Rim, list[View]]:
    r = body["rim"]
    rim = Rim(float(r["cx"]), float(r["cz"]), float(r["h"]), float(r["r"]))
    if "plane" in r and r["plane"] is not None:
        rim.plane = float(r["plane"])
        if not 0.005 <= rim.h - rim.plane <= 0.3:
            rim.plane = None  # not the surface under this bowl
    if not (0.02 <= rim.r <= 0.2):
        raise ValueError("rim radius out of range")
    views = []
    for item in body["views"][:16]:
        raw = base64.b64decode(item["jpg"], validate=True)
        if len(raw) > 2_000_000:
            raise ValueError("image too large")
        img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            raise ValueError("bad image")
        pose = np.array(item["pose"], float).reshape(4, 4).T  # ARCore toMatrix is column-major
        if not np.all(np.isfinite(pose)) or abs(np.linalg.det(pose[:3, :3]) - 1) > 0.05:
            raise ValueError("bad pose")
        h, w = img.shape[:2]
        views.append(View(img, float(item["fx"]), float(item["fy"]), float(item["cx"]), float(item["cy"]), w, h, pose))
    return rim, views


def create_app():
    api = FastAPI(title="Andaaz bowl AI")

    @api.get("/health")
    def health() -> dict:
        import torch
        return {"ok": True, "cuda": torch.cuda.is_available(),
                "device": torch.cuda.get_device_name(0) if torch.cuda.is_available() else "cpu",
                "sam_loaded": _sam is not None}

    @api.post("/v1/bowl-scan")
    async def bowl_scan(request: Request) -> dict:
        raw = await request.body()
        if len(raw) > 24_000_000:
            raise HTTPException(413, "scan too large")
        try:
            rim, views = parse(json.loads(raw))
        except (KeyError, ValueError, TypeError) as e:
            raise HTTPException(400, f"bad scan: {e}") from e
        scan_id = time.strftime("%Y%m%d-%H%M%S")
        out = Path(os.environ.get("ANDAAZ_BOWL_SCANS", "D:/andaaz-ml/scans")) / scan_id
        out.mkdir(parents=True, exist_ok=True)
        (out / "scan.json").write_bytes(raw)  # for offline replay: python -m tools.bowl_ai <scan folder>
        t0 = time.perf_counter()
        for v in views:
            v.mask = outline(v, rim)
        t1 = time.perf_counter()
        result = measure(rim, views)
        result["ms"] = {"sam": round((t1 - t0) * 1000), "fit": round((time.perf_counter() - t1) * 1000)}
        result["scan_id"] = scan_id
        save_overlays(scan_id, rim, views, result)
        print("bowl-scan", json.dumps({k: v for k, v in result.items() if k != "ious"}), flush=True)
        return result

    return api


app = create_app()


if __name__ == "__main__":  # replay a saved scan: python -m tools.bowl_ai D:/andaaz-ml/scans/<id>
    import sys
    src = Path(sys.argv[1])
    rim0, vs = parse(json.loads((src / "scan.json").read_text()))
    for v in vs:
        v.mask = outline(v, rim0)
    res = measure(rim0, vs)
    save_overlays(src.name + "-replay", rim0, vs, res)
    print(json.dumps({k: v for k, v in res.items() if k not in ("ious", "px_error")}))
