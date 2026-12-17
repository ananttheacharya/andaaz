"""FastAPI geometry worker for SageMaker (/ping, /invocations) and Colab HTTP (/measure)."""

from __future__ import annotations

import logging
import os
import secrets
from typing import Any

import numpy as np
from fastapi import Depends, FastAPI, Header, HTTPException, Request, status
from PIL import Image
from pydantic import ValidationError

from andaaz_metrology.measure import decode_image_b64, measure_request
from andaaz_metrology.schemas import GeometryRequest, GeometryResponse

logger = logging.getLogger("andaaz.geometry_container")

MAX_PAYLOAD_BYTES = 12 * 1024 * 1024
MAX_CLIP_FRAMES = 16


class SamDepthEngine:
    """Optional GPU engine pairing Depth Anything V2/V3 with SAM 2.1/3 segmentation."""

    def __init__(self, device: str | None = None) -> None:
        requested = (device or os.environ.get("ANDAAZ_GEOM_DEVICE", "cpu")).strip().lower()
        self.device: str = "cpu"
        self.backend_name: str = "cpu"
        self._depth_pipe: Any = None
        self._sam_model: Any = None
        self._grounding_pipe: Any = None
        self.load_warnings: list[str] = []

        if requested != "cuda":
            return

        try:
            import torch
        except ImportError as exc:
            msg = f"CUDA requested but PyTorch unavailable ({exc}); falling back to CPU metrology."
            logger.warning(msg)
            self.load_warnings.append(msg)
            return

        if not torch.cuda.is_available():
            msg = "ANDAAZ_GEOM_DEVICE=cuda requested but no CUDA device detected; falling back to CPU."
            logger.warning(msg)
            self.load_warnings.append(msg)
            return

        loaded_any = False
        depth_model_id = os.environ.get(
            "ANDAAZ_DEPTH_MODEL",
            "depth-anything/Depth-Anything-V2-Metric-Indoor-Large-hf",
        )
        try:
            from transformers import pipeline

            self._depth_pipe = pipeline(
                task="depth-estimation",
                model=depth_model_id,
                device=0,
            )
            loaded_any = True
        except Exception as exc:
            msg = f"Failed to load Depth Anything model {depth_model_id!r}: {exc}"
            logger.warning(msg)
            self.load_warnings.append(msg)

        sam_model_id = os.environ.get("ANDAAZ_SAM_MODEL", "sam2.1_b.pt")
        try:
            from ultralytics import SAM  # type: ignore[import-not-found]

            self._sam_model = SAM(sam_model_id)
            loaded_any = True
        except Exception as exc:
            msg = f"Failed to load SAM model {sam_model_id!r}: {exc}"
            logger.warning(msg)
            self.load_warnings.append(msg)

        grounding_model_id = os.environ.get("ANDAAZ_GROUNDING_MODEL", "")
        if grounding_model_id:
            try:
                from transformers import pipeline

                self._grounding_pipe = pipeline(
                    task="zero-shot-object-detection",
                    model=grounding_model_id,
                    device=0,
                )
            except Exception as exc:
                logger.warning("Optional GroundingDINO model %r failed to load: %s", grounding_model_id, exc)

        if loaded_any:
            self.device = "cuda"
            self.backend_name = "gpu_sam_da3"

    def _infer_gpu_aux(
        self,
        req: GeometryRequest,
        img_bgr: np.ndarray,
    ) -> tuple[np.ndarray | None, np.ndarray | None]:
        depth_map: np.ndarray | None = None
        mask: np.ndarray | None = None

        rgb = img_bgr[:, :, ::-1]
        pil_img = Image.fromarray(rgb)

        if self._depth_pipe is not None:
            try:
                out = self._depth_pipe(pil_img)
                pred_depth = out.get("predicted_depth")
                if pred_depth is not None:
                    depth_map = np.asarray(pred_depth, dtype=np.float32)
                elif out.get("depth") is not None:
                    depth_map = np.asarray(out["depth"], dtype=np.float32)
            except Exception as exc:
                logger.warning("Depth estimation failed on frame; continuing without depth: %s", exc)

        bbox = req.bbox_xyxy
        if bbox is None and req.object_prompt and self._grounding_pipe is not None:
            try:
                dets = self._grounding_pipe(pil_img, candidate_labels=[req.object_prompt])
                if dets:
                    top = max(dets, key=lambda d: float(d.get("score", 0.0)))
                    box = top.get("box", {})
                    if all(k in box for k in ("xmin", "ymin", "xmax", "ymax")):
                        bbox = [float(box["xmin"]), float(box["ymin"]), float(box["xmax"]), float(box["ymax"])]
            except Exception as exc:
                logger.warning("Grounding detection failed: %s", exc)

        if self._sam_model is not None:
            try:
                if bbox is not None:
                    results = self._sam_model.predict(rgb, bboxes=[bbox], verbose=False)
                else:
                    h, w = rgb.shape[:2]
                    results = self._sam_model.predict(rgb, points=[[w // 2, h // 2]], labels=[1], verbose=False)
                if results and getattr(results[0], "masks", None) is not None and len(results[0].masks.data) > 0:
                    m_tensor = results[0].masks.data[0]
                    mask_arr = m_tensor.cpu().numpy() if hasattr(m_tensor, "cpu") else np.asarray(m_tensor)
                    mask = (mask_arr > 0.5).astype(np.uint8) * 255
            except Exception as exc:
                logger.warning("SAM segmentation failed on frame; continuing with edge detector: %s", exc)

        return depth_map, mask

    def run(self, req: GeometryRequest) -> GeometryResponse:
        """Run metrology with GPU masks/depth when loaded, or CPU fallback."""
        depth_map: np.ndarray | None = None
        mask: np.ndarray | None = None

        if self.backend_name == "gpu_sam_da3":
            raw_b64 = req.image_b64 or (req.clip_frames_b64[0] if req.clip_frames_b64 else None)
            if raw_b64:
                img_bgr = decode_image_b64(raw_b64)
                depth_map, mask = self._infer_gpu_aux(req, img_bgr)

        resp = measure_request(
            req,
            backend_name=self.backend_name,
            depth_map=depth_map,
            mask=mask,
        )
        if self.load_warnings:
            resp.warnings.extend(self.load_warnings)
        return resp


def _verify_bearer_token(authorization: str | None = Header(default=None)) -> None:
    expected = os.environ.get("ANDAAZ_GEOMETRY_TOKEN", "").strip()
    if not expected:
        return
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid Bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    provided = authorization.removeprefix("Bearer ").strip()
    if not secrets.compare_digest(provided, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )


def create_app(engine: SamDepthEngine | None = None) -> FastAPI:
    """Create configured FastAPI app instance."""
    app = FastAPI(title="Andaaz Geometry Worker", version="0.1.0")
    worker_engine = engine or SamDepthEngine()
    app.state.engine = worker_engine

    @app.get("/ping")
    @app.get("/health")
    def health() -> dict[str, str]:
        return {
            "status": "ok",
            "backend": worker_engine.backend_name,
            "device": worker_engine.device,
        }

    @app.post("/invocations", response_model=GeometryResponse)
    @app.post("/measure", response_model=GeometryResponse)
    async def invocations(
        request: Request,
        _: None = Depends(_verify_bearer_token),
    ) -> GeometryResponse:
        content_length = request.headers.get("content-length")
        if content_length is not None:
            try:
                if int(content_length) > MAX_PAYLOAD_BYTES:
                    raise HTTPException(
                        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                        detail=f"Payload exceeds {MAX_PAYLOAD_BYTES} bytes",
                    )
            except ValueError:
                pass

        body = await request.body()
        if len(body) > MAX_PAYLOAD_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=f"Payload exceeds {MAX_PAYLOAD_BYTES} bytes",
            )

        try:
            req = GeometryRequest.model_validate_json(body)
        except ValidationError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=exc.errors(),
            ) from exc

        if len(req.clip_frames_b64) > MAX_CLIP_FRAMES:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"clip_frames_b64 capped at {MAX_CLIP_FRAMES} frames",
            )

        try:
            return worker_engine.run(req)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc

    return app


app = create_app()
