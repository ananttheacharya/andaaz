"""Shared fakes for the andaaz_common tests."""

from __future__ import annotations

import io
import json
from collections.abc import Callable
from typing import Any

from botocore.exceptions import ClientError

PRO = "us.amazon.nova-2-pro-v1:0"
LITE = "us.amazon.nova-2-lite-v1:0"


def client_error(code: str, message: str = "boom", operation: str = "Converse") -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": message}}, operation)


def text_response(
    text: str = "ok", *, input_tokens: int = 100, output_tokens: int = 20, reasoning: str | None = None
) -> dict[str, Any]:
    content: list[dict[str, Any]] = []
    if reasoning:
        content.append({"reasoningContent": {"reasoningText": {"text": reasoning}}})
    content.append({"text": text})
    return {
        "output": {"message": {"role": "assistant", "content": content}},
        "stopReason": "end_turn",
        "usage": {"inputTokens": input_tokens, "outputTokens": output_tokens},
    }


def tool_response(
    payload: dict[str, Any], *, name: str = "emit", input_tokens: int = 100, output_tokens: int = 20
) -> dict[str, Any]:
    return {
        "output": {
            "message": {
                "role": "assistant",
                "content": [{"toolUse": {"toolUseId": "t1", "name": name, "input": payload}}],
            }
        },
        "stopReason": "tool_use",
        "usage": {"inputTokens": input_tokens, "outputTokens": output_tokens},
    }


Script = list[Any]


class FakeRuntime:
    """A bedrock-runtime stand-in. ``script`` entries are responses, exceptions or callables."""

    def __init__(self, script: Script | None = None) -> None:
        self.script: Script = list(script or [])
        self.converse_calls: list[dict[str, Any]] = []
        self.invoke_calls: list[dict[str, Any]] = []
        self.async_calls: list[dict[str, Any]] = []
        self.invoke_body: Any = {}
        self.invocation_arn = "arn:aws:bedrock:us-east-1:123:async-invoke/abc"

    def _next(self, kwargs: dict[str, Any]) -> Any:
        item = self.script.pop(0) if self.script else text_response()
        if callable(item):
            item = item(kwargs)
        if isinstance(item, BaseException):
            raise item
        return item

    def converse(self, **kwargs: Any) -> dict[str, Any]:
        self.converse_calls.append(kwargs)
        return self._next(kwargs)

    def invoke_model(self, **kwargs: Any) -> dict[str, Any]:
        self.invoke_calls.append(kwargs)
        item = self._next(kwargs) if self.script else None
        body = self.invoke_body if item is None else item
        return {"body": io.BytesIO(json.dumps(body).encode())}

    def start_async_invoke(self, **kwargs: Any) -> dict[str, Any]:
        self.async_calls.append(kwargs)
        return {"invocationArn": self.invocation_arn}


def by_model(mapping: dict[str, Any]) -> Callable[[dict[str, Any]], Any]:
    """Script entry that answers according to the requested ``modelId``."""

    def respond(kwargs: dict[str, Any]) -> Any:
        return mapping[kwargs["modelId"]]

    return respond
