from __future__ import annotations

import json
from typing import Any

import pytest
from andaaz_common_helpers import (
    LITE,
    PRO,
    FakeRuntime,
    by_model,
    client_error,
    text_response,
    tool_response,
)
from botocore.exceptions import ClientError

from andaaz_common import (
    AstraDisabledError,
    BedrockClient,
    BudgetExceededError,
    CostLedger,
    JsonExtractionError,
    Settings,
    TokenLimitError,
)
from andaaz_common.bedrock import _extract_json_object

SCHEMA = {
    "type": "object",
    "properties": {"tier": {"type": "string"}},
    "required": ["tier"],
}
MESSAGES = [{"role": "user", "content": [{"text": "hi"}]}]


def make_client(
    script: list[Any] | None = None, *, settings: Settings | None = None, **kwargs: Any
) -> tuple[BedrockClient, FakeRuntime, CostLedger]:
    runtime = FakeRuntime(script)
    ledger = CostLedger(":memory:")
    sleeps: list[float] = []
    client = BedrockClient(
        settings or Settings(_env_file=None),
        ledger=ledger,
        runtime_client=runtime,
        sleep=sleeps.append,
        **kwargs,
    )
    client.sleeps = sleeps  # type: ignore[attr-defined]
    return client, runtime, ledger


# ───────────────────────────── Astra hard invariant ─────────────────────────────


@pytest.mark.parametrize("model", ["us.openai.gpt-6.3-astra", "ASTRA-x", "vendor.Astra.v2"])
def test_astra_is_blocked_before_any_client_call(model: str) -> None:
    client, runtime, ledger = make_client()
    with pytest.raises(AstraDisabledError):
        client.converse(messages=MESSAGES, model_id=model)
    with pytest.raises(AstraDisabledError):
        client.invoke_json(prompt="x", json_schema=SCHEMA, model_id=model)
    with pytest.raises(AstraDisabledError):
        client.assert_model_allowed(model)
    assert runtime.converse_calls == []
    assert ledger.summary()["calls"] == 0
    assert issubclass(AstraDisabledError, PermissionError)


def test_astra_blocked_for_default_model_selection_and_other_apis() -> None:
    cfg = Settings(_env_file=None, reasoning_model="us.openai.gpt-6.3-astra", model_pegasus="x-astra")
    client, runtime, _ = make_client(settings=cfg)
    with pytest.raises(AstraDisabledError):
        client.converse(messages=MESSAGES)
    with pytest.raises(AstraDisabledError):
        client.invoke_pegasus(body={})
    assert runtime.converse_calls == [] and runtime.invoke_calls == []


def test_astra_blocked_even_when_runtime_client_would_explode() -> None:
    client = BedrockClient(Settings(_env_file=None), ledger=CostLedger(":memory:"))
    with pytest.raises(AstraDisabledError):
        client.converse(messages=MESSAGES, model_id=Settings(_env_file=None).model_astra)


def test_astra_allowed_only_when_explicitly_enabled() -> None:
    cfg = Settings(_env_file=None, enable_astra=True)
    client, runtime, ledger = make_client([text_response("hi")], settings=cfg)
    response = client.converse(messages=MESSAGES, model_id=cfg.model_astra)
    assert response.text == "hi" and runtime.converse_calls[0]["modelId"] == cfg.model_astra
    assert ledger.astra_call_count() == 1


def test_fallback_target_is_also_checked_for_astra() -> None:
    cfg = Settings(_env_file=None, model_nova_lite="lite-astra")
    client, runtime, _ = make_client([client_error("AccessDeniedException")], settings=cfg)
    with pytest.raises(AstraDisabledError):
        client.converse(messages=MESSAGES, model_id=cfg.model_nova_pro)
    assert len(runtime.converse_calls) == 1


# ───────────────────────────── guards ─────────────────────────────


def test_input_token_guard_rejects_before_calling() -> None:
    cfg = Settings(_env_file=None, max_input_tokens=100)
    client, runtime, _ = make_client(settings=cfg)
    big = [{"role": "user", "content": [{"text": "x" * 400}]}]
    with pytest.raises(TokenLimitError):
        client.converse(messages=big)
    assert runtime.converse_calls == []
    client.converse(messages=[{"role": "user", "content": [{"text": "x" * 290}]}])
    assert len(runtime.converse_calls) == 1


def test_token_guard_counts_images_system_and_schema() -> None:
    cfg = Settings(_env_file=None, max_input_tokens=1500)
    client, runtime, _ = make_client(settings=cfg)
    image = client.converse_image_block(b"\xff\xd8")
    two_images = [{"role": "user", "content": [image, image]}]
    with pytest.raises(TokenLimitError):
        client.converse(messages=two_images)
    one_image = [{"role": "user", "content": [image, {"text": "x"}]}]
    client.converse(messages=one_image)
    with pytest.raises(TokenLimitError):
        client.converse(messages=one_image, system="y" * 1600)
    assert len(runtime.converse_calls) == 1


def test_capture_budget_blocks_calls_only_for_that_capture() -> None:
    cfg = Settings(_env_file=None, capture_budget_usd=1.0)
    client, runtime, ledger = make_client(settings=cfg)
    ledger.record_llm_call(purpose="p", model_id=PRO, capture_id="c1", cost_usd=1.5)
    with pytest.raises(BudgetExceededError):
        client.converse(messages=MESSAGES, capture_id="c1")
    assert runtime.converse_calls == []
    client.converse(messages=MESSAGES, capture_id="c2")
    client.converse(messages=MESSAGES)
    assert len(runtime.converse_calls) == 2


def test_session_budget_blocks_calls() -> None:
    cfg = Settings(_env_file=None, session_budget_usd=0.5)
    client, runtime, ledger = make_client(settings=cfg)
    ledger.record_llm_call(purpose="p", model_id=PRO, cost_usd=1.0)
    with pytest.raises(BudgetExceededError, match="session"):
        client.converse(messages=MESSAGES)
    assert runtime.converse_calls == []


def test_capture_budget_not_capped_by_lower_session_budget() -> None:
    cfg = Settings(_env_file=None, session_budget_usd=3.0, capture_budget_usd=8.0)
    client, runtime, ledger = make_client(settings=cfg)
    ledger.record_llm_call(purpose="p", model_id=PRO, capture_id="c1", cost_usd=4.5)
    client.converse(messages=MESSAGES, capture_id="c1")
    assert len(runtime.converse_calls) == 1


def test_dry_run_never_touches_the_runtime() -> None:
    client = BedrockClient(Settings(_env_file=None), dry_run=True)
    response = client.converse(messages=MESSAGES, json_schema=SCHEMA)
    assert response.stop_reason == "dry_run" and response.data is None
    assert client.invoke_pegasus(body={"a": 1}) == {}
    assert client.embed_text_marengo(text="x") == []
    assert client.start_marengo_async(video_s3_uri="s3://b/v.mp4", output_s3_uri="s3://b/o/") == "dry-run"
    assert client._runtime is None  # noqa: SLF001
    with pytest.raises(AstraDisabledError):
        client.converse(messages=MESSAGES, model_id="astra")


def test_runtime_never_passes_an_unknown_aws_profile(monkeypatch: pytest.MonkeyPatch) -> None:
    """EC2 has no 'bharat-builds' profile (that's a developer's laptop config). Passing it to
    boto3.Session anyway raises ProfileNotFound there, which every online call then swallowed as
    a silent fallback to the deterministic draft -- this only exercises the real property, since
    make_client()/FakeRuntime inject the client directly and never hit this code path."""
    import boto3

    calls: list[dict[str, Any]] = []

    class FakeSession:
        def __init__(self, profile_name: str | None = None, region_name: str | None = None) -> None:
            calls.append({"profile_name": profile_name, "region_name": region_name})

        @property
        def available_profiles(self) -> list[str]:
            return []  # no profiles configured, as on the EC2 box

        def client(self, name: str, config: Any = None) -> object:
            return object()

    monkeypatch.setattr(boto3, "Session", FakeSession)
    client = BedrockClient(Settings(_env_file=None, aws_profile="bharat-builds"))
    assert client.runtime is not None
    assert calls[-1] == {"profile_name": None, "region_name": client.settings.aws_region}


# ───────────────────────────── converse ─────────────────────────────


def test_converse_parses_response_and_records_ledger() -> None:
    client, runtime, ledger = make_client(
        [text_response("namaste", input_tokens=2000, output_tokens=500, reasoning="thinking...")]
    )
    response = client.converse(
        messages=MESSAGES, system="be brief", purpose="unit", capture_id="c1", max_tokens=256, temperature=0.3
    )
    assert response.text == "namaste"
    assert response.reasoning == "thinking..."
    assert response.model_id == PRO
    assert (response.input_tokens, response.output_tokens) == (2000, 500)
    assert response.stop_reason == "end_turn"
    assert response.cost_usd == pytest.approx(2000 * 1.25e-6 + 500 * 10e-6)
    call = runtime.converse_calls[0]
    assert call["modelId"] == PRO
    assert call["system"] == [{"text": "be brief"}]
    assert call["inferenceConfig"] == {"maxTokens": 256, "temperature": 0.3}
    assert "toolConfig" not in call and "outputConfig" not in call
    assert "additionalModelRequestFields" not in call
    summary = ledger.summary("c1")
    assert summary["calls"] == 1 and summary["cost_usd"] == pytest.approx(response.cost_usd)
    assert summary["by_purpose"]["unit"]["calls"] == 1


def test_converse_without_temperature_and_system_blocks() -> None:
    client, runtime, _ = make_client()
    client.converse(messages=MESSAGES, temperature=None, system=[{"text": "a"}, {"text": "b"}])
    call = runtime.converse_calls[0]
    assert call["inferenceConfig"] == {"maxTokens": 4096}
    assert call["system"] == [{"text": "a"}, {"text": "b"}]


@pytest.mark.parametrize(("effort", "has_temperature"), [("low", True), ("medium", True), ("high", False)])
def test_reasoning_effort_request_fields(effort: str, has_temperature: bool) -> None:
    client, runtime, _ = make_client()
    client.converse(messages=MESSAGES, reasoning_effort=effort, temperature=0.2)  # type: ignore[arg-type]
    call = runtime.converse_calls[0]
    assert call["additionalModelRequestFields"] == {
        "reasoningConfig": {"type": "enabled", "maxReasoningEffort": effort}
    }
    assert ("temperature" in call["inferenceConfig"]) is has_temperature
    assert "topP" not in call["inferenceConfig"]


def test_plain_tools_are_passed_through() -> None:
    tools = [{"toolSpec": {"name": "lookup", "description": "d", "inputSchema": {"json": {"type": "object"}}}}]
    client, runtime, _ = make_client([tool_response({"q": 1}, name="lookup")])
    response = client.converse(messages=MESSAGES, tools=tools, tool_choice={"auto": {}})
    assert runtime.converse_calls[0]["toolConfig"] == {"tools": tools, "toolChoice": {"auto": {}}}
    assert response.tool_uses[0]["name"] == "lookup" and response.tool_uses[0]["input"] == {"q": 1}
    assert response.data is None


# ───────────────────────────── structured output ─────────────────────────────


def test_json_schema_uses_forced_emit_tool_without_output_config() -> None:
    client, runtime, _ = make_client([tool_response({"tier": "nova_lite"})])
    response = client.converse(messages=MESSAGES, json_schema=SCHEMA)
    assert response.data == {"tier": "nova_lite"}
    call = runtime.converse_calls[0]
    assert "outputConfig" not in call
    assert call["toolConfig"]["toolChoice"] == {"tool": {"name": "emit"}}
    spec = call["toolConfig"]["tools"][0]["toolSpec"]
    assert spec["name"] == "emit" and spec["inputSchema"] == {"json": SCHEMA}


def test_custom_schema_name_and_user_tools_merge_with_forced_choice() -> None:
    other = {"toolSpec": {"name": "other", "description": "d", "inputSchema": {"json": {"type": "object"}}}}
    client, runtime, _ = make_client([tool_response({"tier": "a"}, name="answer")])
    response = client.converse(
        messages=MESSAGES, json_schema=SCHEMA, schema_name="answer", tools=[other], tool_choice={"any": {}}
    )
    call = runtime.converse_calls[0]
    assert [t["toolSpec"]["name"] for t in call["toolConfig"]["tools"]] == ["other", "answer"]
    assert call["toolConfig"]["toolChoice"] == {"tool": {"name": "answer"}}
    assert response.data == {"tier": "a"}


def test_json_schema_with_reasoning_prefers_native_output_config_never_with_tool_config() -> None:
    client, runtime, _ = make_client([text_response('{"tier": "nova_pro_low"}')])
    response = client.converse(messages=MESSAGES, json_schema=SCHEMA, reasoning_effort="medium")
    assert response.data == {"tier": "nova_pro_low"}
    call = runtime.converse_calls[0]
    assert "toolConfig" not in call
    assert call["outputConfig"] == {
        "textFormat": {
            "type": "json_schema",
            "structure": {"jsonSchema": {"name": "emit", "schema": json.dumps(SCHEMA)}},
        }
    }
    assert call["additionalModelRequestFields"]["reasoningConfig"]["maxReasoningEffort"] == "medium"


def test_output_config_validation_error_falls_back_to_auto_tool() -> None:
    client, runtime, ledger = make_client(
        [client_error("ValidationException", "outputConfig is not supported"), tool_response({"tier": "x"})]
    )
    response = client.converse(messages=MESSAGES, json_schema=SCHEMA, reasoning_effort="low")
    assert response.data == {"tier": "x"}
    first, second = runtime.converse_calls
    assert "outputConfig" in first and "toolConfig" not in first
    assert "outputConfig" not in second
    assert second["toolConfig"]["toolChoice"] == {"auto": {}}
    assert any("`emit` tool" in block["text"] for block in second["system"])
    assert ledger.summary()["failed_calls"] == 1


def test_high_reasoning_skips_native_output_config() -> None:
    client, runtime, _ = make_client([tool_response({"tier": "h"})])
    response = client.converse(messages=MESSAGES, json_schema=SCHEMA, reasoning_effort="high")
    call = runtime.converse_calls[0]
    assert response.data == {"tier": "h"}
    assert "outputConfig" not in call and call["toolConfig"]["toolChoice"] == {"auto": {}}
    assert "temperature" not in call["inferenceConfig"]


def test_json_in_text_extraction_is_the_last_resort() -> None:
    client, runtime, _ = make_client(
        [
            client_error("ValidationException", "bad toolChoice"),
            text_response('Sure! ```json\n{"tier": "fenced"}\n```'),
        ]
    )
    response = client.converse(messages=MESSAGES, json_schema=SCHEMA, reasoning_effort="high")
    assert response.data == {"tier": "fenced"}
    last = runtime.converse_calls[-1]
    assert "toolConfig" not in last and "outputConfig" not in last
    assert "JSON Schema" in last["system"][-1]["text"]


def test_json_extraction_failure_raises_after_all_modes() -> None:
    client, runtime, _ = make_client([text_response("no json here")] * 3)
    with pytest.raises(JsonExtractionError):
        client.converse(messages=MESSAGES, json_schema=SCHEMA)
    assert len(runtime.converse_calls) == 3
    kinds = ["toolConfig" in c for c in runtime.converse_calls], ["outputConfig" in c for c in runtime.converse_calls]
    assert kinds == ([True, False, False], [False, True, False])


def test_validation_error_in_every_mode_is_raised() -> None:
    cfg = Settings(_env_file=None, nova_pro_fallback_to_lite=False)
    client, _, _ = make_client([client_error("ValidationException", "nope")] * 3, settings=cfg)
    with pytest.raises(ClientError):
        client.converse(messages=MESSAGES, json_schema=SCHEMA)


def test_invoke_json_builds_single_turn_message_with_media_first() -> None:
    client, runtime, _ = make_client([tool_response({"tier": "v"})])
    video = client.converse_video_block(s3_uri="s3://bkt/v.mp4", bucket_owner="123456789012")
    response = client.invoke_json(
        prompt="describe", json_schema=SCHEMA, system="sys", content_blocks=[video],
        purpose="w", capture_id="c9", reasoning_effort=None, max_tokens=128,
    )  # fmt: skip
    call = runtime.converse_calls[0]
    assert call["messages"] == [{"role": "user", "content": [video, {"text": "describe"}]}]
    assert call["inferenceConfig"]["maxTokens"] == 128
    assert response.data == {"tier": "v"}


def test_extract_json_object_variants() -> None:
    assert _extract_json_object('{"a": 1}') == {"a": 1}
    assert _extract_json_object('prefix {"a": {"b": 2}} suffix') == {"a": {"b": 2}}
    assert _extract_json_object("```\n{\"a\": 3}\n```") == {"a": 3}
    assert _extract_json_object("[1, 2]") is None
    assert _extract_json_object("") is None
    assert _extract_json_object("{broken") is None


# ───────────────────────────── retries & fallback ─────────────────────────────


@pytest.mark.parametrize("code", ["ThrottlingException", "ServiceUnavailableException", "ModelTimeoutException"])
def test_retryable_errors_back_off_exponentially(code: str) -> None:
    client, runtime, ledger = make_client([client_error(code), client_error(code), text_response("done")])
    response = client.converse(messages=MESSAGES)
    assert response.text == "done" and len(runtime.converse_calls) == 3
    sleeps = client.sleeps  # type: ignore[attr-defined]
    assert len(sleeps) == 2
    assert 0.25 <= sleeps[0] <= 0.5 and 0.5 <= sleeps[1] <= 1.0
    assert ledger.summary()["calls"] == 1


def test_retries_are_bounded_and_failure_is_recorded() -> None:
    client, runtime, ledger = make_client([client_error("ThrottlingException")] * 10)
    with pytest.raises(ClientError):
        client.converse(messages=MESSAGES, purpose="busy", capture_id="c1")
    assert len(runtime.converse_calls) == client.max_retries + 1
    summary = ledger.summary("c1")
    assert summary["calls"] == 1 and summary["failed_calls"] == 1


def test_non_retryable_errors_are_not_retried() -> None:
    cfg = Settings(_env_file=None)
    client, runtime, _ = make_client([client_error("InternalFailure")], settings=cfg)
    with pytest.raises(ClientError):
        client.converse(messages=MESSAGES, model_id=LITE)
    assert len(runtime.converse_calls) == 1 and client.sleeps == []  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    "code", ["AccessDeniedException", "ResourceNotFoundException", "ModelNotReadyException", "ValidationException"]
)
def test_nova_pro_falls_back_to_lite(code: str) -> None:
    message = "The provided model identifier is invalid." if code == "ValidationException" else "no access"
    client, runtime, ledger = make_client(
        [by_model({PRO: client_error(code, message), LITE: text_response("from lite")})] * 4
    )
    response = client.converse(messages=MESSAGES, purpose="reason", capture_id="c1")
    assert response.text == "from lite" and response.model_id == LITE
    assert [c["modelId"] for c in runtime.converse_calls] == [PRO, LITE]
    summary = ledger.summary("c1")
    assert summary["calls"] == 2 and summary["failed_calls"] == 1
    assert set(summary["by_model"]) == {PRO, LITE}


def test_fallback_restarts_json_strategy_on_lite() -> None:
    client, runtime, _ = make_client(
        [by_model({PRO: client_error("AccessDeniedException"), LITE: tool_response({"tier": "lite"})})] * 2
    )
    response = client.converse(messages=MESSAGES, json_schema=SCHEMA)
    assert response.data == {"tier": "lite"} and response.model_id == LITE
    assert runtime.converse_calls[1]["toolConfig"]["toolChoice"] == {"tool": {"name": "emit"}}


def test_validation_exception_unrelated_to_model_tries_other_json_modes_first() -> None:
    client, runtime, _ = make_client(
        [client_error("ValidationException", "toolChoice not supported"), text_response('{"tier": "t"}')]
    )
    response = client.converse(messages=MESSAGES, json_schema=SCHEMA)
    assert response.model_id == PRO and response.data == {"tier": "t"}
    assert [c["modelId"] for c in runtime.converse_calls] == [PRO, PRO]
    assert "outputConfig" in runtime.converse_calls[1]


def test_fallback_can_be_disabled() -> None:
    cfg = Settings(_env_file=None, nova_pro_fallback_to_lite=False)
    client, runtime, _ = make_client([client_error("AccessDeniedException")], settings=cfg)
    with pytest.raises(ClientError):
        client.converse(messages=MESSAGES)
    assert len(runtime.converse_calls) == 1


def test_lite_failure_does_not_fall_back_again() -> None:
    client, runtime, _ = make_client([client_error("AccessDeniedException")])
    with pytest.raises(ClientError):
        client.converse(messages=MESSAGES, model_id=LITE)
    assert [c["modelId"] for c in runtime.converse_calls] == [LITE]


def test_fallback_failure_surfaces_lite_error() -> None:
    client, runtime, _ = make_client(
        [by_model({PRO: client_error("AccessDeniedException"), LITE: client_error("AccessDeniedException", "lite denied")})]
        * 2
    )
    with pytest.raises(ClientError, match="lite denied"):
        client.converse(messages=MESSAGES)
    assert len(runtime.converse_calls) == 2


# ───────────────────────────── other Bedrock APIs & blocks ─────────────────────────────


def test_invoke_pegasus_records_media_cost() -> None:
    client, runtime, ledger = make_client()
    runtime.invoke_body = {"message": "segments", "finishReason": "stop"}
    body = {"inputPrompt": "segment", "mediaSource": {"s3Location": {"uri": "s3://b/v.mp4"}}}
    result = client.invoke_pegasus(body=body, purpose="w1", capture_id="c1", media_seconds=600)
    assert result == {"message": "segments", "finishReason": "stop"}
    call = runtime.invoke_calls[0]
    assert call["modelId"] == "us.twelvelabs.pegasus-1-5-v1:0"
    assert json.loads(call["body"]) == body
    assert ledger.capture_cost("c1") == pytest.approx(0.30)


def test_invoke_pegasus_failure_is_recorded() -> None:
    client, runtime, ledger = make_client([client_error("AccessDeniedException", operation="InvokeModel")])
    with pytest.raises(ClientError):
        client.invoke_pegasus(body={}, capture_id="c1")
    assert len(runtime.invoke_calls) == 1
    assert ledger.summary("c1")["failed_calls"] == 1


def test_start_marengo_async_request_shape() -> None:
    client, runtime, ledger = make_client()
    arn = client.start_marengo_async(
        video_s3_uri="s3://bkt/v.mp4", output_s3_uri="s3://bkt/out/", bucket_owner="123456789012",
        capture_id="c1", media_seconds=300,
    )  # fmt: skip
    assert arn == runtime.invocation_arn
    call = runtime.async_calls[0]
    assert call["modelId"] == "us.twelvelabs.marengo-embed-3-0-v1:0"
    assert call["modelInput"]["video"]["mediaSource"]["s3Location"] == {
        "uri": "s3://bkt/v.mp4",
        "bucketOwner": "123456789012",
    }
    assert call["outputDataConfig"] == {"s3OutputDataConfig": {"s3Uri": "s3://bkt/out/"}}
    assert ledger.capture_cost("c1") == pytest.approx(0.20)


def test_embed_text_marengo_parses_embedding() -> None:
    client, runtime, _ = make_client()
    runtime.invoke_body = {"data": [{"embedding": [0.1, 0.2, 0.3]}]}
    assert client.embed_text_marengo(text="chai") == [0.1, 0.2, 0.3]
    assert json.loads(runtime.invoke_calls[0]["body"]) == {"inputType": "text", "text": {"inputText": "chai"}}
    runtime.invoke_body = {"nothing": True}
    with pytest.raises(ValueError):
        client.embed_text_marengo(text="chai")


def test_content_block_builders() -> None:
    assert BedrockClient.converse_image_block(b"abc") == {"image": {"format": "jpeg", "source": {"bytes": b"abc"}}}
    assert BedrockClient.converse_image_block(b"abc", "jpg")["image"]["format"] == "jpeg"
    assert BedrockClient.converse_image_block(b"abc", "png")["image"]["format"] == "png"
    assert BedrockClient.converse_video_block(video_bytes=b"v", fmt="mov") == {
        "video": {"format": "mov", "source": {"bytes": b"v"}}
    }
    assert BedrockClient.converse_video_block(s3_uri="s3://b/v.mp4") == {
        "video": {"format": "mp4", "source": {"s3Location": {"uri": "s3://b/v.mp4"}}}
    }
    with pytest.raises(ValueError):
        BedrockClient.converse_video_block()
    with pytest.raises(ValueError):
        BedrockClient.converse_video_block(s3_uri="s3://b/v.mp4", video_bytes=b"v")


# ───────────────────────────── Nova request quirks seen live (20 Dec 2026, ap-southeast-2) ─────────────────────────────


@pytest.mark.parametrize("model", ["apac.amazon.nova-pro-v1:0", "apac.amazon.nova-lite-v1:0", "amazon.nova-micro-v1:0"])
def test_nova_v1_never_gets_reasoning_config(model: str) -> None:
    # Live: "Malformed input request: the provided reasoning config value is invalid".
    client, runtime, _ = make_client([tool_response({"tier": "x"})])
    response = client.converse(messages=MESSAGES, model_id=model, json_schema=SCHEMA, reasoning_effort="medium")
    call = runtime.converse_calls[0]
    assert response.data == {"tier": "x"}
    assert "additionalModelRequestFields" not in call
    assert call["toolConfig"]["toolChoice"] == {"tool": {"name": "emit"}}, "no reasoning: the forced tool works"


def test_nova_2_still_gets_reasoning_config() -> None:
    client, runtime, _ = make_client()
    client.converse(messages=MESSAGES, model_id="global.amazon.nova-2-lite-v1:0", reasoning_effort="low")
    assert runtime.converse_calls[0]["additionalModelRequestFields"]["reasoningConfig"]["maxReasoningEffort"] == "low"


def test_high_reasoning_leaves_max_tokens_unset() -> None:
    # Live: "`maxTokens` must be unset when reasoningConfig type is 'enabled' and maxReasoningEffort is 'high'".
    client, runtime, _ = make_client()
    client.converse(messages=MESSAGES, reasoning_effort="high", max_tokens=512)
    assert "maxTokens" not in runtime.converse_calls[0]["inferenceConfig"]
    client.converse(messages=MESSAGES, reasoning_effort="medium", max_tokens=512)
    assert runtime.converse_calls[1]["inferenceConfig"]["maxTokens"] == 512


def test_a_model_that_refuses_output_config_is_not_asked_again() -> None:
    # Live: "This model doesn't support the outputConfig field. Remove outputConfig and try again."
    refused = client_error("ValidationException", "This model doesn't support the outputConfig field.")
    client, runtime, ledger = make_client(
        [refused, tool_response({"tier": "a"}), tool_response({"tier": "b"})]
    )
    assert client.converse(messages=MESSAGES, json_schema=SCHEMA, reasoning_effort="low").data == {"tier": "a"}
    assert client.converse(messages=MESSAGES, json_schema=SCHEMA, reasoning_effort="low").data == {"tier": "b"}
    assert ["outputConfig" in c for c in runtime.converse_calls] == [True, False, False]
    assert ledger.summary()["failed_calls"] == 1
