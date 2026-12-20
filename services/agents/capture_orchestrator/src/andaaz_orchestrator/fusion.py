"""Log-normal Bayesian multi-cue quantity fusion, split-addition sums and grain/cut prep fusion.

Why log-normal: kitchen amounts are strictly positive and their errors are multiplicative
("about a katori" is ±30 %, not ±45 ml). Every cue ``(x, sigma)`` or ``[lo, hi]`` becomes a
Gaussian in natural-log space,

* ``[lo, hi]`` read as a 90 % interval: ``mu = ln x`` (or the log-midpoint), ``s = ln(hi/lo) / 3.29``;
* ``(x, sigma)``: ``mu = ln x``, ``s = sqrt(ln(1 + (sigma/x)^2))`` (exact log-normal moment match),

floored per source so nothing is ever "exact". Cues are combined by inverse-variance weighting,
with each variance inflated by ``1 / max(0.25, confidence)``::

    tau_i = max(0.25, c_i) / s_i^2,  mu = sum(tau_i mu_i) / sum(tau_i),  s = 1 / sqrt(sum(tau_i))

Disagreement is measured by the largest pairwise z-score between non-prior cues (and between a
"thoda sa" style small-vague claim and a measured amount). Above 2 sigma the posterior is widened
by Birge's ratio ``sqrt(chi2 / dof)`` so the reported interval honestly covers the disagreement,
confidence is penalised and a question is raised. The back-transformed 90 % interval
``exp(mu +- 1.645 s)`` is strictly positive by construction.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from andaaz_common.models import Evidence, Prep, Quantity

from .lexicon import (
    PREP_PHRASES,
    find_phrases,
    normalize_coarseness,
    normalize_cut,
    tokenize_text,
)

Dim = Literal["ml", "g", "count"]
CueSource = Literal["speech", "geometry", "hand_pour", "vision", "prior", "author"]

Z90 = 1.645
SIGMA_DIVISOR = 2 * Z90  # a 90 % interval spans +-1.645 sigma
CONFLICT_Z = 2.0
LOW_CONFIDENCE = 0.60
PRIOR_OUTLIER_Z = 3.0
CONFIDENCE_FLOOR = 0.25
SMALL_VAGUE_ABS_ML = 30.0
SMALL_VAGUE_FACTOR = 2.5
DEFAULT_TYPICAL_SMALL_ML = 5.0
RELATIVE_REF_S = 0.10  # "utna hi" carries ~10 % of its own slack on top of the reference

SOURCE_METHOD: dict[str, str] = {
    "speech": "speech",
    "geometry": "geometry",
    "hand_pour": "geometry",  # schema v1.0 has no hand_pour method; detail keeps the source
    "vision": "vision",
    "prior": "prior",
    "author": "author",
}
# A dish prior is a population range, not a measurement of this cook: its floor is wide on purpose.
_SOURCE_MIN_S = {"speech": 0.06, "geometry": 0.08, "hand_pour": 0.10, "vision": 0.20, "prior": 0.25, "author": 0.03}
_SOURCE_DEFAULT_S = {"speech": 0.15, "geometry": 0.20, "hand_pour": 0.25, "vision": 0.45, "prior": 0.35, "author": 0.05}
_DIM_MIN_S = {"ml": 0.05, "g": 0.05, "count": 0.06}
_DENSITY_S = 0.06  # relative slack of a catalog density
_PIECE_S = 0.25  # relative slack of a "typical piece" weight
_DIMS: tuple[Dim, ...] = ("ml", "g", "count")
_DIM_UNIT = {"ml": "ml", "g": "g", "count": "piece"}


class QuantityCue(BaseModel):
    """One piece of quantity evidence for one ingredient addition."""

    model_config = ConfigDict(extra="forbid")

    source: CueSource
    witness: str
    ml: float | None = None
    sigma_ml: float | None = None
    ml_lo: float | None = None
    ml_hi: float | None = None
    g: float | None = None
    sigma_g: float | None = None
    g_lo: float | None = None
    g_hi: float | None = None
    count: float | None = None
    sigma_count: float | None = None
    count_lo: float | None = None
    count_hi: float | None = None
    value: float | None = None
    unit: str | None = None
    is_vague: bool = False
    vague_kind: Literal["to_taste", "small", "arbitrary"] | None = None
    confidence: float = 0.6
    t: float | None = None
    t_end: float | None = None
    quote: str | None = None
    detail: dict[str, Any] = Field(default_factory=dict)


class FusedQuantity(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quantity: Quantity
    sigma_log: float
    max_z_score: float
    conflict: bool
    needs_question: bool
    question_reason: str | None = None
    dominant_source: str
    evidence: list[Evidence] = Field(default_factory=list)
    dim: Dim | None = None
    median: float | None = None
    lo: float | None = None
    hi: float | None = None
    prior_z: float = 0.0
    chi2_red: float = 0.0
    vague_kinds: list[str] = Field(default_factory=list)
    ambiguous_unit: bool = False


class _Obs(BaseModel):
    """A cue expressed as a log-normal in the fusion dimension."""

    index: int
    source: str
    mu: float
    s: float
    var: float
    tau: float
    confidence: float
    converted: bool


# ───────────────────────────── conversions ─────────────────────────────


def _pos(v: float | None) -> bool:
    return v is not None and math.isfinite(v) and v > 0


def _native(cue: QuantityCue, dim: Dim) -> tuple[float | None, float | None, float | None, float | None]:
    if dim == "ml":
        return cue.ml, cue.ml_lo, cue.ml_hi, cue.sigma_ml
    if dim == "g":
        return cue.g, cue.g_lo, cue.g_hi, cue.sigma_g
    return cue.count, cue.count_lo, cue.count_hi, cue.sigma_count


def native_dims(cue: QuantityCue) -> list[Dim]:
    return [d for d in _DIMS if any(_pos(v) for v in _native(cue, d)[:3])]


def _factor(src: Dim, dst: Dim, density: float | None, piece_g: float | None) -> tuple[float, float] | None:
    """Multiplier from ``src`` to ``dst`` units and the log-slack it adds."""
    if src == dst:
        return 1.0, 0.0
    to_g = {"g": (1.0, 0.0)}
    if _pos(density):
        to_g["ml"] = (float(density), _DENSITY_S)  # type: ignore[arg-type]
    if _pos(piece_g):
        to_g["count"] = (float(piece_g), _PIECE_S)  # type: ignore[arg-type]
    if src not in to_g or dst not in to_g:
        return None
    f_src, s_src = to_g[src]
    f_dst, s_dst = to_g[dst]
    return f_src / f_dst, math.hypot(s_src, s_dst)


def convert(value: float | None, src: Dim, dst: Dim, density: float | None, piece_g: float | None) -> float | None:
    if value is None:
        return None
    f = _factor(src, dst, density, piece_g)
    return None if f is None else value * f[0]


def _lognormal(
    nominal: float | None, lo: float | None, hi: float | None, sigma: float | None, source: str, dim: Dim
) -> tuple[float, float] | None:
    if _pos(lo) and _pos(hi) and hi >= lo:  # type: ignore[operator]
        if hi > lo * 1.0001:  # type: ignore[operator]
            s = math.log(hi / lo) / SIGMA_DIVISOR  # type: ignore[operator]
            inside = _pos(nominal) and lo * 0.999 <= nominal <= hi * 1.001  # type: ignore[operator]
            mu = math.log(nominal) if inside else 0.5 * (math.log(lo) + math.log(hi))  # type: ignore[arg-type]
        else:
            mu, s = math.log(lo), 0.0  # type: ignore[arg-type]
    elif _pos(nominal) and _pos(sigma):
        ratio = sigma / nominal  # type: ignore[operator]
        mu, s = math.log(nominal), math.sqrt(math.log1p(ratio * ratio))  # type: ignore[arg-type]
    else:
        x = next((v for v in (nominal, lo, hi) if _pos(v)), None)
        if x is None:
            return None
        mu, s = math.log(x), _SOURCE_DEFAULT_S.get(source, 0.3)
    return mu, max(s, _SOURCE_MIN_S.get(source, 0.08), _DIM_MIN_S[dim])


def _observe(
    index: int, cue: QuantityCue, dim: Dim, density: float | None, piece_g: float | None
) -> _Obs | None:
    natives = native_dims(cue)
    order = [dim] + [d for d in ("g", "ml", "count") if d != dim]
    for src in order:
        if src not in natives:
            continue
        f = _factor(src, dim, density, piece_g)  # type: ignore[arg-type]
        if f is None:
            continue
        nominal, lo, hi, sigma = _native(cue, src)  # type: ignore[arg-type]
        ln = _lognormal(nominal, lo, hi, sigma, cue.source, dim)
        if ln is None:
            continue
        mu, s = ln
        mu += math.log(f[0])
        s = math.hypot(s, f[1])
        c = max(CONFIDENCE_FLOOR, min(1.0, cue.confidence))
        var = s * s / c
        return _Obs(
            index=index, source=cue.source, mu=mu, s=s, var=var, tau=1.0 / var, confidence=c,
            converted=src != dim,
        )
    return None


def _pick_dim(
    numeric: list[QuantityCue], density: float | None, piece_g: float | None, preferred: Dim | None
) -> Dim | None:
    # The lead cue (strongest non-prior, else strongest prior) sets the native dimension, which
    # avoids needless conversion slack. Log space makes the choice otherwise immaterial.
    lead: QuantityCue | None = None
    lead_tau = -1.0
    for pool in ([c for c in numeric if c.source != "prior"], numeric):
        for i, c in enumerate(pool):
            for d in native_dims(c):
                o = _observe(i, c, d, density, piece_g)
                if o is not None and o.tau > lead_tau:
                    lead, lead_tau = c, o.tau
        if lead is not None:
            break
    lead_dims = native_dims(lead) if lead is not None else []
    best: tuple[int, int, int, int] | None = None
    chosen: Dim | None = None
    for rank, dim in enumerate(_DIMS):
        covered = sum(1 for i, c in enumerate(numeric) if _observe(i, c, dim, density, piece_g) is not None)
        if covered == 0:
            continue
        key = (covered, int(dim == preferred), int(dim in lead_dims), -rank)
        if best is None or key > best:
            best, chosen = key, dim
    return chosen


# ───────────────────────────── public helpers ─────────────────────────────


def small_vague_range_ml(typical_small_ml: float | None) -> tuple[float, float]:
    """"thoda sa" for an ingredient whose everyday unit holds ``typical_small_ml`` ml."""
    base = typical_small_ml if _pos(typical_small_ml) else DEFAULT_TYPICAL_SMALL_ML
    return 0.5 * base, 3.0 * base  # type: ignore[operator]


def relative_cue(
    reference: float | tuple[float, float] | FusedQuantity,
    *,
    factor: float = 1.0,
    witness: str = "speech_relative",
    confidence: float = 0.8,
    t: float | None = None,
    t_end: float | None = None,
    quote: str | None = None,
    reference_id: str | None = None,
) -> QuantityCue | None:
    """Synthetic speech cue for "utna hi" / "uska aadha" with the reference's uncertainty propagated."""
    value: float | None = None
    unit: str | None = None
    if isinstance(reference, FusedQuantity):
        ml = reference.quantity.ml
        s_ref = reference.sigma_log if reference.dim == "ml" else math.hypot(reference.sigma_log, _DENSITY_S)
        if reference.quantity.value is not None and reference.quantity.unit:
            value, unit = reference.quantity.value * factor, reference.quantity.unit
    elif isinstance(reference, tuple):
        ml, s_ref = reference
    else:
        ml, s_ref = float(reference), 0.1
    if not _pos(ml) or not _pos(factor):
        return None
    s = math.hypot(s_ref if s_ref and math.isfinite(s_ref) else 0.1, RELATIVE_REF_S)
    nominal = ml * factor  # type: ignore[operator]
    spread = math.exp(Z90 * s)
    return QuantityCue(
        source="speech",
        witness=witness,
        ml=nominal,
        ml_lo=nominal / spread,
        ml_hi=nominal * spread,
        value=value,
        unit=unit,
        confidence=confidence,
        t=t,
        t_end=t_end,
        quote=quote,
        detail={"relative_ref": reference_id, "relative_factor": factor, "reference_ml": ml},
    )


def calibrate_hand_cue(cue: QuantityCue, *, mutthi_ml: float, sigma_ml: float | None, witness: str) -> QuantityCue:
    """Replace a generic "mutthi" range with the cook's own measured fistful (W7 hand biometrics)."""
    n = cue.value if _pos(cue.value) else 1.0
    sigma = sigma_ml if _pos(sigma_ml) else 0.2 * mutthi_ml
    nominal = n * mutthi_ml  # type: ignore[operator]
    return cue.model_copy(
        update={
            "source": "hand_pour",
            "witness": witness,
            "ml": nominal,
            "sigma_ml": n * sigma,  # type: ignore[operator]
            "ml_lo": None,
            "ml_hi": None,
            "g": None,
            "g_lo": None,
            "g_hi": None,
            "detail": {**cue.detail, "calibrated_by": "hand_volume", "mutthi_ml": mutthi_ml, "n_units": n},
        }
    )


def calibrate_unit_cue(
    cue: QuantityCue, *, unit_ml: float, sigma_ml: float | None, witness: str, confidence: float
) -> QuantityCue | None:
    """"don katori" x the measured volume of *this* katori -> a geometry-grade cue."""
    n = cue.value
    if not _pos(n) or not _pos(unit_ml):
        return None
    sigma = sigma_ml if _pos(sigma_ml) else 0.15 * unit_ml
    return QuantityCue(
        source="geometry",
        witness=witness,
        ml=n * unit_ml,  # type: ignore[operator]
        sigma_ml=n * sigma,  # type: ignore[operator]
        value=cue.value,
        unit=cue.unit,
        confidence=confidence,
        t=cue.t,
        t_end=cue.t_end,
        quote=cue.quote,
        detail={"calibrated_unit": cue.unit, "unit_ml": unit_ml, "n_units": n},
    )


def _round(x: float | None) -> float | None:
    if x is None or not math.isfinite(x):
        return None
    if x >= 100:
        return float(round(x))
    if x >= 10:
        return round(x, 1)
    if x >= 1:
        return round(x, 2)
    return float(f"{x:.3g}")  # significant figures: a positive amount never rounds to 0


def _clamp01(x: float) -> float:
    return max(0.0, min(1.0, x))


def _evidence(cue: QuantityCue, weight: float | None, extra: dict[str, Any]) -> Evidence:
    detail: dict[str, Any] = {"source": cue.source}
    for key in ("ml", "sigma_ml", "g", "sigma_g", "count", "value", "unit"):
        v = getattr(cue, key)
        if v is not None:
            detail[key] = _round(v) if isinstance(v, float) else v
    for lo_k, hi_k, name in (("ml_lo", "ml_hi", "ml_range"), ("g_lo", "g_hi", "g_range"),
                             ("count_lo", "count_hi", "count_range")):
        lo, hi = getattr(cue, lo_k), getattr(cue, hi_k)
        if lo is not None and hi is not None:
            detail[name] = [_round(lo), _round(hi)]
    if cue.is_vague:
        detail["vague_kind"] = cue.vague_kind or "arbitrary"
    if weight is not None:
        detail["weight"] = round(weight, 4)
    detail.update(cue.detail)
    detail.update(extra)
    return Evidence(
        witness=cue.witness,
        t=None if cue.t is None else max(0.0, float(cue.t)),
        t_end=None if cue.t_end is None else max(0.0, float(cue.t_end), float(cue.t or 0.0)),
        quote=cue.quote or None,
        confidence=_clamp01(cue.confidence),
        detail=detail,
    )


# ───────────────────────────── fusion ─────────────────────────────


def fuse_ingredient_quantity(
    cues: Sequence[QuantityCue],
    *,
    density_g_per_ml: float | None = None,
    reference_ml: dict[str, float | tuple[float, float] | FusedQuantity] | None = None,
    relative_ref: str | None = None,
    relative_factor: float = 1.0,
    typical_piece_g: float | None = None,
    sensitivity: str | None = None,
    typical_small_ml: float | None = None,
    ambiguous_unit: bool = False,
    prior_mid_ml: float | None = None,
    preferred_dim: Dim | None = None,
    display_mass: bool = False,
) -> FusedQuantity:
    """Fuse every cue for one ingredient addition into a schema-valid :class:`Quantity`.

    ``display_mass`` reports a solid's posterior in grams when no spoken unit survives.
    """
    density = density_g_per_ml if _pos(density_g_per_ml) else None
    piece_g = typical_piece_g if _pos(typical_piece_g) else None
    all_cues = list(cues)
    if relative_ref and reference_ml and relative_ref in reference_ml:
        rel = relative_cue(reference_ml[relative_ref], factor=relative_factor, reference_id=relative_ref,
                           witness="speech_relative")
        if rel is not None:
            all_cues.append(rel)

    vague = [c for c in all_cues if c.is_vague]
    numeric = [c for c in all_cues if not c.is_vague and native_dims(c)]
    # "Ek chutki haldi" is itself an andaaz: a typical-recipe prior must not drag a pinch to a
    # teaspoon, so priors only join when some real measurement exists.
    measured_cues = [c for c in numeric if c.source != "prior"]
    prior_skipped: list[QuantityCue] = []
    if measured_cues and all(c.detail.get("andaaz_unit") for c in measured_cues):
        prior_skipped = [c for c in numeric if c.source == "prior"]
        numeric = measured_cues
    unusable = [c for c in all_cues if not c.is_vague and not native_dims(c)]
    vague_kinds = sorted({c.vague_kind or "arbitrary" for c in vague})
    andaaz_unit = any(c.detail.get("andaaz_unit") for c in numeric if c.source != "prior")
    to_taste = "to_taste" in vague_kinds
    high = sensitivity == "high"

    if not numeric:
        return _vague_only(all_cues, vague_kinds, unusable, high=high)

    dim = _pick_dim(numeric, density, piece_g, preferred_dim) or "ml"
    obs: list[_Obs] = []
    dropped: list[int] = []
    for i, cue in enumerate(numeric):
        o = _observe(i, cue, dim, density, piece_g)
        if o is None:
            dropped.append(i)
        else:
            obs.append(o)
    if not obs:  # pragma: no cover - _pick_dim guarantees at least one
        return _vague_only(all_cues, vague_kinds, unusable, high=high)

    sum_tau = sum(o.tau for o in obs)
    mu = sum(o.tau * o.mu for o in obs) / sum_tau
    s_post = 1.0 / math.sqrt(sum_tau)

    measured = [o for o in obs if o.source != "prior"]
    priors = [o for o in obs if o.source == "prior"]
    max_z = 0.0
    for a in range(len(measured)):
        for b in range(a + 1, len(measured)):
            oa, ob = measured[a], measured[b]
            max_z = max(max_z, abs(oa.mu - ob.mu) / math.sqrt(oa.var + ob.var))
    prior_z = 0.0
    for p in priors:
        for o in measured:
            prior_z = max(prior_z, abs(o.mu - p.mu) / math.sqrt(o.var + p.var))

    # "thoda sa cheeni" against a measured 180 ml pour must never be averaged away.
    small_rule = False
    small_pseudo: list[tuple[float, float]] = []
    if "small" in vague_kinds and measured:
        lo_ml, hi_ml = small_vague_range_ml(typical_small_ml)
        lo_d, hi_d = convert(lo_ml, "ml", dim, density, piece_g), convert(hi_ml, "ml", dim, density, piece_g)
        if _pos(lo_d) and _pos(hi_d):
            mu_s = 0.5 * (math.log(lo_d) + math.log(hi_d))  # type: ignore[arg-type]
            s_s = math.log(hi_d / lo_d) / SIGMA_DIVISOR  # type: ignore[operator]
            small_pseudo.append((mu_s, s_s * s_s))
            for o in measured:
                if o.mu > mu_s:
                    max_z = max(max_z, (o.mu - mu_s) / math.sqrt(o.var + s_s * s_s))
        limit_ml = max(SMALL_VAGUE_ABS_ML, SMALL_VAGUE_FACTOR * (typical_small_ml or DEFAULT_TYPICAL_SMALL_ML))
        for o in measured:
            cue = numeric[o.index]
            if cue.source == "speech":
                continue
            amount_ml = convert(math.exp(o.mu), dim, "ml", density, piece_g)
            if amount_ml is not None and (
                amount_ml > limit_ml or (_pos(prior_mid_ml) and amount_ml > 1.5 * prior_mid_ml)  # type: ignore[operator]
            ):
                small_rule = True
    conflict = max_z > CONFLICT_Z or small_rule

    chi2_red = 0.0
    if conflict:
        # Birge ratio over the measured cues; a vague claim alone may widen the posterior at most
        # 2x, since "thoda sa" is a reason to ask, not a measurement.
        chi2 = sum(o.tau * (o.mu - mu) ** 2 for o in obs)
        dof = len(obs) - 1
        cap = math.inf
        if dof == 0 or chi2 / max(dof, 1) <= 1.0:
            chi2, dof, cap = 0.0, 0, 2.0
            for mu_s, var_s in small_pseudo:
                chi2 += (mu_s - mu) ** 2 / (var_s + s_post * s_post)
                dof += 1
        if dof > 0:
            chi2_red = chi2 / dof
            if chi2_red > 1.0:
                s_post *= min(cap, math.sqrt(chi2_red))

    weights = {o.index: o.tau / sum_tau for o in obs}
    dominant = max(obs, key=lambda o: o.tau)
    prior_share = sum(weights[o.index] for o in priors)
    method_source = "prior" if prior_share >= 0.5 else dominant.source

    # Confidence: tau-weighted cue confidence x precision, + agreement bonus, - conflict penalty.
    c_bar = sum(o.tau * (0.4 if o.source == "prior" else o.confidence) for o in obs) / sum_tau
    precision = math.exp(-max(0.0, s_post - 0.05) / 0.9)
    confidence = c_bar * precision
    independent = {numeric[o.index].witness for o in measured}
    if not conflict and len(independent) >= 2:
        confidence += (1.0 - confidence) * min(0.3, 0.15 * (len(independent) - 1))
    if conflict:
        confidence *= 0.6
    if not measured:
        confidence = min(confidence, 0.45)
    confidence = round(max(0.05, min(0.97, confidence)), 3)

    median = math.exp(mu)
    lo = math.exp(mu - Z90 * s_post)
    hi = math.exp(mu + Z90 * s_post)
    # Only vague words (plus the dish prior) means mom cooks this one by andaaz: keep the prior's
    # typical range as guidance but report it as "to taste".
    vague_only = bool(vague_kinds) and not measured
    quantity = _quantity_from_posterior(
        dim, median, lo, hi, density, piece_g, numeric, dominant, confidence, method_source,
        to_taste=to_taste or vague_only or (andaaz_unit and not conflict), display_mass=display_mass,
    )

    reason: str | None = None
    if conflict:
        reason = "conflict"
    elif ambiguous_unit and high:
        reason = "ambiguous_unit"
    elif vague_only and high and not to_taste:
        reason = "vague_high_sensitivity"
    elif prior_z > PRIOR_OUTLIER_Z and measured and not andaaz_unit:
        reason = "prior_outlier"
    elif confidence < LOW_CONFIDENCE and not quantity.to_taste:
        reason = "missing_quantity" if not measured else "low_confidence"
    needs_question = reason is not None

    evidence = [
        _evidence(c, weights.get(i), {"dropped": "not_commensurable"} if i in dropped else {})
        for i, c in enumerate(numeric)
    ]
    evidence += [_evidence(c, None, {}) for c in vague + unusable]
    evidence += [_evidence(c, None, {"not_fused": "andaaz_unit"}) for c in prior_skipped]
    evidence.append(
        Evidence(
            witness="orchestrator_fusion",
            confidence=confidence,
            detail={
                "fusion": "lognormal_ivw",
                "dim": dim,
                "median": _round(median),
                "ci90": [_round(lo), _round(hi)],
                "sigma_log": round(s_post, 4),
                "max_z": round(max_z, 3),
                "prior_z": round(prior_z, 3),
                "chi2_red": round(chi2_red, 3),
                "conflict": conflict,
                "dominant_source": dominant.source,
                "n_cues": len(obs),
                "vague_kinds": vague_kinds,
                "ambiguous_unit": ambiguous_unit,
            },
        )
    )
    return FusedQuantity(
        quantity=quantity,
        sigma_log=round(s_post, 5),
        max_z_score=round(max_z, 4),
        conflict=conflict,
        needs_question=needs_question,
        question_reason=reason,
        dominant_source=dominant.source,
        evidence=evidence,
        dim=dim,
        median=median,
        lo=lo,
        hi=hi,
        prior_z=round(prior_z, 4),
        chi2_red=round(chi2_red, 4),
        vague_kinds=vague_kinds,
        ambiguous_unit=ambiguous_unit,
    )


def _vague_only(
    cues: list[QuantityCue], kinds: list[str], unusable: list[QuantityCue], *, high: bool
) -> FusedQuantity:
    evidence = [_evidence(c, None, {}) for c in cues]
    if kinds:
        explicit_taste = "to_taste" in kinds
        conf = 0.6 if explicit_taste else 0.45
        needs = high and not explicit_taste
        quantity = Quantity(unit="to_taste", to_taste=True, confidence=conf, method="speech")
        reason = "vague_high_sensitivity" if needs else None
        source = "speech"
    else:
        spoken = next((c for c in unusable if c.value is not None and c.unit), None)
        lead = spoken or (cues[0] if cues else None)
        quantity = Quantity(
            value=spoken.value if spoken else None,
            unit=spoken.unit if spoken else None,
            confidence=0.3 if spoken else 0.1,
            method=SOURCE_METHOD.get(lead.source, "prior") if lead else "prior",  # type: ignore[arg-type]
        )
        needs, reason, source = True, "missing_quantity", lead.source if lead else "none"
    return FusedQuantity(
        quantity=quantity,
        sigma_log=1.0,
        max_z_score=0.0,
        conflict=False,
        needs_question=needs,
        question_reason=reason,
        dominant_source=source,
        evidence=evidence,
        vague_kinds=kinds,
    )


def _quantity_from_posterior(
    dim: Dim,
    median: float,
    lo: float,
    hi: float,
    density: float | None,
    piece_g: float | None,
    numeric: list[QuantityCue],
    dominant: _Obs,
    confidence: float,
    method_source: str,
    *,
    to_taste: bool,
    display_mass: bool = False,
) -> Quantity:
    ml = convert(median, dim, "ml", density, piece_g) if dim != "count" else None
    g = convert(median, dim, "g", density, piece_g)
    count = median if dim == "count" else None
    value: float | None = None
    unit: str | None = None
    lead = numeric[dominant.index]
    spoken = lead if lead.value is not None and lead.unit and lead.source != "prior" else None
    if spoken is None:
        # A spoken amount that the posterior still agrees with keeps mom's own words.
        for cue in numeric:
            if cue.source in ("speech", "author") and cue.value is not None and cue.unit:
                spoken = cue
                break
    if spoken is not None:
        own = _observe(0, spoken, dim, density, piece_g)
        if own is not None and abs(math.log(median) - own.mu) <= max(0.25, Z90 * own.s):
            value, unit = spoken.value, spoken.unit
            if dim == "count" and spoken.count is not None:
                count = spoken.count
    if value is None:
        if dim == "count":
            value = max(0.5, round(median * 2) / 2)
            count = value
            unit = _DIM_UNIT[dim]
        elif dim == "ml" and display_mass and g is not None:
            value, unit = _round(g), "g"
        else:
            value, unit = _round(median), _DIM_UNIT[dim]
    if dim == "count" and count is not None:
        count = max(0.5, round(count * 2) / 2)
    return Quantity(
        value=value,
        unit=unit,
        ml=_round(ml),
        g=_round(g),
        count=count,
        range=[_round(lo), _round(hi)],  # type: ignore[list-item]
        range_unit=dim,
        to_taste=to_taste,
        confidence=confidence,
        method=SOURCE_METHOD.get(method_source, "speech"),  # type: ignore[arg-type]
    )


# ───────────────────────────── split additions ─────────────────────────────


def _part_amount(part: FusedQuantity, dim: Dim) -> float | None:
    q = part.quantity
    value = {"ml": q.ml, "g": q.g, "count": q.count}[dim]
    return float(value) if _pos(value) else None


def _part_sigma(part: FusedQuantity, dim: Dim, amount: float) -> float:
    q = part.quantity
    if q.range and q.range_unit == dim and _pos(q.range[0]) and _pos(q.range[1]):
        return (q.range[1] - q.range[0]) / SIGMA_DIVISOR
    s = part.sigma_log if math.isfinite(part.sigma_log) else 0.3
    return amount * math.sqrt(max(0.0, math.expm1(s * s)))


_RESTATEMENT_REL_TOL = 0.02


def _restated_quantity(parts: Sequence[FusedQuantity]) -> tuple[Quantity, list[float]] | None:
    """If every part reports essentially the same amount, it is one addition restated (the cook
    naming the amount, then repeating or confirming it later) rather than a genuine split (2 tbsp
    + 1 tbsp, where the parts differ). Summing restated parts multiplies the real amount by how
    many times it was said (confirmed live, 2026-12-20: 240 ml wheat flour named twice, 20+ s
    apart, became 480 ml). A real split still has differing amounts and is unaffected.
    """
    dim: Dim | None = None
    for candidate in ([parts[0].dim] if parts[0].dim else []) + list(_DIMS):
        if candidate and all(_part_amount(p, candidate) is not None for p in parts):
            dim = candidate
            break
    if dim is None:
        return None
    amounts = [_part_amount(p, dim) for p in parts]
    assert all(a is not None for a in amounts)
    biggest, smallest = max(amounts), min(amounts)  # type: ignore[type-var]
    if biggest <= 0 or (biggest - smallest) / biggest > _RESTATEMENT_REL_TOL:
        return None
    lead = max(range(len(parts)), key=lambda i: parts[i].quantity.confidence)
    fractions = [0.0] * len(parts)
    fractions[lead] = 1.0
    return parts[lead].quantity.model_copy(deep=True), fractions


def sum_split_quantities(parts: Sequence[FusedQuantity]) -> tuple[Quantity, list[float]]:
    """Total of split additions (2 tbsp + 1 tbsp ghee) with per-addition ``amount_fraction``.

    Amounts add; their uncertainties add in quadrature. Fractions are normalized to sum to 1.
    A restated amount (every part equal, see ``_restated_quantity``) is never summed.
    """
    if not parts:
        raise ValueError("sum_split_quantities needs at least one part")
    if len(parts) == 1:
        return parts[0].quantity.model_copy(deep=True), [1.0]
    restated = _restated_quantity(parts)
    if restated is not None:
        return restated

    primary: Dim | None = None
    for dim in ([parts[0].dim] if parts[0].dim else []) + list(_DIMS):
        if dim and sum(1 for p in parts if _part_amount(p, dim) is not None) == len(parts):
            primary = dim
            break
    if primary is None:
        for dim in _DIMS:
            if any(_part_amount(p, dim) is not None for p in parts):
                primary = dim
                break

    amounts: list[float | None] = [(_part_amount(p, primary) if primary else None) for p in parts]
    known = [a for a in amounts if a is not None]
    filler = sorted(known)[len(known) // 2] if known else 1.0
    # A part has no amount here either because it's genuinely vague ("a little bit of wheat flour"
    # for dusting -- no measure was ever given) or for some other reason (a dim mismatch). Only the
    # latter should borrow the known median: filling a vague mention with the full known amount
    # assumes a dusting/brushing is the same size as the real addition, which inflated totals every
    # time mom mentioned using a bit more later (confirmed live, 2026-12-20: "one cup" wheat flour
    # + an unmeasured "a little bit" dusting -> 480 ml; "two tbsp" oil + two brushings -> 90 ml). A
    # vague mention with no measure contributes nothing countable to the total.
    filled = [
        0.0 if (a is None and parts[i].quantity.to_taste) else (a if a is not None else filler)
        for i, a in enumerate(amounts)
    ]
    total_primary = sum(filled)
    fractions = [a / total_primary for a in filled] if total_primary > 0 else [1.0 / len(parts)] * len(parts)
    fractions = [round(min(1.0, max(0.0, f)), 4) for f in fractions]
    drift = round(1.0 - sum(fractions), 4)
    biggest = max(range(len(fractions)), key=lambda i: fractions[i])
    fractions[biggest] = round(min(1.0, max(0.0, fractions[biggest] + drift)), 4)

    totals: dict[str, float | None] = {}
    for dim in _DIMS:
        vals = [_part_amount(p, dim) for p in parts]
        totals[dim] = sum(v for v in vals if v is not None) if all(v is not None for v in vals) else None

    rng: list[float] | None = None
    if primary is not None and total_primary > 0:
        sigma = math.sqrt(sum(_part_sigma(p, primary, a) ** 2 for p, a in zip(parts, filled, strict=True)))
        lo = max(total_primary * 0.2, total_primary - Z90 * sigma)
        rng = [_round(lo), _round(total_primary + Z90 * sigma)]  # type: ignore[list-item]

    units = {p.quantity.unit for p in parts}
    values = [p.quantity.value for p in parts]
    if len(units) == 1 and None not in units and all(v is not None for v in values):
        value, unit = sum(v for v in values if v is not None), units.pop()
    elif primary is not None:
        value, unit = _round(total_primary), _DIM_UNIT[primary]
    else:
        value, unit = None, None

    weights = [max(f, 1e-6) for f in fractions]
    confidence = sum(w * p.quantity.confidence for w, p in zip(weights, parts, strict=True)) / sum(weights)
    lead = parts[max(range(len(parts)), key=lambda i: fractions[i])]
    quantity = Quantity(
        value=_round(value) if isinstance(value, float) else value,
        unit=unit,
        ml=_round(totals["ml"]),
        g=_round(totals["g"]),
        count=totals["count"],
        range=rng,
        range_unit=primary if rng else None,
        to_taste=all(p.quantity.to_taste for p in parts),
        confidence=round(max(0.05, min(0.97, confidence * 0.97)), 3),
        method=lead.quantity.method,
    )
    return quantity, fractions


# ───────────────────────────── grain / cut prep ─────────────────────────────


def _grain_data(item: Any) -> tuple[dict[str, Any], float]:
    if hasattr(item, "data") and hasattr(item, "kind"):
        data, conf = dict(item.data), item.confidence
    elif isinstance(item, dict) and isinstance(item.get("data"), dict):
        data, conf = dict(item["data"]), item.get("confidence")
    else:
        data, conf = dict(item or {}), None
    if conf is None:
        conf = data.get("confidence", 0.5)
    return data, float(conf or 0.5)


def _hint_prep(hints: Iterable[str]) -> tuple[str | None, str | None, list[str]]:
    cut: str | None = None
    coarseness: str | None = None
    notes: list[str] = []
    for hint in hints:
        tokens = tokenize_text(hint)
        matched = find_phrases(tokens, [(p, (f, v)) for p, f, v in PREP_PHRASES])
        for _, _, (field, value) in matched:
            if field == "cut" and cut is None:
                cut = value
            elif field == "coarseness" and coarseness is None:
                coarseness = value
            elif field == "note" and value not in notes:
                notes.append(value)
        if not matched:
            direct_c = normalize_coarseness(hint)
            if direct_c and coarseness is None:
                coarseness = direct_c
    return cut, coarseness, notes


def _coarseness_from_grain_mm(mm: float | None) -> str | None:
    if not _pos(mm):
        return None
    if mm < 0.2:  # type: ignore[operator]
        return "powder"
    if mm < 0.6:  # type: ignore[operator]
        return "fine"
    if mm < 1.5:  # type: ignore[operator]
        return "medium"
    return "coarse"


def fuse_grain_prep(
    grain_items: Sequence[Any],
    *,
    cut_hints: Sequence[str] = (),
    speech_hints: Sequence[str] = (),
    catalog_record: dict[str, Any] | None = None,
) -> Prep | None:
    """Combine W7 grain metrics with spoken/visual cut hints, never inventing unresolved sizes.

    A Nyquist-limited measurement (texture finer than the camera can resolve) keeps
    ``size_mm = None`` whatever else is known; only the qualitative coarseness survives.
    """
    hint_cut, hint_coarse, hint_notes = _hint_prep(list(speech_hints))
    for raw in cut_hints:
        if raw and hint_cut is None:
            hint_cut = normalize_cut(raw)
    resolved: list[tuple[dict[str, Any], float]] = []
    limited: list[tuple[dict[str, Any], float]] = []
    for item in grain_items:
        data, conf = _grain_data(item)
        p50 = data.get("p50_mm")
        if data.get("nyquist_limited") or str(data.get("mode", "")).startswith("nyquist") or not _pos(p50):
            limited.append((data, conf))
        else:
            resolved.append((data, conf))

    if resolved:
        weights = [max(CONFIDENCE_FLOOR, c) for _, c in resolved]
        log_mean = sum(w * math.log(float(d["p50_mm"])) for (d, _), w in zip(resolved, weights, strict=True))
        p50 = math.exp(log_mean / sum(weights))
        p10s = [float(d["p10_mm"]) for d, _ in resolved if _pos(d.get("p10_mm"))]
        p90s = [float(d["p90_mm"]) for d, _ in resolved if _pos(d.get("p90_mm"))]
        best, _ = max(resolved, key=lambda dc: dc[1])
        coarseness = normalize_coarseness(best.get("coarseness")) or hint_coarse
        notes = [str(best["notes"])] if best.get("notes") else []
        if hint_coarse and coarseness and hint_coarse != coarseness:
            notes.append(f"spoken as {hint_coarse}")
        notes += hint_notes
        size_range = [round(min(p10s), 2), round(max(p90s), 2)] if p10s and p90s else None
        if size_range and not size_range[0] <= p50 <= size_range[1]:
            size_range = None
        return Prep(
            cut=normalize_cut(best.get("cut_class")) or hint_cut,
            size_mm=round(p50, 2),
            size_range_mm=size_range,
            coarseness=coarseness,  # type: ignore[arg-type]
            nyquist_limited=False,
            notes="; ".join(notes) or None,
        )

    if limited:
        data, _ = max(limited, key=lambda dc: dc[1])
        catalog_coarse = _coarseness_from_grain_mm((catalog_record or {}).get("typical_grain_mm"))
        coarseness = hint_coarse or normalize_coarseness(data.get("coarseness")) or catalog_coarse
        nyq = data.get("nyquist_min_mm")
        msg = "Grain is finer than the camera can resolve"
        if _pos(nyq):
            msg += f" (Nyquist limit {float(nyq):.2f} mm)"
        msg += "; size not measured."
        extra = f" {data['notes']}" if data.get("notes") else ""
        return Prep(
            cut=normalize_cut(data.get("cut_class")) or hint_cut,
            size_mm=None,
            size_range_mm=None,
            coarseness=coarseness,  # type: ignore[arg-type]
            nyquist_limited=True,
            notes=(msg + extra + ("; " + ", ".join(hint_notes) if hint_notes else "")).strip(),
        )

    if hint_cut or hint_coarse or hint_notes:
        return Prep(
            cut=hint_cut,
            coarseness=hint_coarse,  # type: ignore[arg-type]
            notes=", ".join(hint_notes) or None,
        )
    return None
