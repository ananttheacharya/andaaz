"""Analytical utensil volume formulas, error propagation, and inverse fill solver."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

UTENSIL_PRIORS: dict[str, dict[str, Any]] = {
    "katori": {
        "name": "Steel katori",
        "shape": "frustum",
        "nominal_capacity_ml": 150.0,
        "nominal_diameter_cm": 10.0,
        "nominal_depth_cm": 4.5,
        "base_ratio": 0.75,
        "depth_ratio": 0.45,
    },
    "bowl_large": {
        "name": "Large mixing bowl",
        "shape": "frustum",
        "nominal_capacity_ml": 1500.0,
        "nominal_diameter_cm": 20.0,
        "nominal_depth_cm": 8.0,
        "base_ratio": 0.60,
        "depth_ratio": 0.40,
    },
    "kadhai": {
        "name": "Kadhai (wok)",
        "shape": "spherical_cap",
        "nominal_capacity_ml": 2500.0,
        "nominal_diameter_cm": 26.0,
        "nominal_depth_cm": 8.0,
        "depth_ratio": 8.0 / 26.0,
    },
    "patila": {
        "name": "Saucepan / patila",
        "shape": "cylinder",
        "nominal_capacity_ml": 1000.0,
        "nominal_diameter_cm": 14.0,
        "nominal_depth_cm": 7.0,
        "depth_ratio": 0.50,
    },
    "tawa": {
        "name": "Tawa (griddle)",
        "shape": "flat",
        "nominal_capacity_ml": 0.0,
        "nominal_diameter_cm": 26.0,
        "nominal_depth_cm": 0.5,
        "depth_ratio": 0.5 / 26.0,
    },
    "pressure_cooker_3l": {
        "name": "Pressure cooker 3 L",
        "shape": "cylinder",
        "nominal_capacity_ml": 3000.0,
        "nominal_diameter_cm": 18.0,
        "nominal_depth_cm": 12.0,
        "depth_ratio": 12.0 / 18.0,
    },
    "pressure_cooker_5l": {
        "name": "Pressure cooker 5 L",
        "shape": "cylinder",
        "nominal_capacity_ml": 5000.0,
        "nominal_diameter_cm": 22.0,
        "nominal_depth_cm": 13.5,
        "depth_ratio": 13.5 / 22.0,
    },
    "glass_steel": {
        "name": "Steel tumbler",
        "shape": "frustum",
        "nominal_capacity_ml": 250.0,
        "nominal_diameter_cm": 7.5,
        "nominal_depth_cm": 9.5,
        "base_ratio": 0.80,
        "depth_ratio": 9.5 / 7.5,
    },
    "measuring_cup": {
        "name": "Measuring cup",
        "shape": "cylinder",
        "nominal_capacity_ml": 240.0,
        "nominal_diameter_cm": 8.0,
        "nominal_depth_cm": 5.0,
        "depth_ratio": 5.0 / 8.0,
    },
    "karchi": {
        "name": "Ladle",
        "shape": "spherical_cap",
        "nominal_capacity_ml": 45.0,
        "nominal_diameter_cm": 7.0,
        "nominal_depth_cm": 2.5,
        "depth_ratio": 2.5 / 7.0,
    },
    "spoon_tea": {
        "name": "Teaspoon",
        "shape": "other",
        "nominal_capacity_ml": 5.0,
        "nominal_diameter_cm": 2.5,
        "nominal_depth_cm": 0.8,
        "depth_ratio": 0.32,
    },
    "spoon_dinner": {
        "name": "Dinner spoon",
        "shape": "other",
        "nominal_capacity_ml": 10.0,
        "nominal_diameter_cm": 3.6,
        "nominal_depth_cm": 1.1,
        "depth_ratio": 0.31,
    },
    "spoon_table": {
        "name": "Tablespoon",
        "shape": "other",
        "nominal_capacity_ml": 15.0,
        "nominal_diameter_cm": 4.2,
        "nominal_depth_cm": 1.3,
        "depth_ratio": 0.31,
    },
    "masala_dabba": {
        "name": "Spice box",
        "shape": "cylinder",
        "nominal_capacity_ml": 1800.0,
        "nominal_diameter_cm": 21.0,
        "nominal_depth_cm": 5.5,
        "depth_ratio": 5.5 / 21.0,
    },
    "masala_dabba_katori": {
        "name": "Spice box small katori",
        "shape": "cylinder",
        "nominal_capacity_ml": 75.0,
        "nominal_diameter_cm": 7.0,
        "nominal_depth_cm": 2.2,
        "depth_ratio": 2.2 / 7.0,
    },
    "chai_cup": {
        "name": "Chai cup",
        "shape": "frustum",
        "nominal_capacity_ml": 150.0,
        "nominal_diameter_cm": 6.8,
        "nominal_depth_cm": 7.0,
        "base_ratio": 0.75,
        "depth_ratio": 7.0 / 6.8,
    },
}

UTENSIL_ALIASES: dict[str, str] = {
    "batlu": "katori",
    "vati": "katori",
    "kinnam": "katori",
    "ginne": "katori",
    "bowl": "katori",
    "bada bowl": "bowl_large",
    "parat": "bowl_large",
    "kadahi": "kadhai",
    "wok": "kadhai",
    "baandli": "kadhai",
    "vaanali": "kadhai",
    "bhagona": "patila",
    "saucepan": "patila",
    "paatre": "patila",
    "patele": "patila",
    "paathiram": "patila",
    "tava": "tawa",
    "kavali": "tawa",
    "penamu": "tawa",
    "cooker": "pressure_cooker_3l",
    "pressure cooker": "pressure_cooker_3l",
    "tumbler": "glass_steel",
    "glass": "glass_steel",
    "cup": "measuring_cup",
    "ladle": "karchi",
    "teaspoon": "spoon_tea",
    "tsp": "spoon_tea",
    "tablespoon": "spoon_table",
    "tbsp": "spoon_table",
}


def resolve_utensil_prior(hint: str | None) -> tuple[str, dict[str, Any]]:
    """Resolve a utensil hint or synonym to a canonical ID and prior dict."""
    if not hint:
        return "katori", UTENSIL_PRIORS["katori"]
    norm = hint.strip().lower().replace("-", "_")
    if norm in UTENSIL_PRIORS:
        return norm, UTENSIL_PRIORS[norm]
    norm_space = norm.replace("_", " ")
    if norm_space in UTENSIL_ALIASES:
        canonical = UTENSIL_ALIASES[norm_space]
        return canonical, UTENSIL_PRIORS[canonical]
    for key in UTENSIL_PRIORS:
        if key in norm or norm in key:
            return key, UTENSIL_PRIORS[key]
    for alias, canonical in UTENSIL_ALIASES.items():
        if alias in norm_space:
            return canonical, UTENSIL_PRIORS[canonical]
    return norm, UTENSIL_PRIORS["katori"]


def _check_non_negative(**kwargs: float) -> None:
    for name, val in kwargs.items():
        if val < 0.0:
            raise ValueError(f"{name} must be non-negative, got {val}")


def frustum_volume(r_b: float, r_t: float, h: float) -> float:
    """Exact circular frustum volume in ml (inputs in cm)."""
    _check_non_negative(r_b=r_b, r_t=r_t, h=h)
    return (math.pi * h / 3.0) * (r_b * r_b + r_b * r_t + r_t * r_t)


def frustum_fill_volume(r_b: float, r_t: float, h_total: float, h_fill: float) -> float:
    """Partial frustum volume filled from the base up to ``h_fill`` cm."""
    _check_non_negative(r_b=r_b, r_t=r_t, h_total=h_total, h_fill=h_fill)
    if h_total <= 0.0 or h_fill <= 0.0:
        return 0.0
    h_clamped = min(h_fill, h_total)
    frac = h_clamped / h_total
    r_fill = r_b + frac * (r_t - r_b)
    return frustum_volume(r_b, r_fill, h_clamped)


def spherical_cap_volume(r_rim: float, h: float) -> float:
    """Exact spherical cap volume in ml from rim radius and cap height (cm)."""
    _check_non_negative(r_rim=r_rim, h=h)
    return (math.pi * h / 6.0) * (3.0 * r_rim * r_rim + h * h)


def spherical_cap_fill_volume(r_rim: float, h_total: float, h_fill: float) -> float:
    """Partial spherical cap volume filled from the bottom up to ``h_fill`` cm."""
    _check_non_negative(r_rim=r_rim, h_total=h_total, h_fill=h_fill)
    if h_total <= 0.0 or h_fill <= 0.0:
        return 0.0
    h_clamped = min(h_fill, h_total)
    sphere_radius = (r_rim * r_rim + h_total * h_total) / (2.0 * h_total)
    return (math.pi * h_clamped * h_clamped / 3.0) * (3.0 * sphere_radius - h_clamped)


def cylinder_volume(r: float, h: float) -> float:
    """Exact circular cylinder volume in ml (inputs in cm)."""
    _check_non_negative(r=r, h=h)
    return math.pi * r * r * h


def cylinder_fill_volume(r: float, h_fill: float) -> float:
    """Partial cylinder volume filled up to ``h_fill`` cm."""
    return cylinder_volume(r, h_fill)


def cone_volume(r: float, h: float) -> float:
    """Exact circular cone volume in ml (inputs in cm)."""
    _check_non_negative(r=r, h=h)
    return (math.pi * r * r * h) / 3.0


def cone_fill_volume(r: float, h_total: float, h_fill: float) -> float:
    """Partial cone volume filled from the apex up to ``h_fill`` cm."""
    _check_non_negative(r=r, h_total=h_total, h_fill=h_fill)
    if h_total <= 0.0 or h_fill <= 0.0:
        return 0.0
    h_clamped = min(h_fill, h_total)
    r_fill = r * (h_clamped / h_total)
    return cone_volume(r_fill, h_clamped)


def spoon_ellipsoid_volume(length_cm: float, width_cm: float, depth_cm: float) -> float:
    """Half-ellipsoid spoon bowl capacity in ml (inputs in cm)."""
    _check_non_negative(length_cm=length_cm, width_cm=width_cm, depth_cm=depth_cm)
    return (2.0 / 3.0) * math.pi * (length_cm / 2.0) * (width_cm / 2.0) * depth_cm


def _evaluate_shape_volumes(
    shape: str,
    r_t: float,
    h: float,
    r_b: float | None,
    fill_fraction: float,
) -> tuple[float, float]:
    """Return ``(capacity_ml, fill_ml)`` for supported utensil geometries."""
    frac = max(0.0, min(1.0, fill_fraction))
    h_fill = frac * h
    shape_norm = shape.strip().lower()

    if shape_norm == "frustum":
        r_base = 0.75 * r_t if r_b is None else r_b
        return frustum_volume(r_base, r_t, h), frustum_fill_volume(r_base, r_t, h, h_fill)
    if shape_norm == "spherical_cap":
        return spherical_cap_volume(r_t, h), spherical_cap_fill_volume(r_t, h, h_fill)
    if shape_norm == "cylinder":
        return cylinder_volume(r_t, h), cylinder_fill_volume(r_t, h_fill)
    if shape_norm == "cone":
        return cone_volume(r_t, h), cone_fill_volume(r_t, h, h_fill)
    if shape_norm == "flat":
        return 0.0, 0.0
    raise ValueError(f"Unsupported container shape: {shape!r}")


def container_volume_with_sigma(
    shape: str,
    r_t: float,
    h: float,
    *,
    r_b: float | None = None,
    fill_fraction: float = 1.0,
    sigma_r: float = 0.0,
    sigma_h: float = 0.0,
    sigma_fill: float = 0.0,
) -> tuple[float, float, float, float]:
    """Compute ``(capacity_ml, sigma_cap_ml, fill_ml, sigma_fill_ml)`` via Jacobian propagation."""
    _check_non_negative(
        r_t=r_t, h=h, fill_fraction=fill_fraction, sigma_r=sigma_r, sigma_h=sigma_h, sigma_fill=sigma_fill
    )
    if fill_fraction > 1.0:
        raise ValueError(f"fill_fraction must be in [0, 1], got {fill_fraction}")

    cap_ml, fill_ml = _evaluate_shape_volumes(shape, r_t, h, r_b, fill_fraction)

    # Parameter vector theta = [r_t, h, fill_fraction].
    theta = np.array([float(r_t), float(h), float(fill_fraction)], dtype=np.float64)
    sigmas = np.array([float(sigma_r), float(sigma_h), float(sigma_fill)], dtype=np.float64)
    jac = np.zeros((2, 3), dtype=np.float64)

    def _eval(vec: np.ndarray) -> np.ndarray:
        c, f = _evaluate_shape_volumes(shape, float(vec[0]), float(vec[1]), r_b, float(vec[2]))
        return np.array([c, f], dtype=np.float64)

    # Perturb r_t and h using central differences away from zero.
    for idx in (0, 1):
        step = max(1e-5, 1e-4 * abs(theta[idx]))
        t_plus = theta.copy()
        t_plus[idx] += step
        if theta[idx] > step:
            t_minus = theta.copy()
            t_minus[idx] -= step
            jac[:, idx] = (_eval(t_plus) - _eval(t_minus)) / (2.0 * step)
        else:
            jac[:, idx] = (_eval(t_plus) - np.array([cap_ml, fill_ml])) / step

    # Perturb fill_fraction respecting [0, 1] domain boundaries.
    step_f = 1e-5
    if theta[2] <= step_f:
        t_plus = theta.copy()
        t_plus[2] += step_f
        jac[:, 2] = (_eval(t_plus) - np.array([cap_ml, fill_ml])) / step_f
    elif theta[2] >= 1.0 - step_f:
        t_minus = theta.copy()
        t_minus[2] -= step_f
        jac[:, 2] = (np.array([cap_ml, fill_ml]) - _eval(t_minus)) / step_f
    else:
        t_plus = theta.copy()
        t_minus = theta.copy()
        t_plus[2] += step_f
        t_minus[2] -= step_f
        jac[:, 2] = (_eval(t_plus) - _eval(t_minus)) / (2.0 * step_f)

    cov_out = jac @ np.diag(sigmas * sigmas) @ jac.T
    sigma_cap = float(math.sqrt(max(0.0, cov_out[0, 0])))
    sigma_fill_out = float(math.sqrt(max(0.0, cov_out[1, 1])))
    return float(cap_ml), sigma_cap, float(fill_ml), sigma_fill_out


def fill_fraction_for_volume(
    shape: str,
    r_t: float,
    h: float,
    target_ml: float,
    *,
    r_b: float | None = None,
) -> float:
    """Invert fill volume via bisection on ``[0, 1]`` for target capacity in ml."""
    _check_non_negative(r_t=r_t, h=h)
    if target_ml <= 0.0:
        return 0.0
    cap_ml, _ = _evaluate_shape_volumes(shape, r_t, h, r_b, 1.0)
    if cap_ml <= 0.0:
        return 0.0
    if target_ml >= cap_ml:
        return 1.0

    lo, hi = 0.0, 1.0
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        _, v_mid = _evaluate_shape_volumes(shape, r_t, h, r_b, mid)
        if v_mid < target_ml:
            lo = mid
        else:
            hi = mid
    return float(0.5 * (lo + hi))
