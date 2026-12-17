"""3D plane ray-intersection, algebraic circle fitting, and depth-based scale transfer."""

from __future__ import annotations

import math

import numpy as np


def backproject_to_plane(
    uv: np.ndarray,
    K: np.ndarray,
    plane_abcd: tuple[float, float, float, float],
) -> np.ndarray:
    """Intersect camera pixel rays with 3D plane ``ax + by + cz + d = 0``.

    Rejects rays parallel to the plane or intersecting behind the camera (``t <= 0``),
    returning an ``(M, 3)`` array of valid 3D points in camera coordinates.
    """
    pts_uv = np.asarray(uv, dtype=np.float64)
    if pts_uv.ndim == 1:
        if pts_uv.shape[0] != 2:
            raise ValueError(f"Expected 2D pixel coordinate, got shape {pts_uv.shape}")
        pts_uv = pts_uv.reshape(1, 2)
    elif pts_uv.ndim != 2 or pts_uv.shape[1] != 2:
        raise ValueError(f"Expected (N, 2) pixel coordinates, got shape {pts_uv.shape}")

    if len(pts_uv) == 0:
        return np.empty((0, 3), dtype=np.float64)

    k_mat = np.asarray(K, dtype=np.float64)
    if k_mat.shape != (3, 3):
        raise ValueError(f"Expected (3, 3) intrinsics matrix, got shape {k_mat.shape}")

    plane = np.asarray(plane_abcd, dtype=np.float64)
    if plane.shape != (4,):
        raise ValueError(f"Expected 4 plane coefficients (a, b, c, d), got shape {plane.shape}")
    normal = plane[:3]
    norm_n = float(np.linalg.norm(normal))
    if norm_n < 1e-12:
        raise ValueError("Plane normal vector cannot be zero")
    d_coef = float(plane[3])

    k_inv = np.linalg.inv(k_mat)
    hom = np.column_stack([pts_uv, np.ones(len(pts_uv), dtype=np.float64)])
    rays = hom @ k_inv.T

    denom = rays @ normal
    valid = np.abs(denom) > 1e-8 * norm_n
    t_vals = np.zeros(len(pts_uv), dtype=np.float64)
    t_vals[valid] = -d_coef / denom[valid]
    valid &= t_vals > 0.0
    valid &= np.all(np.isfinite(rays), axis=1)

    if not np.any(valid):
        return np.empty((0, 3), dtype=np.float64)
    return rays[valid] * t_vals[valid, None]


def fit_circle_2d(xy: np.ndarray) -> tuple[float, float, float, float]:
    """Fit a 2D circle via centered Taubin algebraic least squares.

    Returns ``(cx, cy, r, rmse)``.
    """
    pts = np.asarray(xy, dtype=np.float64)
    if pts.ndim != 2 or pts.shape[1] != 2 or len(pts) < 3:
        raise ValueError("Need at least 3 (x, y) points to fit a circle")
    if not np.all(np.isfinite(pts)):
        raise ValueError("Input points contain non-finite values")

    mean = np.mean(pts, axis=0)
    u = pts[:, 0] - mean[0]
    v = pts[:, 1] - mean[1]
    z = u * u + v * v
    m_z = float(np.mean(z))
    if m_z < 1e-12:
        raise ValueError("Degenerate coincident points; cannot fit circle")

    design = np.column_stack([z - m_z, u, v])
    scatter = (design.T @ design) / float(len(pts))
    scale_vec = np.array([1.0 / math.sqrt(4.0 * m_z), 1.0, 1.0], dtype=np.float64)
    scaled_mat = (scale_vec[:, None] * scatter) * scale_vec[None, :]

    eigvals, eigvecs = np.linalg.eigh(scaled_mat)
    w = eigvecs[:, int(np.argmin(eigvals))]
    q = scale_vec * w
    coef_a, coef_b, coef_c = float(q[0]), float(q[1]), float(q[2])
    if abs(coef_a) < 1e-10:
        raise ValueError("Points are nearly collinear; cannot fit finite circle")

    uc = -coef_b / (2.0 * coef_a)
    vc = -coef_c / (2.0 * coef_a)
    radius_sq = uc * uc + vc * vc + m_z
    if radius_sq <= 0.0:
        raise ValueError("Degenerate circle radius")
    radius = math.sqrt(radius_sq)

    cx = float(mean[0]) + uc
    cy = float(mean[1]) + vc
    dists = np.hypot(pts[:, 0] - cx, pts[:, 1] - cy)
    rmse = float(np.sqrt(np.mean((dists - radius) ** 2)))
    return cx, cy, radius, rmse


def fit_circle_on_plane(
    pts_3d: np.ndarray,
    plane_abcd: tuple[float, float, float, float],
) -> tuple[np.ndarray, float, float]:
    """Project 3D points onto ``plane_abcd`` and fit a 3D circle.

    Returns ``(center_3d, radius, rmse)``.
    """
    pts = np.asarray(pts_3d, dtype=np.float64)
    if pts.ndim != 2 or pts.shape[1] != 3 or len(pts) < 3:
        raise ValueError("Need at least 3 3D points to fit a circle on a plane")

    plane = np.asarray(plane_abcd, dtype=np.float64)
    if plane.shape != (4,):
        raise ValueError(f"Expected 4 plane coefficients, got shape {plane.shape}")
    norm_n = float(np.linalg.norm(plane[:3]))
    if norm_n < 1e-12:
        raise ValueError("Plane normal cannot be zero")

    n_unit = plane[:3] / norm_n
    d_unit = float(plane[3]) / norm_n
    origin = -d_unit * n_unit

    helper = np.array([1.0, 0.0, 0.0], dtype=np.float64)
    if abs(float(n_unit[0])) >= 0.9:
        helper = np.array([0.0, 1.0, 0.0], dtype=np.float64)
    e1 = np.cross(n_unit, helper)
    e1 /= np.linalg.norm(e1)
    e2 = np.cross(n_unit, e1)

    rel = pts - origin[None, :]
    xy_plane = np.column_stack([rel @ e1, rel @ e2])
    cx, cy, radius, _ = fit_circle_2d(xy_plane)

    center_3d = origin + cx * e1 + cy * e2
    planar_radial_err = np.hypot(xy_plane[:, 0] - cx, xy_plane[:, 1] - cy) - radius
    normal_err = rel @ n_unit
    rmse = float(np.sqrt(np.mean(planar_radial_err**2 + normal_err**2)))
    return center_3d, float(radius), rmse


def transfer_scale_by_depth(
    mm_per_px_anchor: float,
    sigma_anchor: float,
    z_anchor: float,
    z_target: float,
    *,
    sigma_z_rel: float = 0.08,
) -> tuple[float, float]:
    """Transfer image scale from anchor depth ``z_anchor`` to ``z_target`` with uncertainty."""
    if mm_per_px_anchor <= 0.0:
        raise ValueError(f"mm_per_px_anchor must be positive, got {mm_per_px_anchor}")
    if sigma_anchor < 0.0 or sigma_z_rel < 0.0:
        raise ValueError("Uncertainties must be non-negative")
    if z_anchor <= 0.0 or z_target <= 0.0:
        raise ValueError(f"Depths must be positive, got z_anchor={z_anchor}, z_target={z_target}")

    scale_target = float(mm_per_px_anchor * (z_target / z_anchor))
    rel_var = (sigma_anchor / mm_per_px_anchor) ** 2 + 2.0 * (sigma_z_rel**2)
    sigma_target = float(scale_target * math.sqrt(rel_var))
    return scale_target, sigma_target
