"""Nyquist-guarded grain texture (2D FFT) and chopped/grated piece (watershed) sizing."""

from __future__ import annotations

import math
from typing import Any, Literal

import cv2
import numpy as np
from scipy import ndimage

from andaaz_metrology.schemas import GrainEstimate


def laplacian_sharpness(gray: np.ndarray, mask: np.ndarray | None = None) -> float:
    """Compute variance of the Laplacian inside ``mask`` (or full grayscale frame)."""
    if gray is None or gray.size == 0:
        return 0.0
    lap = cv2.Laplacian(gray, cv2.CV_64F)
    if mask is not None:
        valid = mask > 0
        if np.any(valid):
            return float(np.var(lap[valid]))
    return float(np.var(lap))


def _coarseness_from_mm(p50_mm: float) -> Literal["powder", "fine", "medium", "coarse"]:
    if p50_mm < 0.25:
        return "powder"
    if p50_mm < 1.0:
        return "fine"
    if p50_mm < 3.5:
        return "medium"
    return "coarse"


def _cut_class_from_mm(p50_mm: float, aspect_ratio: float) -> str:
    if aspect_ratio >= 2.8:
        if p50_mm < 2.0:
            return "grated_fine"
        if p50_mm < 3.5:
            return "grated_coarse"
        return "julienned"
    if p50_mm < 3.0:
        return "minced"
    if p50_mm < 6.0:
        return "finely_chopped"
    if p50_mm < 14.0:
        return "chopped"
    if p50_mm < 25.0:
        return "roughly_chopped"
    return "diced" if aspect_ratio < 1.8 else "roughly_chopped"


def _crop_to_roi(
    image_bgr: np.ndarray,
    mask: np.ndarray | None,
    bbox_xyxy: tuple[int, int, int, int] | list[float] | None,
) -> tuple[np.ndarray, np.ndarray | None]:
    h, w = image_bgr.shape[:2]
    if bbox_xyxy is not None:
        x1 = max(0, int(round(bbox_xyxy[0])))
        y1 = max(0, int(round(bbox_xyxy[1])))
        x2 = min(w, int(round(bbox_xyxy[2])))
        y2 = min(h, int(round(bbox_xyxy[3])))
        if x2 - x1 >= 8 and y2 - y1 >= 8:
            sub_img = image_bgr[y1:y2, x1:x2]
            sub_mask = mask[y1:y2, x1:x2] if mask is not None else None
            return sub_img, sub_mask
    if mask is not None:
        ys, xs = np.nonzero(mask > 0)
        if len(xs) > 0:
            x1, x2 = int(xs.min()), int(xs.max()) + 1
            y1, y2 = int(ys.min()), int(ys.max()) + 1
            return image_bgr[y1:y2, x1:x2], mask[y1:y2, x1:x2]
    return image_bgr, mask


def _immerkaer_noise_std(gray: np.ndarray, roi_mask: np.ndarray) -> float:
    kernel = np.array([[1, -2, 1], [-2, 4, -2], [1, -2, 1]], dtype=np.float64)
    resp = cv2.filter2D(gray.astype(np.float64), -1, kernel)
    vals = np.abs(resp[roi_mask])
    if len(vals) == 0:
        return 0.0
    return float(np.median(vals)) / (0.6745 * 6.0)


def _prune_neckless_markers(
    comp_peaks: list[tuple[int, int, float]],
    dist_smooth: np.ndarray,
) -> list[tuple[int, int]]:
    """Merge peaks inside one connected component if no valley neck separates them."""
    if len(comp_peaks) <= 1:
        return [(r, c) for r, c, _ in comp_peaks]

    # Sort descending by distance value so dominant peaks anchor components.
    ordered = sorted(comp_peaks, key=lambda item: item[2], reverse=True)
    kept: list[tuple[int, int, float]] = []

    for r, c, p_val in ordered:
        merged = False
        for kr, kc, kp_val in kept:
            steps = max(int(math.hypot(r - kr, c - kc)) + 1, 4)
            rr = np.round(np.linspace(r, kr, steps)).astype(int)
            cc = np.round(np.linspace(c, kc, steps)).astype(int)
            valley = float(np.min(dist_smooth[rr, cc]))
            if valley >= 0.74 * min(p_val, kp_val):
                merged = True
                break
        if not merged:
            kept.append((r, c, p_val))
    return [(r, c) for r, c, _ in kept]


def analyze_macroscopic_pieces(
    image_bgr: np.ndarray,
    *,
    mask: np.ndarray | None = None,
    min_area_px: float = 6.0,
) -> dict[str, Any]:
    """Segment discrete chopped or grated pieces using polarity-aware Otsu + watershed."""
    empty = {
        "count": 0,
        "p10_px": None,
        "p50_px": None,
        "p90_px": None,
        "mean_aspect_ratio": None,
        "median_aspect_ratio": None,
        "iqr_ratio": None,
        "foreground_fraction": 0.0,
    }
    if image_bgr is None or image_bgr.size == 0:
        return empty

    gray = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape
    roi_mask = (mask > 0) if mask is not None else np.ones((h, w), dtype=bool)
    roi_area = int(np.sum(roi_mask))
    if roi_area < 64:
        return empty

    if float(np.std(gray[roi_mask])) < 3.0:
        return empty

    sigma_noise = _immerkaer_noise_std(gray, roi_mask)
    orig_blur = cv2.GaussianBlur(gray, (5, 5), 1.0)

    # Compute Otsu threshold on ROI values.
    roi_vals = orig_blur[roi_mask]
    otsu_val, _ = cv2.threshold(roi_vals, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    bright_init = (orig_blur > otsu_val) & roi_mask
    dark_init = (~(orig_blur > otsu_val)) & roi_mask

    if not np.any(bright_init) or not np.any(dark_init):
        return empty

    contrast = abs(float(np.mean(orig_blur[bright_init])) - float(np.mean(orig_blur[dark_init])))
    # Reject uncorrelated white noise where smoothing collapses separation below noise floor.
    if sigma_noise > 0.5:
        if contrast / sigma_noise < 2.2:
            return empty
    elif contrast < 8.0:
        return empty

    src_gray = orig_blur
    if contrast < 20.0:
        clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
        src_gray = cv2.GaussianBlur(clahe.apply(gray), (3, 3), 0.8)
        otsu_val, _ = cv2.threshold(src_gray[roi_mask], 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)

    bright = (src_gray > otsu_val) & roi_mask

    # Polarity check using outer boundary band of the ROI.
    if mask is not None:
        eroded = ndimage.binary_erosion(roi_mask, iterations=max(2, min(h, w) // 25))
        border_band = roi_mask & (~eroded)
    else:
        border_band = np.zeros((h, w), dtype=bool)
        pad = max(2, min(h, w) // 16)
        border_band[:pad, :] = True
        border_band[-pad:, :] = True
        border_band[:, :pad] = True
        border_band[:, -pad:] = True

    border_bright_frac = (
        float(np.mean(bright[border_band])) if np.any(border_band) else float(np.mean(bright[roi_mask]))
    )
    if border_bright_frac > 0.55:
        fg = (~bright) & roi_mask
    elif border_bright_frac < 0.45:
        fg = bright
    else:
        fg = (~bright) & roi_mask if float(np.mean(bright[roi_mask])) > 0.55 else bright

    fg_u8 = (fg.astype(np.uint8)) * 255
    fg_u8 = cv2.morphologyEx(fg_u8, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    fg_u8 = (ndimage.binary_fill_holes(fg_u8 > 0).astype(np.uint8)) * 255

    fg_area = int(np.sum(fg_u8 > 0))
    if fg_area < min_area_px:
        return empty

    num_cc, cc_labels, cc_stats, _ = cv2.connectedComponentsWithStats(fg_u8)
    dist = cv2.distanceTransform(fg_u8, cv2.DIST_L2, 5)
    dist_smooth = cv2.GaussianBlur(dist, (5, 5), 1.0)
    peak_mask = (
        (dist_smooth == ndimage.maximum_filter(dist_smooth, size=5))
        & (dist_smooth >= 1.8)
        & (fg_u8 > 0)
    )

    markers = np.zeros((h, w), dtype=np.int32)
    markers[fg_u8 == 0] = 1
    next_id = 2

    for cc_id in range(1, num_cc):
        area = float(cc_stats[cc_id, cv2.CC_STAT_AREA])
        if area < min_area_px or area > 0.45 * roi_area:
            continue
        comp_mask = cc_labels == cc_id
        pr, pc = np.nonzero(peak_mask & comp_mask)
        if len(pr) <= 1:
            markers[comp_mask] = next_id
            next_id += 1
        else:
            peaks = [(int(r), int(c), float(dist_smooth[r, c])) for r, c in zip(pr, pc, strict=True)]
            surviving = _prune_neckless_markers(peaks, dist_smooth)
            if len(surviving) <= 1:
                markers[comp_mask] = next_id
                next_id += 1
            else:
                for sr, sc in surviving:
                    markers[sr, sc] = next_id
                    next_id += 1

    if next_id <= 2:
        return empty

    # Run watershed only where pixels remain unlabeled (markers == 0).
    if np.any(markers == 0):
        max_d = max(float(np.max(dist_smooth)), 1.0)
        inv_dist = np.clip(255.0 * (1.0 - dist_smooth / max_d), 0, 255).astype(np.uint8)
        ws_input = cv2.cvtColor(inv_dist, cv2.COLOR_GRAY2BGR)
        cv2.watershed(ws_input, markers)
        markers[fg_u8 == 0] = 1

    diameters: list[float] = []
    aspect_ratios: list[float] = []
    for inst_id in range(2, next_id):
        inst_mask = (markers == inst_id) & (fg_u8 > 0)
        area = float(np.sum(inst_mask))
        if area < min_area_px or area > 0.45 * roi_area:
            continue
        d_eq = 2.0 * math.sqrt(area / math.pi)
        ys, xs = np.nonzero(inst_mask)
        pts = np.column_stack([xs, ys]).astype(np.float32)
        (_, _), (rw, rh), _ = cv2.minAreaRect(pts)
        major = max(float(rw), float(rh), 1.0)
        minor = max(min(float(rw), float(rh)), 1.0)
        ar = major / minor
        diameters.append(d_eq)
        aspect_ratios.append(ar)

    if not diameters:
        return empty

    d_arr = np.asarray(diameters, dtype=np.float64)
    ar_arr = np.asarray(aspect_ratios, dtype=np.float64)
    p10, p25, p50, p75, p90 = np.percentile(d_arr, [10, 25, 50, 75, 90])
    return {
        "count": len(diameters),
        "p10_px": float(p10),
        "p50_px": float(p50),
        "p90_px": float(p90),
        "mean_aspect_ratio": float(np.mean(ar_arr)),
        "median_aspect_ratio": float(np.median(ar_arr)),
        "iqr_ratio": float((p75 - p25) / max(p50, 1e-6)),
        "foreground_fraction": float(fg_area / roi_area),
    }


def analyze_granular_fft(
    image_bgr: np.ndarray,
    *,
    mask: np.ndarray | None = None,
    snr_thresh: float = 2.5,
) -> dict[str, Any]:
    """Estimate characteristic grain wavelength in pixels via radial 2D FFT power spectrum."""
    invalid = {"valid": False, "lambda_px": None, "f_star": None, "snr": 0.0}
    if image_bgr is None or image_bgr.size == 0:
        return invalid

    gray = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY).astype(np.float64)
    h, w = gray.shape
    if min(h, w) < 24:
        return invalid

    valid_mask = (mask > 0) if mask is not None else np.ones((h, w), dtype=bool)
    if int(np.sum(valid_mask)) < 64:
        return invalid

    sigma_bg = max(5.0, min(h, w) / 8.0)
    bg = cv2.GaussianBlur(gray, (0, 0), sigmaX=sigma_bg)
    detrended = gray - bg
    detrended -= float(np.mean(detrended[valid_mask]))
    if float(np.std(detrended[valid_mask])) < 1.5:
        return invalid

    detrended[~valid_mask] = 0.0
    win = np.outer(np.hanning(h), np.hanning(w))
    power = np.abs(np.fft.fftshift(np.fft.fft2(detrended * win))) ** 2

    fy = np.fft.fftshift(np.fft.fftfreq(h, d=1.0))
    fx = np.fft.fftshift(np.fft.fftfreq(w, d=1.0))
    grid_x, grid_y = np.meshgrid(fx, fy)
    freq_r = np.hypot(grid_x, grid_y)

    f_min = max(3.0 / float(min(h, w)), 0.015)
    f_max = 0.42
    if f_max <= f_min:
        return invalid

    n_bins = max(24, min(96, min(h, w) // 2))
    edges = np.linspace(f_min, f_max, n_bins + 1)
    centers = 0.5 * (edges[:-1] + edges[1:])
    df = float(edges[1] - edges[0])

    rad_power: list[float] = []
    rad_freqs: list[float] = []
    for idx in range(n_bins):
        in_bin = (freq_r >= edges[idx]) & (freq_r < edges[idx + 1])
        if np.any(in_bin):
            rad_power.append(float(np.mean(power[in_bin])))
            rad_freqs.append(float(centers[idx]))

    if len(rad_power) < 7:
        return invalid

    p_arr = np.asarray(rad_power, dtype=np.float64)
    f_arr = np.asarray(rad_freqs, dtype=np.float64)
    log_p = np.log(p_arr + 1e-12)

    # Search interior local maxima to reject monotonic 1/f decay at DC edge.
    best_idx = None
    best_snr = 0.0
    for idx in range(1, len(p_arr) - 1):
        if p_arr[idx] <= p_arr[idx - 1] or p_arr[idx] <= p_arr[idx + 1]:
            continue
        bg_mask = np.abs(f_arr - f_arr[idx]) > max(0.035, 3.0 * df)
        bg_ref = float(np.median(p_arr[bg_mask])) if np.any(bg_mask) else float(np.median(p_arr))
        snr = float(p_arr[idx] / max(bg_ref, 1e-12))

        left_min = float(np.min(p_arr[max(0, idx - 6) : idx]))
        right_min = float(np.min(p_arr[idx + 1 : min(len(p_arr), idx + 7)]))
        valley_prom = float(p_arr[idx] / max(left_min, right_min, 1e-12))
        if snr >= snr_thresh and valley_prom >= 1.5 and snr > best_snr:
            best_snr = snr
            best_idx = idx

    if best_idx is None:
        return invalid

    # Parabolic sub-bin interpolation in log-power space.
    y0, y1, y2 = log_p[best_idx - 1], log_p[best_idx], log_p[best_idx + 1]
    denom = y0 - 2.0 * y1 + y2
    delta = 0.0
    if denom < -1e-12:
        delta = max(-0.5, min(0.5, 0.5 * (y0 - y2) / denom))
    f_star = max(f_min, float(f_arr[best_idx] + delta * df))
    lambda_px = 1.0 / f_star
    return {
        "valid": True,
        "lambda_px": float(lambda_px),
        "f_star": float(f_star),
        "snr": float(best_snr),
    }


def estimate_grain_or_cut_size(
    image_bgr: np.ndarray,
    *,
    mask: np.ndarray | None = None,
    bbox_xyxy: tuple[int, int, int, int] | list[float] | None = None,
    mm_per_px: float | None = None,
    sigma_mm_per_px: float | None = None,
    expected_feature_mm: float | None = None,
    ingredient_hint: str | None = None,
    sharpness_min: float = 35.0,
) -> GrainEstimate:
    """Measure food grain/cut size with strict Nyquist and Laplacian sharpness guards."""
    crop_bgr, crop_mask = _crop_to_roi(image_bgr, mask, bbox_xyxy)
    gray = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2GRAY)
    sharpness = laplacian_sharpness(gray, mask=crop_mask)
    nyquist_min_mm = (2.5 * mm_per_px) if (mm_per_px is not None and mm_per_px > 0.0) else None
    prior_coarseness = _coarseness_from_mm(expected_feature_mm) if expected_feature_mm else None

    if sharpness < sharpness_min:
        return GrainEstimate(
            mode="nyquist_limited",
            p10_mm=None,
            p50_mm=None,
            p90_mm=None,
            nyquist_min_mm=nyquist_min_mm,
            nyquist_limited=True,
            sharpness_laplacian=sharpness,
            coarseness=prior_coarseness,
            cut_class=None,
            confidence=0.15,
            notes=f"Frame too blurry for grain/cut metrology (Laplacian={sharpness:.1f} < {sharpness_min:.1f})",
        )

    if mm_per_px is None or mm_per_px <= 0.0:
        return GrainEstimate(
            mode="nyquist_limited",
            p10_mm=None,
            p50_mm=None,
            p90_mm=None,
            nyquist_min_mm=None,
            nyquist_limited=True,
            sharpness_laplacian=sharpness,
            coarseness=prior_coarseness,
            cut_class=None,
            confidence=0.20,
            notes="No scale anchor available to convert pixel measurements to mm",
        )

    if expected_feature_mm is not None and nyquist_min_mm is not None and expected_feature_mm < nyquist_min_mm:
        return GrainEstimate(
            mode="nyquist_limited",
            p10_mm=None,
            p50_mm=None,
            p90_mm=None,
            nyquist_min_mm=nyquist_min_mm,
            nyquist_limited=True,
            sharpness_laplacian=sharpness,
            coarseness=prior_coarseness,
            cut_class=None,
            confidence=0.25,
            notes=(
                f"Expected feature ({expected_feature_mm:.2f} mm) is below Nyquist resolution "
                f"limit ({nyquist_min_mm:.2f} mm at {mm_per_px:.3f} mm/px)"
            ),
        )

    macro = analyze_macroscopic_pieces(crop_bgr, mask=crop_mask)
    fft_res = analyze_granular_fft(crop_bgr, mask=crop_mask)

    macro_count = int(macro["count"])
    macro_p50_px = macro["p50_px"]
    macro_iqr_ratio = macro["iqr_ratio"]

    # Prefer granular FFT when texture has a strong periodic peak and blobs are tiny dense grains.
    dense_granular = (
        fft_res["valid"]
        and fft_res["snr"] >= 4.0
        and macro_p50_px is not None
        and macro_p50_px < 7.0
        and macro_count >= 50
    )
    use_macro = (
        macro_count >= 4
        and macro_p50_px is not None
        and macro_p50_px >= 4.0
        and (macro_iqr_ratio is None or macro_iqr_ratio <= 1.5)
        and not dense_granular
    )

    if use_macro:
        p10_mm = float(macro["p10_px"] * mm_per_px)
        p50_mm = float(macro_p50_px * mm_per_px)
        p90_mm = float(macro["p90_px"] * mm_per_px)
        aspect = float(macro["median_aspect_ratio"] or 1.0)

        if p50_mm < nyquist_min_mm:
            return GrainEstimate(
                mode="nyquist_limited",
                p10_mm=None,
                p50_mm=None,
                p90_mm=None,
                nyquist_min_mm=nyquist_min_mm,
                nyquist_limited=True,
                sharpness_laplacian=sharpness,
                coarseness=_coarseness_from_mm(p50_mm),
                cut_class=None,
                confidence=0.28,
                notes=f"Detected piece size ({p50_mm:.2f} mm) is below Nyquist limit ({nyquist_min_mm:.2f} mm)",
                p50_px=float(macro_p50_px),
                count=macro_count,
                aspect_ratio=aspect,
            )

        rel_scale_unc = (sigma_mm_per_px / mm_per_px) if sigma_mm_per_px else 0.12
        conf = max(0.35, min(0.90, 0.85 - 0.5 * rel_scale_unc - 0.1 * (macro_iqr_ratio or 0.0)))
        hint_prefix = f"{ingredient_hint}: " if ingredient_hint else ""
        return GrainEstimate(
            mode="macroscopic_watershed",
            p10_mm=p10_mm,
            p50_mm=p50_mm,
            p90_mm=p90_mm,
            nyquist_min_mm=nyquist_min_mm,
            nyquist_limited=False,
            sharpness_laplacian=sharpness,
            coarseness=_coarseness_from_mm(p50_mm),
            cut_class=_cut_class_from_mm(p50_mm, aspect),
            confidence=float(conf),
            notes=f"{hint_prefix}Segmented {macro_count} pieces via watershed",
            p50_px=float(macro_p50_px),
            count=macro_count,
            aspect_ratio=aspect,
        )

    if fft_res["valid"] and fft_res["lambda_px"] is not None:
        lambda_px = float(fft_res["lambda_px"])
        p50_mm = lambda_px * mm_per_px
        if p50_mm < nyquist_min_mm:
            return GrainEstimate(
                mode="nyquist_limited",
                p10_mm=None,
                p50_mm=None,
                p90_mm=None,
                nyquist_min_mm=nyquist_min_mm,
                nyquist_limited=True,
                sharpness_laplacian=sharpness,
                coarseness=_coarseness_from_mm(p50_mm),
                cut_class=None,
                confidence=0.25,
                notes=f"FFT wavelength ({p50_mm:.2f} mm) is below Nyquist limit ({nyquist_min_mm:.2f} mm)",
                p50_px=lambda_px,
            )

        snr = float(fft_res["snr"])
        conf = max(0.35, min(0.85, 0.45 + 0.08 * min(snr, 5.0)))
        return GrainEstimate(
            mode="granular_fft",
            p10_mm=None,
            p50_mm=float(p50_mm),
            p90_mm=None,
            nyquist_min_mm=nyquist_min_mm,
            nyquist_limited=False,
            sharpness_laplacian=sharpness,
            coarseness=_coarseness_from_mm(p50_mm),
            cut_class=None,
            confidence=float(conf),
            notes=f"2D radial FFT peak at {lambda_px:.2f} px (SNR={snr:.1f})",
            p50_px=lambda_px,
        )

    return GrainEstimate(
        mode="nyquist_limited",
        p10_mm=None,
        p50_mm=None,
        p90_mm=None,
        nyquist_min_mm=nyquist_min_mm,
        nyquist_limited=True,
        sharpness_laplacian=sharpness,
        coarseness=prior_coarseness,
        cut_class=None,
        confidence=0.10,
        notes="No distinct grains or chopped pieces detected above noise floor",
    )
