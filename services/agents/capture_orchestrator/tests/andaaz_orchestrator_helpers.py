"""Test doubles and fixture loading for andaaz_orchestrator tests (no network, no Astra)."""

from __future__ import annotations

import json
from typing import Any

from andaaz_common.bedrock import BedrockResponse
from andaaz_common.config import REPO_ROOT, Settings
from andaaz_common.ledger import CostLedger
from andaaz_common.models import JevDecision

FIXTURE_DIR = REPO_ROOT / "eval" / "fixtures"
FIXTURE_NAMES = (
    "chai_hinglish",
    "gajar_halwa_worst_case_andaaz",
    "paratha_video_real_transcript",
    "poha_marathi_hinglish",
    "rava_upma_grain_voice_note",
    "unseen_aglio_olio",
)


def load_fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURE_DIR / f"{name}.json").read_text(encoding="utf-8"))


def offline_settings(**overrides: Any) -> Settings:
    """Settings that ignore the developer's .env: Astra on hold, no Jev key, no optional witnesses."""
    values: dict[str, Any] = {"enable_astra": False, "enable_jev": False, "jev_api_key": "",
                              "enable_pegasus": False, "enable_marengo": False}
    values.update(overrides)
    return Settings(_env_file=None, **values)


class FakeBedrock:
    """Scripted stand-in for ``BedrockClient``: records calls in a real ledger, never networks."""

    def __init__(self, settings: Settings, *, converse_script: list[BedrockResponse] | None = None,
                 synthesis: dict[str, Any] | None = None, invoke_data: dict[str, Any] | None = None) -> None:
        self.settings = settings
        self.ledger = CostLedger(None)
        self.dry_run = False
        self.calls: list[dict[str, Any]] = []
        self._script = list(converse_script or [])
        self._synthesis = synthesis
        self._invoke_data = invoke_data if invoke_data is not None else {"fixes": [], "new_questions": []}

    def assert_model_allowed(self, model_id: str) -> None:
        assert "astra" not in model_id.lower(), "Astra must never be requested"

    def _record(self, model: str, purpose: str, capture_id: str | None) -> None:
        self.assert_model_allowed(model)
        self.ledger.record_llm_call(purpose=purpose, model_id=model, capture_id=capture_id, input_tokens=100,
                                    output_tokens=50)

    def converse(self, **kwargs: Any) -> BedrockResponse:
        model = kwargs.get("model_id") or self.settings.reasoning_model
        self.calls.append({"api": "converse", **kwargs})
        self._record(model, kwargs.get("purpose", "converse"), kwargs.get("capture_id"))
        if kwargs.get("json_schema") is not None:
            data = self._synthesis
            return BedrockResponse(text="" if data is not None else "not json", data=data, model_id=model)
        if self._script:
            response = self._script.pop(0)
            return response.model_copy(update={"model_id": model})
        return BedrockResponse(text="Looks consistent.", model_id=model, stop_reason="end_turn")

    def invoke_json(self, **kwargs: Any) -> BedrockResponse:
        model = kwargs.get("model_id") or self.settings.reasoning_model
        self.calls.append({"api": "invoke_json", **kwargs})
        self._record(model, kwargs.get("purpose", "invoke_json"), kwargs.get("capture_id"))
        return BedrockResponse(text="", data=self._invoke_data, model_id=model)

    def invoke_pegasus(self, **kwargs: Any) -> dict[str, Any]:  # pragma: no cover - not reached offline
        self.calls.append({"api": "pegasus", **kwargs})
        return {}


class StubRouter:
    """Records Jev decision points and answers with fixed choices (provider "jev")."""

    def __init__(self, *, tier: str = "nova_pro_low", escalate: str = "inspect_clip",
                 answer_kind: str | None = None) -> None:
        self.tier = tier
        self.escalate = escalate
        self.answer_kind = answer_kind
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    def _decision(self, point: str, answers: dict[str, Any]) -> JevDecision:
        return JevDecision(point=point, answers=answers, confidences=dict.fromkeys(answers, 0.9), min_confidence=0.9,
                           provider="jev", latency_ms=1)

    def route_tier(self, state: str, *, needs_strict_schema: bool = False, capture_id: str | None = None) -> JevDecision:
        self.calls.append(("J1", state, {"needs_strict_schema": needs_strict_schema}))
        return self._decision("J1_tier", {"tier": self.tier, "complexity": 0.5})

    def route_escalation(self, state: str, *, modality: str = "video", capture_id: str | None = None) -> JevDecision:
        self.calls.append(("J5", state, {"modality": modality}))
        action = self.escalate
        if modality == "audio_only" and action in ("inspect_clip", "second_opinion", "measure"):
            action = "ask_mom"
        return self._decision("J5_escalation", {"escalate": action})

    def route_asr_weights(self, state: str, *, capture_id: str | None = None) -> JevDecision:
        self.calls.append(("J6", state, {}))
        return self._decision("J6_asr_weights", {"lang_mix": "hinglish", "keyterm_dense": True})

    def classify_answer(self, state: str, *, capture_id: str | None = None) -> JevDecision:
        self.calls.append(("J7", state, {}))
        return self._decision("J7_answer_kind", {"answer_kind": self.answer_kind or "confirm"})

    def points(self) -> list[str]:
        return [p for p, _, _ in self.calls]
