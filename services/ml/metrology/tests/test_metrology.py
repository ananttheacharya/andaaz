"""Comprehensive unit and contract tests for ``andaaz_metrology`` and ``geometry_container``."""

from __future__ import annotations

import ast
import importlib.util
import json
import math
from pathlib import Path

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from andaaz_metrology.color import (
    browning_rate,
    ciede2000,
    doneness_progress,
    gray_world_white_balance,
    mean_lab,
    surround_reference_mask,
)
from andaaz_metrology.ellipse import (
    EllipseParams,
    detect_rim_ellipse,
    fit_ellipse_direct,
    fit_ellipse_ransac,
)
from andaaz_metrology.grain import estimate_grain_or_cut_size, laplacian_sharpness
from andaaz_metrology.measure import encode_image_b64, measure_request
from andaaz_metrology.plane import (
    backproject_to_plane,
    fit_circle_2d,
    fit_circle_on_plane,
    transfer_scale_by_depth,
)
from andaaz_metrology.pour import (
    VISCOSITY_COEFF,
    count_scoops,
    estimate_fill_delta,
    estimate_pour_from_frames,
    integrate_pour_stream,
)
from andaaz_metrology.scale_anchors import (
    estimate_from_hand_landmarks,
    fuse_scale_anchors,
    try_detect_hand_landmarks,
)
from andaaz_metrology.schemas import AnchorDetection, AnchorEstimate, GeometryRequest
from andaaz_metrology.volume import (
    cone_fill_volume,
    cone_volume,
    container_volume_with_sigma,
    cylinder_fill_volume,
    cylinder_volume,
    fill_fraction_for_volume,
    frustum_fill_volume,
    frustum_volume,
    spherical_cap_fill_volume,
    spherical_cap_volume,
    spoon_ellipsoid_volume,
)

REPO_ROOT = Path(__file__).resolve().parents[4]


def _make_sample_ellipse_points(
    cx: float,
    cy: float,
    a: float,
    b: float,
    angle_rad: float,
    n_inliers: int = 120,
    noise_std: float = 0.6,
    seed: int = 7,
) -> np.ndarray:
    rng = np.random.default_rng(seed)
    t = np.linspace(0.0, 2.0 * math.pi, n_inliers, endpoint=False)
    x_local = a * np.cos(t)
    y_local = b * np.sin(t)
    cos_a = math.cos(angle_rad)
    sin_a = math.sin(angle_rad)
    x = cx + x_local * cos_a - y_local * sin_a + rng.normal(0.0, noise_std, size=n_inliers)
    y = cy + x_local * sin_a + y_local * cos_a + rng.normal(0.0, noise_std, size=n_inliers)
    return np.column_stack([x, y])


def _make_hand_landmarks(
    origin_xy: tuple[float, float] = (100.0, 300.0),
    palm_px: float = 164.0,
    cupped: bool = False,
) -> list[list[float]]:
    """Build synthetic 21-point MediaPipe hand landmarks in pixels."""
    ox, oy = origin_xy
    # Nominal proportions relative to palm width (MCP 5 to MCP 17).
    pts = [[0.0, 0.0]] * 21
    pts[0] = [ox + 0.5 * palm_px, oy + 1.15 * palm_px]  # wrist
    pts[1] = [ox + 0.1 * palm_px, oy + 0.90 * palm_px]
    pts[2] = [ox - 0.1 * palm_px, oy + 0.65 * palm_px]
    pts[3] = [ox - 0.2 * palm_px, oy + 0.45 * palm_px]
    pts[4] = [ox - 0.25 * palm_px, oy + 0.25 * palm_px]

    # MCPs 5, 9, 13, 17 span palm_px horizontally.
    pts[5] = [ox, oy]
    pts[9] = [ox + 0.33 * palm_px, oy - 0.02 * palm_px]
    pts[13] = [ox + 0.67 * palm_px, oy]
    pts[17] = [ox + palm_px, oy + 0.03 * palm_px]

    # Index finger length ~ 72/82 * palm_px = 0.878 * palm_px.
    idx_len = (72.0 / 82.0) * palm_px
    if cupped:
        # Curled fingers near palm center.
        for base_idx, bx in [(5, ox), (9, ox + 0.33 * palm_px), (13, ox + 0.67 * palm_px), (17, ox + palm_px)]:
            pts[base_idx + 1] = [bx, oy + 0.15 * palm_px]
            pts[base_idx + 2] = [bx, oy + 0.32 * palm_px]
            pts[base_idx + 3] = [bx, oy + 0.42 * palm_px]
    else:
        for base_idx, bx, scale in [
            (5, ox, idx_len),
            (9, ox + 0.33 * palm_px, 1.08 * idx_len),
            (13, ox + 0.67 * palm_px, 0.98 * idx_len),
            (17, ox + palm_px, 0.78 * idx_len),
        ]:
            pts[base_idx + 1] = [bx, oy - 0.42 * scale]
            pts[base_idx + 2] = [bx, oy - 0.74 * scale]
            pts[base_idx + 3] = [bx, oy - scale]
    return pts


def test_ellipse_direct_and_ransac_with_gross_outliers() -> None:
    rng = np.random.default_rng(123)
    cx_gt, cy_gt, a_gt, b_gt, ang_gt = 220.0, 165.0, 95.0, 52.0, 0.42
    clean = _make_sample_ellipse_points(cx_gt, cy_gt, a_gt, b_gt, ang_gt, n_inliers=130, noise_std=0.4)

    direct = fit_ellipse_direct(clean)
    assert direct is not None
    assert abs(direct.cx - cx_gt) < 1.0
    assert abs(direct.cy - cy_gt) < 1.0
    assert abs(direct.a - a_gt) < 1.5
    assert abs(direct.b - b_gt) < 1.5

    # Add 35% gross outliers (~70 points scattered across frame).
    outliers = rng.uniform([20.0, 20.0], [440.0, 340.0], size=(70, 2))
    mixed = np.vstack([clean, outliers])
    ransac_ell, ratio = fit_ellipse_ransac(mixed, n_iters=300, inlier_thresh_px=2.5, seed=42)
    assert ransac_ell is not None
    assert ratio > 0.55
    assert abs(ransac_ell.cx - cx_gt) < 2.0
    assert abs(ransac_ell.cy - cy_gt) < 2.0
    assert abs(ransac_ell.a - a_gt) < 3.0
    assert abs(ransac_ell.b - b_gt) < 3.0

    # Canonical EllipseParams normalizes a >= b and angle_rad in [-pi/2, pi/2).
    swapped = EllipseParams(cx=10.0, cy=20.0, a=5.0, b=12.0, angle_rad=0.1)
    assert swapped.a == 12.0
    assert swapped.b == 5.0
    assert -math.pi / 2.0 <= swapped.angle_rad < math.pi / 2.0


def test_detect_rim_ellipse_prefers_upper_rim() -> None:
    img = np.full((360, 480, 3), 35, dtype=np.uint8)
    # Draw tilted bowl: upper rim ellipse centered at (240, 130) and smaller base arc at (240, 235).
    cv2.ellipse(img, (240, 130), (110, 42), 0, 0, 360, (225, 225, 225), 3)
    cv2.ellipse(img, (240, 235), (72, 26), 0, 0, 180, (190, 190, 190), 3)
    cv2.line(img, (130, 130), (168, 235), (190, 190, 190), 2)
    cv2.line(img, (350, 130), (312, 235), (190, 190, 190), 2)

    ell, ratio = detect_rim_ellipse(img, bbox_xyxy=(110, 75, 370, 275))
    assert ell is not None
    assert ratio > 0.25
    assert abs(ell.cx - 240.0) < 8.0
    assert ell.cy < 175.0
    assert abs(ell.a - 110.0) < 12.0


def test_volume_exact_formulas_inverse_and_sigma_propagation() -> None:
    # Cylinder: V = pi * r^2 * h
    assert cylinder_volume(4.0, 5.0) == pytest.approx(math.pi * 16.0 * 5.0, rel=1e-9)
    assert cylinder_fill_volume(4.0, 2.5) == pytest.approx(0.5 * cylinder_volume(4.0, 5.0), rel=1e-9)

    # Cone: V = (1/3) * pi * r^2 * h, half-height fill is 1/8 volume
    assert cone_volume(3.0, 9.0) == pytest.approx(27.0 * math.pi, rel=1e-9)
    assert cone_fill_volume(3.0, 9.0, 4.5) == pytest.approx(0.125 * cone_volume(3.0, 9.0), rel=1e-9)

    # Frustum: katori r_b=3.75, r_t=5.0, h=4.5 -> ~272.2 ml; full fill matches capacity
    v_frust = frustum_volume(3.75, 5.0, 4.5)
    assert frustum_fill_volume(3.75, 5.0, 4.5, 4.5) == pytest.approx(v_frust, rel=1e-9)
    assert frustum_fill_volume(3.75, 5.0, 4.5, 0.0) == pytest.approx(0.0, abs=1e-12)

    # Spherical cap: hemisphere r=h=6 -> (2/3)*pi*6^3 = 144*pi
    assert spherical_cap_volume(6.0, 6.0) == pytest.approx(144.0 * math.pi, rel=1e-9)
    assert spherical_cap_fill_volume(13.0, 8.0, 8.0) == pytest.approx(
        spherical_cap_volume(13.0, 8.0), rel=1e-9
    )

    # Spoon half-ellipsoid
    assert spoon_ellipsoid_volume(5.0, 3.8, 1.5) == pytest.approx(
        (2.0 / 3.0) * math.pi * 2.5 * 1.9 * 1.5, rel=1e-9
    )

    # Bisection inverse round-trip (< 1e-3 error) for all shapes
    for shape, kw in [
        ("frustum", {"r_b": 3.75}),
        ("spherical_cap", {}),
        ("cylinder", {}),
        ("cone", {}),
    ]:
        cap, _, _, _ = container_volume_with_sigma(shape, 5.0, 4.5, **kw)
        target = 0.65 * cap
        frac = fill_fraction_for_volume(shape, 5.0, 4.5, target, **kw)
        _, _, recovered_ml, _ = container_volume_with_sigma(shape, 5.0, 4.5, fill_fraction=frac, **kw)
        assert abs(recovered_ml - target) < 1e-3

    # Analytical sigma verification for cylinder: dV/dr = 2*pi*r*h, dV/dh = pi*r^2
    r, h, sr, sh = 5.0, 8.0, 0.2, 0.3
    cap, sig_cap, fill_ml, sig_fill = container_volume_with_sigma(
        "cylinder", r, h, fill_fraction=0.5, sigma_r=sr, sigma_h=sh, sigma_fill=0.05
    )
    expected_cap = math.pi * r * r * h
    expected_sig_cap = math.hypot(2.0 * math.pi * r * h * sr, math.pi * r * r * sh)
    assert cap == pytest.approx(expected_cap, rel=1e-9)
    assert sig_cap == pytest.approx(expected_sig_cap, rel=1e-4)
    assert fill_ml == pytest.approx(0.5 * expected_cap, rel=1e-9)
    assert sig_fill > 0.0


def test_plane_backprojection_circle_fit_and_depth_scale_transfer() -> None:
    fx = fy = 800.0
    cx0, cy0 = 320.0, 240.0
    k_mat = np.array([[fx, 0.0, cx0], [0.0, fy, cy0], [0.0, 0.0, 1.0]], dtype=np.float64)

    # Tilted table plane in OpenCV camera coords (+y down, +z forward), passing through (0.05, 0.12, 0.65).
    tilt = math.radians(30.0)
    n_unit = np.array([0.0, math.cos(tilt), math.sin(tilt)], dtype=np.float64)
    p_center = np.array([0.05, 0.12, 0.65], dtype=np.float64)
    d_coef = -float(np.dot(n_unit, p_center))
    plane_abcd = (float(n_unit[0]), float(n_unit[1]), float(n_unit[2]), d_coef)

    # Build orthonormal basis on plane and generate 3D circle of radius 0.05 m (5 cm katori).
    e1 = np.array([1.0, 0.0, 0.0])
    e2 = np.cross(n_unit, e1)
    r_gt = 0.05
    thetas = np.linspace(0.0, 1.4 * math.pi, 36)  # Partial lower arc
    pts_3d = p_center + r_gt * (np.outer(np.cos(thetas), e1) + np.outer(np.sin(thetas), e2))

    # Project onto camera image plane.
    proj = (k_mat @ pts_3d.T).T
    uv = proj[:, :2] / proj[:, 2:3]

    # Add a ray pointing above horizon (intersects plane behind camera, t < 0) that must be rejected.
    bad_uv = np.array([[cx0, -300.0]], dtype=np.float64)
    uv_all = np.vstack([uv, bad_uv])

    back = backproject_to_plane(uv_all, k_mat, plane_abcd)
    assert len(back) == len(uv)
    assert np.all(back[:, 2] > 0.0)

    center_est, r_est, rmse = fit_circle_on_plane(back, plane_abcd)
    assert np.linalg.norm(center_est - p_center) < 1e-3
    assert abs(r_est - r_gt) / r_gt < 0.02
    assert rmse < 1e-4

    # Direct 2D Taubin fit check.
    cx2, cy2, r2, rmse2 = fit_circle_2d(np.column_stack([10.0 + 4.0 * np.cos(thetas), -3.0 + 4.0 * np.sin(thetas)]))
    assert cx2 == pytest.approx(10.0, abs=1e-6)
    assert cy2 == pytest.approx(-3.0, abs=1e-6)
    assert r2 == pytest.approx(4.0, abs=1e-6)
    assert rmse2 < 1e-6

    # Depth scale transfer + variance propagation.
    s_t, sig_t = transfer_scale_by_depth(0.40, 0.04, z_anchor=0.50, z_target=0.75, sigma_z_rel=0.08)
    assert s_t == pytest.approx(0.60, rel=1e-9)
    expected_sig_t = 0.60 * math.sqrt((0.04 / 0.40) ** 2 + 2.0 * (0.08**2))
    assert sig_t == pytest.approx(expected_sig_t, rel=1e-9)


def test_hand_landmarks_and_outlier_rejecting_scale_fusion() -> None:
    open_lm = _make_hand_landmarks(palm_px=164.0, cupped=False)
    anchors, hand_vol = estimate_from_hand_landmarks(open_lm)
    assert len(anchors) == 2
    assert anchors[0].mm_per_px == pytest.approx(0.5, rel=1e-3)
    assert hand_vol is not None
    assert hand_vol.is_cupped is False
    assert hand_vol.mutthi_ml == pytest.approx(50.0, rel=1e-3)

    cupped_lm = _make_hand_landmarks(palm_px=164.0, cupped=True)
    _, hand_cupped = estimate_from_hand_landmarks(cupped_lm)
    assert hand_cupped is not None and hand_cupped.is_cupped is True

    # MediaPipe not installed in local test env -> graceful None.
    blank = np.zeros((64, 64, 3), dtype=np.uint8)
    assert try_detect_hand_landmarks(blank) is None

    # 3 consistent anchors around 0.50 mm/px + 1 5x rogue anchor (2.50 mm/px).
    pool = [
        AnchorEstimate(name="palm_width", mm_per_px=0.50, sigma_mm_per_px=0.04, confidence=0.8),
        AnchorEstimate(name="index_finger_len", mm_per_px=0.52, sigma_mm_per_px=0.05, confidence=0.75),
        AnchorEstimate(name="gas_burner_medium", mm_per_px=0.49, sigma_mm_per_px=0.05, confidence=0.75),
        AnchorEstimate(name="rogue_katori", mm_per_px=2.50, sigma_mm_per_px=0.20, confidence=0.70),
    ]
    fused = fuse_scale_anchors(pool, outlier_z=2.5)
    assert fused is not None
    assert len(fused.anchors_used) == 3
    assert len(fused.rejected_anchors) == 1
    assert fused.rejected_anchors[0].name == "rogue_katori"
    assert abs(fused.mm_per_px - 0.50) < 0.03


def test_grain_and_cut_size_all_modes_and_nyquist_guard() -> None:
    # 1. Synthetic chopped onion pieces: 10 mm circles -> radius = 10 px at mm_per_px=0.5.
    board = np.full((320, 320, 3), 40, dtype=np.uint8)
    centers = [(60, 60), (140, 65), (225, 60), (70, 150), (155, 155), (240, 150), (80, 240), (180, 245)]
    for cx, cy in centers:
        cv2.circle(board, (cx, cy), 10, (220, 215, 200), -1)

    res_chop = estimate_grain_or_cut_size(board, mm_per_px=0.5, ingredient_hint="onion")
    assert res_chop.mode == "macroscopic_watershed"
    assert not res_chop.nyquist_limited
    assert res_chop.p50_mm is not None
    assert abs(res_chop.p50_mm - 10.0) / 10.0 <= 0.20
    assert res_chop.cut_class == "chopped"

    # Dark spices on light plate polarity check.
    light_plate = np.full((320, 320, 3), 235, dtype=np.uint8)
    for cx, cy in centers:
        cv2.circle(light_plate, (cx, cy), 10, (35, 30, 25), -1)
    res_dark = estimate_grain_or_cut_size(light_plate, mm_per_px=0.5, ingredient_hint="cloves")
    assert res_dark.mode == "macroscopic_watershed"
    assert res_dark.p50_mm is not None
    assert abs(res_dark.p50_mm - 10.0) / 10.0 <= 0.20

    # 2. Synthetic julienned / grated strips (high aspect ratio >= 2.8).
    strips = np.full((320, 320, 3), 35, dtype=np.uint8)
    for y_pos in (50, 100, 150, 200, 250):
        cv2.rectangle(strips, (50, y_pos), (140, y_pos + 10), (230, 160, 60), -1)
    res_strip = estimate_grain_or_cut_size(strips, mm_per_px=0.4, ingredient_hint="carrot")
    assert res_strip.mode == "macroscopic_watershed"
    assert res_strip.aspect_ratio is not None and res_strip.aspect_ratio >= 2.8
    assert res_strip.cut_class in {"grated_fine", "grated_coarse", "julienned"}

    # 3. Synthetic periodic granular texture: wavelength 8 px at mm_per_px=0.1 -> 0.8 mm coarse rava.
    yy, xx = np.mgrid[0:256, 0:256]
    wave = 128.0 + 45.0 * (np.cos(2.0 * math.pi * xx / 8.0) + np.cos(2.0 * math.pi * yy / 8.0))
    rava = np.repeat(np.clip(wave, 0, 255).astype(np.uint8)[:, :, None], 3, axis=2)
    res_fft = estimate_grain_or_cut_size(rava, mm_per_px=0.1, ingredient_hint="rava")
    assert res_fft.mode == "granular_fft"
    assert not res_fft.nyquist_limited
    assert res_fft.p50_mm is not None
    assert abs(res_fft.p50_mm - 0.8) / 0.8 <= 0.20
    assert res_fft.coarseness == "fine"

    # 4. Nyquist-limit guard: blurred image AND coarse mm_per_px=1.0 with expected_feature_mm=0.6 (sugar).
    blurred = cv2.GaussianBlur(rava, (25, 25), 7.0)
    assert laplacian_sharpness(cv2.cvtColor(blurred, cv2.COLOR_BGR2GRAY)) < 35.0
    res_nyq = estimate_grain_or_cut_size(
        blurred, mm_per_px=1.0, expected_feature_mm=0.6, ingredient_hint="sugar"
    )
    assert res_nyq.mode == "nyquist_limited"
    assert res_nyq.nyquist_limited is True
    assert res_nyq.p50_mm is None
    assert res_nyq.confidence <= 0.30

    # Also coarse scale alone on sharp image must refuse sub-Nyquist expected_feature_mm.
    res_nyq_scale = estimate_grain_or_cut_size(
        rava, mm_per_px=1.0, expected_feature_mm=0.6, ingredient_hint="sugar"
    )
    assert res_nyq_scale.nyquist_limited is True
    assert res_nyq_scale.p50_mm is None
    assert res_nyq_scale.confidence <= 0.30

    # 5. Pure uniform and pure white noise images must NOT hallucinate grain size.
    uniform = np.full((200, 200, 3), 120, dtype=np.uint8)
    res_uni = estimate_grain_or_cut_size(uniform, mm_per_px=0.2)
    assert res_uni.p50_mm is None

    rng = np.random.default_rng(99)
    noise_img = np.clip(rng.normal(128.0, 20.0, size=(200, 200, 3)), 0, 255).astype(np.uint8)
    res_noise = estimate_grain_or_cut_size(noise_img, mm_per_px=0.2)
    assert res_noise.p50_mm is None


def test_pour_stream_delta_scoops_and_frame_fallback() -> None:
    # 4 mm stream for 3 s in oil (k_v=0.65), v_eff=70 cm/s, mm_per_px=0.5 -> widths_px=8.0.
    mm_per_px = 0.5
    widths_px = [8.0] * 7
    ts = [0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0]
    pour = integrate_pour_stream(widths_px, ts, mm_per_px, viscosity_class="oil", v_eff_cm_s=70.0)
    expected_ml = VISCOSITY_COEFF["oil"] * math.pi * (0.2**2) * 70.0 * 3.0
    assert abs(pour.ml - expected_ml) / expected_ml < 0.01
    assert pour.sigma_ml >= 0.35 * pour.ml
    assert pour.duration_s == pytest.approx(3.0)

    # Fill delta.
    delta = estimate_fill_delta(40.0, 75.0, 3.0, 4.0)
    assert delta.ml == pytest.approx(35.0)
    assert delta.sigma_ml == pytest.approx(5.0)
    assert delta.method == "fill_delta"

    # Scoop peak counting: 3 clear Gaussian peaks separated by >= 2 s.
    t_sig = np.linspace(0.0, 10.0, 101)
    sig = (
        np.exp(-((t_sig - 2.0) / 0.25) ** 2)
        + np.exp(-((t_sig - 5.0) / 0.25) ** 2)
        + np.exp(-((t_sig - 8.0) / 0.25) ** 2)
    )
    scoops = count_scoops(sig.tolist(), t_sig.tolist(), unit_ml=15.0, unit_sigma_ml=2.5)
    assert scoops.method == "scoop_count"
    assert scoops.scoop_count == 3
    assert scoops.ml == pytest.approx(45.0)

    # Frame differencing fallback with synthetic vertical liquid stream.
    frames: list[np.ndarray] = []
    for idx in range(5):
        fr = np.full((180, 180, 3), 40, dtype=np.uint8)
        if 1 <= idx <= 3:
            cv2.rectangle(fr, (86, 20), (94, 155), (210, 210, 210), -1)
        frames.append(fr)
    fr_pour = estimate_pour_from_frames(frames, [0.0, 0.5, 1.0, 1.5, 2.0], mm_per_px=0.5)
    assert fr_pour is not None
    assert fr_pour.ml > 0.0


def test_ciede2000_sharma_2005_and_specular_color_doneness() -> None:
    # Exact published pairs from Sharma, Wu, Dalal (2005) Table 1.
    sharma_pairs = [
        ((50.0, 2.6772, -79.7751), (50.0, 0.0, -82.7485), 2.0425),
        ((50.0, 3.1571, -77.2803), (50.0, 0.0, -82.7485), 2.8615),
        ((50.0, 2.8361, -74.0200), (50.0, 0.0, -82.7485), 3.4412),
        ((50.0, -1.3802, -84.2814), (50.0, 0.0, -82.7485), 1.0000),
        ((50.0, 2.4900, -0.0010), (50.0, -2.4900, 0.0009), 7.1792),
        ((60.2574, -34.0099, 36.2677), (60.4626, -34.1751, 39.4387), 1.2644),
        ((2.0776, 0.0795, -1.1350), (0.9033, -0.0636, -0.5514), 0.9082),
    ]
    for lab1, lab2, expected in sharma_pairs:
        assert abs(ciede2000(lab1, lab2) - expected) < 1e-3

    # Specular masking: warm yellow-brown food with 15% bright white steel glare patch.
    food = np.full((100, 100, 3), (45, 130, 175), dtype=np.uint8)
    food[:15, :] = (255, 255, 255)
    _, gains, spec_frac = gray_world_white_balance(food)
    assert len(gains) == 3
    assert all(0.6 <= g <= 1.6 for g in gains)
    assert spec_frac == pytest.approx(0.15, abs=0.02)

    lab_with_glare, _, _ = mean_lab(food)
    food_clean = np.full((100, 100, 3), (45, 130, 175), dtype=np.uint8)
    lab_clean, _, _ = mean_lab(food_clean)
    assert ciede2000(lab_with_glare, lab_clean) < 1.0

    # Doneness monotonicity and browning rate.
    start = [72.0, 2.0, 15.0]
    mid = [58.0, 8.0, 24.0]
    done = [42.0, 14.0, 32.0]
    p_start = doneness_progress(start, start, done)
    p_mid = doneness_progress(mid, start, done)
    p_done = doneness_progress(done, start, done)
    assert p_start == pytest.approx(0.0, abs=1e-6)
    assert 0.0 < p_mid < 1.0
    assert p_done == pytest.approx(1.0, abs=1e-6)
    assert doneness_progress(start, start, start) == pytest.approx(1.0)
    assert browning_rate([start, mid, done], [0.0, 60.0, 120.0]) > 5.0


# --- surround-referenced white balance -----------------------------------------------------------
# A pan seen from above on a neutral grey counter. The same frame is drawn on the phone
# (android/.../VisionTest.kt, panColourMatchesThePipelinesSurroundMeanLab); keep the two in step.
_PAN_W, _PAN_H = 320, 240
_PAN_CX, _PAN_CY, _PAN_A, _PAN_B = 160, 120, 80, 48
_COUNTER = (170, 170, 170)
_WARM = (0.8, 1.0, 1.1)  # tungsten-ish cast on B, G, R; the carrot's red stays below 255
_CARROT = (40, 120, 230)  # raw grated carrot, orange
_HALWA = (45, 60, 170)  # gajar halwa, red-brown
_GREEN = (90, 140, 60)


def _lit(bgr: tuple[int, int, int], light: tuple[float, float, float]) -> tuple[int, int, int]:
    return tuple(int(min(255, round(c * k))) for c, k in zip(bgr, light, strict=True))  # type: ignore[return-value]


def _pan_scene(food: tuple[int, int, int], light: tuple[float, float, float] = (1.0, 1.0, 1.0)) -> np.ndarray:
    img = np.full((_PAN_H, _PAN_W, 3), _lit(_COUNTER, light), dtype=np.uint8)
    c = (_PAN_CX, _PAN_CY)
    cv2.ellipse(img, c, (_PAN_A, _PAN_B), 0, 0, 360, _lit((60, 60, 60), light), -1)  # wall
    cv2.ellipse(img, c, (72, 43), 0, 0, 360, _lit(food, light), -1)  # contents
    cv2.ellipse(img, c, (_PAN_A, _PAN_B), 0, 0, 360, _lit((215, 215, 215), light), 3)  # rim
    return img


def _pan_interior() -> np.ndarray:
    m = np.zeros((_PAN_H, _PAN_W), dtype=np.uint8)
    cv2.ellipse(m, (_PAN_CX, _PAN_CY), (60, 36), 0, 0, 360, 255, -1)  # rim x 0.75, as measure.py
    return m


def _true_lab(bgr: tuple[int, int, int]) -> list[float]:
    px = np.array([[bgr]], dtype=np.float32) / 255.0
    return [float(v) for v in cv2.cvtColor(px, cv2.COLOR_BGR2Lab)[0, 0]]


def _pan_lab(img: np.ndarray, mode: str) -> list[float]:
    ref = None
    if mode == "surround":
        ref = surround_reference_mask(img, _PAN_CX, _PAN_CY, _PAN_A, _PAN_B)
        assert ref is not None
    return mean_lab(img, _pan_interior(), reference_mask=ref)[0]


def _hue_deg(lab: list[float]) -> float:
    return math.degrees(math.atan2(lab[2], lab[1])) % 360.0


def test_surround_white_balance_keeps_the_foods_hue() -> None:
    # Gray-world over the food itself erases a uniform food's colour entirely; the surround keeps it.
    green = _pan_scene(_GREEN)
    self_green = _pan_lab(green, "self")
    assert abs(self_green[1]) < 0.1 and abs(self_green[2]) < 0.1
    assert ciede2000(_pan_lab(green, "surround"), _true_lab(_GREEN)) < 0.5

    # Under neutral light the surround mode returns the food's true colour.
    for food in (_CARROT, _HALWA):
        assert ciede2000(_pan_lab(_pan_scene(food), "surround"), _true_lab(food)) < 0.5

    # Raw orange carrot vs red-brown halwa under a warm light cast.
    true_de = ciede2000(_true_lab(_CARROT), _true_lab(_HALWA))  # ~25
    carrot = {m: _pan_lab(_pan_scene(_CARROT, _WARM), m) for m in ("self", "surround")}
    halwa = {m: _pan_lab(_pan_scene(_HALWA, _WARM), m) for m in ("self", "surround")}
    # Surround: the cast is removed, colours land within ~2.5 dE00 of the truth, and the hue gap survives.
    for got, food in ((carrot["surround"], _CARROT), (halwa["surround"], _HALWA)):
        assert ciede2000(got, _true_lab(food)) < 2.5
        assert abs(_hue_deg(got) - _hue_deg(_true_lab(food))) < 3.0
    assert abs(ciede2000(carrot["surround"], halwa["surround"]) - true_de) < 1.5
    # Self: both are pushed toward grey (carrot loses its red entirely), so they look far closer than they are.
    assert carrot["self"][1] < 0.0 < carrot["surround"][1] - 30.0
    assert ciede2000(carrot["self"], halwa["self"]) < true_de - 5.0

    # Steel glare in the ring is excluded from the reference.
    glare = _pan_scene(_HALWA)
    glare[150:200, 250:310] = (255, 255, 255)
    assert ciede2000(_pan_lab(glare, "surround"), _true_lab(_HALWA)) < 0.5


def test_surround_reference_mask_is_clipped_and_falls_back_when_unusable() -> None:
    img = _pan_scene(_HALWA)
    ring = surround_reference_mask(img, _PAN_CX, _PAN_CY, _PAN_A, _PAN_B)
    assert ring is not None and ring.shape == img.shape[:2]
    full = math.pi * _PAN_A * _PAN_B * (1.6**2 - 1.15**2)
    assert 0.9 * full < np.count_nonzero(ring) < 1.1 * full
    assert ring[_PAN_CY, _PAN_CX] == 0  # nothing of the pan itself
    # A pan near the edge: the ring is clipped to the frame but still usable.
    edge = surround_reference_mask(img, 20, _PAN_CY, _PAN_A, _PAN_B)
    assert edge is not None and np.count_nonzero(edge) < np.count_nonzero(ring)
    # A pan that fills the frame leaves no surround.
    assert surround_reference_mask(img, _PAN_CX, _PAN_CY, 300, 200) is None


def test_measure_request_colour_uses_the_surround() -> None:
    img = _pan_scene(_HALWA, _WARM)
    req = GeometryRequest(image_b64=encode_image_b64(img, ext=".png"), task="color",
                          bbox_xyxy=[70, 62, 250, 178])
    resp = measure_request(req)
    assert resp.color is not None
    assert resp.color.white_balance_reference == "surround"
    assert ciede2000(resp.color.lab, _true_lab(_HALWA)) < 3.0

    # Pan filling the frame: falls back to gray-world over the food and says so.
    crop = img[85:155, 115:205]
    resp = measure_request(GeometryRequest(image_b64=encode_image_b64(crop, ext=".png"), task="color",
                                           roi_bbox_xyxy=[10, 10, 80, 60]))
    assert resp.color is not None
    assert resp.color.white_balance_reference == "self"
    assert any("surround" in w for w in resp.warnings)


def test_measure_request_and_geometry_container_fastapi(monkeypatch: pytest.MonkeyPatch) -> None:
    app_path = REPO_ROOT / "services" / "ml" / "geometry_container" / "app.py"
    spec = importlib.util.spec_from_file_location("geometry_container_app", str(app_path))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    client = TestClient(mod.app)
    ping_r = client.get("/ping")
    assert ping_r.status_code == 200
    assert ping_r.json() == {"status": "ok", "backend": "cpu", "device": "cpu"}

    # Synthetic katori with chopped onion pieces.
    img = np.full((320, 420, 3), 35, dtype=np.uint8)
    cv2.ellipse(img, (210, 160), (100, 65), 0, 0, 360, (220, 220, 220), 4)
    cv2.ellipse(img, (210, 160), (94, 59), 0, 0, 360, (55, 50, 45), -1)
    for px, py in [(175, 145), (205, 140), (235, 150), (190, 175), (225, 175)]:
        cv2.circle(img, (px, py), 9, (225, 210, 195), -1)

    req = GeometryRequest(
        image_b64=encode_image_b64(img),
        task="all",
        utensil_hint="katori",
        ingredient_hint="onion",
        bbox_xyxy=[95, 80, 325, 240],
        anchor_detections=[AnchorDetection(label="katori", px_size=200.0, confidence=0.8)],
        hand_landmarks_px=_make_hand_landmarks(palm_px=164.0, cupped=True),
        fill_fraction=0.6,
    )
    direct_resp = measure_request(req)
    assert direct_resp.backend == "cpu"
    assert direct_resp.scale is not None
    assert direct_resp.container is not None
    assert direct_resp.hand_volume is not None
    assert direct_resp.grain is not None
    assert direct_resp.color is not None
    assert direct_resp.color.white_balance_reference == "surround"

    # Auth off -> 200.
    inv_open = client.post("/invocations", json=req.model_dump())
    assert inv_open.status_code == 200
    assert inv_open.json()["container"]["utensil_class"] == "katori"

    # Auth enabled -> 401 without/wrong token, 200 with right token.
    monkeypatch.setenv("ANDAAZ_GEOMETRY_TOKEN", "super-secret-token")
    assert client.post("/invocations", json=req.model_dump()).status_code == 401
    assert (
        client.post(
            "/invocations",
            json=req.model_dump(),
            headers={"Authorization": "Bearer wrong-token"},
        ).status_code
        == 401
    )
    ok_resp = client.post(
        "/measure",
        json=req.model_dump(),
        headers={"Authorization": "Bearer super-secret-token"},
    )
    assert ok_resp.status_code == 200

    # Clip frames > 16 rejected with 422.
    too_many = req.model_copy(update={"clip_frames_b64": [req.image_b64 or ""] * 17})
    assert (
        client.post(
            "/invocations",
            json=too_many.model_dump(),
            headers={"Authorization": "Bearer super-secret-token"},
        ).status_code
        == 422
    )

    # Oversized payload > 12 MB rejected with 413.
    oversized = b"{" + b" " * (mod.MAX_PAYLOAD_BYTES + 16) + b"}"
    assert (
        client.post(
            "/invocations",
            content=oversized,
            headers={"Authorization": "Bearer super-secret-token", "Content-Type": "application/json"},
        ).status_code
        == 413
    )

    # Requesting CUDA gracefully falls back to CPU when no GPU/torch available.
    fallback_engine = mod.SamDepthEngine(device="cuda")
    assert fallback_engine.backend_name == "cpu"
    assert fallback_engine.device == "cpu"

    # Synthetic GPU mask + depth_map integration into measure_request.
    mask = np.zeros(img.shape[:2], dtype=np.uint8)
    cv2.ellipse(mask, (210, 160), (100, 65), 0, 0, 360, 255, -1)
    depth_map = np.full(img.shape[:2], 0.50, dtype=np.float32)
    depth_map[mask > 0] = 0.515  # 1.5 cm empty headspace from rim
    gpu_resp = measure_request(
        req.model_copy(update={"fill_fraction": None}),
        backend_name="gpu_sam_da3",
        depth_map=depth_map,
        mask=mask,
    )
    assert gpu_resp.backend == "gpu_sam_da3"
    assert gpu_resp.container is not None
    assert 0.4 <= gpu_resp.container.fill_fraction <= 0.85


def test_colab_notebook_valid_nbformat_and_python_syntax() -> None:
    nb_path = REPO_ROOT / "notebooks" / "colab_geometry_worker.ipynb"
    assert nb_path.exists()
    data = json.loads(nb_path.read_text(encoding="utf-8"))
    assert data["nbformat"] == 4
    assert data["nbformat_minor"] == 5
    assert len(data["cells"]) == 6
    assert data["cells"][0]["cell_type"] == "markdown"

    code_cells = [c for c in data["cells"] if c["cell_type"] == "code"]
    assert len(code_cells) == 5
    for cell in code_cells:
        src = "".join(cell["source"])
        ast.parse(src)
