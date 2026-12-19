"""Specular-masked gray-world white balance (self or surround-referenced), true CIE L*a*b*, CIEDE2000, and doneness metrics."""

from __future__ import annotations

import math
from collections.abc import Sequence

import cv2
import numpy as np


def _specular_mask(
    image_bgr: np.ndarray,
    *,
    specular_v_thresh: int = 245,
    specular_s_thresh: int = 30,
) -> np.ndarray:
    hsv = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2HSV)
    return (hsv[:, :, 2] >= specular_v_thresh) & (hsv[:, :, 1] <= specular_s_thresh)


def _gray_world_gains(pixels_bgr: np.ndarray) -> list[float]:
    """Per-channel gains that make the mean of ``pixels_bgr`` (N x 3) neutral, clamped to ``[0.6, 1.6]``."""
    ch_means = np.mean(pixels_bgr.astype(np.float64), axis=0)
    gray_mean = float(np.mean(ch_means))
    if gray_mean < 1e-6:
        return [1.0, 1.0, 1.0]
    return [float(np.clip(gray_mean / max(float(ch_means[c]), 1e-6), 0.6, 1.6)) for c in range(3)]


def _apply_gains(image_bgr: np.ndarray, gains: Sequence[float]) -> np.ndarray:
    gain_arr = np.asarray(gains, dtype=np.float32).reshape(1, 1, 3)
    return np.clip(image_bgr.astype(np.float32) * gain_arr, 0.0, 255.0).astype(np.uint8)


def gray_world_white_balance(
    image_bgr: np.ndarray,
    mask: np.ndarray | None = None,
    *,
    specular_v_thresh: int = 245,
    specular_s_thresh: int = 30,
) -> tuple[np.ndarray, list[float], float]:
    """Apply specular-masked gray-world white balance to a BGR image.

    Returns ``(corrected_bgr_uint8, gains_bgr, specular_fraction)`` with gains clamped
    to ``[0.6, 1.6]``.
    """
    if image_bgr is None or image_bgr.size == 0:
        raise ValueError("Empty image provided to gray_world_white_balance")

    roi_mask = (mask > 0) if mask is not None else np.ones(image_bgr.shape[:2], dtype=bool)
    if not np.any(roi_mask):
        roi_mask = np.ones(image_bgr.shape[:2], dtype=bool)

    spec_mask = _specular_mask(
        image_bgr,
        specular_v_thresh=specular_v_thresh,
        specular_s_thresh=specular_s_thresh,
    )
    roi_spec = spec_mask & roi_mask
    specular_fraction = float(np.sum(roi_spec) / max(int(np.sum(roi_mask)), 1))

    valid = roi_mask & (~spec_mask)
    if not np.any(valid):
        valid = roi_mask

    gains = _gray_world_gains(image_bgr[valid])
    return _apply_gains(image_bgr, gains), gains, specular_fraction


# Reference ring around the pan for surround white balance, in multiples of the rim ellipse's axes.
SURROUND_INNER = 1.15
SURROUND_OUTER = 1.6
# The ring is used only if at least this many usable (in-frame, non-specular) pixels remain, and at
# least this fraction of the ring's full area; otherwise ``surround_reference_mask`` returns None.
SURROUND_MIN_PX = 400
SURROUND_MIN_FRACTION = 0.15


def surround_reference_mask(
    image_bgr: np.ndarray,
    cx: float,
    cy: float,
    a: float,
    b: float,
    angle_deg: float = 0.0,
    *,
    inner: float = SURROUND_INNER,
    outer: float = SURROUND_OUTER,
    specular_v_thresh: int = 245,
    specular_s_thresh: int = 30,
) -> np.ndarray | None:
    """Ring from ``inner`` to ``outer`` times the rim ellipse, clipped to the frame, for white balance.

    Returns a uint8 mask (255 inside the ring, specular pixels removed), or ``None`` when too little
    of the ring is usable (pan filling the frame, ring mostly off-screen or blown out). Axes and centre
    are rounded half-to-even before drawing, exactly as the phone does.
    """
    h, w = image_bgr.shape[:2]
    center = (int(round(cx)), int(round(cy)))

    def axes(k: float) -> tuple[int, int]:
        return (max(2, int(round(a * k))), max(2, int(round(b * k))))

    ring = np.zeros((h, w), dtype=np.uint8)
    cv2.ellipse(ring, center, axes(outer), angle_deg, 0, 360, 255, -1)
    cv2.ellipse(ring, center, axes(inner), angle_deg, 0, 360, 0, -1)
    spec = _specular_mask(image_bgr, specular_v_thresh=specular_v_thresh, specular_s_thresh=specular_s_thresh)
    ring[spec] = 0
    usable = int(np.count_nonzero(ring))
    full_area = math.pi * a * b * (outer * outer - inner * inner)
    if usable < max(SURROUND_MIN_PX, SURROUND_MIN_FRACTION * full_area):
        return None
    return ring


def mean_lab(
    image_bgr: np.ndarray,
    mask: np.ndarray | None = None,
    *,
    reference_mask: np.ndarray | None = None,
    specular_v_thresh: int = 245,
    specular_s_thresh: int = 30,
) -> tuple[list[float], list[float], float]:
    """Compute white-balanced, specular-masked mean CIE ``[L*, a*, b*]`` over ``mask``.

    Two white-balance modes:

    * ``reference_mask=None`` (legacy, "self"): gray-world gains from the measured region itself.
      This pulls the food's own hue toward grey (a uniform patch comes out at a* = b* = 0).
    * ``reference_mask`` given ("surround"): gray-world gains from the non-specular pixels of that
      region (normally :func:`surround_reference_mask`, the counter around the pan), applied to the
      measured region. The light's cast is removed and the food keeps its hue.

    Returns ``(lab, white_balance_gains, specular_fraction)`` where ``L*`` is in
    ``[0, 100]``, ``a*, b*`` are in ``[-128, 127]`` and ``specular_fraction`` is over ``mask``.
    """
    if image_bgr is None or image_bgr.size == 0:
        raise ValueError("Empty image provided to mean_lab")

    roi_mask = (mask > 0) if mask is not None else np.ones(image_bgr.shape[:2], dtype=bool)
    if not np.any(roi_mask):
        roi_mask = np.ones(image_bgr.shape[:2], dtype=bool)

    spec_mask = _specular_mask(
        image_bgr,
        specular_v_thresh=specular_v_thresh,
        specular_s_thresh=specular_s_thresh,
    )
    spec_frac = float(np.sum(spec_mask & roi_mask) / max(int(np.sum(roi_mask)), 1))

    valid = roi_mask & (~spec_mask)
    if not np.any(valid):
        valid = roi_mask

    ref = (reference_mask > 0) if reference_mask is not None else None
    if ref is not None and np.any(ref):
        ref_valid = ref & (~spec_mask)
        gains = _gray_world_gains(image_bgr[ref_valid if np.any(ref_valid) else ref])
    else:
        gains = _gray_world_gains(image_bgr[valid])
    wb_bgr = _apply_gains(image_bgr, gains)

    # Convert float32 [0, 1] BGR directly to true CIE D65 L*a*b* to avoid uint8 scaling artifacts.
    wb_float = wb_bgr.astype(np.float32) / 255.0
    lab_img = cv2.cvtColor(wb_float, cv2.COLOR_BGR2Lab)
    mean_vals = np.mean(lab_img[valid], axis=0)
    lab = [float(mean_vals[0]), float(mean_vals[1]), float(mean_vals[2])]
    return lab, gains, spec_frac


def ciede2000(
    lab1: Sequence[float],
    lab2: Sequence[float],
    *,
    kL: float = 1.0,
    kC: float = 1.0,
    kH: float = 1.0,
) -> float:
    """Compute exact CIEDE2000 color difference (Sharma, Wu, Dalal 2005)."""
    l1, a1, b1 = float(lab1[0]), float(lab1[1]), float(lab1[2])
    l2, a2, b2 = float(lab2[0]), float(lab2[1]), float(lab2[2])

    c1 = math.hypot(a1, b1)
    c2 = math.hypot(a2, b2)
    c_bar = 0.5 * (c1 + c2)
    c_bar7 = c_bar**7
    pow25_7 = 25.0**7
    g = 0.5 * (1.0 - math.sqrt(c_bar7 / (c_bar7 + pow25_7)))

    a1_p = (1.0 + g) * a1
    a2_p = (1.0 + g) * a2
    c1_p = math.hypot(a1_p, b1)
    c2_p = math.hypot(a2_p, b2)

    h1_p = 0.0 if (a1_p == 0.0 and b1 == 0.0) else (math.degrees(math.atan2(b1, a1_p)) % 360.0)
    h2_p = 0.0 if (a2_p == 0.0 and b2 == 0.0) else (math.degrees(math.atan2(b2, a2_p)) % 360.0)

    delta_l_p = l2 - l1
    delta_c_p = c2_p - c1_p

    c_prod = c1_p * c2_p
    if c_prod == 0.0:
        delta_h_p = 0.0
    else:
        dh = h2_p - h1_p
        if abs(dh) <= 180.0:
            delta_h_p = dh
        elif dh > 180.0:
            delta_h_p = dh - 360.0
        else:
            delta_h_p = dh + 360.0

    delta_big_h_p = 2.0 * math.sqrt(c_prod) * math.sin(math.radians(0.5 * delta_h_p))

    l_bar_p = 0.5 * (l1 + l2)
    c_bar_p = 0.5 * (c1_p + c2_p)

    if c_prod == 0.0:
        h_bar_p = h1_p + h2_p
    elif abs(h1_p - h2_p) <= 180.0:
        h_bar_p = 0.5 * (h1_p + h2_p)
    elif h1_p + h2_p < 360.0:
        h_bar_p = 0.5 * (h1_p + h2_p + 360.0)
    else:
        h_bar_p = 0.5 * (h1_p + h2_p - 360.0)

    t = (
        1.0
        - 0.17 * math.cos(math.radians(h_bar_p - 30.0))
        + 0.24 * math.cos(math.radians(2.0 * h_bar_p))
        + 0.32 * math.cos(math.radians(3.0 * h_bar_p + 6.0))
        - 0.20 * math.cos(math.radians(4.0 * h_bar_p - 63.0))
    )

    delta_theta = 30.0 * math.exp(-(((h_bar_p - 275.0) / 25.0) ** 2))
    c_bar_p7 = c_bar_p**7
    r_c = 2.0 * math.sqrt(c_bar_p7 / (c_bar_p7 + pow25_7))

    l_diff_sq = (l_bar_p - 50.0) ** 2
    s_l = 1.0 + (0.015 * l_diff_sq) / math.sqrt(20.0 + l_diff_sq)
    s_c = 1.0 + 0.045 * c_bar_p
    s_h = 1.0 + 0.015 * c_bar_p * t
    r_t = -math.sin(math.radians(2.0 * delta_theta)) * r_c

    term_l = delta_l_p / (kL * s_l)
    term_c = delta_c_p / (kC * s_c)
    term_h = delta_big_h_p / (kH * s_h)

    de_sq = term_l * term_l + term_c * term_c + term_h * term_h + r_t * term_c * term_h
    return float(math.sqrt(max(0.0, de_sq)))


def doneness_progress(
    now_lab: Sequence[float],
    start_lab: Sequence[float],
    done_lab: Sequence[float],
) -> float:
    """Compute cooking doneness progress in ``[0.0, 1.0]`` from CIE Lab colors."""
    total_de = ciede2000(start_lab, done_lab)
    rem_de = ciede2000(now_lab, done_lab)
    if total_de < 1e-6:
        return 1.0 if rem_de < 1e-6 else 0.0
    progress = 1.0 - (rem_de / total_de)
    return float(max(0.0, min(1.0, progress)))


def browning_rate(labs: list[Sequence[float]], timestamps_s: list[float]) -> float:
    """Estimate browning rate in ΔE00 units per minute via linear regression."""
    if len(labs) != len(timestamps_s):
        raise ValueError("labs and timestamps_s must have identical lengths")
    if len(labs) < 2:
        return 0.0

    t_min = (np.asarray(timestamps_s, dtype=np.float64) - float(timestamps_s[0])) / 60.0
    de = np.array([ciede2000(labs[0], lab) for lab in labs], dtype=np.float64)
    dt = t_min - np.mean(t_min)
    denom = float(np.sum(dt * dt))
    if denom < 1e-12:
        return 0.0
    return float(np.sum(dt * (de - np.mean(de))) / denom)
