"""The bowl profile fit recovers known bowls from rendered outlines (no SAM, no GPU needed)."""
import numpy as np
import pytest

pytest.importorskip("scipy")
pytest.importorskip("fastapi")
from tools.bowl_ai import Rim, View, capacity_ml, fit_profile, measure, silhouette  # noqa: E402


def camera(az_deg: float, elev_deg: float, dist: float = 0.35) -> View:
    az, el = np.radians(az_deg), np.radians(elev_deg)
    pos = np.array([dist * np.cos(el) * np.sin(az), dist * np.sin(el), dist * np.cos(el) * np.cos(az)])
    back = pos - np.array([0, -0.015, 0])
    back /= np.linalg.norm(back)
    right = np.cross([0, 1, 0], back)
    right /= np.linalg.norm(right)
    up = np.cross(back, right)
    pose = np.eye(4)
    pose[:3, 0], pose[:3, 1], pose[:3, 2], pose[:3, 3] = right, up, back, pos
    return View(None, 500, 500, 320, 240, 640, 480, pose)


def scan(radius_at, depth: float) -> tuple[list[View], float]:
    """Outlines of a bowl whose radius at fraction f of its depth (0 = rim) is radius_at(f), seen along a slide
    that starts at the live-mode angle (low, about 25 degrees) and rises over the bowl."""
    fine = np.array([radius_at(f) for f in np.linspace(0, 1, 41)])
    truth = Rim(0.0, 0.0, 0.0, fine[0])
    views = []
    for i, (az, el) in enumerate([(-25, 42), (-15, 30), (-5, 22), (5, 25), (15, 35), (25, 45), (0, 60), (10, 50)]):
        v = camera(az, el)
        v.mask = silhouette(truth, fine, depth, v, scale=1.0)
        views.append(v)
    return views, capacity_ml(fine, depth)


def phone_rim(views, r, k):
    """The phone's rim fit when its scale is off by k: the true rim scaled about the mean camera centre, plus a few mm."""
    eye = np.mean([v.pose[:3, 3] for v in views], axis=0)
    return Rim(eye[0] * (1 - k) + 0.003, eye[2] * (1 - k) - 0.002, eye[1] * (1 - k) + 0.002, r * k)


# A straight steel katori (the weighed demo bowl) and a rounded katori with no flat foot.
CASES = {
    "katori": (lambda f: 0.05 - 0.0175 * f, 0.036),
    "rounded": (lambda f: 0.044 * np.sqrt(max(1 - 0.75 * f * f, 0.0)), 0.040),
}


@pytest.mark.parametrize("name", CASES)
def test_profile_from_outlines(name):
    radius_at, depth = CASES[name]
    views, truth_ml = scan(radius_at, depth)
    fit = fit_profile(phone_rim(views, radius_at(0), 1.05), views)
    assert np.median(fit["ious"]) > 0.9
    assert fit["radii"][0] == pytest.approx(radius_at(0), rel=0.06)
    assert fit["height"] == pytest.approx(depth, rel=0.2)  # a rounded floor is hidden from above; capacity matters
    assert capacity_ml(fit["radii"], fit["height"]) == pytest.approx(truth_ml, rel=0.12)


@pytest.mark.parametrize("k", [1.75, 0.6])
def test_wrong_phone_scale_is_corrected(k):
    """On the phone the parallax rim was once 1.75x too big (9.2 vs 5.25 cm): the outlines must re-solve the size."""
    radius_at, depth = CASES["katori"]
    views, truth_ml = scan(radius_at, depth)
    fit = fit_profile(phone_rim(views, radius_at(0), k), views)
    assert fit["radii"][0] == pytest.approx(radius_at(0), rel=0.08)
    assert capacity_ml(fit["radii"], fit["height"]) == pytest.approx(truth_ml, rel=0.15)


@pytest.mark.parametrize("name", CASES)
def test_table_plane_fixes_the_size(name):
    """Bowl 1 on the phone: the outlines gave the right shape but an 18% large size. The table under the bowl fixes it."""
    radius_at, depth = CASES[name]
    views, truth_ml = scan(radius_at, depth)
    rim = phone_rim(views, radius_at(0), 1.18)
    eye = np.mean([v.pose[:3, 3] for v in views], axis=0)
    rim.plane = -depth  # the true rim is at y=0; the surface is under its floor
    fit = fit_profile(rim, views)
    assert fit["radii"][0] == pytest.approx(radius_at(0), rel=0.04)
    assert capacity_ml(fit["radii"], fit["height"]) == pytest.approx(truth_ml, rel=0.1)


def test_bad_outlines_are_not_a_measurement():
    views, _ = scan(CASES["katori"][0], 0.036)
    for v in views:
        v.mask = np.zeros_like(v.mask)
        v.mask[100:140, 50:600] = True  # the counter, not a bowl
    assert measure(Rim(0, 0, 0, 0.05), views)["status"] == "retry"
    assert measure(Rim(0, 0, 0, 0.05), views[:3])["reason"] == "too_few_outlines"
