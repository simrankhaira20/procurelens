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
        tool_calls = [
            ToolCall(
                id=str(i),
                name=(tc.get("function") or {}).get("name", ""),
                arguments=(tc.get("function") or {}).get("arguments") or {},
            )
            for i, tc in enumerate(message.get("tool_calls") or [])
        ]
        return LLMResponse(text=text, tool_calls=tool_calls, raw=data)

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
        kwargs: Dict[str, Any] = {}
        if tools:
            kwargs["tools"] = tools  # already Anthropic's native shape, no translation needed

        response = self._client.messages.create(
            model=self._model,
            max_tokens=1024,
            messages=messages,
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
