"""Pydantic v2 request and response schemas for ``andaaz_metrology``."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator


def _validate_bbox4(value: list[float] | tuple[float, ...] | None) -> list[float] | None:
    if value is None:
        return None
    coords = [float(v) for v in value]
    if len(coords) != 4:
        raise ValueError(f"Expected 4 bbox coordinates [x1, y1, x2, y2], got {len(coords)}")
    return coords


class AnchorDetection(BaseModel):
    """Detected visual reference object used to infer pixel-to-millimetre scale."""

    label: str
    bbox_xyxy: list[float] | None = None
    px_size: float | None = Field(default=None, gt=0.0)
    confidence: float = Field(default=0.8, ge=0.0, le=1.0)
    depth_m: float | None = Field(default=None, gt=0.0)
    nominal_mm: float | None = Field(default=None, gt=0.0)
    sigma_mm: float | None = Field(default=None, ge=0.0)

    @field_validator("bbox_xyxy", mode="before")
    @classmethod
    def _check_bbox(cls, value: list[float] | tuple[float, ...] | None) -> list[float] | None:
        return _validate_bbox4(value)


class GeometryRequest(BaseModel):
    """HTTP and direct-Python request contract for kitchen metrology inference."""

    image_b64: str | None = None
    clip_frames_b64: list[str] = Field(default_factory=list)
    clip_timestamps: list[float] = Field(default_factory=list)
    task: Literal["all", "container", "grain", "color", "pour", "anchors"] = "all"
    object_prompt: str | None = None
    ingredient_hint: str | None = None
    utensil_hint: str | None = None
    bbox_xyxy: list[float] | None = None
    roi_bbox_xyxy: list[float] | None = None
    known_mm_per_px: float | None = Field(default=None, gt=0.0)
    known_sigma_mm_per_px: float | None = Field(default=None, ge=0.0)
    expected_feature_mm: float | None = Field(default=None, gt=0.0)
    viscosity_class: Literal["water", "milk", "oil", "ghee", "batter", "honey"] = "water"
    hand_landmarks_px: list[list[float]] | None = None
    anchor_detections: list[AnchorDetection] = Field(default_factory=list)

    # Optional structured inputs for direct / multi-cue metrology calls.
    fill_fraction: float | None = Field(default=None, ge=0.0, le=1.0)
    pour_widths_px: list[float] | None = None
    scoop_signal: list[float] | None = None
    scoop_unit_ml: float | None = Field(default=None, gt=0.0)
    scoop_unit_sigma_ml: float | None = Field(default=None, ge=0.0)
    start_lab: list[float] | None = None
    done_lab: list[float] | None = None
    intrinsics_k: list[list[float]] | None = None
    plane_abcd: list[float] | None = None

    @field_validator("bbox_xyxy", "roi_bbox_xyxy", mode="before")
    @classmethod
    def _check_bboxes(cls, value: list[float] | tuple[float, ...] | None) -> list[float] | None:
        return _validate_bbox4(value)


class AnchorEstimate(BaseModel):
    """Scale estimate contributed by a single anchor cue."""

    name: str
    mm_per_px: float = Field(gt=0.0)
    sigma_mm_per_px: float = Field(ge=0.0)
    px_measured: float | None = None
    nominal_mm: float | None = None
    confidence: float = Field(default=0.7, ge=0.0, le=1.0)
    accepted: bool = True
    z_score: float | None = None
    source: str = "prior"


class ScaleEstimate(BaseModel):
    """Fused image plane scale (mm/px) with propagated uncertainty."""

    mm_per_px: float = Field(gt=0.0)
    sigma_mm_per_px: float = Field(ge=0.0)
    confidence: float = Field(ge=0.0, le=1.0)
    anchors_used: list[AnchorEstimate] = Field(default_factory=list)
    rejected_anchors: list[AnchorEstimate] = Field(default_factory=list)


class ContainerEstimate(BaseModel):
    """Estimated container dimensions, capacity, and fill volume."""

    utensil_class: str
    diameter_cm: float = Field(ge=0.0)
    height_cm: float = Field(ge=0.0)
    capacity_ml: float = Field(ge=0.0)
    fill_fraction: float = Field(ge=0.0, le=1.0)
    fill_ml: float = Field(ge=0.0)
    sigma_ml: float = Field(ge=0.0)
    confidence: float = Field(ge=0.0, le=1.0)
    sigma_capacity_ml: float | None = None
    shape: str | None = None
    rim_ellipse: list[float] | None = None


class HandVolumeEstimate(BaseModel):
    """Hand-biometric handful (mutthi) volume estimate."""

    mutthi_ml: float = Field(ge=0.0)
    sigma_ml: float = Field(ge=0.0)
    palm_width_mm: float = Field(gt=0.0)
    confidence: float = Field(ge=0.0, le=1.0)
    is_cupped: bool | None = None


class GrainEstimate(BaseModel):
    """Nyquist-guarded grain texture and chopped/grated piece size estimate."""

    mode: Literal["granular_fft", "macroscopic_watershed", "nyquist_limited"]
    p10_mm: float | None = None
    p50_mm: float | None = None
    p90_mm: float | None = None
    nyquist_min_mm: float | None = None
    nyquist_limited: bool = False
    sharpness_laplacian: float = Field(ge=0.0)
    coarseness: Literal["powder", "fine", "medium", "coarse"] | None = None
    cut_class: str | None = None
    confidence: float = Field(ge=0.0, le=1.0)
    notes: str = ""
    p50_px: float | None = None
    count: int | None = None
    aspect_ratio: float | None = None


class PourEstimate(BaseModel):
    """Estimated poured or scooped volume."""

    ml: float = Field(ge=0.0)
    sigma_ml: float = Field(ge=0.0)
    duration_s: float = Field(ge=0.0)
    method: Literal["stream_integration", "fill_delta", "scoop_count"]
    scoop_count: int | None = None
    confidence: float = Field(ge=0.0, le=1.0)


class ColorEstimate(BaseModel):
    """Specular-masked gray-world CIE L*a*b* color and doneness estimate."""

    lab: list[float]
    white_balance_gains: list[float]
    # "surround": gains from a ring of counter around the pan (hue kept); "self": from the food itself.
    white_balance_reference: Literal["surround", "self"] = "self"
    specular_fraction: float = Field(ge=0.0, le=1.0)
    doneness_progress: float | None = None


class GeometryResponse(BaseModel):
    """Unified metrology output returned by ``measure_request`` and HTTP endpoints."""

    backend: Literal["cpu", "gpu_sam_da3"] = "cpu"
    scale: ScaleEstimate | None = None
    container: ContainerEstimate | None = None
    hand_volume: HandVolumeEstimate | None = None
    grain: GrainEstimate | None = None
    pour: PourEstimate | None = None
    color: ColorEstimate | None = None
    warnings: list[str] = Field(default_factory=list)
