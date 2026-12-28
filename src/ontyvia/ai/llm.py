"""The LLM interface: a small provider contract, a policy gateway, and adapters.

Nothing in Ontyvia's core imports this package. Every call goes through the
Gateway, which decides what content may leave, masks it, and records the call.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field, replace
from typing import Any

import httpx

from ontyvia.core.metamodel import CLASSIFICATIONS
from ontyvia.core.store import Store
from ontyvia.errors import OntyviaError


class LLMError(OntyviaError):
    code = "llm_error"
    http_status = 502


class ContentNotAllowed(OntyviaError):
    code = "content_not_allowed"
    http_status = 403


@dataclass(frozen=True)
class Capabilities:
    context_tokens: int
    local: bool  # content stays on infrastructure the operator controls
    structured_output: bool = True
    tools: bool = True


@dataclass
class Content:
    text: str
    source: str
    classification: str = "internal"


@dataclass
class Result:
    data: dict
    model: str
    usage: dict = field(default_factory=dict)


@dataclass
class ToolCall:
    id: str
    name: str
    input: dict


@dataclass
class Tool:
    name: str
    description: str
    schema: dict


@dataclass
class Step:
    text: str
    calls: list[ToolCall]
    model: str
    raw: Any = None  # provider-specific content that must be sent back unchanged
    usage: dict = field(default_factory=dict)


@dataclass
class Turn:
    """One entry of a provider-neutral transcript."""

    role: str  # user, assistant, tools
    text: str = ""
    step: Step | None = None
    results: list[dict] = field(default_factory=list)  # id, name, content, is_error
    context: dict = field(default_factory=dict)


class LLMProvider(ABC):
    model: str
    capabilities: Capabilities

    @abstractmethod
    def structured(self, task: str, instructions: str, content: list[Content], schema: dict) -> Result:
        """Return JSON that follows `schema`."""

    @abstractmethod
    def step(self, instructions: str, transcript: list[Turn], tools: list[Tool]) -> Step:
        """Take the next step of an agent: text, tool calls, or both."""


# ---------------------------------------------------------------- gateway

MASKS = [
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "[email]"),
    (re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,3})?\b"), "[account number]"),
    (re.compile(r"(?<![\w-])\+?\d(?:[ -]?\d){8,18}(?![\w-])"), "[number]"),
]


def mask(text: str) -> str:
    for pattern, replacement in MASKS:
        text = pattern.sub(replacement, text)
    return text


class Gateway:
    def __init__(self, provider: LLMProvider, store: Store, max_classification: str | None = None):
        self.provider, self.store = provider, store
        # By default, only a local model may see confidential content.
        self.max_classification = max_classification or ("restricted" if provider.capabilities.local else "internal")

    def structured(self, actor: str, task: str, prompt_version: str, instructions: str, content: list[Content],
                   schema: dict) -> Result:
        prepared = [self._admit(c) for c in content]
        result = self.provider.structured(task, self._mask(instructions), prepared, schema)
        self._record(actor, task, prompt_version, result.model, result.usage, prepared)
        return result

    def step(self, actor: str, prompt_version: str, instructions: str, transcript: list[Turn], tools: list[Tool]) -> Step:
        # The model's own turns go back unchanged; everything Ontyvia adds is treated like a document.
        sent = [t if t.role == "assistant" else replace(
            t, text=self._mask(t.text), results=[r | {"content": self._mask(r["content"])} for r in t.results or []])
            for t in transcript]
        step = self.provider.step(self._mask(instructions), sent, tools)
        added = [Content(r["content"], f"tool:{r['name']}") for r in sent[-1].results or []] or [
            Content(sent[-1].text, "request")]
        self._record(actor, "agent-step", prompt_version, step.model, step.usage, added)
        return step

    def _mask(self, text: str) -> str:
        return text if self.provider.capabilities.local else mask(text)

    def _admit(self, c: Content) -> Content:
        if CLASSIFICATIONS.index(c.classification) > CLASSIFICATIONS.index(self.max_classification):
            raise ContentNotAllowed(f"{c.source} is {c.classification}; {self.provider.model} may receive content up to "
                                    f"{self.max_classification}")
        return Content(self._mask(c.text), c.source, c.classification)

    def _record(self, actor, task, prompt_version, model, usage, content):
        self.store.audit(actor, "llm.call", task, model=model, promptVersion=prompt_version, usage=usage, content=[
            {"source": c.source, "classification": c.classification,
             "sha256": hashlib.sha256(c.text.encode()).hexdigest()[:16]} for c in content])


def render(content: list[Content]) -> str:
    return "\n\n".join(f"<source name={json.dumps(c.source)}>\n{c.text}\n</source>" for c in content)


# ---------------------------------------------------------------- adapters

class AnthropicProvider(LLMProvider):
    """Claude through the official SDK (`pip install ontyvia[anthropic]`)."""

    capabilities = Capabilities(context_tokens=1_000_000, local=False)

    def __init__(self, model: str = "claude-opus-5-6", client=None):
        if client is None:
            import anthropic

            client = anthropic.Anthropic()
        self.model, self.client = model, client

    def _create(self, **request):
        import anthropic

        # Haiku has no server-side fallback for declined requests.
        fallback = {} if "haiku" in self.model else {
            "betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
        try:
            response = self.client.beta.messages.create(
                model=self.model, max_tokens=16_000, **fallback, **request)
        except anthropic.RateLimitError as e:
            raise LLMError("The model provider is rate limiting requests") from e
        except anthropic.APIStatusError as e:
            raise LLMError(f"The model provider returned {e.status_code}: {e.message}") from e
        except anthropic.APIConnectionError as e:
            raise LLMError("The model provider could not be reached") from e
        usage = {"inputTokens": response.usage.input_tokens, "outputTokens": response.usage.output_tokens}
        return response, usage

    def structured(self, task, instructions, content, schema):
        response, usage = self._create(
            system=instructions, messages=[{"role": "user", "content": render(content)}],
            output_config={"effort": "medium", "format": {"type": "json_schema", "schema": schema}})
        if response.stop_reason != "end_turn":
            raise LLMError(f"The model gave no usable output ({response.stop_reason})")
        text = next((b.text for b in reversed(response.content) if b.type == "text"), "")
        try:
            return Result(json.loads(text), response.model, usage)
        except json.JSONDecodeError as e:
            raise LLMError("The model returned invalid JSON") from e

    def step(self, instructions, transcript, tools):
        messages = []
        for t in transcript:
            if t.role == "user":
                messages.append({"role": "user", "content": t.text})
            elif t.role == "assistant":
                messages.append({"role": "assistant", "content": t.step.raw})
            else:
                messages.append({"role": "user", "content": [
                    {"type": "tool_result", "tool_use_id": r["id"], "content": r["content"], "is_error": r["is_error"]}
                    for r in t.results]})
        response, usage = self._create(
            system=instructions, messages=messages, output_config={"effort": "medium"},
            tools=[{"name": t.name, "description": t.description, "strict": True, "input_schema": t.schema}
                   for t in tools])
        if response.stop_reason not in ("end_turn", "tool_use"):
            raise LLMError(f"The model stopped without a usable step ({response.stop_reason})")
        calls = [ToolCall(b.id, b.name, b.input) for b in response.content if b.type == "tool_use"]
        text = "\n".join(b.text for b in response.content if b.type == "text")
        return Step(text, calls if response.stop_reason == "tool_use" else [], response.model, response.content, usage)


class OpenAICompatibleProvider(LLMProvider):
    """Any server with the chat completions protocol, such as Ollama, vLLM or a hosted service."""

    def __init__(self, model: str, base_url: str, api_key: str = "", local=False, context_tokens=32_000,
                 transport: httpx.BaseTransport | None = None):
        self.model = model
        self.capabilities = Capabilities(context_tokens=context_tokens, local=local)
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self.http = httpx.Client(base_url=base_url.rstrip("/"), headers=headers, timeout=300, transport=transport)

    def _post(self, body):
        try:
            response = self.http.post("/chat/completions", json={"model": self.model, **body})
            response.raise_for_status()
            data = response.json()
            choice = data["choices"][0]
        except httpx.HTTPStatusError as e:
            raise LLMError(f"The model server returned {e.response.status_code}") from e
        except (httpx.HTTPError, ValueError, KeyError, IndexError) as e:
            raise LLMError(f"The model server gave no usable response: {type(e).__name__}") from e
        if choice.get("finish_reason") == "length":
            raise LLMError("The model output was cut off")
        usage = data.get("usage") or {}
        return choice["message"], {"inputTokens": usage.get("prompt_tokens"), "outputTokens": usage.get("completion_tokens")}

    def structured(self, task, instructions, content, schema):
        message, usage = self._post({
            "messages": [{"role": "system", "content": instructions}, {"role": "user", "content": render(content)}],
            "response_format": {"type": "json_schema", "json_schema": {"name": "result", "strict": True, "schema": schema}}})
        try:
            return Result(json.loads(message.get("content") or ""), self.model, usage)
        except json.JSONDecodeError as e:
            raise LLMError("The model returned invalid JSON") from e

    def step(self, instructions, transcript, tools):
        messages = [{"role": "system", "content": instructions}]
        for t in transcript:
            if t.role == "user":
                messages.append({"role": "user", "content": t.text})
            elif t.role == "assistant":
                messages.append(t.step.raw)
            else:
                messages += [{"role": "tool", "tool_call_id": r["id"], "content": r["content"]} for r in t.results]
        message, usage = self._post({"messages": messages, "tools": [
            {"type": "function", "function": {"name": t.name, "description": t.description, "parameters": t.schema}}
            for t in tools]})
        calls = []
        for c in message.get("tool_calls") or []:
            try:
                calls.append(ToolCall(c["id"], c["function"]["name"], json.loads(c["function"]["arguments"] or "{}")))
            except json.JSONDecodeError as e:
                raise LLMError("The model sent invalid tool input") from e
        return Step(message.get("content") or "", calls, self.model, message, usage)


def provider_from_env(env=os.environ) -> LLMProvider:
    """ONTYVIA_LLM = offline (default) | anthropic | openai | openai-compatible"""
    kind = env.get("ONTYVIA_LLM", "offline")
    if kind == "offline":
        from ontyvia.ai.offline import OfflineProvider

        return OfflineProvider()
    if kind == "anthropic":
        return AnthropicProvider(env.get("ONTYVIA_LLM_MODEL", "claude-opus-5-6"))
    if kind == "openai":
        for name in ("OPENAI_API_KEY", "ONTYVIA_OPENAI_MODEL"):
            if not env.get(name):
                raise LLMError(f"ONTYVIA_LLM=openai needs {name}")
        return OpenAICompatibleProvider(env["ONTYVIA_OPENAI_MODEL"], "https://api.openai.com/v1", env["OPENAI_API_KEY"])
    if kind == "openai-compatible":
        return OpenAICompatibleProvider(env["ONTYVIA_LLM_MODEL"], env["ONTYVIA_LLM_BASE_URL"],
                                        env.get("ONTYVIA_LLM_API_KEY", ""), env.get("ONTYVIA_LLM_LOCAL") == "true")
    raise LLMError(f"Unknown ONTYVIA_LLM value {kind!r}")
