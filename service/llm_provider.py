"""Small model-provider abstraction: one interface, two adapters. Not a
framework -- the rest of the app (fact extraction here on Day 5, the AI
assistant on Day 6) calls `get_provider().generate(messages, tools)` and
never knows or cares which backend answered.

- OllamaProvider: default, zero-cost, fully local. Talks to Ollama's own
  HTTP API (/api/chat) via `requests` -- no separate SDK needed.
- ClaudeProvider: optional, selected via MODEL_PROVIDER=anthropic. Only
  this class ever imports/constructs the `anthropic` client -- selecting
  "ollama" means that import and every Anthropic network call are simply
  never reached, not merely skipped at runtime.

Tool schemas are defined once, in Anthropic's native shape
(name/description/input_schema -- see service/tools.py), since that
requires zero translation for ClaudeProvider; OllamaProvider translates to
Ollama's OpenAI-style function-calling shape internally. Callers never see
either wire format.
"""

import json
import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import requests

from config.settings import settings

logger = logging.getLogger(__name__)


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: Dict[str, Any]


@dataclass
class LLMResponse:
    text: str
    tool_calls: List[ToolCall] = field(default_factory=list)
    raw: Any = None  # provider's raw response -- debugging only, never parsed by callers


class LLMProvider(ABC):
    @abstractmethod
    def generate(self, messages: List[Dict[str, str]], tools: Optional[List[dict]] = None) -> LLMResponse:
        """messages: [{"role": "user"|"assistant"|"system", "content": str}, ...].
        tools: tool definitions in the canonical shape from service/tools.py,
        or None/[] for a plain completion with no tool-calling."""
        raise NotImplementedError


class OllamaProvider(LLMProvider):
    def __init__(self):
        self._base_url = settings.ollama_base_url
        self._model = settings.ollama_model

    def generate(self, messages: List[Dict[str, str]], tools: Optional[List[dict]] = None) -> LLMResponse:
        body: Dict[str, Any] = {"model": self._model, "messages": messages, "stream": False}
        if tools:
            body["tools"] = [self._to_ollama_tool(t) for t in tools]

        response = requests.post(f"{self._base_url}/api/chat", json=body, timeout=120)
        response.raise_for_status()
        data = response.json()

        message = data.get("message", {}) or {}
        text = message.get("content") or ""
        tool_calls = []
        for i, tc in enumerate(message.get("tool_calls") or []):
            if not isinstance(tc, dict):
                logger.warning("skipping malformed Ollama tool_call entry (not an object): %r", tc)
                continue
            function = tc.get("function") or {}
            if not isinstance(function, dict):
                logger.warning("skipping malformed Ollama tool_call.function (not an object): %r", function)
                continue
            name = function.get("name")
            if not isinstance(name, str) or not name:
                logger.warning("skipping Ollama tool_call with missing/invalid name: %r", function)
                continue
            tool_calls.append(
                ToolCall(id=str(i), name=name, arguments=self._coerce_tool_arguments(function.get("arguments")))
            )
        return LLMResponse(text=text, tool_calls=tool_calls, raw=data)

    @staticmethod
    def _coerce_tool_arguments(raw_arguments: Any) -> dict:
        """Ollama models vary in whether tool-call arguments come back as a
        parsed object or a JSON-encoded string, and a model can return
        malformed JSON or an unexpected type entirely. None of that may
        propagate as a crash here: fall back to an empty dict and let
        service/tools.py's own argument validation report a clear error to
        whatever calls generate(), instead of an AttributeError/TypeError
        surfacing from deep inside tool dispatch."""
        if isinstance(raw_arguments, dict):
            return raw_arguments
        if isinstance(raw_arguments, str):
            try:
                parsed = json.loads(raw_arguments)
            except (json.JSONDecodeError, TypeError):
                logger.warning("could not parse Ollama tool-call arguments as JSON: %r", raw_arguments)
                return {}
            return parsed if isinstance(parsed, dict) else {}
        if raw_arguments is not None:
            logger.warning("unexpected Ollama tool-call arguments type %s: %r", type(raw_arguments).__name__, raw_arguments)
        return {}

    @staticmethod
    def _to_ollama_tool(tool: dict) -> dict:
        return {
            "type": "function",
            "function": {
                "name": tool["name"],
                "description": tool.get("description", ""),
                "parameters": tool.get("input_schema", {"type": "object", "properties": {}}),
            },
        }


class ClaudeProvider(LLMProvider):
    def __init__(self):
        import anthropic  # imported only when this class is actually constructed

        self._client = anthropic.Anthropic(api_key=settings.anthropic_api_key)
        self._model = settings.anthropic_model

    def generate(self, messages: List[Dict[str, str]], tools: Optional[List[dict]] = None) -> LLMResponse:
        # Anthropic's API has no role="system" message -- it takes the
        # system prompt as a separate top-level `system` param. Ollama (and
        # the generic LLMProvider contract) accepts role="system" inline, so
        # callers pass it that way uniformly; this is the one place that
        # difference gets reconciled, not something every caller must know.
        system_text = "\n\n".join(m["content"] for m in messages if m.get("role") == "system")
        conversation = [m for m in messages if m.get("role") != "system"]

        kwargs: Dict[str, Any] = {}
        if tools:
            kwargs["tools"] = tools  # already Anthropic's native shape, no translation needed
        if system_text:
            kwargs["system"] = system_text

        response = self._client.messages.create(
            model=self._model,
            max_tokens=1024,
            messages=conversation,
            **kwargs,
        )
        text = "".join(block.text for block in response.content if block.type == "text")
        tool_calls = [
            ToolCall(id=block.id, name=block.name, arguments=block.input)
            for block in response.content
            if block.type == "tool_use"
        ]
        return LLMResponse(text=text, tool_calls=tool_calls, raw=response)


def get_provider() -> LLMProvider:
    """The single place provider selection happens. Selecting 'ollama'
    (the default) means ClaudeProvider's __init__ -- and therefore the
    `anthropic` import and client construction -- is never reached."""
    if settings.model_provider == "anthropic":
        logger.info("using ClaudeProvider (model=%s)", settings.anthropic_model)
        return ClaudeProvider()
    logger.info("using OllamaProvider (model=%s, base_url=%s)", settings.ollama_model, settings.ollama_base_url)
    return OllamaProvider()
