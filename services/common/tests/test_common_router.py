from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
import respx
from andaaz_common_helpers import FakeRuntime, client_error, tool_response

from andaaz_common import BedrockClient, CostLedger, JevRouter, Settings

JEV_URL = "https://jev.test/v1/systemone"
TIER_QUESTIONS = {
    "tier": {"type": "choice", "options": ["nova_lite", "nova_pro_low", "nova_pro_high"], "prompt": "tier?"},
    "complexity": {"type": "score", "prompt": "how hard?"},
    "needs_check": {"type": "noul", "prompt": "check?"},
}
STATIC = {"tier": "nova_pro_low", "complexity": 0.4, "needs_check": False}


def jev_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {"jev_api_url": JEV_URL, "jev_api_key": "test-key"}
    return Settings(_env_file=None, **{**values, **overrides})


def make_router(
    settings: Settings | None = None, *, runtime: FakeRuntime | None = None, dry_run: bool = False
) -> tuple[JevRouter, CostLedger, FakeRuntime | None]:
    cfg = settings or jev_settings()
    ledger = CostLedger(":memory:")
    bedrock = (
        BedrockClient(cfg, ledger=ledger, runtime_client=runtime, dry_run=dry_run, sleep=lambda _s: None)
        if runtime is not None or dry_run
        else None
    )
    return JevRouter(cfg, bedrock=bedrock, ledger=ledger, http_client=httpx.Client()), ledger, runtime


def jev_body(**answers: Any) -> dict[str, Any]:
    return {"answers": answers}


def decide(router: JevRouter, **kwargs: Any) -> Any:
    return router.decide(
        point="J_test", state="3 chammach cheeni", questions=TIER_QUESTIONS, static_fallback=STATIC, **kwargs
    )


GOOD = jev_body(
    tier={"answer": "nova_lite", "confidence": 0.92},
    complexity={"score": 0.2, "confidence": 0.9},
    needs_check={"p": 0.95},
)


# ───────────────────────────── Jev happy path ─────────────────────────────


@respx.mock
def test_jev_request_shape_and_parsing() -> None:
    route = respx.post(JEV_URL).respond(200, json=GOOD)
    router, ledger, _ = make_router()
    decision = decide(router, capture_id="c1")
    request = route.calls.last.request
    assert request.headers["Authorization"] == "Bearer test-key"
    payload = json.loads(request.content)
    assert payload == {"model": "jev-latest", "state": "3 chammach cheeni", "questions": TIER_QUESTIONS}
    assert request.extensions["timeout"]["read"] == pytest.approx(0.8)
    assert decision.provider == "jev"
    assert decision.answers == {"tier": "nova_lite", "complexity": 0.2, "needs_check": True}
    assert decision.confidences == {"tier": 0.92, "complexity": 0.9, "needs_check": 0.95}
    assert decision.min_confidence == 0.9
    assert decision.raw["noul_probabilities"] == {"needs_check": 0.95}
    summary = ledger.summary("c1")
    assert summary["jev_decisions"] == {"jev": 1}
    assert summary["by_model"]["jev-latest"]["calls"] == 1


@respx.mock
def test_noul_confidence_is_max_p_one_minus_p() -> None:
    respx.post(JEV_URL).respond(
        200, json=jev_body(tier="nova_lite", complexity=0.5, needs_check=0.1)
    )
    decision = decide(make_router()[0])
    assert decision.provider == "jev"
    assert decision.answers["needs_check"] is False
    assert decision.confidences["needs_check"] == pytest.approx(0.9)
    assert decision.confidences["tier"] == 1.0  # bare value, no confidence supplied


@respx.mock
def test_choice_confidence_from_probabilities_and_score_clamping() -> None:
    respx.post(JEV_URL).respond(
        200,
        json=jev_body(
            tier={"choice": "nova_pro_high", "probabilities": {"nova_pro_high": 0.8, "nova_lite": 0.2}},
            complexity={"score": 1.7},
            needs_check={"noul": 0.7, "confidence": 0.99},
        ),
    )
    decision = decide(make_router()[0])
    assert decision.confidences["tier"] == pytest.approx(0.8)
    assert decision.answers["complexity"] == 1.0
    assert decision.confidences["needs_check"] == 0.99


@respx.mock
def test_flat_response_without_answers_wrapper_is_accepted() -> None:
    respx.post(JEV_URL).respond(200, json=GOOD["answers"])
    assert decide(make_router()[0]).provider == "jev"


# ───────────────────────────── fallback chain ─────────────────────────────


NOVA_ANSWERS = {
    "tier": {"answer": "nova_pro_low", "confidence": 0.8},
    "complexity": {"answer": 0.55, "confidence": 0.7},
    "needs_check": {"answer": True, "confidence": 0.9},
}


@respx.mock
def test_jev_timeout_falls_back_to_nova_lite() -> None:
    respx.post(JEV_URL).mock(side_effect=httpx.ConnectTimeout("slow"))
    runtime = FakeRuntime([tool_response(NOVA_ANSWERS)])
    router, ledger, _ = make_router(runtime=runtime)
    decision = decide(router, capture_id="c1")
    assert decision.provider == "nova_fallback"
    assert decision.answers == {"tier": "nova_pro_low", "complexity": 0.55, "needs_check": True}
    assert decision.min_confidence == 0.7
    assert decision.raw["jev_error"] == "timeout"
    call = runtime.converse_calls[0]
    assert call["modelId"] == "us.amazon.nova-2-lite-v1:0"
    assert call["toolConfig"]["toolChoice"] == {"tool": {"name": "emit"}}
    schema = call["toolConfig"]["tools"][0]["toolSpec"]["inputSchema"]["json"]
    assert schema["properties"]["tier"]["properties"]["answer"]["enum"] == TIER_QUESTIONS["tier"]["options"]
    assert schema["properties"]["needs_check"]["properties"]["answer"] == {"type": "boolean"}
    summary = ledger.summary("c1")
    assert summary["jev_decisions"] == {"nova_fallback": 1}
    assert summary["failed_calls"] == 1  # the timed-out Jev call


@respx.mock
@pytest.mark.parametrize("status", [401, 429, 500, 503])
def test_http_errors_fall_back(status: int) -> None:
    respx.post(JEV_URL).respond(status)
    decision = decide(make_router(runtime=FakeRuntime([tool_response(NOVA_ANSWERS)]))[0])
    assert decision.provider == "nova_fallback"
    assert decision.raw["jev_error"] == f"http_{status}"


@respx.mock
def test_invalid_json_and_unparseable_answers_fall_back() -> None:
    route = respx.post(JEV_URL)
    route.respond(200, content=b"<html>nope</html>")
    assert decide(make_router()[0]).provider == "static_rule"
    route.respond(200, json=jev_body(tier={"answer": "not_a_tier", "confidence": 0.99}))
    decision = decide(make_router()[0])
    assert decision.provider == "static_rule" and "unparseable" in decision.raw["jev_error"]
    route.respond(200, json=jev_body(tier="nova_lite"))  # missing questions
    assert decide(make_router()[0]).provider == "static_rule"


@respx.mock
def test_low_confidence_falls_back_even_though_jev_answered() -> None:
    body = jev_body(
        tier={"answer": "nova_lite", "confidence": 0.99},
        complexity={"score": 0.1, "confidence": 0.5},
        needs_check={"p": 0.95},
    )
    respx.post(JEV_URL).respond(200, json=body)
    decision = decide(make_router(runtime=FakeRuntime([tool_response(NOVA_ANSWERS)]))[0])
    assert decision.provider == "nova_fallback"
    assert decision.raw["jev_rejected"]["min_confidence"] == 0.5
    assert decision.raw["jev_rejected"]["floor"] == 0.65


@respx.mock
def test_noul_close_to_half_is_treated_as_low_confidence() -> None:
    respx.post(JEV_URL).respond(
        200, json=jev_body(tier="nova_lite", complexity=0.2, needs_check=0.55)
    )
    assert decide(make_router()[0]).provider == "static_rule"


@respx.mock
def test_confidence_floor_is_configurable() -> None:
    respx.post(JEV_URL).respond(
        200, json=jev_body(tier="nova_lite", complexity=0.2, needs_check=0.55)
    )
    decision = decide(make_router(jev_settings(jev_confidence_floor=0.5))[0])
    assert decision.provider == "jev"


@respx.mock
def test_nova_failure_falls_back_to_static_rule() -> None:
    respx.post(JEV_URL).mock(side_effect=httpx.ReadTimeout("slow"))
    runtime = FakeRuntime([client_error("AccessDeniedException")] * 4)
    router, ledger, _ = make_router(runtime=runtime)
    decision = decide(router)
    assert decision.provider == "static_rule"
    assert decision.answers == STATIC
    assert decision.min_confidence == 0.0
    assert "nova_error" in decision.raw and decision.raw["jev_error"] == "timeout"
    assert ledger.summary()["jev_decisions"] == {"static_rule": 1}


@respx.mock
def test_nova_with_missing_answers_falls_back_to_static() -> None:
    respx.post(JEV_URL).respond(500)
    runtime = FakeRuntime([tool_response({"tier": {"answer": "nova_lite", "confidence": 0.9}})])
    assert decide(make_router(runtime=runtime)[0]).provider == "static_rule"


@respx.mock
def test_disabled_jev_and_missing_key_never_call_http() -> None:
    route = respx.post(JEV_URL).respond(200, json=GOOD)
    for cfg in (jev_settings(enable_jev=False), jev_settings(jev_api_key="")):
        decision = decide(make_router(cfg)[0])
        assert decision.provider == "static_rule"
    assert not route.called
    runtime = FakeRuntime([tool_response(NOVA_ANSWERS)])
    decision = decide(make_router(jev_settings(enable_jev=False), runtime=runtime)[0])
    assert decision.provider == "nova_fallback"
    assert "jev_skipped" in decision.raw


@respx.mock
def test_nova_text_only_skips_the_nova_fallback_and_goes_straight_to_static() -> None:
    # Confirmed live, 2026-12-20: with Jev unavailable, every J1/J5 decision point otherwise
    # falls through to a Nova Lite Bedrock call (5 in one 25s build), on top of the already-tight
    # per-minute quota text-only mode exists to protect.
    route = respx.post(JEV_URL).respond(200, json=GOOD)
    runtime = FakeRuntime([tool_response(NOVA_ANSWERS)])
    cfg = jev_settings(enable_jev=False, nova_text_only=True)
    decision = decide(make_router(cfg, runtime=runtime)[0])
    assert decision.provider == "static_rule"
    assert "nova_error" not in decision.raw
    assert runtime.converse_calls == []
    assert not route.called


@respx.mock
def test_dry_run_bedrock_is_not_used_as_fallback() -> None:
    respx.post(JEV_URL).respond(500)
    decision = decide(make_router(dry_run=True)[0])
    assert decision.provider == "static_rule" and decision.raw["nova_skipped"] == "unavailable"


@respx.mock
def test_dict_state_is_accepted() -> None:
    route = respx.post(JEV_URL).respond(200, json=GOOD)
    router = make_router()[0]
    router.decide(
        point="J_test", state={"a": 1}, questions=TIER_QUESTIONS, static_fallback=STATIC
    )
    assert json.loads(route.calls.last.request.content)["state"] == {"a": 1}


# ───────────────────────────── J1 / J5 / J6 / J7 ─────────────────────────────


def static_router() -> tuple[JevRouter, CostLedger]:
    router, ledger, _ = make_router(jev_settings(jev_api_key=""))
    return router, ledger


def test_route_tier_static_rules() -> None:
    router, ledger = static_router()
    easy = router.route_tier("short")
    assert easy.provider == "static_rule"
    assert easy.answers["tier"] == "nova_lite" and easy.answers["complexity"] < 0.25
    assert router.route_tier("short", needs_strict_schema=True).answers["tier"] == "nova_pro_low"
    assert router.route_tier("x" * 2500).answers["tier"] == "nova_pro_low"
    assert router.route_tier("x" * 5000).answers["tier"] == "nova_pro_high"
    assert easy.point == "J1_tier"
    assert ledger.summary()["jev_decisions"] == {"static_rule": 4}


@respx.mock
def test_route_tier_never_picks_lite_for_strict_schema() -> None:
    respx.post(JEV_URL).respond(
        200, json=jev_body(tier={"answer": "nova_lite", "confidence": 0.99}, complexity={"score": 0.1})
    )
    decision = make_router()[0].route_tier("simple", needs_strict_schema=True)
    assert decision.provider == "jev"
    assert decision.answers["tier"] == "nova_pro_low"
    assert decision.raw["tier_adjusted"]


@respx.mock
def test_route_escalation_offers_only_audible_actions_in_audio_only() -> None:
    route = respx.post(JEV_URL).respond(200, json=jev_body(escalate={"answer": "ask_mom", "confidence": 0.9}))
    decision = make_router()[0].route_escalation("w4 and w5 disagree on the sugar", modality="audio_only")
    options = json.loads(route.calls.last.request.content)["questions"]["escalate"]["options"]
    assert options == ["accept", "ask_mom"]
    assert decision.answers["escalate"] == "ask_mom"

    route.respond(200, json=jev_body(escalate={"answer": "measure", "confidence": 0.9}))
    video = make_router()[0].route_escalation("volume unclear", modality="video")
    assert video.answers["escalate"] == "measure"
    assert "measure" in json.loads(route.calls.last.request.content)["questions"]["escalate"]["options"]


@pytest.mark.parametrize(
    ("state", "expected_video", "expected_audio"),
    [
        ("everything agrees", "accept", "accept"),
        ("witnesses conflict on quantity", "inspect_clip", "ask_mom"),
        ("how much volume was poured", "measure", "ask_mom"),
        ("mom's words are unclear", "ask_mom", "ask_mom"),
    ],
)
def test_route_escalation_static_maps_visual_actions_to_ask_mom(
    state: str, expected_video: str, expected_audio: str
) -> None:
    router, _ = static_router()
    assert router.route_escalation(state).answers["escalate"] == expected_video
    audio = router.route_escalation(state, modality="audio_only")
    assert audio.answers["escalate"] == expected_audio


def test_visual_actions_are_remapped_if_a_provider_returns_them_in_audio_only(monkeypatch: pytest.MonkeyPatch) -> None:
    router, _ = static_router()
    original = router.decide

    def decide_visual(**kwargs: Any) -> Any:
        kwargs["static_fallback"] = {"escalate": "second_opinion"}
        return original(**kwargs)

    monkeypatch.setattr(router, "decide", decide_visual)
    decision = router.route_escalation("whatever", modality="audio_only")
    assert decision.answers["escalate"] == "ask_mom"
    assert decision.raw["escalate_original"] == "second_opinion"


@pytest.mark.parametrize(
    ("state", "mix", "dense"),
    [
        ("ek chammach cheeni daalo phir doodh", "hinglish", True),
        ("add two cups of water and stir", "en", False),
        ("एक चम्मच चीनी डालो", "hi", True),
        ("ಒಂದು ಚಮಚ ಸಕ್ಕರೆ", "kn", True),
        ("ஒரு கரண்டி சர்க்கரை", "ta", True),
        ("ఒక చెంచా పంచదార", "te", True),
        ("ondu chamacha sakkare haaki", "kanglish", True),
        ("", "other", False),
    ],
)
def test_route_asr_weights_static(state: str, mix: str, dense: bool) -> None:
    decision = static_router()[0].route_asr_weights(state)
    assert decision.point == "J6_asr_weights"
    assert decision.answers["lang_mix"] == mix
    assert decision.answers["keyterm_dense"] is dense


@pytest.mark.parametrize(
    ("state", "kind"),
    [
        ("haan sahi hai", "confirm"),
        ("yes that is right", "confirm"),
        ("nahi, 3 chammach tha", "correct_value"),
        ("actually it was two cups", "correct_value"),
        ("pehle pyaaz daalte hain phir tomato", "correct_order"),
        ("pata nahi, shayad", "unsure"),
        ("hmm", "unsure"),
    ],
)
def test_classify_answer_static(state: str, kind: str) -> None:
    decision = static_router()[0].classify_answer(state)
    assert decision.answers["answer_kind"] == kind
    assert decision.point == "J7_answer_kind"


@respx.mock
def test_classify_answer_uses_jev_when_confident() -> None:
    respx.post(JEV_URL).respond(
        200, json=jev_body(answer_kind={"answer": "correct_order", "confidence": 0.97})
    )
    decision = make_router()[0].classify_answer("pehle haldi")
    assert decision.provider == "jev" and decision.answers == {"answer_kind": "correct_order"}


@respx.mock
def test_route_asr_weights_via_jev_parses_noul() -> None:
    respx.post(JEV_URL).respond(
        200, json=jev_body(lang_mix={"answer": "kanglish", "confidence": 0.9}, keyterm_dense={"p": 0.2})
    )
    decision = make_router()[0].route_asr_weights("ondu chamacha")
    assert decision.provider == "jev"
    assert decision.answers == {"lang_mix": "kanglish", "keyterm_dense": False}
    assert decision.confidences["keyterm_dense"] == pytest.approx(0.8)


def test_router_context_manager_closes_owned_client() -> None:
    with JevRouter(jev_settings(jev_api_key="")) as router:
        assert router.route_tier("hi").provider == "static_rule"
        client = router.http
        assert not client.is_closed
    assert client.is_closed


@respx.mock
def test_text_only_mode_keeps_nova_for_the_recipe_not_routing() -> None:
    respx.post(JEV_URL).respond(500)
    runtime = FakeRuntime([tool_response(NOVA_ANSWERS)])
    decision = decide(make_router(jev_settings(nova_text_only=True), runtime=runtime)[0])
    assert decision.provider == "static_rule"
    assert runtime.converse_calls == []
