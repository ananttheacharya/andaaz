"""Live voice companion: the learner talks to a cooking assistant that knows mom's recipe.

Engines (switchable per session):
- ``nova``   Amazon Nova 2 Sonic, Bedrock bidirectional stream (us-east-1). Default.
- ``gemini`` Google Gemini Live (BidiGenerateContent). Needs GEMINI_API_KEY.
- ``mock``   deterministic, offline; for tests and UI work.

Every engine is a :class:`VoiceSession`: 16 kHz mono PCM16 in, 24 kHz mono PCM16 out, plus transcript,
interruption and tool-call events. :class:`Companion` grounds the engine in the recipe (system prompt + tools)
and turns tool calls into the phone messages of ``schemas/live_protocol.schema.json`` (step_update, timer).

The WebSocket route lives in ``tools/api.py`` (``/live/voice``).
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import logging
import math
import os
import struct
import time
import uuid
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

log = logging.getLogger("andaaz.voice")

IN_RATE = 16_000
OUT_RATE = 24_000
NOVA_MODEL = os.environ.get("ANDAAZ_NOVA_SONIC_MODEL", "amazon.nova-2-sonic-v1:0")
GEMINI_MODEL = os.environ.get("ANDAAZ_GEMINI_LIVE_MODEL", "gemini-live-1")
# The native-audio Live models are served on v1alpha (v1beta answers 404 for them).
GEMINI_API_VERSION = os.environ.get("ANDAAZ_GEMINI_API_VERSION", "v1beta")
# "off" where Nova 2 Sonic can't be reached (it isn't offered in ap-southeast-2 and has no cross-region profile):
# sessions go straight to Gemini instead of waiting for Nova to time out first.
NOVA_SONIC_OFF = os.environ.get("ANDAAZ_NOVA_SONIC", "on") == "off"
PREFER_WAIT_S = 1.5  # once one engine is up, how long a preferred one still connecting may take
NOVA_RENEW_S = 7.5 * 60  # Nova Sonic closes a connection at 8 minutes; renew before that
# A refused stream (no IAM access) makes the SDK hang instead of raising, so opening waits for the service's
# initial response and gives up after this long.
NOVA_HANDSHAKE_S = float(os.environ.get("ANDAAZ_NOVA_HANDSHAKE_S", "8"))

# Nova 2 Sonic voices (docs: sonic-language-support). Hindi needs the assistant's gender in the prompt.
NOVA_VOICES = {
    "hi-IN": ("kiara", "feminine"), "en-IN": ("kiara", "feminine"), "en-US": ("tiffany", "feminine"),
    "en-GB": ("amy", "feminine"), "fr-FR": ("ambre", "feminine"), "de-DE": ("tina", "feminine"),
    "es-US": ("lupe", "feminine"), "it-IT": ("beatrice", "feminine"), "pt-BR": ("carolina", "feminine"),
}
NOVA_MASCULINE = {"arjun", "matthew", "florian", "lennart", "carlos", "lorenzo", "leo"}
NOVA_LANGS = set(NOVA_VOICES)

TOOLS: list[dict[str, Any]] = [
    {"name": "next_step", "description": "Move to the next step of the recipe when the cook is ready.",
     "parameters": {"type": "object", "properties": {}, "required": []}},
    {"name": "previous_step", "description": "Go back to the previous step.",
     "parameters": {"type": "object", "properties": {}, "required": []}},
    {"name": "repeat_step", "description": "Repeat the current step's instruction.",
     "parameters": {"type": "object", "properties": {}, "required": []}},
    {"name": "set_timer", "description": "Start a kitchen timer.",
     "parameters": {"type": "object", "properties": {
         "seconds": {"type": "integer", "description": "Timer length in seconds"},
         "label": {"type": "string", "description": "What the timer is for, e.g. 'simmer the milk'"}},
         "required": ["seconds"]}},
    {"name": "show_mom_clip", "description": "Play mom's own video clip for the current step.",
     "parameters": {"type": "object", "properties": {}, "required": []}},
]


# ───────────────────────────── engine interface ─────────────────────────────


@dataclass
class VoiceEvent:
    """``audio`` (pcm, 24 kHz), ``transcript`` (role, text), ``interrupted``, ``tool`` (name, args, id),
    ``turn_end``, ``closed`` (reason)."""

    type: str
    pcm: bytes = b""
    role: str = ""
    text: str = ""
    name: str = ""
    args: dict[str, Any] = field(default_factory=dict)
    id: str = ""


@dataclass
class VoiceConfig:
    system_prompt: str
    lang: str = "en-IN"
    voice: str | None = None
    tools: list[dict[str, Any]] = field(default_factory=lambda: list(TOOLS))


class VoiceUnavailable(RuntimeError):
    """The engine can't start here (no credentials, no access, SDK missing); try another engine."""


class VoiceSession(ABC):
    engine: str

    @abstractmethod
    async def start(self, cfg: VoiceConfig) -> None: ...

    @abstractmethod
    async def send_audio(self, pcm16k: bytes) -> None: ...

    @abstractmethod
    async def send_text(self, text: str) -> None:
        """Typed or on-device-recognised words, for when the mic stream isn't available."""

    @abstractmethod
    async def send_tool_result(self, call_id: str, name: str, result: dict[str, Any]) -> None: ...

    @abstractmethod
    def events(self) -> AsyncIterator[VoiceEvent]: ...

    @abstractmethod
    async def close(self) -> None: ...

    async def update_context(self, system_prompt: str) -> None:
        """The cook moved to another step. Default: keep it for the next (re)connect."""
        self.cfg.system_prompt = system_prompt


# ───────────────────────────── mock ─────────────────────────────


class MockSession(VoiceSession):
    """Offline stand-in: answers after ~1 s of speech-level audio or any text, and obeys 'next'/'timer'."""

    engine = "mock"

    def __init__(self) -> None:
        self._q: asyncio.Queue[VoiceEvent] = asyncio.Queue()
        self._voiced = 0
        self._closed = False

    async def start(self, cfg: VoiceConfig) -> None:
        self.cfg = cfg

    async def send_audio(self, pcm16k: bytes) -> None:
        n = len(pcm16k) // 2
        if n and _rms(pcm16k) > 500:
            self._voiced += n
        if self._voiced >= IN_RATE:  # one second of speech
            self._voiced = 0
            await self._reply("(mock) I heard you.")

    async def send_text(self, text: str) -> None:
        await self._q.put(VoiceEvent("transcript", role="user", text=text))
        low = text.lower()
        if "next" in low or "agla" in low or "aage" in low:
            await self._q.put(VoiceEvent("tool", name="next_step", args={}, id=uuid.uuid4().hex))
        elif "timer" in low:
            await self._q.put(VoiceEvent("tool", name="set_timer", args={"seconds": 120, "label": "timer"},
                                         id=uuid.uuid4().hex))
        else:
            await self._reply(f"(mock) You said: {text}")

    async def send_tool_result(self, call_id: str, name: str, result: dict[str, Any]) -> None:
        await self._reply(f"(mock) {name}: {result.get('say') or 'done'}")

    async def _reply(self, text: str) -> None:
        await self._q.put(VoiceEvent("transcript", role="assistant", text=text))
        await self._q.put(VoiceEvent("audio", pcm=_tone(0.3)))
        await self._q.put(VoiceEvent("turn_end"))

    async def events(self) -> AsyncIterator[VoiceEvent]:
        while not self._closed:
            ev = await self._q.get()
            if ev.type == "closed":
                return
            yield ev

    async def close(self) -> None:
        self._closed = True
        await self._q.put(VoiceEvent("closed", text="client closed"))


# ───────────────────────────── Nova 2 Sonic ─────────────────────────────


class NovaSonicSession(VoiceSession):
    """Amazon Nova 2 Sonic over Bedrock's bidirectional stream (aws_sdk_bedrock_runtime).

    Event flow follows AWS's console-python sample: sessionStart, promptStart, a SYSTEM text content, then one
    interactive AUDIO content that stays open; tool results go back as TOOL content. The connection is renewed
    before Nova's 8-minute limit, carrying the recent conversation in the new system prompt.
    """

    engine = "nova"

    def __init__(self, *, region: str | None = None, profile: str | None = None) -> None:
        self.region = region or os.environ.get("AWS_REGION", "us-east-1")
        self.profile = profile or os.environ.get("AWS_PROFILE", "bharat-builds")
        self._q: asyncio.Queue[VoiceEvent] = asyncio.Queue()
        self._stream: Any = None
        self._reader: asyncio.Task[None] | None = None
        self._opened = 0.0
        self._history: list[tuple[str, str]] = []
        self._tool: dict[str, Any] = {}
        self._closed = False
        self._lock = asyncio.Lock()

    def _client(self) -> Any:
        if self.profile == "lear-deploy":
            raise VoiceUnavailable("the lear-deploy profile must never be used by Andaaz")
        try:
            import boto3
            from aws_sdk_bedrock_runtime.client import BedrockRuntimeClient
            from aws_sdk_bedrock_runtime.config import Config
            from smithy_aws_core.identity import StaticCredentialsResolver
        except ImportError as err:  # pragma: no cover - dependency missing
            raise VoiceUnavailable(f"Nova Sonic SDK not installed: {err}") from err
        known = boto3.Session().available_profiles
        creds = boto3.Session(profile_name=self.profile if self.profile in known else None).get_credentials()
        if creds is None:
            raise VoiceUnavailable(f"no AWS credentials for profile {self.profile!r}")
        frozen = creds.get_frozen_credentials()
        return BedrockRuntimeClient(config=Config(
            endpoint_uri=f"https://bedrock-runtime.{self.region}.amazonaws.com", region=self.region,
            aws_access_key_id=frozen.access_key, aws_secret_access_key=frozen.secret_key,
            aws_session_token=frozen.token, aws_credentials_identity_resolver=StaticCredentialsResolver(),
        ))

    async def start(self, cfg: VoiceConfig) -> None:
        self.cfg = cfg
        voice = cfg.voice or NOVA_VOICES.get(cfg.lang, ("tiffany", "feminine"))[0]
        self.voice = voice
        await self._open(cfg.system_prompt)

    async def _open(self, system_prompt: str) -> None:
        from aws_sdk_bedrock_runtime.client import InvokeModelWithBidirectionalStreamOperationInput

        try:
            client = self._client()
            self._stream = await client.invoke_model_with_bidirectional_stream(
                InvokeModelWithBidirectionalStreamOperationInput(model_id=NOVA_MODEL))
        except VoiceUnavailable:
            raise
        except Exception as err:
            raise VoiceUnavailable(f"Nova Sonic stream failed to open: {err!r}"[:300]) from err
        self._opened = time.monotonic()
        self.prompt, self.audio_content = uuid.uuid4().hex, uuid.uuid4().hex
        tools = [{"toolSpec": {"name": t["name"], "description": t["description"],
                               "inputSchema": {"json": json.dumps(t["parameters"])}}} for t in self.cfg.tools]
        await self._send({"sessionStart": {"inferenceConfiguration": {"maxTokens": 1024, "topP": 0.9,
                                                                      "temperature": 0.7}}})
        await self._send({"promptStart": {
            "promptName": self.prompt,
            "textOutputConfiguration": {"mediaType": "text/plain"},
            "audioOutputConfiguration": {"mediaType": "audio/lpcm", "sampleRateHertz": OUT_RATE, "sampleSizeBits": 16,
                                         "channelCount": 1, "voiceId": self.voice, "encoding": "base64",
                                         "audioType": "SPEECH"},
            "toolUseOutputConfiguration": {"mediaType": "application/json"},
            "toolConfiguration": {"tools": tools},
        }})
        await self._text_content("SYSTEM", system_prompt, interactive=False)
        await self._send({"contentStart": {
            "promptName": self.prompt, "contentName": self.audio_content, "type": "AUDIO", "interactive": True,
            "role": "USER", "audioInputConfiguration": {"mediaType": "audio/lpcm", "sampleRateHertz": IN_RATE,
                                                        "sampleSizeBits": 16, "channelCount": 1,
                                                        "audioType": "SPEECH", "encoding": "base64"}}})
        try:
            await asyncio.wait_for(self._stream.await_output(), NOVA_HANDSHAKE_S)
        except TimeoutError as err:  # asyncio.TimeoutError is TimeoutError on 3.11+
            self._stream = None
            raise VoiceUnavailable(f"Nova Sonic did not answer within {NOVA_HANDSHAKE_S:g} s: no access? The IAM user "
                                   "needs bedrock:InvokeModelWithBidirectionalStream on " + NOVA_MODEL) from err
        except Exception as err:
            self._stream = None
            raise VoiceUnavailable(f"Nova Sonic refused the stream: {err!r}"[:300]) from err
        self._reader = asyncio.create_task(self._read())

    async def _text_content(self, role: str, text: str, *, interactive: bool) -> None:
        name = uuid.uuid4().hex
        await self._send({"contentStart": {"promptName": self.prompt, "contentName": name, "type": "TEXT",
                                           "interactive": interactive, "role": role,
                                           "textInputConfiguration": {"mediaType": "text/plain"}}})
        await self._send({"textInput": {"promptName": self.prompt, "contentName": name, "content": text}})
        await self._send({"contentEnd": {"promptName": self.prompt, "contentName": name}})

    async def _send(self, event: dict[str, Any]) -> None:
        from aws_sdk_bedrock_runtime.models import (
            BidirectionalInputPayloadPart,
            InvokeModelWithBidirectionalStreamInputChunk,
        )

        chunk = InvokeModelWithBidirectionalStreamInputChunk(
            value=BidirectionalInputPayloadPart(bytes_=json.dumps({"event": event}).encode("utf-8")))
        await self._stream.input_stream.send(chunk)

    async def _maybe_renew(self) -> None:
        if time.monotonic() - self._opened < NOVA_RENEW_S:
            return
        async with self._lock:
            if time.monotonic() - self._opened < NOVA_RENEW_S:
                return
            recent = "\n".join(f"{r}: {t}" for r, t in self._history[-12:])
            await self._shutdown_stream()
            await self._open(f"{self.cfg.system_prompt}\n\nConversation so far (continue it naturally):\n{recent}")

    async def send_audio(self, pcm16k: bytes) -> None:
        await self._maybe_renew()
        await self._send({"audioInput": {"promptName": self.prompt, "contentName": self.audio_content,
                                         "content": base64.b64encode(pcm16k).decode("ascii")}})

    async def send_text(self, text: str) -> None:
        await self._maybe_renew()
        await self._text_content("USER", text, interactive=True)

    async def send_tool_result(self, call_id: str, name: str, result: dict[str, Any]) -> None:
        content = uuid.uuid4().hex
        await self._send({"contentStart": {"promptName": self.prompt, "contentName": content, "interactive": False,
                                           "type": "TOOL", "role": "TOOL",
                                           "toolResultInputConfiguration": {
                                               "toolUseId": call_id, "type": "TEXT",
                                               "textInputConfiguration": {"mediaType": "text/plain"}}}})
        await self._send({"toolResult": {"promptName": self.prompt, "contentName": content,
                                         "content": json.dumps(result)}})
        await self._send({"contentEnd": {"promptName": self.prompt, "contentName": content}})

    async def _read(self) -> None:
        role, speculative = "", False
        try:
            while True:
                output = await self._stream.await_output()
                result = await output[1].receive()
                if not (result.value and result.value.bytes_):
                    continue
                ev = json.loads(result.value.bytes_.decode("utf-8")).get("event", {})
                if "contentStart" in ev:
                    cs = ev["contentStart"]
                    role = cs.get("role", role)
                    try:
                        stage = json.loads(cs.get("additionalModelFields") or "{}").get("generationStage")
                    except ValueError:
                        stage = None
                    speculative = stage == "SPECULATIVE"
                elif "textOutput" in ev:
                    text = ev["textOutput"].get("content", "")
                    if '{ "interrupted" : true }' in text:  # Nova's barge-in signal
                        await self._q.put(VoiceEvent("interrupted"))
                        continue
                    r = "user" if role == "USER" else "assistant"
                    if r == "user" or not speculative:  # FINAL assistant text only; speculative is a preview
                        self._history.append((r, text))
                        await self._q.put(VoiceEvent("transcript", role=r, text=text))
                elif "audioOutput" in ev:
                    await self._q.put(VoiceEvent("audio", pcm=base64.b64decode(ev["audioOutput"]["content"])))
                elif "toolUse" in ev:
                    self._tool = ev["toolUse"]
                elif "contentEnd" in ev and ev["contentEnd"].get("type") == "TOOL" and self._tool:
                    try:
                        args = json.loads(self._tool.get("content") or "{}")
                    except ValueError:
                        args = {}
                    await self._q.put(VoiceEvent("tool", name=self._tool.get("toolName", ""), args=args,
                                                 id=self._tool.get("toolUseId", "")))
                    self._tool = {}
                elif "completionEnd" in ev:
                    await self._q.put(VoiceEvent("turn_end"))
        except asyncio.CancelledError:
            raise
        except Exception as err:
            if not self._closed:
                log.warning("nova sonic stream ended: %r", err)
                await self._q.put(VoiceEvent("closed", text=f"nova stream ended: {err!r}"[:200]))

    async def events(self) -> AsyncIterator[VoiceEvent]:
        while True:
            ev = await self._q.get()
            yield ev
            if ev.type == "closed":
                return

    async def _shutdown_stream(self) -> None:
        if self._reader:
            self._reader.cancel()
        if self._stream is None:
            return
        try:
            await self._send({"contentEnd": {"promptName": self.prompt, "contentName": self.audio_content}})
            await self._send({"promptEnd": {"promptName": self.prompt}})
            await self._send({"sessionEnd": {}})
            await self._stream.input_stream.close()
        except Exception as err:  # the stream may already be gone
            log.debug("nova close: %r", err)
        self._stream = None

    async def close(self) -> None:
        self._closed = True
        await self._shutdown_stream()
        await self._q.put(VoiceEvent("closed", text="client closed"))


# ───────────────────────────── Gemini Live ─────────────────────────────


class GeminiLiveSession(VoiceSession):
    """Google Gemini Live (google-genai ``client.aio.live``), resumed on GoAway with the session handle."""

    engine = "gemini"

    def __init__(self, api_key: str | None = None) -> None:
        self.api_key = api_key or os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        self._q: asyncio.Queue[VoiceEvent] = asyncio.Queue()
        self._session: Any = None
        self._cm: Any = None
        self._reader: asyncio.Task[None] | None = None
        self._handle: str | None = None
        self._closed = False

    async def start(self, cfg: VoiceConfig) -> None:
        if not self.api_key:
            raise VoiceUnavailable("GEMINI_API_KEY is not set")
        try:
            from google import genai  # noqa: F401
        except ImportError as err:  # pragma: no cover
            raise VoiceUnavailable(f"google-genai not installed: {err}") from err
        self.cfg = cfg
        await self._open()

    def _config(self) -> Any:
        from google.genai import types

        # Native-audio models pick the language from what they hear (and the prompt), and refuse language_code.
        speech: dict[str, Any] = {} if "native-audio" in GEMINI_MODEL else {"language_code": self.cfg.lang}
        if self.cfg.voice:
            speech["voice_config"] = {"prebuilt_voice_config": {"voice_name": self.cfg.voice}}
        return types.LiveConnectConfig(
            response_modalities=["AUDIO"],
            system_instruction=self.cfg.system_prompt,
            speech_config=speech,
            input_audio_transcription={},
            output_audio_transcription={},
            tools=[{"function_declarations": self.cfg.tools}],
            session_resumption=types.SessionResumptionConfig(handle=self._handle),
            context_window_compression=types.ContextWindowCompressionConfig(sliding_window=types.SlidingWindow()),
        )

    async def _open(self) -> None:
        from google import genai

        try:
            client = genai.Client(api_key=self.api_key, http_options={"api_version": GEMINI_API_VERSION})
            self._cm = client.aio.live.connect(model=GEMINI_MODEL, config=self._config())
            self._session = await self._cm.__aenter__()
        except Exception as err:
            raise VoiceUnavailable(f"Gemini Live failed to connect: {err!r}"[:300]) from err
        self._reader = asyncio.create_task(self._read())

    async def send_audio(self, pcm16k: bytes) -> None:
        from google.genai import types

        await self._session.send_realtime_input(audio=types.Blob(data=pcm16k, mime_type=f"audio/pcm;rate={IN_RATE}"))

    async def send_text(self, text: str) -> None:
        await self._session.send_realtime_input(text=text)

    async def update_context(self, system_prompt: str) -> None:
        self.cfg.system_prompt = system_prompt
        if "native-audio" in GEMINI_MODEL:
            # Native-audio models refuse context updates ("Unsupported message type"): pass the new step's
            # context as a quiet turn instead (no reply asked for).
            await self._session.send_client_content(turns={"role": "user", "parts": [
                {"text": "Context update, no need to answer:\n" + system_prompt}]}, turn_complete=False)
            return
        await self._session.send_context_update(system_instruction=system_prompt)

    async def send_tool_result(self, call_id: str, name: str, result: dict[str, Any]) -> None:
        from google.genai import types

        await self._session.send_tool_response(
            function_responses=[types.FunctionResponse(id=call_id, name=name, response=result)])

    async def _read(self) -> None:
        try:
            async for msg in self._session.receive():
                sc = msg.server_content
                if msg.session_resumption_update and msg.session_resumption_update.resumable:
                    self._handle = msg.session_resumption_update.new_handle
                if msg.go_away is not None:  # planned disconnect: reconnect with the resume handle
                    asyncio.create_task(self._reconnect())
                if msg.tool_call:
                    for fc in msg.tool_call.function_calls or []:
                        await self._q.put(VoiceEvent("tool", name=fc.name, args=dict(fc.args or {}), id=fc.id))
                if sc is None:
                    continue
                if sc.interrupted:
                    await self._q.put(VoiceEvent("interrupted"))
                if sc.input_transcription and sc.input_transcription.text:
                    await self._q.put(VoiceEvent("transcript", role="user", text=sc.input_transcription.text))
                if sc.output_transcription and sc.output_transcription.text:
                    await self._q.put(VoiceEvent("transcript", role="assistant", text=sc.output_transcription.text))
                for part in (sc.model_turn.parts if sc.model_turn else None) or []:
                    if part.inline_data and part.inline_data.data:
                        await self._q.put(VoiceEvent("audio", pcm=part.inline_data.data))
                if sc.turn_complete:
                    await self._q.put(VoiceEvent("turn_end"))
        except asyncio.CancelledError:
            raise
        except Exception as err:
            if not self._closed:
                log.warning("gemini live ended: %r", err)
                await self._q.put(VoiceEvent("closed", text=f"gemini stream ended: {err!r}"[:200]))

    async def _reconnect(self) -> None:
        old_cm, old_reader = self._cm, self._reader
        await self._open()
        if old_reader:
            old_reader.cancel()
        try:
            await old_cm.__aexit__(None, None, None)
        except Exception as err:
            log.debug("gemini old session close: %r", err)

    async def events(self) -> AsyncIterator[VoiceEvent]:
        while True:
            ev = await self._q.get()
            yield ev
            if ev.type == "closed":
                return

    async def close(self) -> None:
        self._closed = True
        if self._reader:
            self._reader.cancel()
        if self._cm is not None:
            try:
                await self._cm.__aexit__(None, None, None)
            except Exception as err:
                log.debug("gemini close: %r", err)
        await self._q.put(VoiceEvent("closed", text="client closed"))


# ───────────────────────────── recipe grounding ─────────────────────────────


def _amount(q: dict[str, Any]) -> str:
    if q.get("to_taste"):
        return "to taste"
    if q.get("value") is not None and q.get("unit"):
        return f"{q['value']:g} {q['unit']}" + (f" (~{q['ml']:.0f} ml)" if q.get("ml") and q["unit"] != "ml" else "")
    if q.get("count") is not None:
        return f"{q['count']:g}"
    return "some"


def system_prompt(graph: dict[str, Any], step: int, lang: str, voice: str | None) -> str:
    meta = graph.get("meta") or {}
    ings = "\n".join(f"- {i['name']}: {_amount(i.get('quantity') or {})}" + (f" (mom said: \"{i['said_as']}\")"
                                                                             if i.get("said_as") else "")
                     for i in graph.get("ingredients", []))
    steps = graph.get("steps", [])
    lines = "\n".join(f"{s['index'] + 1}. {s['instruction']}" for s in steps)
    cur = steps[step]["instruction"] if 0 <= step < len(steps) else "(not started)"
    gender = ""
    if lang.startswith("hi"):
        masculine = (voice or "").lower() in NOVA_MASCULINE
        gender = (" You are a man; use masculine first-person forms (main bata raha hoon)." if masculine else
                  " You are a woman; use feminine first-person forms (main bata rahi hoon).")
    return (
        f"You are Andaaz, a warm cooking companion helping someone cook their mom's {meta.get('title', 'recipe')} "
        f"live in their kitchen. Speak in the language of locale {lang}; if they switch language, follow them.{gender}\n"
        "Keep every reply to one or two short spoken sentences: they are cooking with busy hands. "
        "Use only the amounts and steps in mom's recipe below; never invent an amount. If something isn't in "
        "the recipe, say so and suggest the closest thing mom did. Call next_step when they say they're done "
        "or ready, previous_step to go back, repeat_step to repeat, set_timer for any waiting time, and "
        "show_mom_clip when they ask how mom did it.\n\n"
        f"Ingredients ({meta.get('servings_base') or '?'} servings):\n{ings}\n\nSteps:\n{lines}\n\n"
        f"They are on step {step + 1} of {len(steps)}: {cur}"
    )


class Companion:
    """Owns one phone session: picks/falls back between engines and maps tool calls to phone messages."""

    def __init__(self, graph: dict[str, Any], *, step: int = 0, lang: str = "en-IN", engine: str = "nova",
                 voice: str | None = None, factories: dict[str, Any] | None = None) -> None:
        self.graph, self.step, self.lang, self.voice = graph, step, lang, voice
        self.factories = factories or {"nova": NovaSonicSession, "gemini": GeminiLiveSession, "mock": MockSession}
        order = [engine] + [e for e in ("nova", "gemini") if e != engine]
        if engine == "nova" and lang not in NOVA_LANGS:
            order = ["gemini", "nova"]  # e.g. ta-IN, kn-IN, mr-IN: Gemini covers them, Nova doesn't
        if NOVA_SONIC_OFF:
            order = [e for e in order if e != "nova"]
        self.order = [e for e in order if e in self.factories]
        self.session: VoiceSession | None = None
        self.failures: list[str] = []

    async def _try(self, name: str) -> VoiceSession | None:
        session = self.factories[name]()
        voice = self.voice if name == self.order[0] else None
        cfg = VoiceConfig(system_prompt=system_prompt(self.graph, self.step, self.lang, voice), lang=self.lang, voice=voice)
        try:
            await session.start(cfg)
            return session
        except VoiceUnavailable as err:
            self.failures.append(f"{name}: {err}")
            log.warning("voice engine %s unavailable: %s", name, err)
            return None

    async def start(self) -> VoiceSession:
        """Every engine at once (Nova 2 Sonic and Gemini Live): the first in ``order`` that opens wins. Once one is
        up, a preferred engine still connecting gets PREFER_WAIT_S more, so a Nova that can't answer (8 s timeout)
        never delays Gemini. None up: VoiceUnavailable, and the phone speaks on its own."""
        tasks = {name: asyncio.ensure_future(self._try(name)) for name in self.order}
        opened: dict[str, VoiceSession] = {}
        pending = set(tasks.values())
        deadline: float | None = None
        loop = asyncio.get_running_loop()
        while pending:
            timeout = None if deadline is None else max(0.0, deadline - loop.time())
            done, pending = await asyncio.wait(pending, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
            if not done:
                break  # grace over
            for name, task in tasks.items():
                if task in done and task.result() is not None:
                    opened[name] = task.result()
            best = next((n for n in self.order if n in opened), None)
            if best is not None and all(tasks[n].done() for n in self.order[: self.order.index(best)]):
                break  # nothing preferred is still trying
            if opened and deadline is None:
                deadline = loop.time() + PREFER_WAIT_S
        for task in pending:
            task.cancel()
        best = next((n for n in self.order if n in opened), None)
        for name, session in opened.items():
            if name != best:
                with contextlib.suppress(Exception):
                    await session.close()
        if best is None:
            raise VoiceUnavailable("; ".join(self.failures) or "no voice engine")
        self.session = opened[best]
        return self.session

    async def move_to(self, step: int) -> None:
        """The phone changed step (button or on-device command): re-ground the engine."""
        steps = self.graph.get("steps", [])
        self.step = max(0, min(len(steps) - 1, step)) if steps else 0
        if self.session is not None:
            await self.session.update_context(system_prompt(self.graph, self.step, self.lang, self.voice))

    def on_tool(self, name: str, args: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any]]:
        """(message for the phone, result for the model)."""
        steps = self.graph.get("steps", [])
        if name in ("next_step", "previous_step"):
            self.step = max(0, min(len(steps) - 1, self.step + (1 if name == "next_step" else -1)))
            say = steps[self.step]["instruction"] if steps else ""
            return {"type": "step_update", "index": self.step}, {"step": self.step + 1, "say": say}
        if name == "repeat_step":
            return None, {"step": self.step + 1, "say": steps[self.step]["instruction"] if steps else ""}
        if name == "set_timer":
            seconds = int(args.get("seconds") or 60)
            seconds = max(5, min(seconds, 4 * 3600))
            return ({"type": "timer", "seconds": seconds, "label": str(args.get("label") or "")[:60]},
                    {"started": True, "seconds": seconds})
        if name == "show_mom_clip":
            return {"type": "show_mom_clip", "index": self.step}, {"shown": True}
        return None, {"error": f"unknown tool {name}"}


# ───────────────────────────── audio helpers ─────────────────────────────


def _rms(pcm: bytes) -> float:
    n = len(pcm) // 2
    if not n:
        return 0.0
    samples = struct.unpack(f"<{n}h", pcm[: n * 2])
    return math.sqrt(sum(s * s for s in samples) / n)


def _tone(seconds: float, hz: float = 440.0) -> bytes:
    n = int(OUT_RATE * seconds)
    return struct.pack(f"<{n}h", *(int(3000 * math.sin(2 * math.pi * hz * i / OUT_RATE)) for i in range(n)))
