"""Mom's side REST API (docs/api-contract.md, the subset the Android app calls).

Run:  uv run uvicorn tools.api:app --host 0.0.0.0 --port 8000
Env:  ANDAAZ_API_DIR (default .andaaz_cache/api), ANDAAZ_API_MOCK=0 to call real AWS models.

shortcut: state lives in a local folder and the pipeline runs in-process; move captures/recipes
to S3 + DynamoDB and the pipeline to an async worker when this is deployed behind API Gateway.
"""

from __future__ import annotations

import json
import os
import re
import threading
import uuid
from pathlib import Path
from typing import Any

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

DATA = Path(os.environ.get("ANDAAZ_API_DIR", ".andaaz_cache/api")).resolve()
MOCK = os.environ.get("ANDAAZ_API_MOCK", "1") != "0"
_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_lock = threading.Lock()
_catalog: Any = None

app = FastAPI(title="Andaaz mom API")


def _dir(capture_id: str) -> Path:
    if not _ID.match(capture_id):
        raise HTTPException(400, "bad id")
    return DATA / capture_id


def _record(capture_id: str) -> dict[str, Any]:
    path = _dir(capture_id) / "capture.json"
    if not path.exists():
        raise HTTPException(404, "no such capture")
    return json.loads(path.read_text("utf-8"))


def _save(capture_id: str, record: dict[str, Any]) -> None:
    path = _dir(capture_id) / "capture.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(record, ensure_ascii=False), "utf-8")
    tmp.replace(path)


def _servings(text: str | None) -> float | None:
    m = re.search(r"\d+", text or "")
    return float(m.group()) if m else None


class NewCapture(BaseModel):
    capture_id: str | None = None
    dish_hint: str | None = None
    servings: str | None = None
    languages: list[str] | None = None
    prompts: list[dict[str, Any]] = []


@app.post("/captures")
def create_capture(body: NewCapture) -> dict[str, str]:
    capture_id = body.capture_id or uuid.uuid4().hex
    folder = _dir(capture_id)
    folder.mkdir(parents=True, exist_ok=True)
    with _lock:
        record = json.loads((folder / "capture.json").read_text("utf-8")) if (folder / "capture.json").exists() else {}
        if record.get("status") in ("processing", "ready"):
            return {"capture_id": capture_id}  # retried upload of a capture already started
        record.update(body.model_dump(exclude_none=True), capture_id=capture_id, status="uploading")
        _save(capture_id, record)
    return {"capture_id": capture_id}


async def _receive(request: Request, dest: Path) -> None:
    tmp = dest.with_suffix(".part")
    with tmp.open("wb") as out:
        async for chunk in request.stream():
            out.write(chunk)
    if tmp.stat().st_size == 0:
        tmp.unlink()
        raise HTTPException(400, "empty upload")
    tmp.replace(dest)


@app.post("/captures/{capture_id}/video")
async def upload_video(capture_id: str, request: Request) -> dict[str, str]:
    _record(capture_id)
    await _receive(request, _dir(capture_id) / "video.mp4")
    return {"status": "ok"}


@app.post("/captures/{capture_id}/final_photo")
async def upload_photo(capture_id: str, request: Request) -> dict[str, str]:
    _record(capture_id)
    await _receive(request, _dir(capture_id) / "final.jpg")
    return {"status": "ok"}


def _run(capture_id: str) -> None:
    global _catalog
    from andaaz_catalog import CatalogStore
    from andaaz_orchestrator.pipeline import run_capture_pipeline

    record = _record(capture_id)
    try:
        _catalog = _catalog or CatalogStore()
        bedrock = None
        if not MOCK:
            from andaaz_common.bedrock import BedrockClient

            bedrock = BedrockClient()
        result = run_capture_pipeline(
            _dir(capture_id) / "video.mp4", out_dir=_dir(capture_id) / "bundle", catalog=_catalog,
            dish_hint=record.get("dish_hint"), servings_hint=_servings(record.get("servings")),
            languages=record.get("languages"), mock=MOCK, offline=MOCK, bedrock=bedrock,
        )
        (_dir(capture_id) / "graph.json").write_text(json.dumps(result.graph.to_json_dict(), ensure_ascii=False), "utf-8")
        record.update(status="ready", warnings=result.warnings)
    except Exception as err:  # keep the upload; the capture can be re-run with POST /start
        record.update(status="failed", error=repr(err))
    with _lock:
        _save(capture_id, record)


@app.post("/captures/{capture_id}/start")
def start(capture_id: str, tasks: BackgroundTasks) -> dict[str, str]:
    with _lock:
        record = _record(capture_id)
        if not (_dir(capture_id) / "video.mp4").exists():
            raise HTTPException(409, "upload the video first")
        if record["status"] in ("processing", "ready"):
            return {"status": record["status"]}
        record["status"] = "processing"
        _save(capture_id, record)
    tasks.add_task(_run, capture_id)
    return {"status": "processing"}


def _summary(capture_id: str) -> dict[str, Any]:
    record = _record(capture_id)
    graph_path = _dir(capture_id) / "graph.json"
    graph = json.loads(graph_path.read_text("utf-8")) if graph_path.exists() else None
    photo = f"/assets/{capture_id}/final.jpg" if (_dir(capture_id) / "final.jpg").exists() else None
    return {"id": capture_id, "status": record["status"], "dish_hint": record.get("dish_hint"),
            "final_photo": photo, "graph": graph}


@app.get("/recipes")
def recipes() -> list[dict[str, Any]]:
    if not DATA.exists():
        return []
    folders = sorted((p for p in DATA.iterdir() if (p / "capture.json").exists()),
                     key=lambda p: p.stat().st_mtime, reverse=True)
    return [_summary(p.name) for p in folders]


@app.get("/recipes/{recipe_id}")
def recipe(recipe_id: str) -> dict[str, Any]:
    return _summary(recipe_id)


class Answers(BaseModel):
    answers: list[dict[str, Any]]


@app.post("/recipes/{recipe_id}/answers")
def answer(recipe_id: str, body: Answers) -> dict[str, Any]:
    global _catalog
    from andaaz_catalog import CatalogStore
    from andaaz_common.models import RecipeGraph
    from andaaz_orchestrator.clarify import apply_answers

    graph_path = _dir(recipe_id) / "graph.json"
    if not graph_path.exists():
        raise HTTPException(409, "recipe not ready")
    _catalog = _catalog or CatalogStore()
    with _lock:
        graph = RecipeGraph.model_validate_json(graph_path.read_text("utf-8"))
        result = apply_answers(graph, body.answers, catalog=_catalog, offline=True)
        graph_path.write_text(json.dumps(result.graph.to_json_dict(), ensure_ascii=False), "utf-8")
    return _summary(recipe_id)


@app.get("/assets/{capture_id}/{name}")
def asset(capture_id: str, name: str) -> FileResponse:
    if name not in ("final.jpg", "video.mp4"):
        raise HTTPException(404, "no such asset")
    path = _dir(capture_id) / name
    if not path.exists():
        raise HTTPException(404, "no such asset")
    return FileResponse(path)
