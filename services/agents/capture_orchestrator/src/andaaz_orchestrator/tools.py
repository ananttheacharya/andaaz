"""Orchestrator tool registry (capture engine Pass 2.4), usable by Nova 2 natively or via Strands.

Every tool returns a JSON-safe ``dict`` with ``"ok"``; :meth:`OrchestratorToolchain.dispatch` clamps
inputs, never raises, and truncates large results, so a model-driven tool loop cannot crash.
When no model or media is reachable (offline, dry-run, cached witnesses), the video tools answer
from the cached witness timeline instead. In ``audio_only`` mode the visual tools report
``{"available": false, "reason": "audio_only_modality"}``.

GPT-6.3 Astra is never used: frame inspection runs on Nova 2 Pro, clip second opinions on
Nova 2 Lite, and :class:`andaaz_common.bedrock.BedrockClient` refuses Astra ids regardless.
"""

from __future__ import annotations

import json
import logging
import math
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from andaaz_common.models import WitnessEnvelope

from .lexicon import tokenize_text, unique_key
from .speech_extractor import augmented_units, quantity_parser
from .timeline import coerce_envelopes

if TYPE_CHECKING:
    from andaaz_catalog import CatalogStore
    from andaaz_common.bedrock import BedrockClient
    from andaaz_common.config import Settings
    from andaaz_common.router import JevRouter

    from .timeline import MergedTimeline

log = logging.getLogger(__name__)

VISUAL_TOOLS = frozenset({"inspect_clip", "second_opinion", "inspect_frames", "measure"})
MAX_WINDOW_S = 60.0
MAX_FRAMES = 8
MAX_K = 20
MAX_TEXT = 500
MAX_RESULT_CHARS = 12_000
_UNAVAILABLE_AUDIO = {"ok": True, "available": False, "reason": "audio_only_modality"}

_OBSERVATION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "answer": {"type": "string"},
        "ingredients_seen": {"type": "array", "items": {"type": "string"}},
        "amount_estimate": {"type": ["string", "null"]},
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
    },
    "required": ["answer", "confidence"],
}

TOOL_SPECS: dict[str, tuple[str, dict[str, Any]]] = {
    "inspect_clip": (
        "Ask a focused visual question about the video between t0 and t1 seconds (Pegasus/Nova).",
        {
            "type": "object",
            "properties": {
                "t0": {"type": "number"},
                "t1": {"type": "number"},
                "question": {"type": "string"},
                "schema": {"type": "object"},
            },
            "required": ["t0", "t1", "question"],
        },
    ),
    "second_opinion": (
        "Independent Nova 2 Lite look at a clip between t0 and t1 seconds.",
        {
            "type": "object",
            "properties": {"t0": {"type": "number"}, "t1": {"type": "number"}, "question": {"type": "string"}},
            "required": ["t0", "t1", "question"],
        },
    ),
    "inspect_frames": (
        "Look at the sharpest still frames near the given timestamps (labels, texture, colour).",
        {
            "type": "object",
            "properties": {"ts": {"type": "array", "items": {"type": "number"}}, "question": {"type": "string"}},
            "required": ["ts", "question"],
        },
    ),
    "find_moments": (
        "Find the k moments that best match a text description (Marengo or transcript search).",
        {
            "type": "object",
            "properties": {"text": {"type": "string"}, "k": {"type": "integer", "minimum": 1, "maximum": MAX_K}},
            "required": ["text"],
        },
    ),
    "measure": (
        "Geometry measurement (W7) of an object or pour near time t: volume, fill, grain size.",
        {
            "type": "object",
            "properties": {"t": {"type": "number"}, "object": {"type": "string"}},
            "required": ["t", "object"],
        },
    ),
    "transcript_window": (
        "Fused transcript words and clauses between t0 and t1 seconds.",
        {
            "type": "object",
            "properties": {"t0": {"type": "number"}, "t1": {"type": "number"}},
            "required": ["t0", "t1"],
        },
    ),
    "catalog_lookup": (
        "Look up an ingredient, dish, unit, utensil or technique in the multilingual catalog.",
        {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": ["ingredient", "dish", "unit", "utensil", "technique"]},
                "term": {"type": "string"},
                "lang": {"type": "string"},
            },
            "required": ["kind", "term"],
        },
    ),
    "convert": (
        "Convert a household amount (value + unit) of an ingredient to ml / g / count with ranges.",
        {
            "type": "object",
            "properties": {
                "value": {"type": "number"},
                "unit": {"type": "string"},
                "ingredient": {"type": "string"},
            },
            "required": ["value", "unit"],
        },
    ),
    "dish_priors": (
        "Typical ingredient ratios and base servings for a catalog dish.",
        {"type": "object", "properties": {"dish": {"type": "string"}}, "required": ["dish"]},
    ),
    "add_question": (
        "Queue a clarification question for the cook (max 5 are kept, highest priority first).",
        {
            "type": "object",
            "properties": {
                "question": {"type": "string"},
                "question_native": {"type": "string"},
                "field_path": {"type": "string"},
                "t": {"type": "number"},
                "asset": {"type": "string"},
                "priority": {"type": "integer", "minimum": 1, "maximum": 5},
            },
            "required": ["question"],
        },
    ),
    "decide": (
        "Fast routing decision (Jev J5 escalation / J6 ASR weights) with a static fallback.",
        {
            "type": "object",
            "properties": {
                "point": {"type": "string", "enum": ["J5", "J6"]},
                "state": {"type": "string"},
            },
            "required": ["point", "state"],
        },
    ),
}


def _num(value: Any, default: float = 0.0) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return default
    return out if math.isfinite(out) else default


def _text(value: Any, limit: int = MAX_TEXT) -> str:
    return str(value or "")[:limit]


def _json_safe(value: Any) -> Any:
    return json.loads(json.dumps(value, ensure_ascii=False, default=str))


class OrchestratorToolchain:
    """Tools the capture orchestrator (deterministic or Nova-driven) may call."""

    def __init__(
        self,
        *,
        catalog: CatalogStore,
        timeline: MergedTimeline | None = None,
        witnesses: Mapping[str, WitnessEnvelope | dict[str, Any]] | None = None,
        settings: Settings | None = None,
        bedrock: BedrockClient | None = None,
        router: JevRouter | None = None,
        prep: Any = None,
        modality: str = "video",
        capture_id: str | None = None,
        measure_fn: Callable[[float, str], dict[str, Any]] | None = None,
    ) -> None:
        self.catalog = catalog
        self.timeline = timeline
        self.witnesses = coerce_envelopes(witnesses or {})
        self.settings = settings
        self.bedrock = bedrock
        self.router = router
        self.prep = prep
        self.modality = modality
        self.capture_id = capture_id or (timeline.capture_id if timeline else None)
        self.measure_fn = measure_fn
        self.questions: list[dict[str, Any]] = []
        self.calls: list[dict[str, Any]] = []
        self._question_ids: set[str] = set()
        self.duration_s = float(timeline.duration_s) if timeline and timeline.duration_s else 0.0

    # ── plumbing ──

    @property
    def online(self) -> bool:
        return self.bedrock is not None and not getattr(self.bedrock, "dry_run", True)

    def _window(self, t0: Any, t1: Any) -> tuple[float, float]:
        a, b = max(0.0, _num(t0)), max(0.0, _num(t1))
        if b < a:
            a, b = b, a
        if self.duration_s:
            a, b = min(a, self.duration_s), min(b, self.duration_s)
        if b - a > MAX_WINDOW_S:
            b = a + MAX_WINDOW_S
        if b <= a:
            b = a + 1.0
        return round(a, 3), round(b, 3)

    def _cached_items(self, t0: float, t1: float, *, prefixes: tuple[str, ...] = ("w1_", "w2_", "w3_", "w7_")) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for name, env in self.witnesses.items():
            if not name.startswith(prefixes) or env.status != "done":
                continue
            for item in env.items:
                end = item.t_end if item.t_end is not None else item.t
                if end >= t0 - 2 and item.t <= t1 + 2 and item.kind not in ("word", "token"):
                    items.append({"witness": name, "t": item.t, "t_end": item.t_end, "kind": item.kind,
                                  "data": item.data, "confidence": item.confidence})
        items.sort(key=lambda x: x["t"])
        return items[:40]

    def _video_uri(self) -> str | None:
        meta = getattr(self.prep, "metadata", None) or {}
        for key in ("stab_video_s3_uri", "video_s3_uri", "raw_video_s3_uri", "s3_uri"):
            if isinstance(meta.get(key), str) and meta[key].startswith("s3://"):
                return meta[key]
        return None

    # ── video tools ──

    def inspect_clip(self, t0: float, t1: float, question: str, schema: dict[str, Any] | None = None) -> dict[str, Any]:
        if self.modality == "audio_only":
            return dict(_UNAVAILABLE_AUDIO)
        a, b = self._window(t0, t1)
        question = _text(question)
        uri = self._video_uri()
        settings = self.settings
        if self.online and uri and settings is not None and settings.enable_pegasus:
            body: dict[str, Any] = {
                "inputPrompt": f"Between {a:.1f}s and {b:.1f}s: {question}",
                "mediaSource": {"s3Location": {"uri": uri, **({"bucketOwner": settings.bucket_owner}
                                                              if settings.bucket_owner else {})}},
                "startTime": a,
                "endTime": b,
            }
            if schema:
                body["responseFormat"] = {"jsonSchema": schema}
            try:
                raw = self.bedrock.invoke_pegasus(body=body, purpose="tool_inspect_clip",  # type: ignore[union-attr]
                                                  capture_id=self.capture_id, media_seconds=b - a)
                return {"ok": True, "available": True, "source": "pegasus", "t0": a, "t1": b, "result": raw}
            except Exception as err:
                log.warning("inspect_clip pegasus failed: %s", err)
        return {"ok": True, "available": True, "source": "cached_witnesses", "t0": a, "t1": b,
                "question": question, "items": self._cached_items(a, b)}

    def second_opinion(self, t0: float, t1: float, question: str) -> dict[str, Any]:
        if self.modality == "audio_only":
            return dict(_UNAVAILABLE_AUDIO)
        a, b = self._window(t0, t1)
        question = _text(question)
        if self.online and self.settings is not None:
            block = self._clip_block(a, b)
            if block is not None:
                try:
                    resp = self.bedrock.invoke_json(  # type: ignore[union-attr]
                        prompt=f"Clip {a:.1f}-{b:.1f}s of a home cooking video. {question} Only report what is visible.",
                        json_schema=_OBSERVATION_SCHEMA,
                        model_id=self.settings.model_nova_lite,
                        content_blocks=[block],
                        purpose="tool_second_opinion",
                        capture_id=self.capture_id,
                        max_tokens=800,
                    )
                    return {"ok": True, "available": True, "source": "nova_lite", "t0": a, "t1": b,
                            "result": resp.data or {"answer": resp.text}}
                except Exception as err:
                    log.warning("second_opinion failed: %s", err)
        return {"ok": True, "available": True, "source": "cached_witnesses", "t0": a, "t1": b,
                "question": question, "items": self._cached_items(a, b, prefixes=("w3_", "w1_"))}

    def _clip_block(self, t0: float, t1: float) -> dict[str, Any] | None:
        from andaaz_common.bedrock import BedrockClient

        uri = self._video_uri()
        video_path = getattr(self.prep, "stab_video_path", None) or getattr(self.prep, "raw_video_path", None)
        if video_path:
            try:
                from andaaz_capture.preprocess import extract_clip  # type: ignore[import-not-found]

                out = Path(video_path).with_name(f"_tool_clip_{int(t0 * 10)}_{int(t1 * 10)}.mp4")
                clip = extract_clip(Path(video_path), t0, t1, out)
                data = Path(clip).read_bytes()
                if len(data) <= 25 * 1024 * 1024:
                    return BedrockClient.converse_video_block(video_bytes=data)
            except Exception as err:
                log.debug("clip extraction unavailable: %s", err)
        if uri:
            owner = self.settings.bucket_owner if self.settings else None
            return BedrockClient.converse_video_block(s3_uri=uri, bucket_owner=owner or None)
        return None

    def inspect_frames(self, ts: list[float], question: str) -> dict[str, Any]:
        if self.modality == "audio_only":
            return dict(_UNAVAILABLE_AUDIO)
        stamps = sorted({round(max(0.0, _num(t)), 2) for t in (ts or [])})[:MAX_FRAMES]
        if not stamps:
            return {"ok": False, "error": "no timestamps given"}
        question = _text(question)
        if self.online and self.settings is not None and self.prep is not None:
            blocks = self._frame_blocks(stamps)
            if blocks:
                try:
                    resp = self.bedrock.invoke_json(  # type: ignore[union-attr]
                        prompt=f"Still frames at {stamps}s from a home cooking video. {question}",
                        json_schema=_OBSERVATION_SCHEMA,
                        model_id=self.settings.model_nova_pro,  # never Astra
                        content_blocks=blocks,
                        purpose="tool_inspect_frames",
                        capture_id=self.capture_id,
                        max_tokens=800,
                    )
                    return {"ok": True, "available": True, "source": "nova_pro_frames", "ts": stamps,
                            "result": resp.data or {"answer": resp.text}}
                except Exception as err:
                    log.warning("inspect_frames failed: %s", err)
        items = [i for t in stamps for i in self._cached_items(t - 1.5, t + 1.5)]
        return {"ok": True, "available": True, "source": "cached_witnesses", "ts": stamps, "question": question,
                "items": items[:40]}

    def _frame_blocks(self, stamps: list[float]) -> list[dict[str, Any]]:
        from andaaz_common.bedrock import BedrockClient

        try:
            from andaaz_capture.preprocess import extract_sharpest_frame  # type: ignore[import-not-found]
        except Exception:
            return []
        blocks: list[dict[str, Any]] = []
        for t in stamps:
            try:
                _, path = extract_sharpest_frame(self.prep, t)
                blocks.append(BedrockClient.converse_image_block(Path(path).read_bytes(), fmt="jpeg"))
            except Exception as err:
                log.debug("frame extraction failed at %s: %s", t, err)
        return blocks

    def measure(self, t: float, object: str) -> dict[str, Any]:  # noqa: A002 - tool argument name
        if self.modality == "audio_only":
            return dict(_UNAVAILABLE_AUDIO)
        at = max(0.0, _num(t))
        target = _text(object, 120)
        if self.measure_fn is not None:
            try:
                return {"ok": True, "available": True, "source": "metrology", "t": at,
                        "result": _json_safe(self.measure_fn(at, target))}
            except Exception as err:
                log.warning("measure_fn failed: %s", err)
        items = [i for i in self._cached_items(at - 3, at + 3, prefixes=("w7_",))
                 if i["kind"] in ("pour", "container", "grain", "hand_volume", "scale")]
        words = set(tokenize_text(target))
        items.sort(key=lambda i: (not (words & set(tokenize_text(json.dumps(i["data"], default=str)))),
                                  abs(i["t"] - at)))
        return {"ok": True, "available": bool(items), "source": "cached_w7", "t": at, "object": target,
                "items": items[:10], **({} if items else {"reason": "no_geometry_near_t"})}

    # ── text / catalog tools ──

    def find_moments(self, text: str, k: int = 5) -> dict[str, Any]:
        query = set(tokenize_text(_text(text)))
        k = int(min(MAX_K, max(1, _num(k, 5))))
        if not query:
            return {"ok": False, "error": "empty query"}
        scored: list[tuple[float, dict[str, Any]]] = []
        tl = self.timeline
        if tl is not None and tl.speech is not None:
            for clause in tl.speech.clauses:
                overlap = len(query & set(clause.tokens))
                if overlap:
                    scored.append((overlap / len(query), {"t": clause.start, "t_end": clause.end,
                                                          "source": "transcript", "text": clause.text}))
        for name, env in self.witnesses.items():
            if env.status != "done":
                continue
            for item in env.items:
                if item.kind in ("word", "token"):
                    continue
                blob = set(tokenize_text(json.dumps(item.data, ensure_ascii=False, default=str)))
                overlap = len(query & blob)
                if overlap:
                    scored.append((overlap / len(query) * 0.9, {"t": item.t, "t_end": item.t_end, "source": name,
                                                                "kind": item.kind}))
        scored.sort(key=lambda x: (-x[0], x[1]["t"]))
        return {"ok": True, "source": "lexical", "moments": [dict(m, score=round(s, 3)) for s, m in scored[:k]]}

    def transcript_window(self, t0: float, t1: float) -> dict[str, Any]:
        a, b = max(0.0, _num(t0)), max(0.0, _num(t1))
        if b < a:
            a, b = b, a
        b = min(b, a + 5 * MAX_WINDOW_S)
        tl = self.timeline
        transcript = tl.transcript if tl else None
        if transcript is None:
            return {"ok": True, "available": False, "reason": "no_transcript"}
        words = [w for w in transcript.words if w.end >= a and w.start <= b]
        clauses = [c.text for c in (tl.speech.clauses if tl and tl.speech else []) if c.end >= a and c.start <= b]
        return {"ok": True, "available": True, "t0": a, "t1": b, "text": " ".join(w.word for w in words),
                "words": [{"w": w.word, "t": w.start, "c": round(w.confidence, 2)} for w in words][:200],
                "clauses": clauses}

    def catalog_lookup(self, kind: str, term: str, lang: str | None = None) -> dict[str, Any]:
        term = _text(term, 120)
        lookups = {
            "ingredient": self.catalog.lookup_ingredient,
            "dish": self.catalog.lookup_dish,
            "unit": self.catalog.lookup_unit,
            "utensil": self.catalog.lookup_utensil,
            "technique": self.catalog.lookup_technique,
        }
        fn = lookups.get(str(kind))
        if fn is None:
            return {"ok": False, "error": f"unknown kind {kind!r}"}
        hits = fn(term, lang=lang, limit=5)
        return {"ok": True, "kind": kind, "term": term,
                "hits": [{"id": h.id, "name": h.name, "score": h.score, "matched": h.matched_term} for h in hits]}

    def convert(self, value: float, unit: str, ingredient: str | None = None) -> dict[str, Any]:
        amount = _num(value, float("nan"))
        if not math.isfinite(amount) or amount <= 0:
            return {"ok": False, "error": "value must be a positive number"}
        units = augmented_units(self.catalog)
        density = None
        if ingredient:
            rec = self.catalog.get_ingredient(str(ingredient))
            if rec is None:
                hits = self.catalog.lookup_ingredient(str(ingredient), limit=1, min_score=90.0)
                rec = hits[0].record if hits else None
            density = self.catalog.get_density(rec["id"]) if rec else None
        parsed = quantity_parser(units).parse(f"{amount:g} {_text(unit, 40)}", density)
        if parsed.unit_code is None and parsed.count is None:
            return {"ok": False, "error": f"unknown unit {unit!r}"}
        return {"ok": True, "value": amount, "unit": parsed.unit_code, "density_g_per_ml": density,
                "ml": [parsed.ml_lo, parsed.ml_nominal, parsed.ml_hi],
                "g": [parsed.g_lo, parsed.g_nominal, parsed.g_hi], "count": parsed.count}

    def dish_priors(self, dish: str) -> dict[str, Any]:
        name = _text(dish, 120)
        record = self.catalog.get_dish(name)
        if record is None:
            hits = self.catalog.lookup_dish(name, limit=1, min_score=88.0)
            record = hits[0].record if hits else None
        if record is None:
            return {"ok": True, "found": False, "dish": name}
        return {"ok": True, "found": True, "dish": record.get("id"), "name": record.get("name"),
                "servings_base": record.get("servings_base"), "typical_ratios": record.get("typical_ratios") or {}}

    def add_question(
        self,
        question: str,
        field_path: str | None = None,
        t: float | None = None,
        asset: str | None = None,
        priority: int = 3,
        question_native: str | None = None,
    ) -> dict[str, Any]:
        text = _text(question, 400).strip()
        if not text:
            return {"ok": False, "error": "empty question"}
        qid = unique_key(f"q_tool_{len(self.questions) + 1}", self._question_ids)
        entry = {
            "id": qid,
            "question": text,
            "question_native": _text(question_native, 400) or None,
            "field_path": _text(field_path, 120) or None,
            "t": max(0.0, _num(t)) if t is not None else None,
            "asset": _text(asset, 200) or None,
            "priority": int(min(5, max(1, _num(priority, 3)))),
            "status": "open",
        }
        self.questions.append(entry)
        return {"ok": True, "id": qid}

    def decide(self, point: str, state: str) -> dict[str, Any]:
        state = _text(state, 4000)
        if self.router is None:
            return {"ok": True, "provider": "none", "answers": {}}
        if str(point).upper().startswith("J5"):
            decision = self.router.route_escalation(state, modality=self.modality, capture_id=self.capture_id)
        elif str(point).upper().startswith("J6"):
            decision = self.router.route_asr_weights(state, capture_id=self.capture_id)
        else:
            return {"ok": False, "error": f"unsupported decision point {point!r}"}
        return {"ok": True, "provider": decision.provider, "answers": decision.answers,
                "min_confidence": decision.min_confidence}

    # ── registry ──

    def bedrock_tool_specs(self) -> list[dict[str, Any]]:
        """Bedrock Converse ``toolConfig.tools`` entries (visual tools omitted for voice notes)."""
        specs = []
        for name, (description, schema) in TOOL_SPECS.items():
            if self.modality == "audio_only" and name in VISUAL_TOOLS:
                continue
            specs.append({"toolSpec": {"name": name, "description": description, "inputSchema": {"json": schema}}})
        return specs

    def dispatch(self, name: str, tool_input: Mapping[str, Any] | None) -> dict[str, Any]:
        """Run one tool call safely; failures come back as ``{"ok": false, "error": ...}``."""
        args = dict(tool_input or {})
        record: dict[str, Any] = {"tool": name, "input": _json_safe(args)}
        try:
            if name not in TOOL_SPECS:
                result: dict[str, Any] = {"ok": False, "error": f"unknown tool {name!r}"}
            elif self.modality == "audio_only" and name in VISUAL_TOOLS:
                result = dict(_UNAVAILABLE_AUDIO)
            else:
                result = self._call(name, args)
        except Exception as err:  # never crash the agent loop
            result = {"ok": False, "error": f"{type(err).__name__}: {err}"[:400]}
        result = _json_safe(result)
        text = json.dumps(result, ensure_ascii=False)
        if len(text) > MAX_RESULT_CHARS:
            result = {"ok": result.get("ok", True), "truncated": True, "preview": text[:MAX_RESULT_CHARS]}
        record["ok"] = bool(result.get("ok", False))
        self.calls.append(record)
        return result

    def _call(self, name: str, a: dict[str, Any]) -> dict[str, Any]:
        if name == "inspect_clip":
            return self.inspect_clip(a.get("t0", 0), a.get("t1", 0), a.get("question", ""), a.get("schema"))
        if name == "second_opinion":
            return self.second_opinion(a.get("t0", 0), a.get("t1", 0), a.get("question", ""))
        if name == "inspect_frames":
            ts = a.get("ts") or []
            return self.inspect_frames(ts if isinstance(ts, list) else [ts], a.get("question", ""))
        if name == "find_moments":
            return self.find_moments(a.get("text", ""), a.get("k", 5))
        if name == "measure":
            return self.measure(a.get("t", 0), a.get("object", ""))
        if name == "transcript_window":
            return self.transcript_window(a.get("t0", 0), a.get("t1", 0))
        if name == "catalog_lookup":
            return self.catalog_lookup(a.get("kind", ""), a.get("term", ""), a.get("lang"))
        if name == "convert":
            return self.convert(a.get("value"), a.get("unit", ""), a.get("ingredient"))  # type: ignore[arg-type]
        if name == "dish_priors":
            return self.dish_priors(a.get("dish", ""))
        if name == "add_question":
            return self.add_question(a.get("question", ""), a.get("field_path"), a.get("t"), a.get("asset"),
                                     a.get("priority", 3), a.get("question_native"))
        if name == "decide":
            return self.decide(a.get("point", ""), a.get("state", ""))
        return {"ok": False, "error": f"unknown tool {name!r}"}  # pragma: no cover

    def to_strands_tools(self) -> list[Any]:
        """Strands ``@tool`` wrappers (empty when the optional ``strands`` package is absent)."""
        try:
            from strands import tool  # type: ignore[import-not-found]
        except Exception:
            return []
        wrapped = []
        for name, (description, _) in TOOL_SPECS.items():
            if self.modality == "audio_only" and name in VISUAL_TOOLS:
                continue

            def _make(tool_name: str, doc: str) -> Any:
                def _fn(**kwargs: Any) -> dict[str, Any]:
                    return self.dispatch(tool_name, kwargs)

                _fn.__name__ = tool_name
                _fn.__doc__ = doc
                return tool(_fn)

            wrapped.append(_make(name, description))
        return wrapped
