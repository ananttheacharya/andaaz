"""Numerically stable ellipse fitting and container rim detection."""

from __future__ import annotations

import math
from dataclasses import dataclass

import cv2
import numpy as np


@dataclass(frozen=True, slots=True)
class EllipseParams:
    """Canonical 2D ellipse parameterization with ``a >= b > 0``."""

    cx: float
    cy: float
    a: float
    b: float
    angle_rad: float

    def __post_init__(self) -> None:
        if self.a <= 0.0 or self.b <= 0.0:
            raise ValueError(f"Ellipse semi-axes must be positive, got a={self.a}, b={self.b}")
        a, b, angle = float(self.a), float(self.b), float(self.angle_rad)
        if b > a:
            a, b = b, a
            angle += math.pi / 2.0
        # Wrap major-axis orientation into [-pi/2, pi/2).
        angle = (angle + math.pi / 2.0) % math.pi - math.pi / 2.0
        object.__setattr__(self, "cx", float(self.cx))
        object.__setattr__(self, "cy", float(self.cy))
        object.__setattr__(self, "a", a)
        object.__setattr__(self, "b", b)
        object.__setattr__(self, "angle_rad", angle)

    def as_list(self) -> list[float]:
        """Return ``[cx, cy, a, b, angle_rad]``."""
        return [self.cx, self.cy, self.a, self.b, self.angle_rad]

    def sampson_distance(self, points: np.ndarray) -> np.ndarray:
        """Compute first-order geometric (Sampson) distance in pixels to the ellipse."""
        pts = np.asarray(points, dtype=np.float64)
        if pts.ndim != 2 or pts.shape[1] != 2:
            raise ValueError(f"Expected (N, 2) points array, got shape {pts.shape}")
        if len(pts) == 0:
            return np.empty((0,), dtype=np.float64)

        dx = pts[:, 0] - self.cx
        dy = pts[:, 1] - self.cy
        cos_t = math.cos(self.angle_rad)
        sin_t = math.sin(self.angle_rad)
        u = dx * cos_t + dy * sin_t
        v = -dx * sin_t + dy * cos_t

        a2 = self.a * self.a
        b2 = self.b * self.b
        algebraic = (u * u) / a2 + (v * v) / b2 - 1.0
        grad_norm = 2.0 * np.hypot(u / a2, v / b2)
        dist = np.abs(algebraic) / np.maximum(grad_norm, 1e-12)
        # Fallback near center where gradient vanishes.
        center_mask = grad_norm < 1e-12
        if np.any(center_mask):
            dist[center_mask] = self.b
        return dist


def fit_ellipse_direct(points: np.ndarray) -> EllipseParams | None:
    """Fit an ellipse using centered/normalized Halir-Flusser direct least squares."""
    pts = np.asarray(points, dtype=np.float64)
    if pts.ndim != 2 or pts.shape[1] != 2 or len(pts) < 5:
        return None
    finite = np.all(np.isfinite(pts), axis=1)
    pts = pts[finite]
    if len(pts) < 5:
        return None

    mean = np.mean(pts, axis=0)
    centered = pts - mean
    scale = float(np.sqrt(np.mean(np.sum(centered * centered, axis=1))))
    if not math.isfinite(scale) or scale < 1e-6:
        return None

    xn = centered[:, 0] / scale
    yn = centered[:, 1] / scale

    d1 = np.column_stack([xn * xn, xn * yn, yn * yn])
    d2 = np.column_stack([xn, yn, np.ones_like(xn)])
    s1 = d1.T @ d1
    s2 = d1.T @ d2
    s3 = d2.T @ d2

    try:
        if np.linalg.cond(s3) > 1e10:
            return None
        t_mat = -np.linalg.solve(s3, s2.T)
    except np.linalg.LinAlgError:
        return None

    m_mat = s1 + s2 @ t_mat
    m_reduced = np.vstack([0.5 * m_mat[2, :], -m_mat[1, :], 0.5 * m_mat[0, :]])

    try:
        eigvals, eigvecs = np.linalg.eig(m_reduced)
    except np.linalg.LinAlgError:
        return None

    best_a1: np.ndarray | None = None
    best_score = float("inf")
    for idx in range(3):
        if abs(eigvals[idx].imag) > 1e-7:
            continue
        vec = eigvecs[:, idx].real
        cond = 4.0 * vec[0] * vec[2] - vec[1] * vec[1]
        if cond <= 1e-10:
            continue
        residual = float(vec @ m_mat @ vec)
        if residual < best_score:
            best_score = residual
            best_a1 = vec

    if best_a1 is None:
        return None

    a2 = t_mat @ best_a1
    coef_a, coef_b, coef_c = float(best_a1[0]), float(best_a1[1]), float(best_a1[2])
    coef_d, coef_e, coef_f = float(a2[0]), float(a2[1]), float(a2[2])

    if coef_a < 0.0:
        coef_a, coef_b, coef_c, coef_d, coef_e, coef_f = (
            -coef_a,
            -coef_b,
            -coef_c,
            -coef_d,
            -coef_e,
            -coef_f,
        )

    denom = coef_b * coef_b - 4.0 * coef_a * coef_c
    if denom >= -1e-10:
        return None

    cx_n = (2.0 * coef_c * coef_d - coef_b * coef_e) / denom
    cy_n = (2.0 * coef_a * coef_e - coef_b * coef_d) / denom
    f0 = (
        coef_a * cx_n * cx_n
        + coef_b * cx_n * cy_n
        + coef_c * cy_n * cy_n
        + coef_d * cx_n
        + coef_e * cy_n
        + coef_f
    )
    if not math.isfinite(f0) or -f0 <= 1e-12:
        return None

    theta = 0.5 * math.atan2(coef_b, coef_a - coef_c)
    cos_t = math.cos(theta)
    sin_t = math.sin(theta)
    a_prime = coef_a * cos_t * cos_t + coef_b * sin_t * cos_t + coef_c * sin_t * sin_t
    c_prime = coef_a * sin_t * sin_t - coef_b * sin_t * cos_t + coef_c * cos_t * cos_t
    if a_prime <= 1e-12 or c_prime <= 1e-12:
        return None

    r_u = math.sqrt(-f0 / a_prime)
    r_v = math.sqrt(-f0 / c_prime)
    if max(r_u, r_v) / min(r_u, r_v) > 50.0:
        return None

    cx = cx_n * scale + float(mean[0])
    cy = cy_n * scale + float(mean[1])
    a = r_u * scale
    b = r_v * scale
    if not all(math.isfinite(val) for val in (cx, cy, a, b, theta)):
        return None
    return EllipseParams(cx=cx, cy=cy, a=a, b=b, angle_rad=theta)


def fit_ellipse_ransac(
    points: np.ndarray,
    *,
    n_iters: int = 300,
    inlier_thresh_px: float = 2.5,
    min_inlier_ratio: float = 0.3,
    seed: int = 42,
) -> tuple[EllipseParams | None, float]:
    """Robustly fit an ellipse via RANSAC over Halir-Flusser direct proposals."""
    pts = np.asarray(points, dtype=np.float64)
    if pts.ndim != 2 or pts.shape[1] != 2 or len(pts) < 5:
        return None, 0.0
    pts = pts[np.all(np.isfinite(pts), axis=1)]
    n_pts = len(pts)
    if n_pts < 5:
        return None, 0.0

    span_xy = np.ptp(pts, axis=0)
    max_span = float(max(span_xy[0], span_xy[1], 1.0))

    if n_pts == 5:
        ell = fit_ellipse_direct(pts)
        if ell is None:
            return None, 0.0
        dists = ell.sampson_distance(pts)
        ratio = float(np.mean(dists <= inlier_thresh_px))
        return (ell, ratio) if ratio >= min_inlier_ratio else (None, ratio)

    rng = np.random.default_rng(seed)
    sample_size = min(6, n_pts)
    best_inliers: np.ndarray | None = None
    best_count = 0
    best_err = float("inf")

    for _ in range(max(1, n_iters)):
        idx = rng.choice(n_pts, size=sample_size, replace=False)
        cand = fit_ellipse_direct(pts[idx])
        if cand is None or cand.a > 8.0 * max_span or cand.a / cand.b > 20.0:
            continue
        dists = cand.sampson_distance(pts)
        inliers = dists <= inlier_thresh_px
        count = int(np.sum(inliers))
        if count < 5:
            continue
        mean_err = float(np.mean(dists[inliers]))
        if count > best_count or (count == best_count and mean_err < best_err):
            best_count = count
            best_err = mean_err
            best_inliers = inliers

    if best_inliers is None:
        return None, 0.0

    # Iterative least-squares refinement on consensus inliers.
    refined: EllipseParams | None = None
    inlier_mask = best_inliers
    for _ in range(2):
        cand_refit = fit_ellipse_direct(pts[inlier_mask])
        if cand_refit is None or cand_refit.a > 8.0 * max_span:
            break
        refined = cand_refit
        new_mask = cand_refit.sampson_distance(pts) <= inlier_thresh_px
        if int(np.sum(new_mask)) >= 5:
            inlier_mask = new_mask

    if refined is None:
        return None, float(best_count / n_pts)

    final_ratio = float(np.mean(refined.sampson_distance(pts) <= inlier_thresh_px))
    if final_ratio < min_inlier_ratio:
        return None, final_ratio
    return refined, final_ratio


def _extract_rim_edge_points(crop_bgr: np.ndarray, *, mask_border_px: int = 2) -> tuple[np.ndarray, list[np.ndarray]]:
    """Extract cleaned Canny + fallback adaptive contour edges and top contour candidates."""
    gray = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape
    ksize = 5 if min(h, w) >= 32 else 3
    blurred = cv2.GaussianBlur(gray, (ksize, ksize), 1.0)

    med = float(np.median(blurred))
    low_t = max(20, int(0.66 * med))
    high_t = max(65, int(1.33 * med))
    if high_t <= low_t:
        low_t, high_t = 40, 120
    edges = cv2.Canny(blurred, low_t, high_t)

    # Supplement with adaptive threshold contours only when Canny is sparse (low contrast).
    if int(np.count_nonzero(edges)) < max(40, int(0.35 * min(h, w))):
        block = max(15, (min(h, w) // 4) | 1)
        adaptive = cv2.adaptiveThreshold(
            blurred, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, block, 4
        )
        grad = cv2.morphologyEx(adaptive, cv2.MORPH_GRADIENT, np.ones((3, 3), np.uint8))
        contours_ad, _ = cv2.findContours(grad, cv2.RETR_LIST, cv2.CHAIN_APPROX_NONE)
        min_arc = max(16.0, 0.20 * min(h, w))
        for cnt in contours_ad:
            if cv2.arcLength(cnt, closed=False) >= min_arc:
                cv2.drawContours(edges, [cnt], -1, 255, 1)

    if mask_border_px > 0 and h > 2 * mask_border_px and w > 2 * mask_border_px:
        edges[:mask_border_px, :] = 0
        edges[-mask_border_px:, :] = 0
        edges[:, :mask_border_px] = 0
        edges[:, -mask_border_px:] = 0

    closed = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    contours, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    top_contours = [
        cnt.reshape(-1, 2).astype(np.float64)
        for cnt in sorted(contours, key=lambda c: cv2.arcLength(c, False), reverse=True)[:3]
        if len(cnt) >= 12
    ]

    ys, xs = np.nonzero(edges)
    if len(xs) == 0:
        return np.empty((0, 2), dtype=np.float64), top_contours
    pts = np.column_stack([xs, ys]).astype(np.float64)
    if len(pts) > 1800:
        idx = np.linspace(0, len(pts) - 1, 1800, dtype=int)
        pts = pts[idx]
    return pts, top_contours


def detect_rim_ellipse(
    image_bgr: np.ndarray,
    bbox_xyxy: tuple[int, int, int, int] | None = None,
) -> tuple[EllipseParams | None, float]:
    """Detect a container rim ellipse in an image or ROI bounding box."""
    if image_bgr is None or image_bgr.size == 0:
        return None, 0.0
    img_h, img_w = image_bgr.shape[:2]

    if bbox_xyxy is not None:
        bx1, by1, bx2, by2 = (int(round(v)) for v in bbox_xyxy)
        pad = 4
        x1 = max(0, bx1 - pad)
        y1 = max(0, by1 - pad)
        x2 = min(img_w, bx2 + pad)
        y2 = min(img_h, by2 + pad)
    else:
        x1, y1, x2, y2 = 0, 0, img_w, img_h

    if x2 - x1 < 16 or y2 - y1 < 16:
        return None, 0.0

    crop = image_bgr[y1:y2, x1:x2]
    roi_h, roi_w = crop.shape[:2]
    pts, top_contours = _extract_rim_edge_points(crop, mask_border_px=2)
    if len(pts) < 10:
        return None, 0.0

    thresh = max(3.0, 0.02 * min(roi_w, roi_h))
    candidates: list[tuple[EllipseParams, float, float]] = []

    def _evaluate_candidate(cand_pts: np.ndarray, seed: int, upper_only: bool) -> None:
        if len(cand_pts) < 10:
            return
        ell, ratio = fit_ellipse_ransac(
            cand_pts,
            n_iters=320,
            inlier_thresh_px=thresh,
            min_inlier_ratio=0.14,
            seed=seed,
        )
        if ell is None:
            return
        # Reject implausible slivers or ellipses far outside the ROI.
        if ell.b / ell.a < 0.12:
            return
        if not (0.05 * roi_w <= ell.cx <= 0.95 * roi_w and 0.05 * roi_h <= ell.cy <= 0.95 * roi_h):
            return
        if 2.0 * ell.a < 0.25 * roi_w or 2.0 * ell.a > 1.35 * max(roi_w, roi_h):
            return

        # Measure support on all ROI edge points (plus upper-region preference).
        global_inliers = int(np.sum(ell.sampson_distance(pts) <= thresh))
        if global_inliers < 20:
            return
        upper_bonus = 1.25 if (0.12 * roi_h <= ell.cy <= 0.58 * roi_h) else 0.95
        size_bonus = 1.0 + 0.15 * min(1.0, (2.0 * ell.a) / max(roi_w, 1))
        score = global_inliers * upper_bonus * size_bonus
        if upper_only and ell.cy > 0.65 * roi_h:
            score *= 0.6
        candidates.append((ell, max(ratio, float(global_inliers / len(pts))), score))

    _evaluate_candidate(pts, seed=42, upper_only=False)
    upper_pts = pts[pts[:, 1] <= 0.65 * roi_h]
    if len(upper_pts) >= 12:
        _evaluate_candidate(upper_pts, seed=101, upper_only=True)
    for idx, cnt_pts in enumerate(top_contours):
        _evaluate_candidate(cnt_pts, seed=200 + idx, upper_only=False)
        cnt_up = cnt_pts[cnt_pts[:, 1] <= 0.65 * roi_h]
        if len(cnt_up) >= 12:
            _evaluate_candidate(cnt_up, seed=300 + idx, upper_only=True)

    if not candidates:
        return None, 0.0

    best_ell, best_ratio, _ = max(candidates, key=lambda item: item[2])
    shifted = EllipseParams(
        cx=best_ell.cx + x1,
        cy=best_ell.cy + y1,
        a=best_ell.a,
        b=best_ell.b,
        angle_rad=best_ell.angle_rad,
    )
    return shifted, float(best_ratio)
