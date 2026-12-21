"""Mom's side REST API (docs/api-contract.md, the subset the Android app calls).

Run:  uv run uvicorn tools.api:app --host 0.0.0.0 --port 8000
Env:  ANDAAZ_API_DIR (default .andaaz_cache/api), ANDAAZ_API_MODE=mock|offline|live (default mock;
      ANDAAZ_API_MOCK=0 means live).
      ANDAAZ_API_MOCK=0 ANDAAZ_API_NO_BEDROCK=1: real AWS without Bedrock (Free plan): Whisper on SageMaker
      (W10, needs ANDAAZ_ENABLE_WHISPER=1 and the endpoint up), local geometry, the rule-based builder.

shortcut: state lives in a local folder and the pipeline runs in-process; move captures/recipes
to S3 + DynamoDB and the pipeline to an async worker when this is deployed behind API Gateway.
"""

from __future__ import annotations

import asyncio
import contextlib
import html
import ipaddress
import json
import logging
import os
import re
import socket
import threading
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel

from tools.auth import install as install_auth
from tools.auth import verifier_from_env

_log = logging.getLogger(__name__)

DATA = Path(os.environ.get("ANDAAZ_API_DIR", ".andaaz_cache/api")).resolve()
# mock: scripted witnesses (tests, UI work); offline: the real pipeline without cloud calls (captions,
# on-device geometry); live: real AWS models. ANDAAZ_API_MOCK=0 still means live.
MODE = os.environ.get("ANDAAZ_API_MODE") or ("mock" if os.environ.get("ANDAAZ_API_MOCK", "1") != "0" else "live")
if MODE not in ("mock", "offline", "live"):
    raise ValueError(f"ANDAAZ_API_MODE must be mock, offline or live, not {MODE!r}")
MOCK = MODE == "mock"
NO_BEDROCK = MODE == "live" and os.environ.get("ANDAAZ_API_NO_BEDROCK", "0") == "1"
# ANDAAZ_API_NO_BEDROCK=0 ANDAAZ_NOVA_TEXT_ONLY=1: Bedrock stays on, but only for text (the fused
# transcript + W7 geometry) -- never video -- to keep each recipe to a handful of Bedrock calls.
NOVA_TEXT_ONLY = MODE == "live" and not NO_BEDROCK and os.environ.get("ANDAAZ_NOVA_TEXT_ONLY", "0") == "1"
# The witnesses that work without Bedrock or Transcribe.
NO_BEDROCK_WITNESSES = {"w0_captions", "w4_saaras", "w7_geometry", "w10_whisper", "w11_gpu_asr"}
_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_lock = threading.Lock()
_catalog: Any = None

app = FastAPI(title="Andaaz mom API")
AUTH = verifier_from_env()
install_auth(app, AUTH)


@app.get("/health")
def health() -> dict[str, Any]:
    return {"ok": True, "mock": MOCK, "no_bedrock": NO_BEDROCK, "nova_text_only": NOVA_TEXT_ONLY,
            "auth": AUTH is not None}


@app.get("/me")
def me(request: Request) -> dict[str, Any]:
    """Who is signed in (Cognito claims), or ``{"user": null}`` when sign-in is off."""
    claims = request.state.user or {}
    if not claims:
        return {"user": None}
    return {"user": {"sub": claims.get("sub"), "username": claims.get("cognito:username") or claims.get("username"),
                     "email": claims.get("email")}}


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


def _user(request: Request) -> str | None:
    """The caller's Cognito ``sub``; None when sign-in is off (local dev), where every check passes."""
    if AUTH is None:
        return None
    return (getattr(request.state, "user", None) or {}).get("sub")


def _can_view(record: dict[str, Any], sub: str | None) -> bool:
    # Recipes saved before owners were checked (no created_by) stay visible to everyone signed in.
    owner = record.get("created_by")
    # sample: true marks a starter recipe every account sees (read-only), so no one starts with an empty list.
    return sub is None or not owner or owner == sub or bool(record.get("sample")) or sub in (record.get("shared_with") or [])


def _viewable(request: Request, capture_id: str) -> dict[str, Any]:
    record = _record(capture_id)
    if not _can_view(record, _user(request)):
        raise HTTPException(404, "no such capture")  # 404, not 403: don't confirm the id exists
    return record


def _owned(request: Request, capture_id: str) -> dict[str, Any]:
    record = _record(capture_id)
    sub = _user(request)
    if sub is not None and record.get("created_by") != sub:
        if not _can_view(record, sub):
            raise HTTPException(404, "no such capture")
        raise HTTPException(403, "only the person who made this recipe can do that")
    return record


def _servings(text: str | None) -> float | None:
    m = re.search(r"\d+", text or "")
    return float(m.group()) if m else None


class NewCapture(BaseModel):
    capture_id: str | None = None
    dish_hint: str | None = None
    servings: str | None = None
    languages: list[str] | None = None
    prompts: list[dict[str, Any]] = []
    source_url: str | None = None  # a video link or a recipe web page, instead of an uploaded video


@app.post("/captures")
def create_capture(body: NewCapture, request: Request) -> dict[str, str]:
    if body.source_url is not None and urlsplit(body.source_url).scheme not in ("http", "https"):
        raise HTTPException(400, "source_url must be an http(s) link")
    capture_id = body.capture_id or uuid.uuid4().hex
    folder = _dir(capture_id)
    folder.mkdir(parents=True, exist_ok=True)
    with _lock:
        record = json.loads((folder / "capture.json").read_text("utf-8")) if (folder / "capture.json").exists() else {}
        sub = _user(request)
        # An id that exists is only ever its owner's to retry: nobody else may change or claim it (an ownerless
        # legacy one included), and they get the same 404 whatever its status.
        if record and sub is not None and record.get("created_by") != sub:
            raise HTTPException(404, "no such capture")
        if record.get("status") in ("processing", "ready"):
            return {"capture_id": capture_id}  # retried upload of a capture already started
        record.update(body.model_dump(exclude_none=True), capture_id=capture_id, status="uploading")
        if sub:
            record.setdefault("created_by", sub)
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
    _owned(request, capture_id)
    await _receive(request, _dir(capture_id) / "video.mp4")
    return {"status": "ok"}


MAX_PAGE_BYTES = 5_000_000


@app.post("/captures/{capture_id}/page")
async def upload_page(capture_id: str, request: Request) -> dict[str, str]:
    """The recipe page as the phone's browser showed it (HTML). Sites that refuse servers still
    open for a person on her phone; the server then reads the recipe from this copy, never fetching."""
    _owned(request, capture_id)
    dest = _dir(capture_id) / "page.html"
    await _receive(request, dest)
    if dest.stat().st_size > MAX_PAGE_BYTES:
        dest.unlink()
        raise HTTPException(413, "page too large")
    return {"status": "ok"}


@app.post("/captures/{capture_id}/final_photo")
async def upload_photo(capture_id: str, request: Request) -> dict[str, str]:
    _owned(request, capture_id)
    await _receive(request, _dir(capture_id) / "final.jpg")
    return {"status": "ok"}


_VIDEO_HOSTS = ("youtube.com", "youtu.be", "instagram.com", "facebook.com", "fb.watch", "vimeo.com", "dailymotion.com")


def _on_video_host(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in _VIDEO_HOSTS)


def _is_video_link(url: str) -> bool:
    return _on_video_host(url) or url.lower().split("?")[0].endswith(".mp4")


def _check_public(url: str) -> None:
    """Refuse a link the server must not fetch: not http(s), with a password, or to a private/loopback/link-local address."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError(f"not an http(s) link: {url}")
    if parts.username or parts.password:
        raise ValueError("refusing a link with a username or password")
    for info in socket.getaddrinfo(parts.hostname, None):
        ip = ipaddress.ip_address(info[4][0])
        if not ip.is_global or (ip.version == 6 and ip.ipv4_mapped and not ip.ipv4_mapped.is_global):
            raise ValueError(f"refusing non-public address for {parts.hostname}")


def _fetch_video(url: str, dest: Path, limit: int = 500_000_000) -> None:
    """Download a direct video link here, every redirect hop checked, instead of handing it to yt-dlp."""
    for _ in range(5):
        _check_public(url)
        with httpx.stream("GET", url, timeout=30, headers={"User-Agent": "Mozilla/5.0 (Andaaz recipe import)"}) as resp:
            if resp.is_redirect:
                url = urljoin(url, resp.headers["location"])
                continue
            resp.raise_for_status()
            tmp, size = dest.with_suffix(".part"), 0
            try:
                with tmp.open("wb") as out:
                    for chunk in resp.iter_bytes():
                        size += len(chunk)
                        if size > limit:
                            raise ValueError("video too large")
                        out.write(chunk)
                tmp.replace(dest)
            finally:
                tmp.unlink(missing_ok=True)
            return
    raise ValueError("too many redirects")


def _fetch_page(url: str) -> str:
    """GET a public web page; refuses private/loopback addresses so the server can't be pointed inward."""
    for _ in range(5):  # follow redirects by hand so every hop is checked
        _check_public(url)
        resp = httpx.get(url, timeout=20, headers={"User-Agent": "Mozilla/5.0 (Andaaz recipe import)"})
        if resp.is_redirect:
            url = urljoin(url, resp.headers["location"])
            continue
        resp.raise_for_status()
        if len(resp.content) > 5_000_000:
            raise ValueError("page too large")
        return resp.text
    raise ValueError("too many redirects")


def _walk(node: Any):
    if isinstance(node, dict):
        yield node
        for v in node.values():
            yield from _walk(v)
    elif isinstance(node, list):
        for v in node:
            yield from _walk(v)


def _steps(x: Any) -> list[str]:
    if isinstance(x, str):
        return [x]
    if isinstance(x, list):
        return [s for item in x for s in _steps(item)]
    if isinstance(x, dict):
        return [x["text"]] if isinstance(x.get("text"), str) else _steps(x.get("itemListElement"))
    return []


def _recipe_yield(page: str) -> str | None:
    """The schema.org Recipe's yield ("4", "4 servings", ["4", "4 servings"]) as text, if the page has one."""
    for block in re.findall(r"<script[^>]*application/ld\+json[^>]*>(.*?)</script>", page, re.S | re.I):
        try:
            data = json.loads(block)
        except ValueError:
            continue
        for node in _walk(data):
            kinds = node.get("@type")
            if "Recipe" in (kinds if isinstance(kinds, list) else [kinds]):
                y = node.get("recipeYield")
                y = next((v for v in y if re.search(r"\d", str(v))), None) if isinstance(y, list) else y
                if y is not None and re.search(r"\d", str(y)):
                    return str(y)
    return None


def _strip_notes(line: str) -> str:
    """'2 tablespoon ghee ( or oil or butter)' -> '2 tablespoon ghee': bracketed notes hold alternatives
    ('or oil'), translations ('(jeera)') and 'optional', which read as extra ingredients."""
    prev = None
    while prev != line:  # innermost brackets first: '((refer notes))', '(slit (optional))'
        prev, line = line, re.sub(r"\([^()]*\)", " ", line)
    return re.sub(r"\s+", " ", line).strip(" ,")


def _recipe_text(page: str) -> tuple[str | None, str]:
    """(title, text) of a recipe page: the schema.org Recipe most cooking sites embed, else the visible text."""
    for block in re.findall(r"<script[^>]*application/ld\+json[^>]*>(.*?)</script>", page, re.S | re.I):
        try:
            data = json.loads(block)
        except ValueError:
            continue
        for node in _walk(data):
            kinds = node.get("@type")
            if "Recipe" in (kinds if isinstance(kinds, list) else [kinds]):
                ingredients = [_strip_notes(i) for i in node.get("recipeIngredient") or [] if isinstance(i, str)]
                text = "\n".join(ingredients + _steps(node.get("recipeInstructions")))
                if text.strip():
                    return node.get("name"), html.unescape(text)
    title = re.search(r"<title[^>]*>(.*?)</title>", page, re.S | re.I)
    body = re.sub(r"<(script|style)[^>]*>.*?</\1>|<[^>]+>", " ", page, flags=re.S | re.I)
    return (html.unescape(title.group(1)).strip() if title else None), re.sub(r"\s+", " ", html.unescape(body))[:20_000]


_mirrored: dict[str, tuple[int, int]] = {}
_storage: Any = None


def _mirror(capture_id: str) -> None:
    """With ``ANDAAZ_STORAGE_BACKEND=s3``, copy the capture's files to ``api/<id>/`` in the media bucket.

    The local folder stays the working copy (the server reads it); S3 is the durable store. Files are
    re-sent only when their size or mtime changed. Failures are logged, never raised.
    """
    global _storage
    from andaaz_common.config import get_settings

    settings = get_settings()
    if settings.storage_backend != "s3":
        return
    try:
        if _storage is None:
            from andaaz_common.storage import make_storage

            _storage = make_storage(settings)
        folder = _dir(capture_id)
        for path in sorted(p for p in folder.rglob("*") if p.is_file() and p.suffix not in (".part", ".tmp")):
            stat = path.stat()
            key = f"api/{capture_id}/{path.relative_to(folder).as_posix()}"
            if _mirrored.get(key) != (stat.st_size, stat.st_mtime_ns):
                _storage.put_file(key, path)
                _mirrored[key] = (stat.st_size, stat.st_mtime_ns)
    except Exception as err:
        import logging

        logging.getLogger(__name__).warning("S3 copy of %s failed: %s", capture_id, err)


def _run(capture_id: str) -> None:
    global _catalog
    from andaaz_catalog import CatalogStore
    from andaaz_orchestrator.pipeline import run_capture_pipeline

    record = _record(capture_id)
    try:
        _catalog = _catalog or CatalogStore()
        bedrock = None
        if MODE == "live" and not NO_BEDROCK:
            from andaaz_common.bedrock import BedrockClient

            bedrock = BedrockClient()
        video, url = _dir(capture_id) / "video.mp4", record.get("source_url")
        page = _dir(capture_id) / "page.html"
        if not video.exists() and not page.exists() and url and _is_video_link(url):
            _check_public(url)
            if not _on_video_host(url):  # yt-dlp only gets the known video sites; any other .mp4 is fetched here
                _fetch_video(url, video)
        source: Any = video if video.exists() else url
        # Text-only Bedrock still needs the no-video witness set: W3 Nova video, Pegasus (W1/W2) and
        # Marengo (W8) all cost a Bedrock call per use, which the per-minute quota can't afford.
        extra: dict[str, Any] = {"enabled_witnesses": NO_BEDROCK_WITNESSES} if (NO_BEDROCK or NOVA_TEXT_ONLY) else {}
        if not video.exists() and (page.exists() or not _is_video_link(url)):  # a recipe web page: build from its text
            page_html = page.read_text("utf-8", errors="replace") if page.exists() else _fetch_page(url)
            title, text = _recipe_text(page_html)
            # The page names the dish and its servings; she isn't asked either (app sends neither).
            if not record.get("dish_hint"):
                record["dish_hint"] = title
            if not record.get("servings"):
                record["servings"] = _recipe_yield(page_html)
            with _lock:
                _save(capture_id, {**_record(capture_id), "dish_hint": record["dish_hint"], "servings": record["servings"]})
            source, extra = None, {"preloaded_witnesses": {}, "transcript_override": text, "modality_override": "audio_only"}
        result = run_capture_pipeline(
            source, out_dir=_dir(capture_id) / "bundle", catalog=_catalog,
            dish_hint=record.get("dish_hint"), servings_hint=_servings(record.get("servings")),
            languages=record.get("languages"), mock=MOCK, offline=MODE != "live" or NO_BEDROCK, bedrock=bedrock, **extra,
        )
        page_import = page.exists() and not video.exists()
        if page_import:  # nobody can answer the rules' questions about a website's recipe: the page is the answer
            for q in result.graph.open_questions or []:
                if q.status == "open":
                    q.status = "dismissed"
        (_dir(capture_id) / "graph.json").write_text(json.dumps(result.graph.to_json_dict(), ensure_ascii=False), "utf-8")
        _save_transcript(capture_id, result.transcript)
        if page_import:
            _finalize_if_due(capture_id)  # before "ready", so the first recipe she sees is Nova's
        mock_note = ["mock models (ANDAAZ_API_MOCK=1): this is sample data, not this video's recipe"] if MOCK else []
        outcome: dict[str, Any] = {"status": "ready", "warnings": mock_note + result.warnings}
    except Exception as err:  # keep the upload; the capture can be re-run with POST /start
        outcome = {"status": "failed", "error": repr(err)}
    with _lock:  # read it again: only the outcome is ours, anything else saved during the run stays
        record = {**_record(capture_id), **outcome}
        _save(capture_id, record)
    _mirror(capture_id)
    if record.get("status") == "ready":
        _finalize_if_due(capture_id)  # no questions to wait for: finish the recipe now


@app.post("/captures/{capture_id}/start")
def start(capture_id: str, request: Request, tasks: BackgroundTasks) -> dict[str, str]:
    _owned(request, capture_id)
    with _lock:
        record = _record(capture_id)
        folder = _dir(capture_id)
        if not (folder / "video.mp4").exists() and not (folder / "page.html").exists() and not record.get("source_url"):
            raise HTTPException(409, "upload the video or the page, or give a source_url first")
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
    video = f"/assets/{capture_id}/video.mp4" if (_dir(capture_id) / "video.mp4").exists() else None
    return {"id": capture_id, "status": record["status"], "dish_hint": record.get("dish_hint"),
            "final_photo": photo, "video": video, "graph": graph, "warnings": record.get("warnings", []),
            "error": record.get("error"), "finalize": record.get("finalize")}


@app.get("/recipes")
def recipes(request: Request) -> list[dict[str, Any]]:
    if not DATA.exists():
        return []
    sub = _user(request)
    folders = sorted((p for p in DATA.iterdir() if (p / "capture.json").exists()),
                     key=lambda p: p.stat().st_mtime, reverse=True)
    out = []
    for p in folders:
        try:
            record = _record(p.name)
            if _can_view(record, sub):
                # "shared": someone else's recipe you can cook but not change; the app hides owner-only actions.
                role = "shared" if sub is not None and record.get("created_by") != sub else "owner"
                out.append({**_summary(p.name), "role": role})
        except Exception as err:  # one unreadable capture must not hide everyone's list
            _log.warning("skipping unreadable capture %s: %r", p.name, err)
    return out


@app.get("/recipes/{recipe_id}")
def recipe(recipe_id: str, request: Request, servings: float | None = None) -> dict[str, Any]:
    """Classic mode: ``?servings=N`` returns the graph scaled by the non-linear autoscaler."""
    return _recipe_for(_user(request), recipe_id, servings)


def _recipe_for(sub: str | None, recipe_id: str, servings: float | None = None) -> dict[str, Any]:
    """The recipe as ``sub`` may see it (HTTP route and live voice alike); 404 when they can't."""
    if not _can_view(_record(recipe_id), sub):
        raise HTTPException(404, "no such capture")  # 404, not 403: don't confirm the id exists
    return _recipe_view(recipe_id, servings)


def _recipe_view(recipe_id: str, servings: float | None = None) -> dict[str, Any]:
    global _catalog
    summary = _summary(recipe_id)
    if servings is None or summary["graph"] is None:
        return summary
    if not 0 < servings <= 100:
        raise HTTPException(422, "servings must be between 0 and 100")
    from andaaz_catalog import CatalogStore
    from andaaz_common.models import RecipeGraph
    from andaaz_common.scaler import scale_recipe

    _catalog = _catalog or CatalogStore()
    base = RecipeGraph.model_validate(summary["graph"])
    report = scale_recipe(base, servings, ingredient_meta=_catalog.ingredient_meta_map())
    summary["graph"] = _rescale_step_text(base, report.graph).to_json_dict()
    return summary


def _rescale_step_text(base: Any, scaled: Any) -> Any:
    """The scaler changes quantities but not the step text: swap each "<amount> <name>" for the scaled amount."""
    from andaaz_orchestrator.orchestrator import input_amount, short_name

    before = {i.id: i for i in base.ingredients}
    after = {i.id: i for i in scaled.ingredients}
    for step in scaled.steps:
        for inp in step.inputs or []:
            if inp.ref not in before or inp.ref not in after:
                continue
            name = short_name(after[inp.ref].name, inp.ref).lower()
            old = f"{input_amount(before[inp.ref].quantity, inp.amount_fraction)} {name}"
            new = f"{input_amount(after[inp.ref].quantity, inp.amount_fraction)} {name}"
            step.instruction = step.instruction.replace(old, new, 1)
    return scaled


class Answers(BaseModel):
    answers: list[dict[str, Any]]


@app.post("/recipes/{recipe_id}/answers")
def answer(recipe_id: str, body: Answers, request: Request, tasks: BackgroundTasks) -> dict[str, Any]:
    _owned(request, recipe_id)
    global _catalog
    from andaaz_catalog import CatalogStore
    from andaaz_common.models import RecipeGraph
    from andaaz_orchestrator.clarify import apply_answers

    graph_path = _dir(recipe_id) / "graph.json"
    if not graph_path.exists():
        raise HTTPException(409, "recipe not ready")
    _catalog = _catalog or CatalogStore()
    # "We could not make out the recipe ... can you tell us?": her spoken answer is the recipe (a voice note).
    told = next((str(a.get("text") or "").strip() for a in body.answers
                 if a.get("question_id") == "q_recipe" and str(a.get("text") or "").strip()), None)
    if told:
        _rebuild_from_words(recipe_id, told)
        tasks.add_task(_finalize_if_due, recipe_id)
        return _summary(recipe_id)
    bedrock = None
    if MODE == "live" and not NO_BEDROCK:
        from andaaz_common.bedrock import BedrockClient

        bedrock = BedrockClient()
    rules_path = _dir(recipe_id) / "graph.rules.json"
    with _lock:
        # Once Nova has written the recipe, an answer corrects the rule-built one Nova rebuilds from (its question
        # paths are the rules'), and she sees that until Nova's new version lands.
        finalized = rules_path.exists()
        graph = RecipeGraph.model_validate_json((rules_path if finalized else graph_path).read_text("utf-8"))
        # Rules first, always; Nova is only a fallback when the deterministic parse finds nothing
        # (apply_answers tries _apply_value/_apply_order before ever calling the model).
        result = apply_answers(graph, body.answers, catalog=_catalog, bedrock=bedrock,
                               offline=MODE != "live" or NO_BEDROCK)
        out = json.dumps(result.graph.to_json_dict(), ensure_ascii=False)
        graph_path.write_text(out, "utf-8")
        if finalized:
            rules_path.write_text(out, "utf-8")
    # Her last answer is in: Nova rebuilds the recipe with everything (after this reply, so she never waits).
    tasks.add_task(_finalize_if_due, recipe_id, finalized)
    return _summary(recipe_id)


@app.post("/recipes/{recipe_id}/finalize")
def finalize(recipe_id: str, request: Request, tasks: BackgroundTasks, again: bool = False) -> dict[str, Any]:
    _owned(request, recipe_id)
    """Run the Nova finalize pass now (``again=true`` redoes it from the rule-built recipe)."""
    if not (_dir(recipe_id) / "graph.json").exists():
        raise HTTPException(409, "recipe not ready")
    if not _nova_on():
        raise HTTPException(409, "Bedrock is off on this server")
    tasks.add_task(_finalize_if_due, recipe_id, again)
    return {"status": "finalizing", "previous": _record(recipe_id).get("finalize")}


_finalizing: set[str] = set()
_rerun: dict[str, bool] = {}  # asked for while running: run again (with this ``again``) once it ends


def _nova_on() -> bool:
    return MODE == "live" and not NO_BEDROCK


def _finalize_if_due(recipe_id: str, again: bool = False) -> None:
    """Nova finalize once no question is open; the rule-built graph is kept as ``graph.rules.json``.

    Never raises: any failure leaves the recipe mom already has. A graph that changed while Nova was
    thinking (another answer came in) is not overwritten; that answer's own call finalizes it.
    """
    import logging

    from andaaz_common.models import RecipeGraph
    from andaaz_orchestrator.finalize import finalize_recipe, needs_finalize

    global _catalog
    if not _nova_on():
        return
    folder = _dir(recipe_id)
    graph_path, rules_path = folder / "graph.json", folder / "graph.rules.json"
    with _lock:
        if recipe_id in _finalizing:  # an answer landed mid-run: that run goes stale, so run again after it
            _rerun[recipe_id] = _rerun.get(recipe_id, False) or again
            return
        if not graph_path.exists():
            return
        text = graph_path.read_text("utf-8")
        graph = RecipeGraph.model_validate_json(text)
        record = _record(recipe_id)
        # A recipe page (no video, not a voice note): Nova reads it as written text, with no times.
        written = not (folder / "video.mp4").exists() and bool(record.get("source_url")) and not record.get("told")
        if again and rules_path.exists():
            graph = RecipeGraph.model_validate_json(rules_path.read_text("utf-8"))
        if written:
            # Nobody can answer questions about a stranger's written recipe: the page itself is the
            # answer, so the rules' questions are set aside and Nova finalizes from the full text now.
            for q in graph.open_questions or []:
                if q.status == "open":
                    q.status = "dismissed"
        if not again and not needs_finalize(graph):
            return
        if any(q.status == "open" for q in graph.open_questions or []):
            return
        _finalizing.add(recipe_id)
        record["finalize"] = {"status": "running"}
        _save(recipe_id, record)
    try:
        from andaaz_catalog import CatalogStore
        from andaaz_common.bedrock import BedrockClient

        _catalog = _catalog or CatalogStore()
        result = finalize_recipe(graph, _transcript(recipe_id, graph), catalog=_catalog, bedrock=BedrockClient(),
                                 written=written)
        summary = result.summary()
        with _lock:
            if graph_path.read_text("utf-8") != text:
                summary.update(status="stale", reason="the recipe changed while Nova was writing it")
            elif result.status == "applied":
                if not rules_path.exists():
                    rules_path.write_text(text, "utf-8")
                graph_path.write_text(json.dumps(result.graph.to_json_dict(), ensure_ascii=False), "utf-8")
            record = _record(recipe_id)
            record["finalize"] = summary
            _save(recipe_id, record)
        logging.getLogger(__name__).info("finalize %s: %s", recipe_id, summary)
        _mirror(recipe_id)
    except Exception as err:  # the recipe she has stays
        logging.getLogger(__name__).exception("finalize %s failed", recipe_id)
        with _lock:
            record = _record(recipe_id)
            record["finalize"] = {"status": "failed", "reason": repr(err)[:300]}
            _save(recipe_id, record)
    finally:
        with _lock:
            _finalizing.discard(recipe_id)
            rerun = _rerun.pop(recipe_id, None)
        if rerun is not None:
            _finalize_if_due(recipe_id, rerun)


def _save_transcript(capture_id: str, segments: list[dict[str, Any]]) -> None:
    if segments:
        (_dir(capture_id) / "transcript.json").write_text(json.dumps(segments, ensure_ascii=False), "utf-8")


def _transcript(recipe_id: str, graph: Any) -> list[dict[str, Any]]:
    """Timed sentences for finalize: the saved transcript, else the ASR witnesses in S3, else her words."""
    import logging

    from andaaz_orchestrator.finalize import segments_from_envelope

    path = _dir(recipe_id) / "transcript.json"
    if path.exists():
        return json.loads(path.read_text("utf-8"))
    best: list[dict[str, Any]] = []
    capture_id = graph.meta.source.capture_id if graph.meta.source else None
    names = [w.name for w in (graph.provenance.witnesses or [] if graph.provenance else [])
             if re.match(r"^w\d+_", w.name)]
    if capture_id and names:  # recipes made before transcript.json was saved
        global _storage
        try:
            from andaaz_common.config import get_settings
            from andaaz_common.storage import make_storage

            _storage = _storage or make_storage(get_settings())
            for name in names:
                with contextlib.suppress(Exception):
                    segs = segments_from_envelope(_storage.get_json(f"captures/{capture_id}/witness/{name}.json"))
                    if sum(len(s["text"]) for s in segs) > sum(len(s["text"]) for s in best):
                        best = segs
        except Exception as err:
            logging.getLogger(__name__).warning("no saved transcript for %s: %s", recipe_id, err)
    told = _record(recipe_id).get("told")
    if not best and told:
        best = [{"t": 0.0, "t_end": 0.0, "text": told}]
    _save_transcript(recipe_id, best)
    return best


def _rebuild_from_words(capture_id: str, words: str) -> None:
    from andaaz_orchestrator.pipeline import run_capture_pipeline

    record = _record(capture_id)
    bedrock = None
    if MODE == "live" and not NO_BEDROCK:
        from andaaz_common.bedrock import BedrockClient

        bedrock = BedrockClient()
    result = run_capture_pipeline(
        None, out_dir=_dir(capture_id) / "bundle", catalog=_catalog, dish_hint=record.get("dish_hint"),
        servings_hint=_servings(record.get("servings")), languages=record.get("languages"), mock=False,
        offline=MODE != "live" or NO_BEDROCK, bedrock=bedrock, preloaded_witnesses={}, transcript_override=words,
        modality_override="audio_only",
    )
    with _lock:
        (_dir(capture_id) / "graph.json").write_text(json.dumps(result.graph.to_json_dict(), ensure_ascii=False), "utf-8")
        _save_transcript(capture_id, result.transcript)
        record = _record(capture_id)
        record.update(status="ready", warnings=result.warnings, told=words[:5000])
        _save(capture_id, record)


# ───────────────────────────── sharing (docs/share-links.md) ─────────────────────────────

_shares: dict[str, tuple[str, bool]] | None = None  # token -> (recipe id, still active)


def _share_index() -> dict[str, tuple[str, bool]]:
    """Token lookup, rebuilt from the capture.json files on first use; call with _lock held."""
    global _shares
    if _shares is None:
        index: dict[str, tuple[str, bool]] = {}  # built whole before it is kept, so a failure can't leave half an index
        for folder in DATA.iterdir() if DATA.exists() else []:
            path = folder / "capture.json"
            if not path.exists():
                continue
            try:
                record = json.loads(path.read_text("utf-8"))
                for token in record.get("revoked_tokens") or []:
                    index[token] = (folder.name, False)
                if (record.get("share") or {}).get("token"):
                    index[record["share"]["token"]] = (folder.name, True)
            except Exception as err:  # one unreadable capture must not take every link down
                _log.warning("share index: skipping unreadable capture %s: %r", folder.name, err)
        _shares = index
    return _shares


def _share_url(request: Request, token: str) -> str:
    base = os.environ.get("ANDAAZ_PUBLIC_BASE") or str(request.base_url)
    return f"{base.rstrip('/')}/r/{token}"


def _resolve(token: str) -> str:
    """Recipe id for an active token; 404 unknown, 410 turned off. Call with _lock held."""
    hit = _share_index().get(token)
    if hit is None:
        raise HTTPException(404, "no such link")
    if not hit[1]:
        raise HTTPException(410, "this link was turned off")
    return hit[0]


@app.post("/recipes/{recipe_id}/share")
def share(recipe_id: str, request: Request) -> dict[str, str]:
    """The recipe's share link: made once, the same link on every later call (owner only)."""
    import secrets
    from datetime import UTC, datetime

    with _lock:
        record = _owned(request, recipe_id)
        if record.get("status") != "ready":
            raise HTTPException(409, "the recipe isn't ready yet")
        if not (record.get("share") or {}).get("token"):
            token = secrets.token_urlsafe(32)
            record["share"] = {"token": token, "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
                               "created_by": _user(request)}
            _save(recipe_id, record)
            _share_index()[token] = (recipe_id, True)
        token = record["share"]["token"]
    return {"url": _share_url(request, token), "token": token}


@app.delete("/recipes/{recipe_id}/share")
def stop_sharing(recipe_id: str, request: Request) -> dict[str, str]:
    """Turn the link off; people who already accepted keep the recipe (owner only, idempotent)."""
    with _lock:
        record = _owned(request, recipe_id)
        token = (record.pop("share", None) or {}).get("token")
        if token:
            record["revoked_tokens"] = [*(record.get("revoked_tokens") or []), token]
            _save(recipe_id, record)
            _share_index()[token] = (recipe_id, False)
    return {"status": "off"}


@app.post("/shares/{token}/accept")
def accept_share(token: str, request: Request) -> dict[str, Any]:
    """Add the signed-in caller to the recipe's family; harmless to repeat. Not under /r/, which is open."""
    sub = _user(request)
    with _lock:
        recipe_id = _resolve(token)
        record = _record(recipe_id)
        if sub and sub != record.get("created_by") and sub not in (record.get("shared_with") or []):
            record["shared_with"] = sorted({*(record.get("shared_with") or []), sub})
            _save(recipe_id, record)
    return _summary(recipe_id)


_PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{title} · Andaaz</title>
<style>body{{font-family:system-ui,sans-serif;background:#F5ECDD;color:#2A1A0F;margin:0;padding:24px;max-width:640px}}
h1{{font-size:30px;margin:12px 0 4px}}p.sub{{color:#6B5442;margin:0 0 16px}}img{{width:100%;border-radius:20px}}
a.btn{{display:block;text-align:center;background:#D49A3A;color:#241509;font-weight:700;padding:16px;border-radius:999px;
text-decoration:none;margin:18px 0}}li{{margin:6px 0}}h2{{font-size:20px;margin-top:22px}}</style></head>
<body>{body}</body></html>"""


def _page(title: str, body: str, status: int = 200) -> HTMLResponse:
    page = _PAGE.format(title=html.escape(title), body=body)
    return HTMLResponse(page, status_code=status, headers={"Cache-Control": "no-store"})


@app.get("/r/{token}")
def shared_page(token: str, request: Request) -> HTMLResponse:
    """The link someone was sent, readable without the app or an account. Shows no owner details."""
    from andaaz_orchestrator.orchestrator import fmt_quantity

    with _lock:
        hit = _share_index().get(token)
    if hit is None:
        return _page("Not found", "<h1>Recipe not found</h1><p class=sub>This link doesn't lead to a recipe.</p>", 404)
    if not hit[1]:
        return _page("Link turned off", "<h1>This link was turned off</h1>"
                     "<p class=sub>Ask the person who shared it for a new one.</p>", 410)
    summary = _summary(hit[0])
    graph = summary["graph"]
    open_app = (f'<a class=btn href="intent://{request.url.netloc}/r/{html.escape(token)}'
                f'#Intent;scheme={request.url.scheme};package=app.andaaz;end">Open in Andaaz</a>')
    if summary["status"] != "ready" or graph is None:
        return _page("Still being written", "<h1>Still being written</h1>"
                     "<p class=sub>This recipe isn't ready yet. Check back soon.</p>" + open_app)
    meta = graph["meta"]
    esc = html.escape
    photo = f'<img src="{esc(summary["final_photo"])}" alt="">' if summary.get("final_photo") else ""
    items = "".join(
        f"<li><b>{esc(fmt_quantity(_quantity(i)))}</b> {esc(i['name'])}{' (optional)' if i.get('optional') else ''}</li>"
        for i in graph["ingredients"])
    steps = "".join(f"<li>{esc(s['instruction'])}</li>" for s in graph["steps"])
    body = (f"{photo}<h1>{esc(meta['title'])}</h1><p class=sub>For {meta['servings_base']:g} people · "
            f"{len(graph['steps'])} steps · a family recipe on Andaaz</p>{open_app}"
            f"<h2>Ingredients</h2><ul>{items}</ul><h2>Steps</h2><ol>{steps}</ol>")
    return _page(meta["title"], body)


def _quantity(ingredient: dict[str, Any]) -> Any:
    from andaaz_common.models import Quantity

    return Quantity.model_validate(ingredient["quantity"])


@app.delete("/recipes/{recipe_id}/shared_with/{member}")
def remove_member(recipe_id: str, member: str, request: Request) -> dict[str, str]:
    """The owner removes someone, or a member removes themselves."""
    sub = _user(request)
    with _lock:
        record = _viewable(request, recipe_id)
        if sub is not None and sub != record.get("created_by") and sub != member:
            raise HTTPException(403, "only the person who made this recipe can do that")
        if member in (record.get("shared_with") or []):
            record["shared_with"] = [m for m in record["shared_with"] if m != member]
            _save(recipe_id, record)
    return {"status": "removed"}


@app.get("/recipes/{recipe_id}/voice")
def voice(recipe_id: str, request: Request, servings: float | None = None) -> dict[str, Any]:
    """Each step line and open question as Polly Kajal audio. ``audio_url`` is null when voice is off
    (ANDAAZ_ENABLE_POLLY) or Polly fails, so the app can speak that line on-device instead."""
    from andaaz_common import voice as v
    from andaaz_common.config import get_settings
    from andaaz_common.models import RecipeGraph

    _viewable(request, recipe_id)
    graph = _recipe_view(recipe_id, servings)["graph"]
    if graph is None:
        raise HTTPException(409, "recipe not ready")
    settings = get_settings()
    lines = v.recipe_lines(RecipeGraph.model_validate(graph))
    factory = (lambda: v.polly_client(settings.polly_region, settings.aws_profile)) if settings.enable_polly else None
    names = v.render(lines, _dir(recipe_id) / "voice", factory)
    _mirror(recipe_id)
    return {
        "voice": v.VOICE,
        "lines": [
            {"key": line.key, "kind": line.kind, "ref": line.ref, "text": line.text, "language": line.language,
             "audio_url": f"/assets/{recipe_id}/voice/{names[line.key]}" if names[line.key] else None}
            for line in lines
        ],
    }


@app.get("/assets/{capture_id}/voice/{name}")
def voice_asset(capture_id: str, name: str) -> FileResponse:
    from andaaz_common.voice import is_audio_name

    path = _dir(capture_id) / "voice" / name
    if not is_audio_name(name) or not path.exists():
        raise HTTPException(404, "no such asset")
    return FileResponse(path, media_type="audio/mpeg")


@app.get("/assets/{capture_id}/{name}")
def asset(capture_id: str, name: str) -> FileResponse:
    if name not in ("final.jpg", "video.mp4"):
        raise HTTPException(404, "no such asset")
    path = _dir(capture_id) / name
    if not path.exists():
        raise HTTPException(404, "no such asset")
    return FileResponse(path)


# ───────────────────────────── live voice ─────────────────────────────

# Default engine when the phone doesn't pick one (nova | gemini). "mock" forces the offline engine for every
# session, whatever the phone asks (demos and emulator runs without cloud access).
VOICE_ENGINE = os.environ.get("ANDAAZ_VOICE_ENGINE", "nova")
VOICE_FACTORIES: dict[str, Any] | None = None  # tests swap in fakes
NARRATE_PREFIX = "Say this to the cook in your own words, briefly: "


@app.websocket("/live/voice")
async def live_voice(ws: WebSocket) -> None:
    """The learner's voice companion. First text frame: {"type": "start", "recipe_id", "servings"?, "step"?,
    "lang"?, "engine"?, "voice"?}. Then binary frames are 16 kHz mono PCM16 mic audio; text frames are
    {"type": "step", "index"}, {"type": "text", "text"} (words from the cook), {"type": "narrate", "text"} (a line
    the app wants spoken: step announcements, nudges, timers) or {"type": "stop"}.

    Server -> phone: {"type": "ready", "engine", "sample_rate", "fallbacks"}; binary 24 kHz PCM16 speech;
    {"type": "transcript", "role", "text"}, {"type": "interrupted"} (stop playback now), {"type": "turn_end"},
    {"type": "step_update", "index"}, {"type": "timer", "seconds", "label"}, {"type": "show_mom_clip"},
    {"type": "error", "code", "message"}. On "voice_unavailable" the phone falls back to on-device speech.
    """
    from tools.live_voice import Companion, VoiceUnavailable

    await ws.accept()
    try:
        # The HTTP sign-in middleware doesn't see WebSockets: check the Cognito token here, before anything else.
        sub = None
        if AUTH is not None:
            header = ws.headers.get("authorization", "")
            try:
                if not header.lower().startswith("bearer "):
                    raise ValueError("no token")
                sub = (await asyncio.to_thread(AUTH.verify, header[7:].strip())).get("sub")
                if not sub:
                    raise ValueError("token has no sub")
            except Exception:  # missing, expired, wrong pool, bad signature
                await ws.send_json({"type": "error", "code": "unauthorized", "message": "sign in first"})
                await ws.close(code=1008)
                return
        start = await ws.receive_json()
        if start.get("type") != "start" or not isinstance(start.get("recipe_id"), str):
            await ws.send_json({"type": "error", "code": "bad_start", "message": "first message must be start"})
            await ws.close(code=1008)
            return
        try:
            servings = start.get("servings")
            body = await asyncio.to_thread(_recipe_for, sub, start["recipe_id"], float(servings) if servings else None)
        except HTTPException:
            await ws.send_json({"type": "error", "code": "no_recipe", "message": "no such recipe"})
            await ws.close(code=1008)
            return
        if not body.get("graph"):
            await ws.send_json({"type": "error", "code": "no_recipe", "message": "recipe not ready"})
            await ws.close(code=1008)
            return
        companion = Companion(body["graph"], step=int(start.get("step") or 0), lang=str(start.get("lang") or "en-IN"),
                              engine="mock" if VOICE_ENGINE == "mock" else str(start.get("engine") or VOICE_ENGINE),
                              voice=start.get("voice"),
                              factories=VOICE_FACTORIES)
        try:
            session = await companion.start()
        except VoiceUnavailable as err:
            await ws.send_json({"type": "error", "code": "voice_unavailable", "message": str(err)[:300]})
            await ws.close()
            return
        await ws.send_json({"type": "ready", "engine": session.engine, "sample_rate": 24000,
                            "fallbacks": companion.failures})
    except WebSocketDisconnect:
        return

    async def to_phone() -> None:
        async for ev in session.events():
            if ev.type == "audio":
                await ws.send_bytes(ev.pcm)
            elif ev.type == "transcript":
                if ev.role == "user" and ev.text.startswith(NARRATE_PREFIX):
                    continue  # our own "say this" instruction, not something the cook said
                await ws.send_json({"type": "transcript", "role": ev.role, "text": ev.text})
            elif ev.type in ("interrupted", "turn_end"):
                await ws.send_json({"type": ev.type})
            elif ev.type == "tool":
                message, result = companion.on_tool(ev.name, ev.args)
                if message is not None:
                    await ws.send_json(message)
                if message and message["type"] == "step_update":
                    await companion.move_to(message["index"])
                await session.send_tool_result(ev.id, ev.name, result)
            elif ev.type == "closed":
                await ws.send_json({"type": "error", "code": "voice_closed", "message": ev.text})
                return

    pump = asyncio.create_task(to_phone())
    try:
        while not pump.done():
            msg = await ws.receive()
            if msg.get("type") == "websocket.disconnect":
                break
            if msg.get("bytes"):
                await session.send_audio(msg["bytes"])
            elif msg.get("text"):
                data = json.loads(msg["text"])
                if data.get("type") == "step":
                    await companion.move_to(int(data.get("index") or 0))
                elif data.get("type") == "text" and data.get("text"):
                    await session.send_text(str(data["text"])[:500])
                elif data.get("type") == "narrate" and data.get("text"):
                    await session.send_text(NARRATE_PREFIX + str(data["text"])[:500])
                elif data.get("type") == "stop":
                    break
    except (WebSocketDisconnect, ValueError):
        pass
    finally:
        await session.close()  # never leave an upstream Nova/Gemini session open after the phone goes
        pump.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await pump
