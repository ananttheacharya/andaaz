"""Thin, guarded Bedrock client: Nova 2 Converse, TwelveLabs witnesses and embeddings.

Guardrails applied before any network call (in this order):

1. ``assert_model_allowed`` -- GPT-6.3 Astra is on hold, so any ``astra`` model id raises
   :class:`AstraDisabledError` unless ``ANDAAZ_ENABLE_ASTRA=true``.
2. Input-token guard (``max_input_tokens``) -- a conservative character-based estimate.
3. Capture / session budget checks against the :class:`~andaaz_common.ledger.CostLedger`.

Every request that reaches AWS is recorded in the ledger, successful or not.
"""

from __future__ import annotations

import json
import random
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from botocore.exceptions import BotoCoreError, ClientError, ConnectTimeoutError, ReadTimeoutError
from pydantic import BaseModel, Field

from .config import Settings, get_settings
from .ledger import CostLedger

ReasoningEffort = Literal["low", "medium", "high"]
_JsonMode = Literal["tool", "tool_auto", "text"]

RETRYABLE_CODES = frozenset({"ThrottlingException", "ServiceUnavailableException", "ModelTimeoutException"})
FALLBACK_CODES = frozenset(
    {"AccessDeniedException", "ResourceNotFoundException", "ModelNotReadyException", "ValidationException"}
)
_MODEL_UNAVAILABLE_CODES = FALLBACK_CODES - {"ValidationException"}
_MODEL_UNAVAILABLE_HINTS = (
    "model identifier",
    "model id",
    "on-demand throughput",
    "not accessible",
    "access to the model",
    "have access",
    "not available",
    "does not exist",
    "doesn't exist",
    "not found",
)

CHARS_PER_TOKEN = 3  # conservative: Devanagari / Hinglish tokenize worse than English
IMAGE_TOKENS = 1_000
VIDEO_TOKENS = 20_000
DOCUMENT_TOKENS = 2_000


class AstraDisabledError(PermissionError):
    """An ``astra`` model was requested while ``ANDAAZ_ENABLE_ASTRA`` is false."""


class TokenLimitError(ValueError):
    """The estimated input exceeds ``max_input_tokens``."""


class JsonExtractionError(ValueError):
    """The model answered, but no JSON object matching the request could be extracted."""


class BedrockResponse(BaseModel):
    text: str
    reasoning: str | None = None
    data: dict[str, Any] | None = None
    tool_uses: list[dict[str, Any]] = Field(default_factory=list)
    model_id: str
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0
    cost_usd: float = 0.0
    stop_reason: str = ""


@dataclass(frozen=True)
class _ConverseRequest:
    messages: list[dict[str, Any]]
    system: str | list[dict[str, Any]] | None
    purpose: str
    capture_id: str | None
    max_tokens: int
    temperature: float | None
    reasoning_effort: ReasoningEffort | None
    tools: list[dict[str, Any]] | None
    tool_choice: dict[str, Any] | None
    json_schema: dict[str, Any] | None
    schema_name: str


def _supports_reasoning_config(model: str) -> bool:
    """Only Nova 2 models accept ``additionalModelRequestFields.reasoningConfig``. Nova Pro v1
    (e.g. ``apac.amazon.nova-pro-v1:0``, confirmed live 2026-12-20) rejects it outright with
    "reasoning config value is invalid", so a reasoning_effort meant for a Nova 2 model must not
    be sent when the caller falls back to, or is explicitly given, a non-Nova-2 model id."""
    return "nova-2" in model.lower()


def _error_code(err: BaseException) -> str:
    response = getattr(err, "response", None) or {}
    return str(response.get("Error", {}).get("Code", ""))


def _describe(err: BaseException) -> str:
    if isinstance(err, ClientError):
        message = err.response.get("Error", {}).get("Message", "")
        return f"{_error_code(err)}: {message}".strip(": ")[:500]
    return f"{type(err).__name__}: {err}"[:500]


def _extract_json_object(text: str) -> dict[str, Any] | None:
    """Best-effort: parse a JSON object from model text (plain, fenced, or embedded in prose)."""
    candidate = text.strip()
    if not candidate:
        return None
    fenced = re.search(r"```(?:json)?\s*(.*?)```", candidate, flags=re.DOTALL | re.IGNORECASE)
    for attempt in (candidate, fenced.group(1).strip() if fenced else ""):
        if not attempt:
            continue
        try:
            parsed = json.loads(attempt)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            return parsed
    decoder = json.JSONDecoder()
    for match in re.finditer(r"\{", candidate):
        try:
            parsed, _ = decoder.raw_decode(candidate[match.start() :])
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            return parsed
    return None


class BedrockClient:
    max_retries = 4
    backoff_base_s = 0.5
    backoff_max_s = 8.0

    def __init__(
        self,
        settings: Settings | None = None,
        ledger: CostLedger | None = None,
        runtime_client: Any = None,
        dry_run: bool = False,
        *,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.settings = settings or get_settings()
        if ledger is None:
            ledger = CostLedger(None if dry_run else self.settings.ledger_path)
        self.ledger = ledger
        self.dry_run = dry_run
        self._runtime = runtime_client
        self._sleep = sleep

    # ───────────────────────────── plumbing ─────────────────────────────

    @property
    def runtime(self) -> Any:
        """The ``bedrock-runtime`` boto3 client, created lazily with the configured profile."""
        if self._runtime is None:
            import boto3
            from botocore.config import Config

            profile = self.settings.aws_profile
            known = boto3.Session().available_profiles
            session = boto3.Session(
                profile_name=profile if profile in known else None, region_name=self.settings.aws_region
            )
            self._runtime = session.client(
                "bedrock-runtime",
                config=Config(retries={"max_attempts": 1}, read_timeout=300, connect_timeout=10),
            )
        return self._runtime

    def assert_model_allowed(self, model_id: str) -> None:
        if "astra" in model_id.lower() and not self.settings.enable_astra:
            raise AstraDisabledError(
                f"model {model_id!r} is disabled: GPT-6.3 Astra is on hold (ANDAAZ_ENABLE_ASTRA=false)"
            )

    def _check_budgets(self, capture_id: str | None) -> None:
        if capture_id is not None:
            self.ledger.check_budget(capture_id, self.settings.capture_budget_usd)
        else:
            self.ledger.check_session_budget(self.settings.session_budget_usd)

    def _guard_input(self, *parts: Any) -> None:
        estimated = sum(_estimate_tokens(part) for part in parts)
        if estimated > self.settings.max_input_tokens:
            raise TokenLimitError(
                f"estimated {estimated} input tokens exceeds max_input_tokens="
                f"{self.settings.max_input_tokens}"
            )

    def _with_retries(self, operation: Callable[[], Any]) -> Any:
        attempt = 0
        while True:
            try:
                return operation()
            except (ClientError, ReadTimeoutError, ConnectTimeoutError, BotoCoreError) as err:
                retryable = (
                    _error_code(err) in RETRYABLE_CODES
                    if isinstance(err, ClientError)
                    else isinstance(err, ReadTimeoutError | ConnectTimeoutError)
                )
                if not retryable or attempt >= self.max_retries:
                    raise
                delay = min(self.backoff_max_s, self.backoff_base_s * 2**attempt)
                self._sleep(delay * (0.5 + random.random() / 2))
                attempt += 1

    def _record(
        self,
        *,
        purpose: str,
        model_id: str,
        capture_id: str | None,
        started: float,
        input_tokens: int = 0,
        output_tokens: int = 0,
        media_seconds: float = 0.0,
        error: BaseException | None = None,
    ) -> tuple[float, int]:
        latency_ms = int((time.perf_counter() - started) * 1000)
        cost = self.ledger.record_llm_call(
            purpose=purpose,
            model_id=model_id,
            capture_id=capture_id,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            media_seconds=media_seconds,
            latency_ms=latency_ms,
            ok=error is None,
            error=None if error is None else _describe(error),
        )
        return cost, latency_ms

    # ───────────────────────────── Converse ─────────────────────────────

    def converse(
        self,
        *,
        messages: list[dict[str, Any]],
        model_id: str | None = None,
        system: str | list[dict[str, Any]] | None = None,
        purpose: str = "converse",
        capture_id: str | None = None,
        max_tokens: int = 4096,
        temperature: float | None = 0.1,
        reasoning_effort: ReasoningEffort | None = None,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: dict[str, Any] | None = None,
        json_schema: dict[str, Any] | None = None,
        schema_name: str = "emit",
    ) -> BedrockResponse:
        """Call the Converse API.

        With ``json_schema`` the structured result is returned in ``BedrockResponse.data``. The
        strategy is chosen so incompatible request fields are never sent together (native
        ``outputConfig`` JSON schema is never used: every model confirmed working in this account
        rejects it):

        * default: a single forced tool named ``schema_name`` (``toolConfig`` only);
        * reasoning enabled (forced tools are unsupported): an auto-choice ``emit`` tool, then
          JSON-in-text extraction.
        * ``reasoning_effort`` is only sent as ``additionalModelRequestFields.reasoningConfig`` when
          ``model_id`` is a Nova 2 model; other models (e.g. Nova Pro v1) reject it outright, so it
          is silently dropped for them rather than sent and retried.

        A ``ValidationException`` moves on to the next strategy. If ``model_id`` is Nova 2 Pro and
        is not usable, the request is retried once on Nova 2 Lite when
        ``nova_pro_fallback_to_lite`` is enabled.
        """
        model = model_id or self.settings.reasoning_model
        self.assert_model_allowed(model)
        request = _ConverseRequest(
            messages=messages,
            system=system,
            purpose=purpose,
            capture_id=capture_id,
            max_tokens=max_tokens,
            temperature=temperature,
            reasoning_effort=reasoning_effort,
            tools=tools,
            tool_choice=tool_choice,
            json_schema=json_schema,
            schema_name=schema_name,
        )
        self._guard_input(messages, system, tools, json_schema)
        self._check_budgets(capture_id)
        if self.dry_run:
            return BedrockResponse(text="", model_id=model, stop_reason="dry_run")
        try:
            return self._converse_on(model, request)
        except ClientError as err:
            if not self._should_fallback(model, err):
                raise
            lite = self.settings.model_nova_lite
            self.assert_model_allowed(lite)
            self._check_budgets(capture_id)
            return self._converse_on(lite, request)

    def _should_fallback(self, model: str, err: ClientError) -> bool:
        return (
            self.settings.nova_pro_fallback_to_lite
            and model == self.settings.model_nova_pro
            and model != self.settings.model_nova_lite
            and _error_code(err) in FALLBACK_CODES
        )

    @staticmethod
    def _is_model_unavailable(err: ClientError) -> bool:
        code = _error_code(err)
        if code in _MODEL_UNAVAILABLE_CODES:
            return True
        message = str(err.response.get("Error", {}).get("Message", "")).lower()
        return code == "ValidationException" and any(h in message for h in _MODEL_UNAVAILABLE_HINTS)

    @staticmethod
    def _json_modes(model: str, request: _ConverseRequest) -> list[_JsonMode]:
        # outputConfig (native JSON-schema structured output) is never tried: both models
        # confirmed working in this account reject it outright (ValidationException), so trying
        # it first would waste a call on every reasoning-effort request.
        effort = request.reasoning_effort if _supports_reasoning_config(model) else None
        if request.tools:
            return ["tool_auto"] if effort else ["tool"]
        if effort is None:
            return ["tool", "text"]
        return ["tool_auto", "text"]

    def _converse_on(self, model: str, request: _ConverseRequest) -> BedrockResponse:
        if request.json_schema is None:
            return self._converse_once(model, request, None)
        modes = self._json_modes(model, request)
        for index, mode in enumerate(modes):
            last = index == len(modes) - 1
            try:
                response = self._converse_once(model, request, mode)
            except ClientError as err:
                if (
                    not last
                    and _error_code(err) == "ValidationException"
                    and not self._is_model_unavailable(err)
                ):
                    continue
                raise
            data = self._extract_data(response, request.schema_name)
            if data is not None:
                response.data = data
                return response
            if last:
                raise JsonExtractionError(
                    f"{model} returned no JSON matching {request.schema_name!r}: {response.text[:200]!r}"
                )
        raise AssertionError("unreachable")  # pragma: no cover

    @staticmethod
    def _extract_data(response: BedrockResponse, schema_name: str) -> dict[str, Any] | None:
        for tool_use in response.tool_uses:
            if tool_use.get("name") != schema_name:
                continue
            payload = tool_use.get("input")
            if isinstance(payload, dict):
                return payload
            if isinstance(payload, str):
                return _extract_json_object(payload)
        return _extract_json_object(response.text)

    def _build_kwargs(
        self, model: str, request: _ConverseRequest, mode: _JsonMode | None
    ) -> dict[str, Any]:
        effort = request.reasoning_effort if _supports_reasoning_config(model) else None
        inference: dict[str, Any] = {}
        # Nova 2 rejects maxTokens alongside reasoningConfig at maxReasoningEffort "high"
        # ("maxTokens must be unset when reasoningConfig is enabled with maxReasoningEffort high").
        if effort != "high":
            inference["maxTokens"] = request.max_tokens
        if request.temperature is not None and effort != "high":
            inference["temperature"] = request.temperature
        kwargs: dict[str, Any] = {
            "modelId": model,
            "messages": request.messages,
            "inferenceConfig": inference,
        }
        system = _system_blocks(request.system)
        if effort:
            kwargs["additionalModelRequestFields"] = {
                "reasoningConfig": {"type": "enabled", "maxReasoningEffort": effort}
            }

        schema = request.json_schema
        name = request.schema_name
        if mode is None:
            if request.tools:
                tool_config: dict[str, Any] = {"tools": request.tools}
                if request.tool_choice:
                    tool_config["toolChoice"] = request.tool_choice
                kwargs["toolConfig"] = tool_config
        elif mode in ("tool", "tool_auto"):
            emit_tool = {
                "toolSpec": {
                    "name": name,
                    "description": "Return the final structured result.",
                    "inputSchema": {"json": schema},
                }
            }
            choice: dict[str, Any] = (
                {"tool": {"name": name}} if mode == "tool" else {"auto": {}}
            )
            kwargs["toolConfig"] = {"tools": [*(request.tools or []), emit_tool], "toolChoice": choice}
            if mode == "tool_auto":
                system.append({"text": f"Return your final answer by calling the `{name}` tool."})
        else:  # text
            system.append(
                {
                    "text": "Respond with ONLY a single JSON object that conforms to this JSON "
                    f"Schema, with no prose or code fences:\n{json.dumps(schema)}"
                }
            )
        if system:
            kwargs["system"] = system
        return kwargs

    def _converse_once(
        self, model: str, request: _ConverseRequest, mode: _JsonMode | None
    ) -> BedrockResponse:
        kwargs = self._build_kwargs(model, request, mode)
        started = time.perf_counter()
        try:
            raw = self._with_retries(lambda: self.runtime.converse(**kwargs))
        except Exception as err:
            self._record(
                purpose=request.purpose,
                model_id=model,
                capture_id=request.capture_id,
                started=started,
                error=err,
            )
            raise
        response = _parse_converse(raw, model)
        cost, latency_ms = self._record(
            purpose=request.purpose,
            model_id=model,
            capture_id=request.capture_id,
            started=started,
            input_tokens=response.input_tokens,
            output_tokens=response.output_tokens,
        )
        response.cost_usd = cost
        response.latency_ms = latency_ms
        return response

    def invoke_json(
        self,
        *,
        prompt: str,
        json_schema: dict[str, Any],
        schema_name: str = "emit",
        model_id: str | None = None,
        system: str | None = None,
        content_blocks: list[dict[str, Any]] | None = None,
        purpose: str = "invoke_json",
        capture_id: str | None = None,
        reasoning_effort: ReasoningEffort | None = None,
        max_tokens: int = 4096,
    ) -> BedrockResponse:
        """Single-turn structured-output call; ``content_blocks`` (images/video) precede the prompt."""
        messages = [{"role": "user", "content": [*(content_blocks or []), {"text": prompt}]}]
        return self.converse(
            messages=messages,
            model_id=model_id,
            system=system,
            purpose=purpose,
            capture_id=capture_id,
            max_tokens=max_tokens,
            reasoning_effort=reasoning_effort,
            json_schema=json_schema,
            schema_name=schema_name,
        )

    # ───────────────────────────── InvokeModel witnesses ─────────────────────────────

    def _invoke_model(
        self,
        *,
        model: str,
        body: dict[str, Any],
        purpose: str,
        capture_id: str | None,
        media_seconds: float = 0.0,
        input_tokens: int = 0,
    ) -> dict[str, Any]:
        self.assert_model_allowed(model)
        self._check_budgets(capture_id)
        if self.dry_run:
            return {}
        payload = json.dumps(body)
        started = time.perf_counter()
        try:
            raw = self._with_retries(
                lambda: self.runtime.invoke_model(
                    modelId=model, body=payload, contentType="application/json", accept="application/json"
                )
            )
            stream = raw["body"]
            content = stream.read() if hasattr(stream, "read") else stream
            result = json.loads(content)
        except Exception as err:
            self._record(
                purpose=purpose, model_id=model, capture_id=capture_id, started=started, error=err
            )
            raise
        self._record(
            purpose=purpose,
            model_id=model,
            capture_id=capture_id,
            started=started,
            input_tokens=input_tokens,
            media_seconds=media_seconds,
        )
        return result if isinstance(result, dict) else {"result": result}

    def invoke_pegasus(
        self,
        *,
        body: dict[str, Any],
        purpose: str = "pegasus",
        capture_id: str | None = None,
        media_seconds: float = 0.0,
    ) -> dict[str, Any]:
        """Run TwelveLabs Pegasus with a caller-built request ``body``; returns the parsed reply."""
        return self._invoke_model(
            model=self.settings.model_pegasus,
            body=body,
            purpose=purpose,
            capture_id=capture_id,
            media_seconds=media_seconds,
        )

    def start_marengo_async(
        self,
        *,
        video_s3_uri: str,
        output_s3_uri: str,
        bucket_owner: str | None = None,
        capture_id: str | None = None,
        media_seconds: float = 0.0,
    ) -> str:
        """Start an async Marengo video embedding job; returns the invocation ARN."""
        model = self.settings.model_marengo
        self.assert_model_allowed(model)
        self._check_budgets(capture_id)
        if self.dry_run:
            return "dry-run"
        location: dict[str, Any] = {"uri": video_s3_uri}
        owner = bucket_owner or self.settings.bucket_owner
        if owner:
            location["bucketOwner"] = owner
        model_input = {
            "inputType": "video",
            "video": {"mediaSource": {"s3Location": location}},
        }
        started = time.perf_counter()
        try:
            raw = self._with_retries(
                lambda: self.runtime.start_async_invoke(
                    modelId=model,
                    modelInput=model_input,
                    outputDataConfig={"s3OutputDataConfig": {"s3Uri": output_s3_uri}},
                )
            )
            arn = str(raw["invocationArn"])
        except Exception as err:
            self._record(
                purpose="marengo_async", model_id=model, capture_id=capture_id, started=started, error=err
            )
            raise
        self._record(
            purpose="marengo_async",
            model_id=model,
            capture_id=capture_id,
            started=started,
            media_seconds=media_seconds,
        )
        return arn

    def embed_text_marengo(self, *, text: str, capture_id: str | None = None) -> list[float]:
        """Embed ``text`` into the Marengo joint video-text space."""
        result = self._invoke_model(
            model=self.settings.model_marengo,
            body={"inputType": "text", "text": {"inputText": text}},
            purpose="marengo_embed_text",
            capture_id=capture_id,
            input_tokens=len(text) // CHARS_PER_TOKEN,
        )
        if self.dry_run:
            return []
        data = result.get("data")
        embedding = data[0].get("embedding") if isinstance(data, list) and data else result.get("embedding")
        if not isinstance(embedding, list):
            raise ValueError("Marengo response contained no embedding")
        return [float(x) for x in embedding]

    # ───────────────────────────── content blocks ─────────────────────────────

    @staticmethod
    def converse_video_block(
        s3_uri: str | None = None,
        video_bytes: bytes | None = None,
        fmt: str = "mp4",
        bucket_owner: str | None = None,
    ) -> dict[str, Any]:
        if (s3_uri is None) == (video_bytes is None):
            raise ValueError("provide exactly one of s3_uri or video_bytes")
        if s3_uri is not None:
            location: dict[str, Any] = {"uri": s3_uri}
            if bucket_owner:
                location["bucketOwner"] = bucket_owner
            source: dict[str, Any] = {"s3Location": location}
        else:
            source = {"bytes": video_bytes}
        return {"video": {"format": fmt, "source": source}}

    @staticmethod
    def converse_image_block(image_bytes: bytes, fmt: str = "jpeg") -> dict[str, Any]:
        return {"image": {"format": "jpeg" if fmt == "jpg" else fmt, "source": {"bytes": image_bytes}}}


def _system_blocks(system: str | list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    if system is None:
        return []
    if isinstance(system, str):
        return [{"text": system}] if system else []
    return list(system)


def _parse_converse(raw: dict[str, Any], model: str) -> BedrockResponse:
    texts: list[str] = []
    reasoning: list[str] = []
    tool_uses: list[dict[str, Any]] = []
    for block in raw.get("output", {}).get("message", {}).get("content", []):
        if "text" in block:
            texts.append(block["text"])
        elif "toolUse" in block:
            tool_uses.append(dict(block["toolUse"]))
        elif "reasoningContent" in block:
            reasoning_text = block["reasoningContent"].get("reasoningText", {}).get("text")
            if reasoning_text:
                reasoning.append(reasoning_text)
    usage = raw.get("usage", {})
    return BedrockResponse(
        text="".join(texts),
        reasoning="\n".join(reasoning) or None,
        tool_uses=tool_uses,
        model_id=model,
        input_tokens=int(usage.get("inputTokens", 0)),
        output_tokens=int(usage.get("outputTokens", 0)),
        stop_reason=str(raw.get("stopReason", "")),
    )


def _estimate_tokens(value: Any) -> int:
    """Conservative input-token estimate: chars/3 for text, flat costs for media blocks."""
    if value is None:
        return 0
    if isinstance(value, str):
        return len(value) // CHARS_PER_TOKEN
    if isinstance(value, bytes | bytearray):
        return 0
    if isinstance(value, dict):
        if "image" in value:
            return IMAGE_TOKENS
        if "video" in value:
            return VIDEO_TOKENS
        if "document" in value:
            return DOCUMENT_TOKENS
        return sum(_estimate_tokens(v) for v in value.values())
    if isinstance(value, list | tuple):
        return sum(_estimate_tokens(v) for v in value)
    return len(str(value)) // CHARS_PER_TOKEN
