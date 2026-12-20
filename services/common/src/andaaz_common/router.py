"""Jev decision layer: hyperfast routing/classification with a Nova 2 Lite and static fallback.

``JevRouter.decide`` asks the TypeSafe AI ``/v1/systemone`` endpoint a set of questions about a
text ``state``. Provider order: ``jev`` -> ``nova_fallback`` (Nova 2 Lite via Bedrock) ->
``static_rule``. Every decision is logged to the ledger.

Question specs (``questions[name]``):

* ``{"type": "choice", "prompt": str, "options": [str, ...]}``
* ``{"type": "noul", "prompt": str}``  -- yes/no with a probability ``p`` (answer is ``p >= 0.5``)
* ``{"type": "score", "prompt": str, "min": 0.0, "max": 1.0}``

Answer entries in the Jev reply may be bare values or objects with ``answer``/``choice``/
``score``/``p`` plus an optional ``confidence`` (``probabilities`` is used to derive one for
choices). A missing confidence on a valid choice/score is treated as ``1.0``; for ``noul`` it is
``max(p, 1 - p)``. Static-rule decisions carry confidence ``0.0``: they are not model-backed.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any

import httpx

from .bedrock import BedrockClient
from .config import Settings, get_settings
from .ledger import CostLedger
from .models import JevDecision

TIERS = ("nova_lite", "nova_pro_low", "nova_pro_high")
ESCALATIONS = ("accept", "inspect_clip", "second_opinion", "measure", "ask_mom")
VISUAL_ESCALATIONS = frozenset({"inspect_clip", "second_opinion", "measure"})
LANG_MIXES = ("hi", "kn", "mr", "ta", "te", "hinglish", "kanglish", "en", "other")
ANSWER_KINDS = ("confirm", "correct_value", "correct_order", "unsure")

_ANSWER_KEYS = ("answer", "choice", "score", "value", "label", "noul", "p", "probability")
_PROB_KEYS = ("probabilities", "probs", "distribution")


class _Unusable(Exception):
    """A provider produced no usable answer set (reason carried in the message)."""


class JevRouter:
    def __init__(
        self,
        settings: Settings | None = None,
        bedrock: BedrockClient | None = None,
        ledger: CostLedger | None = None,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.bedrock = bedrock
        self.ledger = ledger or (bedrock.ledger if bedrock is not None else CostLedger(None))
        self._http = http_client
        self._owns_http = http_client is None

    @property
    def http(self) -> httpx.Client:
        if self._http is None:
            self._http = httpx.Client()
        return self._http

    def close(self) -> None:
        if self._owns_http and self._http is not None:
            self._http.close()
            self._http = None

    def __enter__(self) -> JevRouter:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # ───────────────────────────── core ─────────────────────────────

    def decide(
        self,
        *,
        point: str,
        state: str | dict[str, Any],
        questions: dict[str, dict[str, Any]],
        static_fallback: dict[str, Any],
        capture_id: str | None = None,
    ) -> JevDecision:
        started = time.perf_counter()
        state_text = state if isinstance(state, str) else json.dumps(state, ensure_ascii=False, default=str)
        trail: dict[str, Any] = {}

        decision = self._try_jev(point, state, questions, capture_id, trail, started)
        if decision is None and not getattr(self.settings, "nova_text_only", False):
            # In text-only mode every J1/J5 decision point falls through to Nova whenever Jev is
            # unavailable, burning a Bedrock call each time against a tight per-minute quota
            # (confirmed live, 2026-12-20: 5 of these in one 25s build). The static rule is cheap
            # and good enough there.
            decision = self._try_nova(point, state_text, questions, capture_id, trail, started)
        if decision is None:
            decision = self._static(point, questions, static_fallback, trail, started)

        self.ledger.record_decision(decision, capture_id=capture_id, state_chars=len(state_text))
        return decision

    @staticmethod
    def _elapsed_ms(started: float) -> int:
        return int((time.perf_counter() - started) * 1000)

    def _try_jev(
        self,
        point: str,
        state: str | dict[str, Any],
        questions: dict[str, dict[str, Any]],
        capture_id: str | None,
        trail: dict[str, Any],
        started: float,
    ) -> JevDecision | None:
        cfg = self.settings
        if not cfg.enable_jev:
            trail["jev_skipped"] = "disabled"
            return None
        if not cfg.jev_api_key:
            trail["jev_skipped"] = "missing_api_key"
            return None

        payload = {"model": cfg.jev_model, "state": state, "questions": questions}
        call_started = time.perf_counter()
        ok, error = True, None
        body: Any = None
        try:
            response = self.http.post(
                cfg.jev_api_url,
                json=payload,
                headers={"Authorization": f"Bearer {cfg.jev_api_key}"},
                timeout=cfg.jev_timeout_ms / 1000,
            )
            response.raise_for_status()
            body = response.json()
        except httpx.TimeoutException:
            ok, error = False, "timeout"
        except httpx.HTTPStatusError as err:
            ok, error = False, f"http_{err.response.status_code}"
        except (httpx.HTTPError, ValueError) as err:
            ok, error = False, f"{type(err).__name__}"
        self.ledger.record_llm_call(
            purpose=f"jev:{point}",
            model_id=cfg.jev_model,
            capture_id=capture_id,
            input_tokens=len(json.dumps(payload, ensure_ascii=False, default=str)) // 4,
            latency_ms=self._elapsed_ms(call_started),
            ok=ok,
            error=error,
        )
        if not ok:
            trail["jev_error"] = error
            return None

        try:
            answers, confidences, extra = _parse_answers(body, questions)
        except _Unusable as err:
            trail["jev_error"] = f"unparseable: {err}"
            return None
        min_conf = min(confidences.values(), default=0.0)
        if min_conf < cfg.jev_confidence_floor:
            trail["jev_rejected"] = {
                "min_confidence": min_conf,
                "floor": cfg.jev_confidence_floor,
                "answers": answers,
            }
            return None
        return JevDecision(
            point=point,
            answers=answers,
            confidences=confidences,
            min_confidence=min_conf,
            provider="jev",
            latency_ms=self._elapsed_ms(started),
            raw={**trail, "response": body, **extra},
        )

    def _try_nova(
        self,
        point: str,
        state: str,
        questions: dict[str, dict[str, Any]],
        capture_id: str | None,
        trail: dict[str, Any],
        started: float,
    ) -> JevDecision | None:
        if self.bedrock is None or self.bedrock.dry_run:
            trail["nova_skipped"] = "unavailable"
            return None
        try:
            result = self.bedrock.invoke_json(
                prompt=_nova_prompt(state, questions),
                json_schema=_nova_schema(questions),
                model_id=self.settings.model_nova_lite,
                system="You are a fast, precise routing classifier for a cooking-capture pipeline.",
                purpose=f"jev_fallback:{point}",
                capture_id=capture_id,
                max_tokens=512,
            )
            body = result.data or {}
            answers, confidences, extra = _parse_answers(body, questions)
        except Exception as err:  # any provider failure degrades to the static rule
            trail["nova_error"] = f"{type(err).__name__}: {err}"[:300]
            return None
        return JevDecision(
            point=point,
            answers=answers,
            confidences=confidences,
            min_confidence=min(confidences.values(), default=0.0),
            provider="nova_fallback",
            latency_ms=self._elapsed_ms(started),
            raw={**trail, "response": body, **extra},
        )

    def _static(
        self,
        point: str,
        questions: dict[str, dict[str, Any]],
        static_fallback: dict[str, Any],
        trail: dict[str, Any],
        started: float,
    ) -> JevDecision:
        answers = {name: static_fallback[name] for name in questions if name in static_fallback}
        extra_answers = {k: v for k, v in static_fallback.items() if k not in answers}
        answers.update(extra_answers)
        return JevDecision(
            point=point,
            answers=answers,
            confidences={name: 0.0 for name in answers},
            min_confidence=0.0,
            provider="static_rule",
            latency_ms=self._elapsed_ms(started),
            raw=dict(trail),
        )

    # ───────────────────────────── J1 / J5 / J6 / J7 ─────────────────────────────

    def route_tier(
        self, state: str, *, needs_strict_schema: bool = False, capture_id: str | None = None
    ) -> JevDecision:
        """J1: pick the reasoning tier (``tier``) and a ``complexity`` score in [0, 1]."""
        complexity = min(1.0, len(state) / 6000)
        if complexity < 0.25:
            tier = "nova_lite"
        elif complexity < 0.6:
            tier = "nova_pro_low"
        else:
            tier = "nova_pro_high"
        if needs_strict_schema and tier == "nova_lite":
            tier = "nova_pro_low"
        decision = self.decide(
            point="J1_tier",
            state=state,
            questions={
                "tier": {
                    "type": "choice",
                    "options": list(TIERS),
                    "prompt": "Which model tier suits this task? Use nova_lite for simple "
                    "extraction, nova_pro_low for multi-step reasoning, nova_pro_high for hard "
                    "conflicts."
                    + (" The output must follow a strict schema." if needs_strict_schema else ""),
                },
                "complexity": {
                    "type": "score",
                    "min": 0.0,
                    "max": 1.0,
                    "prompt": "How complex is the task from 0 (trivial) to 1 (very hard)?",
                },
            },
            static_fallback={"tier": tier, "complexity": round(complexity, 3)},
            capture_id=capture_id,
        )
        if needs_strict_schema and decision.answers.get("tier") == "nova_lite":
            decision.answers["tier"] = "nova_pro_low"
            decision.raw["tier_adjusted"] = "strict_schema_requires_pro"
        return decision

    def route_escalation(
        self, state: str, *, modality: str = "video", capture_id: str | None = None
    ) -> JevDecision:
        """J5: pick ``escalate``. In ``audio_only`` mode visual actions are mapped to ``ask_mom``."""
        audio_only = modality == "audio_only"
        options = [e for e in ESCALATIONS if not (audio_only and e in VISUAL_ESCALATIONS)]
        decision = self.decide(
            point="J5_escalation",
            state=state,
            questions={
                "escalate": {
                    "type": "choice",
                    "options": options,
                    "prompt": "How should this uncertain item be resolved?"
                    + (" There is no video, only audio." if audio_only else ""),
                }
            },
            static_fallback={"escalate": _static_escalation(state)},
            capture_id=capture_id,
        )
        if audio_only and decision.answers.get("escalate") in VISUAL_ESCALATIONS:
            decision.raw["escalate_original"] = decision.answers["escalate"]
            decision.answers["escalate"] = "ask_mom"
        return decision

    def route_asr_weights(self, state: str, *, capture_id: str | None = None) -> JevDecision:
        """J6: classify the spoken ``lang_mix`` and whether the transcript is ``keyterm_dense``."""
        lang_mix, dense = _static_asr(state)
        return self.decide(
            point="J6_asr_weights",
            state=state,
            questions={
                "lang_mix": {
                    "type": "choice",
                    "options": list(LANG_MIXES),
                    "prompt": "Which language mix is being spoken?",
                },
                "keyterm_dense": {
                    "type": "noul",
                    "prompt": "Is the speech dense with cooking key terms (quantities, utensils)?",
                },
            },
            static_fallback={"lang_mix": lang_mix, "keyterm_dense": dense},
            capture_id=capture_id,
        )

    def classify_answer(self, state: str, *, capture_id: str | None = None) -> JevDecision:
        """J7: classify a user's reply into ``answer_kind``."""
        return self.decide(
            point="J7_answer_kind",
            state=state,
            questions={
                "answer_kind": {
                    "type": "choice",
                    "options": list(ANSWER_KINDS),
                    "prompt": "What is the user's reply doing: confirming, correcting a value, "
                    "correcting step order, or unsure?",
                }
            },
            static_fallback={"answer_kind": _static_answer_kind(state)},
            capture_id=capture_id,
        )


# ───────────────────────────── parsing ─────────────────────────────


def _question_type(spec: dict[str, Any]) -> str:
    declared = spec.get("type") or spec.get("kind")
    if declared in ("choice", "noul", "score"):
        return str(declared)
    return "choice" if spec.get("options") else "noul"


def _as_float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _entry_value(entry: Any) -> tuple[Any, dict[str, Any]]:
    if isinstance(entry, dict):
        for key in _ANSWER_KEYS:
            if key in entry:
                return entry[key], entry
        return None, entry
    return entry, {}


def _noul_probability(value: Any, entry: dict[str, Any]) -> float | None:
    """Probability of "yes": an explicit ``p`` wins, then a numeric/boolean/yes-no answer."""
    for key in ("p", "probability", "noul"):
        p = _as_float(entry.get(key))
        if p is not None:
            return p
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if isinstance(value, str) and value.strip().lower() in ("yes", "true", "no", "false"):
        return 1.0 if value.strip().lower() in ("yes", "true") else 0.0
    return _as_float(value)


def _parse_answers(
    body: Any, questions: dict[str, dict[str, Any]]
) -> tuple[dict[str, Any], dict[str, float], dict[str, Any]]:
    """Normalise a provider reply into ``(answers, confidences, extra)`` for every question."""
    if not isinstance(body, dict):
        raise _Unusable("response is not an object")
    container = body
    for key in ("answers", "results", "result", "data"):
        if isinstance(body.get(key), dict):
            container = body[key]
            break

    answers: dict[str, Any] = {}
    confidences: dict[str, float] = {}
    probabilities: dict[str, float] = {}
    for name, spec in questions.items():
        if name not in container:
            raise _Unusable(f"missing answer for {name!r}")
        value, entry = _entry_value(container[name])
        explicit = _as_float(entry.get("confidence"))
        kind = _question_type(spec)

        if kind == "noul":
            p = _noul_probability(value, entry)
            if p is None or not 0.0 <= p <= 1.0:
                raise _Unusable(f"invalid noul probability for {name!r}")
            answers[name] = p >= 0.5
            probabilities[name] = p
            confidences[name] = explicit if explicit is not None else max(p, 1.0 - p)
        elif kind == "score":
            score = _as_float(value)
            if score is None:
                raise _Unusable(f"invalid score for {name!r}")
            lo, hi = float(spec.get("min", 0.0)), float(spec.get("max", 1.0))
            answers[name] = min(hi, max(lo, score))
            confidences[name] = explicit if explicit is not None else 1.0
        else:
            options = spec.get("options")
            if not isinstance(value, str) or (options and value not in options):
                raise _Unusable(f"invalid choice for {name!r}: {value!r}")
            answers[name] = value
            confidence = explicit
            if confidence is None:
                for key in _PROB_KEYS:
                    probs = entry.get(key)
                    if isinstance(probs, dict) and probs:
                        confidence = _as_float(probs.get(value)) or _as_float(max(probs.values()))
                        break
            confidences[name] = 1.0 if confidence is None else confidence
        if not 0.0 <= confidences[name] <= 1.0:
            raise _Unusable(f"confidence out of range for {name!r}")
    extra = {"noul_probabilities": probabilities} if probabilities else {}
    return answers, confidences, extra


def _nova_schema(questions: dict[str, dict[str, Any]]) -> dict[str, Any]:
    properties: dict[str, Any] = {}
    for name, spec in questions.items():
        kind = _question_type(spec)
        if kind == "noul":
            answer: dict[str, Any] = {"type": "boolean"}
        elif kind == "score":
            answer = {
                "type": "number",
                "minimum": float(spec.get("min", 0.0)),
                "maximum": float(spec.get("max", 1.0)),
            }
        else:
            answer = {"type": "string"}
            if spec.get("options"):
                answer["enum"] = list(spec["options"])
        properties[name] = {
            "type": "object",
            "properties": {"answer": answer, "confidence": {"type": "number", "minimum": 0, "maximum": 1}},
            "required": ["answer", "confidence"],
            "additionalProperties": False,
        }
    return {
        "type": "object",
        "properties": properties,
        "required": list(questions),
        "additionalProperties": False,
    }


def _nova_prompt(state: str, questions: dict[str, dict[str, Any]]) -> str:
    lines = ["Answer each question about the state below. Give a confidence in [0, 1] for each.", ""]
    for name, spec in questions.items():
        kind = _question_type(spec)
        options = f" Options: {', '.join(spec['options'])}." if spec.get("options") else ""
        lines.append(f"- {name} ({kind}): {spec.get('prompt', '')}{options}")
    lines += ["", "STATE:", state]
    return "\n".join(lines)


# ───────────────────────────── static rules ─────────────────────────────


def _static_escalation(state: str) -> str:
    text = state.lower()
    if any(w in text for w in ("pata nahi", "unclear", "unsure", "cannot tell", "ambiguous")):
        return "ask_mom"
    if any(w in text for w in ("conflict", "disagree", "mismatch")):
        return "inspect_clip"
    if any(w in text for w in ("volume", "size", "how much", "quantity", "geometry")):
        return "measure"
    return "accept"


_DEVANAGARI = re.compile(r"[ऀ-ॿ]")
_KANNADA = re.compile(r"[ಀ-೿]")
_TAMIL = re.compile(r"[஀-௿]")
_TELUGU = re.compile(r"[ఀ-౿]")
_LATIN = re.compile(r"[A-Za-z]")
_HINGLISH_WORDS = frozenset(
    {
        "ek", "do", "teen", "char", "paanch", "chammach", "katori", "daalo", "daal", "dalo", "paani",
        "doodh", "cheeni", "namak", "haldi", "mirch", "adrak", "lahsun", "phir", "fir", "aur", "thoda",
        "sa", "hai", "kar", "karo", "ubaal", "aadha", "dedh", "dhai", "nahi", "jab", "tab", "bhar",
        "ke", "ko", "mein", "se",
    }
)
_KANGLISH_WORDS = frozenset(
    {
        "ondu", "eradu", "mooru", "naalku", "aidu", "chamacha", "batlu", "swalpa", "haaki", "hakki",
        "neeru", "uppu", "sakkare",
    }
)
_KEYTERM_WORDS = frozenset(
    {
        "chammach", "katori", "glass", "gilaas", "cup", "tsp", "tbsp", "ml", "gram", "kg", "mutthi",
        "chutki", "litre", "piece", "seeti", "ubaal", "inch", "spoon", "bowl", "chamacha", "batlu",
        "vati", "pali", "karchi", "चम्मच", "कटोरी", "गिलास", "कप", "ग्राम", "किलो", "मुट्ठी", "चुटकी",
        "ಚಮಚ", "ಬಟ್ಟಲು", "ஸ்பூன்", "கரண்டி", "చెంచా",
    }
)


def _static_asr(state: str) -> tuple[str, bool]:
    words = [w for w in (t.strip(".,;:!?()\"'\u0964") for t in state.lower().split()) if w]
    latin = len(_LATIN.findall(state))
    if _KANNADA.search(state):
        mix = "kanglish" if latin > 20 else "kn"
    elif _TAMIL.search(state):
        mix = "ta"
    elif _TELUGU.search(state):
        mix = "te"
    elif _DEVANAGARI.search(state):
        mix = "hinglish" if latin > 20 else "hi"
    elif sum(w in _KANGLISH_WORDS for w in words) >= 2:
        mix = "kanglish"
    elif sum(w in _HINGLISH_WORDS for w in words) >= 2:
        mix = "hinglish"
    elif words:
        mix = "en"
    else:
        mix = "other"
    dense = bool(words) and sum(w in _KEYTERM_WORDS for w in words) / len(words) >= 0.08
    return mix, dense


def _static_answer_kind(state: str) -> str:
    text = state.lower()
    if any(w in text for w in ("pata nahi", "not sure", "don't know", "dont know", "shayad", "maybe", "unsure")):
        return "unsure"
    if re.search(r"\b(order|pehle|baad mein|baad me|first|before|after|swap)\b", text):
        return "correct_order"
    if re.search(r"\d", text) or re.search(r"\b(nahi|nahin|galat|no|wrong|actually|nope)\b", text):
        return "correct_value"
    if re.search(r"\b(haan|ha|yes|yeah|sahi|ok|okay|correct|theek|thik|right)\b", text):
        return "confirm"
    return "unsure"
