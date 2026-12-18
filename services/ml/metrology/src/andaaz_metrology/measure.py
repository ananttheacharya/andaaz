"""Unified metrology inference entry point combining scale, container, grain, pour, and color."""

from __future__ import annotations

import base64
import math

import cv2
import numpy as np

from andaaz_metrology.color import doneness_progress, mean_lab, surround_reference_mask
from andaaz_metrology.ellipse import EllipseParams, detect_rim_ellipse, fit_ellipse_ransac
from andaaz_metrology.grain import estimate_grain_or_cut_size
from andaaz_metrology.plane import transfer_scale_by_depth
from andaaz_metrology.pour import (
    count_scoops,
    estimate_pour_from_frames,
    integrate_pour_stream,
)
from andaaz_metrology.scale_anchors import (
    estimate_from_hand_landmarks,
    fuse_scale_anchors,
    lookup_anchor_prior,
    try_detect_hand_landmarks,
)
from andaaz_metrology.schemas import (
    AnchorEstimate,
    ColorEstimate,
    ContainerEstimate,
    GeometryRequest,
    GeometryResponse,
    GrainEstimate,
    HandVolumeEstimate,
    PourEstimate,
    ScaleEstimate,
)
from andaaz_metrology.volume import (
    container_volume_with_sigma,
    resolve_utensil_prior,
    spoon_ellipsoid_volume,
)


def decode_image_b64(b64: str) -> np.ndarray:
    """Decode a base64 JPEG/PNG image string (with optional data-URI prefix) into BGR uint8."""
    if not b64 or not b64.strip():
        raise ValueError("Empty base64 image payload")
    payload = b64.strip()
    if payload.startswith("data:") and "," in payload:
        payload = payload.split(",", 1)[1]
    try:
        raw = base64.b64decode(payload, validate=False)
    except Exception as exc:
        raise ValueError("Invalid base64 encoding in image payload") from exc
    arr = np.frombuffer(raw, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None or img.size == 0:
        raise ValueError("Could not decode image bytes via OpenCV")
    return img


def encode_image_b64(image_bgr: np.ndarray, ext: str = ".jpg") -> str:
    """Encode a BGR image array to a base64 string."""
    ok, buf = cv2.imencode(ext, image_bgr)
    if not ok:
        raise ValueError(f"Failed to encode image as {ext}")
    return base64.b64encode(buf.tobytes()).decode("ascii")


def _fit_ellipse_from_mask(mask: np.ndarray) -> tuple[EllipseParams | None, float]:
    mask_u8 = ((mask > 0).astype(np.uint8)) * 255
    contours, _ = cv2.findContours(mask_u8, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    if not contours:
        return None, 0.0
    largest = max(contours, key=cv2.contourArea)
    pts = largest.reshape(-1, 2).astype(np.float64)
    if len(pts) < 6:
        return None, 0.0
    return fit_ellipse_ransac(pts, n_iters=250, inlier_thresh_px=3.0, min_inlier_ratio=0.35)


def _ellipse_interior_mask(shape_hw: tuple[int, int], ell: EllipseParams, shrink: float = 0.78) -> np.ndarray:
    h, w = shape_hw
    mask = np.zeros((h, w), dtype=np.uint8)
    center = (int(round(ell.cx)), int(round(ell.cy)))
    axes = (max(2, int(round(ell.a * shrink))), max(2, int(round(ell.b * shrink))))
    angle_deg = math.degrees(ell.angle_rad)
    cv2.ellipse(mask, center, axes, angle_deg, 0, 360, 255, -1)
    return mask


def _bbox_mask(shape_hw: tuple[int, int], bbox_xyxy: list[float]) -> np.ndarray:
    h, w = shape_hw
    mask = np.zeros((h, w), dtype=np.uint8)
    x1 = max(0, int(round(bbox_xyxy[0])))
    y1 = max(0, int(round(bbox_xyxy[1])))
    x2 = min(w, int(round(bbox_xyxy[2])))
    y2 = min(h, int(round(bbox_xyxy[3])))
    if x2 > x1 and y2 > y1:
        mask[y1:y2, x1:x2] = 255
    return mask


def _depth_at_bbox(depth_map: np.ndarray | None, bbox_xyxy: list[float] | None) -> float | None:
    if depth_map is None or bbox_xyxy is None:
        return None
    h, w = depth_map.shape[:2]
    x1 = max(0, int(round(bbox_xyxy[0])))
    y1 = max(0, int(round(bbox_xyxy[1])))
    x2 = min(w, int(round(bbox_xyxy[2])))
    y2 = min(h, int(round(bbox_xyxy[3])))
    if x2 <= x1 or y2 <= y1:
        return None
    patch = depth_map[y1:y2, x1:x2]
    valid = patch[np.isfinite(patch) & (patch > 0.0)]
    if len(valid) == 0:
        return None
    return float(np.median(valid))


def measure_request(
    req: GeometryRequest,
    *,
    backend_name: str = "cpu",
    depth_map: np.ndarray | None = None,
    mask: np.ndarray | None = None,
) -> GeometryResponse:
    """Execute requested metrology tasks using optional GPU mask and depth assistance."""
    warnings: list[str] = []
    img: np.ndarray | None = None

    if req.image_b64:
        img = decode_image_b64(req.image_b64)
    elif req.clip_frames_b64:
        img = decode_image_b64(req.clip_frames_b64[0])

    if img is not None:
        img_h, img_w = img.shape[:2]
        if mask is not None and mask.shape[:2] != (img_h, img_w):
            mask = cv2.resize(mask.astype(np.uint8), (img_w, img_h), interpolation=cv2.INTER_NEAREST)
        if depth_map is not None and depth_map.shape[:2] != (img_h, img_w):
            depth_map = cv2.resize(depth_map.astype(np.float32), (img_w, img_h), interpolation=cv2.INTER_LINEAR)

    run_container = req.task in ("all", "container")
    run_grain = req.task in ("all", "grain")
    run_color = req.task in ("all", "color")
    run_pour = req.task in ("all", "pour")
    run_anchors = req.task in ("all", "anchors", "container", "grain", "pour")

    # Detect rim ellipse when container/color or utensil-prior scale needs it.
    rim_ellipse: EllipseParams | None = None
    rim_inlier_ratio = 0.0
    if img is not None and (run_container or run_color or (run_anchors and req.utensil_hint)):
        if mask is not None and np.any(mask > 0):
            rim_ellipse, rim_inlier_ratio = _fit_ellipse_from_mask(mask)
        if rim_ellipse is None:
            bbox_t = (
                (int(round(req.bbox_xyxy[0])), int(round(req.bbox_xyxy[1])), int(round(req.bbox_xyxy[2])), int(round(req.bbox_xyxy[3])))
                if req.bbox_xyxy is not None
                else None
            )
            rim_ellipse, rim_inlier_ratio = detect_rim_ellipse(img, bbox_xyxy=bbox_t)

    # Scale estimation and hand biometrics.
    scale: ScaleEstimate | None = None
    hand_vol: HandVolumeEstimate | None = None
    anchors: list[AnchorEstimate] = []

    if run_anchors:
        if req.known_mm_per_px is not None:
            sig_known = (
                req.known_sigma_mm_per_px
                if req.known_sigma_mm_per_px is not None
                else 0.05 * req.known_mm_per_px
            )
            anchors.append(
                AnchorEstimate(
                    name="known_mm_per_px",
                    mm_per_px=req.known_mm_per_px,
                    sigma_mm_per_px=sig_known,
                    confidence=0.95,
                    source="known",
                )
            )

        landmarks = req.hand_landmarks_px
        if landmarks is None and img is not None:
            landmarks = try_detect_hand_landmarks(img)
        if landmarks:
            hand_anchors, hand_vol = estimate_from_hand_landmarks(
                landmarks,
                image_shape=img.shape if img is not None else None,
                known_mm_per_px=req.known_mm_per_px,
                known_sigma_mm_per_px=req.known_sigma_mm_per_px,
            )
            anchors.extend(hand_anchors)

        target_depth = _depth_at_bbox(depth_map, req.bbox_xyxy)
        for det in req.anchor_detections:
            prior = lookup_anchor_prior(det.label)
            nom_mm = det.nominal_mm if det.nominal_mm is not None else (prior[0] if prior else None)
            sig_mm = det.sigma_mm if det.sigma_mm is not None else (prior[1] if prior else None)
            if nom_mm is None or sig_mm is None:
                warnings.append(f"Unknown anchor label {det.label!r}; skipped")
                continue

            px_size = det.px_size
            if px_size is None and det.bbox_xyxy is not None:
                px_size = max(
                    abs(det.bbox_xyxy[2] - det.bbox_xyxy[0]),
                    abs(det.bbox_xyxy[3] - det.bbox_xyxy[1]),
                )
            if px_size is None or px_size <= 1.0:
                continue

            s_est = nom_mm / px_size
            sigma_px = max(2.0, 0.03 * px_size)
            sigma_s = s_est * math.hypot(sig_mm / nom_mm, sigma_px / px_size)
            z_anchor = det.depth_m if det.depth_m is not None else _depth_at_bbox(depth_map, det.bbox_xyxy)
            if z_anchor is not None and target_depth is not None and z_anchor > 0.0 and target_depth > 0.0:
                s_est, sigma_s = transfer_scale_by_depth(s_est, sigma_s, z_anchor, target_depth)

            anchors.append(
                AnchorEstimate(
                    name=det.label,
                    mm_per_px=s_est,
                    sigma_mm_per_px=sigma_s,
                    px_measured=float(px_size),
                    nominal_mm=float(nom_mm),
                    confidence=det.confidence,
                    source="detection",
                )
            )

        # Fallback soft class prior from detected rim only if no external anchors exist.
        if not anchors and rim_ellipse is not None and (req.utensil_hint or req.object_prompt):
            u_name, u_prior = resolve_utensil_prior(req.utensil_hint or req.object_prompt)
            nom_diam_cm = u_prior.get("nominal_diameter_cm")
            if nom_diam_cm and rim_ellipse.a > 2.0:
                diam_px = 2.0 * rim_ellipse.a
                s_prior = (float(nom_diam_cm) * 10.0) / diam_px
                anchors.append(
                    AnchorEstimate(
                        name=f"{u_name}_rim_prior",
                        mm_per_px=s_prior,
                        sigma_mm_per_px=0.14 * s_prior,
                        px_measured=diam_px,
                        nominal_mm=float(nom_diam_cm) * 10.0,
                        confidence=0.48,
                        source="utensil_rim",
                    )
                )
                warnings.append(
                    f"Scale inferred solely from {u_name!r} diameter prior; volume uncertainty is elevated."
                )

        scale = fuse_scale_anchors(anchors)
        if scale is not None and landmarks and hand_vol is not None and req.known_mm_per_px is None:
            _, hand_vol = estimate_from_hand_landmarks(
                landmarks,
                image_shape=img.shape if img is not None else None,
                known_mm_per_px=scale.mm_per_px,
                known_sigma_mm_per_px=scale.sigma_mm_per_px,
            )

    # Container sizing and volume estimation.
    container_est: ContainerEstimate | None = None
    if run_container:
        u_class, u_prior = resolve_utensil_prior(req.utensil_hint or req.object_prompt)
        shape = str(u_prior.get("shape", "frustum"))
        if rim_ellipse is not None and scale is not None:
            diameter_cm = (2.0 * rim_ellipse.a * scale.mm_per_px) / 10.0
            rel_r_err = math.hypot(
                scale.sigma_mm_per_px / max(scale.mm_per_px, 1e-9),
                max(0.02, 0.05 * (1.0 - rim_inlier_ratio)),
            )
            r_t_cm = 0.5 * diameter_cm
            sigma_r_cm = r_t_cm * rel_r_err

            depth_ratio = float(u_prior.get("depth_ratio", 0.45))
            height_cm = depth_ratio * diameter_cm
            sigma_h_cm = 0.15 * height_cm

            fill_frac = req.fill_fraction if req.fill_fraction is not None else 0.5
            sigma_fill = 0.06 if req.fill_fraction is not None else 0.22

            # Use depth map inside vs outside rim if metric depth is available.
            if depth_map is not None and img is not None:
                inside_mask = _ellipse_interior_mask(img.shape[:2], rim_ellipse, shrink=0.55) > 0
                outer_ring = (
                    _ellipse_interior_mask(img.shape[:2], rim_ellipse, shrink=1.18) > 0
                ) & (~(_ellipse_interior_mask(img.shape[:2], rim_ellipse, shrink=0.92) > 0))
                z_in = depth_map[inside_mask & np.isfinite(depth_map) & (depth_map > 0)]
                z_rim = depth_map[outer_ring & np.isfinite(depth_map) & (depth_map > 0)]
                if len(z_in) >= 20 and len(z_rim) >= 20:
                    dz_cm = float(np.median(z_in) - np.median(z_rim)) * 100.0
                    if 0.3 <= dz_cm <= max(height_cm * 1.2, 20.0) and req.fill_fraction is None:
                        fill_frac = float(np.clip(1.0 - (dz_cm / max(height_cm, 1e-3)), 0.05, 0.98))
                        sigma_fill = 0.12

            if shape == "flat":
                cap_ml, sigma_cap_ml, fill_ml, sigma_fill_ml = 0.0, 0.0, 0.0, 0.0
            elif "spoon" in u_class:
                width_cm = diameter_cm * (rim_ellipse.b / rim_ellipse.a)
                cap_ml = spoon_ellipsoid_volume(diameter_cm, width_cm, height_cm)
                sigma_cap_ml = cap_ml * math.hypot(2.0 * rel_r_err, 0.18)
                fill_ml = cap_ml * fill_frac
                sigma_fill_ml = fill_ml * math.hypot(sigma_cap_ml / max(cap_ml, 1e-6), sigma_fill / max(fill_frac, 1e-6))
            else:
                geom_shape = shape if shape in ("frustum", "spherical_cap", "cylinder", "cone") else "frustum"
                base_ratio = u_prior.get("base_ratio")
                r_b_cm = (r_t_cm * float(base_ratio)) if (geom_shape == "frustum" and base_ratio is not None) else None
                cap_ml, sigma_cap_ml, fill_ml, sigma_fill_ml = container_volume_with_sigma(
                    geom_shape,
                    r_t_cm,
                    height_cm,
                    r_b=r_b_cm,
                    fill_fraction=fill_frac,
                    sigma_r=sigma_r_cm,
                    sigma_h=sigma_h_cm,
                    sigma_fill=sigma_fill,
                )

            c_conf = max(0.20, min(0.92, scale.confidence * (0.65 + 0.35 * rim_inlier_ratio)))
            container_est = ContainerEstimate(
                utensil_class=u_class,
                diameter_cm=float(diameter_cm),
                height_cm=float(height_cm),
                capacity_ml=float(cap_ml),
                fill_fraction=float(fill_frac),
                fill_ml=float(fill_ml),
                sigma_ml=float(sigma_fill_ml),
                confidence=float(c_conf),
                sigma_capacity_ml=float(sigma_cap_ml),
                shape=shape,
                rim_ellipse=rim_ellipse.as_list(),
            )
        elif img is not None:
            warnings.append("Could not detect container rim ellipse or scale for container sizing.")

    # Grain / cut size estimation.
    grain_est: GrainEstimate | None = None
    if run_grain and img is not None:
        roi_box = req.roi_bbox_xyxy or req.bbox_xyxy
        grain_est = estimate_grain_or_cut_size(
            img,
            mask=mask if roi_box is None else None,
            bbox_xyxy=roi_box,
            mm_per_px=scale.mm_per_px if scale is not None else None,
            sigma_mm_per_px=scale.sigma_mm_per_px if scale is not None else None,
            expected_feature_mm=req.expected_feature_mm,
            ingredient_hint=req.ingredient_hint,
        )

    # Color & doneness estimation.
    color_est: ColorEstimate | None = None
    if run_color and img is not None:
        color_mask: np.ndarray | None = None
        if mask is not None and np.any(mask > 0):
            color_mask = mask
        elif rim_ellipse is not None:
            color_mask = _ellipse_interior_mask(img.shape[:2], rim_ellipse, shrink=0.75)
        elif req.roi_bbox_xyxy is not None:
            color_mask = _bbox_mask(img.shape[:2], req.roi_bbox_xyxy)
        elif req.bbox_xyxy is not None:
            color_mask = _bbox_mask(img.shape[:2], req.bbox_xyxy)

        # White balance from the counter around the pan, not from the food: gray-world over the food
        # itself erases its hue. Falls back to the food region when the ring is not usable.
        reference_mask: np.ndarray | None = None
        if rim_ellipse is not None:
            reference_mask = surround_reference_mask(
                img, rim_ellipse.cx, rim_ellipse.cy, rim_ellipse.a, rim_ellipse.b,
                math.degrees(rim_ellipse.angle_rad),
            )
        if reference_mask is None:
            warnings.append("No usable surround around the pan; colour white-balanced over the food itself.")

        lab, gains, spec_frac = mean_lab(img, mask=color_mask, reference_mask=reference_mask)
        prog = None
        if req.start_lab is not None and req.done_lab is not None:
            prog = doneness_progress(lab, req.start_lab, req.done_lab)
        color_est = ColorEstimate(
            lab=lab,
            white_balance_gains=gains,
            white_balance_reference="surround" if reference_mask is not None else "self",
            specular_fraction=spec_frac,
            doneness_progress=prog,
        )

    # Pour / scoop estimation.
    pour_est: PourEstimate | None = None
    if run_pour:
        if req.pour_widths_px is not None and req.clip_timestamps:
            if scale is not None:
                pour_est = integrate_pour_stream(
                    req.pour_widths_px,
                    req.clip_timestamps,
                    scale.mm_per_px,
                    viscosity_class=req.viscosity_class,
                    sigma_mm_per_px=scale.sigma_mm_per_px,
                )
            else:
                warnings.append("Cannot integrate pour widths without scale estimate.")
        elif req.scoop_signal is not None and req.clip_timestamps:
            pour_est = count_scoops(
                req.scoop_signal,
                req.clip_timestamps,
                unit_ml=req.scoop_unit_ml or 15.0,
                unit_sigma_ml=req.scoop_unit_sigma_ml or 3.0,
            )
        elif len(req.clip_frames_b64) >= 2 and scale is not None:
            frames = [decode_image_b64(b) for b in req.clip_frames_b64]
            ts = (
                req.clip_timestamps
                if len(req.clip_timestamps) == len(frames)
                else [0.5 * i for i in range(len(frames))]
            )
            pour_est = estimate_pour_from_frames(
                frames,
                ts,
                scale.mm_per_px,
                roi_bbox_xyxy=req.roi_bbox_xyxy or req.bbox_xyxy,
                viscosity_class=req.viscosity_class,
                sigma_mm_per_px=scale.sigma_mm_per_px,
            )

    backend_literal = "gpu_sam_da3" if backend_name == "gpu_sam_da3" else "cpu"
    return GeometryResponse(
        backend=backend_literal,
        scale=scale,
        container=container_est,
        hand_volume=hand_vol,
        grain=grain_est,
        pour=pour_est,
        color=color_est,
        warnings=warnings,
    )
