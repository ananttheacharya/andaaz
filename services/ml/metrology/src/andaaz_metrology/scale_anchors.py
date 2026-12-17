"""Multi-cue monocular scale priors, MediaPipe hand biometrics, and robust anchor fusion."""

from __future__ import annotations

import math

import numpy as np

from andaaz_metrology.schemas import AnchorEstimate, HandVolumeEstimate, ScaleEstimate

# Nominal diameter/span in mm and 1-sigma population spread in mm.
ANCHOR_PRIORS_MM: dict[str, tuple[float, float]] = {
    "palm_width": (82.0, 6.0),
    "index_finger_len": (72.0, 6.0),
    "thumb_width": (19.0, 2.0),
    "hand_span_mcp_to_tip": (175.0, 12.0),
    "katori": (100.0, 12.0),
    "katori_small": (85.0, 8.0),
    "katori_large": (120.0, 12.0),
    "masala_dabba_katori": (70.0, 5.0),
    "masala_dabba": (210.0, 15.0),
    "gas_burner_small": (65.0, 6.0),
    "gas_burner_medium": (80.0, 8.0),
    "gas_burner_large": (100.0, 10.0),
    "spoon_tea": (25.0, 3.0),
    "spoon_dinner": (36.0, 4.0),
    "spoon_table": (42.0, 4.0),
    "cardamom": (11.0, 2.0),
    "garlic_clove": (28.0, 5.0),
    "kadhai": (260.0, 25.0),
    "patila": (145.0, 18.0),
    "glass_steel": (75.0, 6.0),
    "measuring_cup": (80.0, 5.0),
    "chai_cup": (68.0, 6.0),
}

_ANCHOR_ALIASES: dict[str, str] = {
    "batlu": "katori",
    "vati": "katori",
    "kinnam": "katori",
    "elaichi": "cardamom",
    "garlic": "garlic_clove",
    "lahsun": "garlic_clove",
    "kadahi": "kadhai",
    "wok": "kadhai",
    "bhagona": "patila",
    "saucepan": "patila",
    "tumbler": "glass_steel",
    "cup": "chai_cup",
    "teaspoon": "spoon_tea",
    "tablespoon": "spoon_table",
    "burner": "gas_burner_medium",
    "gas_burner": "gas_burner_medium",
}


def lookup_anchor_prior(label: str) -> tuple[float, float] | None:
    """Return ``(nominal_mm, sigma_mm)`` for an anchor label or alias."""
    norm = label.strip().lower().replace(" ", "_").replace("-", "_")
    if norm in ANCHOR_PRIORS_MM:
        return ANCHOR_PRIORS_MM[norm]
    if norm in _ANCHOR_ALIASES:
        return ANCHOR_PRIORS_MM[_ANCHOR_ALIASES[norm]]
    return None


def _normalize_landmarks_to_px(
    landmarks_px: list[list[float]],
    image_shape: tuple[int, ...] | None,
) -> np.ndarray:
    pts = np.asarray(landmarks_px, dtype=np.float64)
    if pts.ndim != 2 or pts.shape[1] < 2:
        raise ValueError(f"Expected (N, >=2) hand landmarks, got shape {pts.shape}")
    xy = pts[:, :2].copy()
    if image_shape is not None and len(image_shape) >= 2 and np.max(np.abs(xy)) <= 1.05:
        h, w = float(image_shape[0]), float(image_shape[1])
        xy[:, 0] *= w
        xy[:, 1] *= h
    return xy


def estimate_from_hand_landmarks(
    landmarks_px: list[list[float]],
    image_shape: tuple[int, ...] | None = None,
    *,
    known_mm_per_px: float | None = None,
    known_sigma_mm_per_px: float | None = None,
) -> tuple[list[AnchorEstimate], HandVolumeEstimate | None]:
    """Extract scale anchors and mutthi volume from 21-point MediaPipe hand landmarks."""
    if not landmarks_px or len(landmarks_px) < 21:
        return [], None

    xy = _normalize_landmarks_to_px(landmarks_px, image_shape)
    if not np.all(np.isfinite(xy[:21])):
        return [], None

    palm_px = float(np.linalg.norm(xy[5] - xy[17]))
    wrist_mid_px = float(np.linalg.norm(xy[0] - xy[9]))
    index_chord_px = float(np.linalg.norm(xy[5] - xy[8]))
    index_chain_px = float(
        np.linalg.norm(xy[5] - xy[6])
        + np.linalg.norm(xy[6] - xy[7])
        + np.linalg.norm(xy[7] - xy[8])
    )

    if palm_px < 12.0:
        return [], None

    # Check palm foreshortening via palm_width / wrist-to-middle-MCP aspect ratio (~0.86 nominal).
    palm_aspect = palm_px / max(wrist_mid_px, 1e-6)
    foreshortened = palm_aspect < 0.48 or palm_aspect > 1.65
    foreshorten_factor = 1.8 if foreshortened else 1.0

    anchors: list[AnchorEstimate] = []
    nom_palm_mm, sig_palm_mm = ANCHOR_PRIORS_MM["palm_width"]
    s_palm = nom_palm_mm / palm_px
    sigma_px_palm = max(2.0, 0.03 * palm_px)
    rel_var_palm = (sig_palm_mm / nom_palm_mm) ** 2 + (sigma_px_palm / palm_px) ** 2
    sigma_s_palm = s_palm * math.sqrt(rel_var_palm) * foreshorten_factor
    palm_conf = 0.45 if foreshortened else 0.78
    anchors.append(
        AnchorEstimate(
            name="palm_width",
            mm_per_px=s_palm,
            sigma_mm_per_px=sigma_s_palm,
            px_measured=palm_px,
            nominal_mm=nom_palm_mm,
            confidence=palm_conf,
            source="hand_landmarks",
        )
    )

    # Index finger anchor only when finger is reasonably extended and non-foreshortened.
    index_straightness = index_chord_px / max(index_chain_px, 1e-6)
    index_palm_ratio = index_chord_px / palm_px
    if (
        index_chord_px >= 12.0
        and index_straightness >= 0.78
        and 0.52 <= index_palm_ratio <= 1.38
    ):
        nom_idx_mm, sig_idx_mm = ANCHOR_PRIORS_MM["index_finger_len"]
        s_idx = nom_idx_mm / index_chord_px
        sigma_px_idx = max(2.0, 0.035 * index_chord_px)
        rel_var_idx = (sig_idx_mm / nom_idx_mm) ** 2 + (sigma_px_idx / index_chord_px) ** 2
        sigma_s_idx = s_idx * math.sqrt(rel_var_idx)
        anchors.append(
            AnchorEstimate(
                name="index_finger_len",
                mm_per_px=s_idx,
                sigma_mm_per_px=sigma_s_idx,
                px_measured=index_chord_px,
                nominal_mm=nom_idx_mm,
                confidence=0.72,
                source="hand_landmarks",
            )
        )

    # Cupping check: average fingertip distance to palm center normalized by palm width.
    palm_center = np.mean(xy[[0, 5, 9, 13, 17]], axis=0)
    tip_dists = [float(np.linalg.norm(xy[idx] - palm_center)) for idx in (8, 12, 16, 20)]
    mean_tip_ratio = float(np.mean(tip_dists)) / palm_px
    is_cupped = mean_tip_ratio < 0.90

    if known_mm_per_px is not None and known_mm_per_px > 0.0:
        palm_width_mm = palm_px * known_mm_per_px
        s_sig = (
            known_sigma_mm_per_px
            if known_sigma_mm_per_px is not None
            else 0.07 * known_mm_per_px
        )
        sigma_palm_width_mm = math.hypot(palm_px * s_sig, 2.0 * known_mm_per_px)
    else:
        palm_width_mm = nom_palm_mm
        sigma_palm_width_mm = sig_palm_mm * foreshorten_factor

    palm_ratio = palm_width_mm / nom_palm_mm
    mutthi_ml = 50.0 * (palm_ratio**3)
    rel_sigma_mutthi = math.hypot(3.0 * (sigma_palm_width_mm / max(palm_width_mm, 1e-6)), 0.12)
    sigma_mutthi_ml = mutthi_ml * rel_sigma_mutthi
    hand_conf = 0.55 if foreshortened else (0.75 if is_cupped else 0.65)
    hand_vol = HandVolumeEstimate(
        mutthi_ml=float(mutthi_ml),
        sigma_ml=float(sigma_mutthi_ml),
        palm_width_mm=float(palm_width_mm),
        confidence=hand_conf,
        is_cupped=is_cupped,
    )
    return anchors, hand_vol


def try_detect_hand_landmarks(image_bgr: np.ndarray) -> list[list[float]] | None:
    """Detect 21-point hand landmarks in pixels if ``mediapipe`` is installed."""
    if image_bgr is None or image_bgr.size == 0:
        return None
    try:
        import mediapipe as mp  # type: ignore[import-not-found]
    except ImportError:
        return None

    try:
        solutions = getattr(mp, "solutions", None)
        if solutions is None or not hasattr(solutions, "hands"):
            return None
        h, w = image_bgr.shape[:2]
        rgb = image_bgr[:, :, ::-1]
        with solutions.hands.Hands(
            static_image_mode=True,
            max_num_hands=1,
            min_detection_confidence=0.5,
        ) as hands:
            result = hands.process(rgb)
        if not getattr(result, "multi_hand_landmarks", None):
            return None
        lm_list = result.multi_hand_landmarks[0].landmark
        return [[float(lm.x * w), float(lm.y * h), float(lm.z * w)] for lm in lm_list]
    except Exception:
        return None


def fuse_scale_anchors(
    anchors: list[AnchorEstimate],
    *,
    outlier_z: float = 2.5,
) -> ScaleEstimate | None:
    """Iteratively fuse scale anchors via inverse variance with outlier rejection."""
    valid = [
        a.model_copy()
        for a in anchors
        if a.mm_per_px > 0.0 and a.sigma_mm_per_px > 0.0 and a.confidence > 0.0
    ]
    if not valid:
        return None

    if len(valid) == 1:
        only = valid[0].model_copy(update={"accepted": True, "z_score": 0.0})
        return ScaleEstimate(
            mm_per_px=only.mm_per_px,
            sigma_mm_per_px=only.sigma_mm_per_px,
            confidence=min(0.88, only.confidence),
            anchors_used=[only],
            rejected_anchors=[],
        )

    def _eff_sigma(a: AnchorEstimate) -> float:
        return float(a.sigma_mm_per_px) / math.sqrt(max(float(a.confidence), 0.15))

    n = len(valid)
    active_idx = list(range(n))

    # Stage 1: robust median screen for >= 3 anchors so one massive outlier cannot skew LOO means.
    if n >= 3:
        vals = np.array([a.mm_per_px for a in valid], dtype=np.float64)
        sigs = np.array([_eff_sigma(a) for a in valid], dtype=np.float64)
        med = float(np.median(vals))
        med_sig = float(np.median(sigs))
        z_med = np.abs(vals - med) / np.hypot(sigs, med_sig)
        screened = [i for i in range(n) if z_med[i] <= max(outlier_z * 1.25, 2.8)]
        if len(screened) >= 2:
            active_idx = screened

    # Stage 2: iterative leave-one-out Mahalanobis outlier rejection.
    while len(active_idx) >= 3:
        weights = {i: 1.0 / (_eff_sigma(valid[i]) ** 2) for i in active_idx}
        worst_i = None
        worst_z = 0.0
        for i in active_idx:
            w_other = sum(weights[j] for j in active_idx if j != i)
            if w_other <= 0.0:
                continue
            mu_other = sum(weights[j] * valid[j].mm_per_px for j in active_idx if j != i) / w_other
            var_other = 1.0 / w_other
            z_i = abs(valid[i].mm_per_px - mu_other) / math.sqrt(_eff_sigma(valid[i]) ** 2 + var_other)
            if z_i > worst_z:
                worst_z = z_i
                worst_i = i
        if worst_i is not None and worst_z > outlier_z:
            active_idx.remove(worst_i)
        else:
            break

    # Stage 3: pairwise conflict check when exactly 2 anchors remain.
    if len(active_idx) == 2:
        i0, i1 = active_idx
        a0, a1 = valid[i0], valid[i1]
        z_pair = abs(a0.mm_per_px - a1.mm_per_px) / math.hypot(_eff_sigma(a0), _eff_sigma(a1))
        if z_pair > outlier_z:
            # Keep the higher-confidence (tie-break: tighter relative sigma) anchor.
            score0 = (a0.confidence, -a0.sigma_mm_per_px / a0.mm_per_px)
            score1 = (a1.confidence, -a1.sigma_mm_per_px / a1.mm_per_px)
            active_idx = [i0] if score0 >= score1 else [i1]

    weights_final = [1.0 / (_eff_sigma(valid[i]) ** 2) for i in active_idx]
    w_sum = sum(weights_final)
    mu = sum(w * valid[i].mm_per_px for w, i in zip(weights_final, active_idx, strict=True)) / w_sum
    var = 1.0 / w_sum

    # Birge ratio inflation if remaining inliers exhibit residual scatter > 1 sigma.
    if len(active_idx) >= 2:
        chi2 = sum(
            ((valid[i].mm_per_px - mu) / _eff_sigma(valid[i])) ** 2 for i in active_idx
        )
        chi2_red = chi2 / float(len(active_idx) - 1)
        if chi2_red > 1.0:
            var *= chi2_red

    sigma = math.sqrt(var)
    active_set = set(active_idx)
    used: list[AnchorEstimate] = []
    rejected: list[AnchorEstimate] = []

    for idx, anchor in enumerate(valid):
        z_val = abs(anchor.mm_per_px - mu) / math.hypot(_eff_sigma(anchor), sigma)
        accepted = idx in active_set
        annotated = anchor.model_copy(update={"accepted": accepted, "z_score": float(z_val)})
        if accepted:
            used.append(annotated)
        else:
            rejected.append(annotated)

    mean_conf = (
        sum(w * valid[i].confidence for w, i in zip(weights_final, active_idx, strict=True)) / w_sum
    )
    rel_sigma = sigma / max(mu, 1e-9)
    multi_bonus = min(0.12, 0.04 * (len(used) - 1))
    conflict_penalty = 0.12 if rejected else 0.0
    confidence = max(0.05, min(0.95, mean_conf * max(0.35, 1.0 - rel_sigma) + multi_bonus - conflict_penalty))

    return ScaleEstimate(
        mm_per_px=float(mu),
        sigma_mm_per_px=float(sigma),
        confidence=float(confidence),
        anchors_used=used,
        rejected_anchors=rejected,
    )
