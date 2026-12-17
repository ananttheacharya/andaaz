"""Liquid pour stream integration, container fill delta, and scoop peak counting."""

from __future__ import annotations

import math

import cv2
import numpy as np
from scipy.signal import find_peaks

from andaaz_metrology.schemas import PourEstimate

VISCOSITY_COEFF: dict[str, float] = {
    "water": 1.0,
    "milk": 0.95,
    "oil": 0.65,
    "ghee": 0.72,
    "batter": 0.32,
    "honey": 0.12,
}


def integrate_pour_stream(
    widths_px: list[float],
    timestamps_s: list[float],
    mm_per_px: float,
    *,
    viscosity_class: str = "water",
    v_eff_cm_s: float = 70.0,
    sigma_mm_per_px: float = 0.0,
) -> PourEstimate:
    """Integrate monocular liquid stream flow rate ``Q = k_v * pi * r^2 * v_eff`` over time."""
    if len(widths_px) != len(timestamps_s):
        raise ValueError("widths_px and timestamps_s must have identical lengths")
    if mm_per_px <= 0.0:
        raise ValueError(f"mm_per_px must be positive, got {mm_per_px}")
    if viscosity_class not in VISCOSITY_COEFF:
        raise ValueError(f"Unknown viscosity_class {viscosity_class!r}")
    if v_eff_cm_s <= 0.0:
        raise ValueError(f"v_eff_cm_s must be positive, got {v_eff_cm_s}")
    if len(widths_px) < 2:
        return PourEstimate(
            ml=0.0,
            sigma_ml=0.0,
            duration_s=0.0,
            method="stream_integration",
            scoop_count=None,
            confidence=0.1,
        )

    w_arr = np.maximum(np.asarray(widths_px, dtype=np.float64), 0.0)
    t_arr = np.asarray(timestamps_s, dtype=np.float64)
    if np.any(np.diff(t_arr) < 0.0):
        raise ValueError("timestamps_s must be non-decreasing")

    k_v = VISCOSITY_COEFF[viscosity_class]
    d_cm = w_arr * (mm_per_px / 10.0)
    r_cm = 0.5 * d_cm
    flow_ml_s = k_v * math.pi * (r_cm * r_cm) * v_eff_cm_s
    ml = float(np.trapezoid(flow_ml_s, x=t_arr))
    duration_s = float(max(0.0, t_arr[-1] - t_arr[0]))

    rel_scale = max(0.0, sigma_mm_per_px) / mm_per_px
    rel_sigma = max(0.35, math.hypot(0.35, 2.0 * rel_scale))
    sigma_ml = float(max(0.0, ml * rel_sigma))

    active_frac = float(np.mean(w_arr > 0.0))
    conf = 0.45 if (duration_s > 0.1 and active_frac > 0.1) else 0.20
    return PourEstimate(
        ml=ml,
        sigma_ml=sigma_ml,
        duration_s=duration_s,
        method="stream_integration",
        scoop_count=None,
        confidence=conf,
    )


def estimate_fill_delta(
    before_ml: float,
    after_ml: float,
    sigma_before: float,
    sigma_after: float,
    *,
    duration_s: float = 0.0,
) -> PourEstimate:
    """Estimate poured volume from container fill change with quadrature uncertainty."""
    delta = max(0.0, float(after_ml) - float(before_ml))
    sigma = float(math.hypot(max(0.0, sigma_before), max(0.0, sigma_after)))
    conf = 0.78 if delta > sigma else 0.50
    return PourEstimate(
        ml=delta,
        sigma_ml=sigma,
        duration_s=max(0.0, float(duration_s)),
        method="fill_delta",
        scoop_count=None,
        confidence=conf,
    )


def count_scoops(
    signal: list[float],
    timestamps_s: list[float],
    unit_ml: float,
    unit_sigma_ml: float,
    *,
    min_prominence: float | None = None,
    min_gap_s: float = 0.6,
) -> PourEstimate:
    """Count discrete spoon/ladle transfer peaks in a 1D motion/presence signal."""
    if len(signal) != len(timestamps_s):
        raise ValueError("signal and timestamps_s must have identical lengths")
    if unit_ml < 0.0 or unit_sigma_ml < 0.0:
        raise ValueError("unit_ml and unit_sigma_ml must be non-negative")
    if len(signal) < 3:
        return PourEstimate(
            ml=0.0,
            sigma_ml=0.0,
            duration_s=float(max(0.0, timestamps_s[-1] - timestamps_s[0])) if len(timestamps_s) >= 2 else 0.0,
            method="scoop_count",
            scoop_count=0,
            confidence=0.25,
        )

    sig = np.asarray(signal, dtype=np.float64)
    t_arr = np.asarray(timestamps_s, dtype=np.float64)
    if np.any(np.diff(t_arr) <= 0.0):
        raise ValueError("timestamps_s must be strictly increasing for peak distance estimation")

    dt_med = float(np.median(np.diff(t_arr)))
    min_dist = max(1, int(round(min_gap_s / max(dt_med, 1e-4))))

    if min_prominence is None:
        span = float(np.ptp(sig))
        noise_mad = 1.4826 * float(np.median(np.abs(np.diff(sig)))) / math.sqrt(2.0)
        prom = max(0.25 * span, 4.0 * noise_mad, 1e-6)
    else:
        prom = float(min_prominence)

    peaks, _ = find_peaks(sig, prominence=prom, distance=min_dist)
    n_scoops = int(len(peaks))
    ml = float(n_scoops * unit_ml)
    sigma_ml = float(math.sqrt(n_scoops) * unit_sigma_ml) if n_scoops > 0 else 0.0
    duration_s = float(max(0.0, t_arr[-1] - t_arr[0]))
    conf = 0.78 if n_scoops > 0 else 0.45
    return PourEstimate(
        ml=ml,
        sigma_ml=sigma_ml,
        duration_s=duration_s,
        method="scoop_count",
        scoop_count=n_scoops,
        confidence=conf,
    )


def estimate_pour_from_frames(
    frames_bgr: list[np.ndarray],
    timestamps_s: list[float],
    mm_per_px: float,
    *,
    roi_bbox_xyxy: tuple[int, int, int, int] | list[float] | None = None,
    viscosity_class: str = "water",
    sigma_mm_per_px: float = 0.0,
) -> PourEstimate | None:
    """CPU fallback estimating pour stream widths via vertical motion/background differencing."""
    if len(frames_bgr) < 2 or len(frames_bgr) != len(timestamps_s):
        return None
    if mm_per_px <= 0.0:
        return None

    crops: list[np.ndarray] = []
    for frame in frames_bgr:
        if frame is None or frame.size == 0:
            return None
        h, w = frame.shape[:2]
        if roi_bbox_xyxy is not None:
            x1 = max(0, int(round(roi_bbox_xyxy[0])))
            y1 = max(0, int(round(roi_bbox_xyxy[1])))
            x2 = min(w, int(round(roi_bbox_xyxy[2])))
            y2 = min(h, int(round(roi_bbox_xyxy[3])))
            roi = frame[y1:y2, x1:x2] if (x2 - x1 >= 8 and y2 - y1 >= 8) else frame
        else:
            roi = frame
        gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY).astype(np.float32)
        crops.append(cv2.GaussianBlur(gray, (3, 3), 0.8))

    roi_h, roi_w = crops[0].shape
    stack = np.stack(crops, axis=0)
    ref_bg = np.median(stack, axis=0) if len(crops) >= 3 else crops[0]

    widths_px: list[float] = []
    for idx, gray in enumerate(crops):
        diff_bg = np.abs(gray - ref_bg)
        diff_prev = np.abs(gray - crops[idx - 1]) if idx > 0 else np.abs(crops[1] - gray)
        motion = np.maximum(diff_bg, diff_prev)
        mad = float(np.median(motion))
        thresh = max(16.0, 3.5 * 1.4826 * mad)
        active = (motion > thresh).astype(np.uint8) * 255
        active = cv2.morphologyEx(active, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))

        num_cc, labels, stats, _ = cv2.connectedComponentsWithStats(active)
        best_width = 0.0
        for cc_id in range(1, num_cc):
            cw = int(stats[cc_id, cv2.CC_STAT_WIDTH])
            ch = int(stats[cc_id, cv2.CC_STAT_HEIGHT])
            area = int(stats[cc_id, cv2.CC_STAT_AREA])
            # Look for vertically elongated stream spanning >= 20% of ROI height.
            if ch >= max(10, int(0.20 * roi_h)) and ch > 1.5 * max(cw, 1) and area >= 12:
                comp = labels == cc_id
                row_widths = np.sum(comp, axis=1)
                active_rows = row_widths[row_widths > 0]
                if len(active_rows) > 0:
                    w_med = float(np.median(active_rows))
                    if w_med <= 0.4 * roi_w:
                        best_width = max(best_width, w_med)
        widths_px.append(best_width)

    if max(widths_px) <= 0.0:
        return None
    return integrate_pour_stream(
        widths_px,
        timestamps_s,
        mm_per_px,
        viscosity_class=viscosity_class,
        sigma_mm_per_px=sigma_mm_per_px,
    )
