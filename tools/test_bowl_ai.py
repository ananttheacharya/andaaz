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


# A straight steel katori (the weighed demo bowl) and a rounded katori with no flat foot.
CASES = {
    "katori": (lambda f: 0.05 - 0.0175 * f, 0.036),
    "rounded": (lambda f: 0.044 * np.sqrt(max(1 - 0.75 * f * f, 0.0)), 0.040),
}


@pytest.mark.parametrize("name", CASES)
def test_profile_from_outlines(name):
    radius_at, depth = CASES[name]
    views, truth_ml = scan(radius_at, depth)
    prior = Rim(0.004, -0.003, 0.003, radius_at(0) * 1.05)  # the phone's rim fit is a few mm and 5% off
    fit = fit_profile(prior, views)
    assert np.median(fit["ious"]) > 0.9
    assert fit["radii"][0] == pytest.approx(radius_at(0), rel=0.06)
    assert fit["height"] == pytest.approx(depth, rel=0.12)
    assert capacity_ml(fit["radii"], fit["height"]) == pytest.approx(truth_ml, rel=0.12)


def test_bad_outlines_are_not_a_measurement():
    views, _ = scan(CASES["katori"][0], 0.036)
    for v in views:
        v.mask = np.zeros_like(v.mask)
        v.mask[100:140, 50:600] = True  # the counter, not a bowl
    assert measure(Rim(0, 0, 0, 0.05), views)["status"] == "retry"
    assert measure(Rim(0, 0, 0, 0.05), views[:3])["reason"] == "too_few_outlines"
