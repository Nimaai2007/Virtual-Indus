"""Provider-agnostic async LLM adapter supporting OpenAI-compatible and Gemini APIs."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx


@dataclass(frozen=True)
class LLMToolCall:
    """Single function/tool call requested by a model."""

    id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class LLMResponse:
    """Normalized model completion response."""

    content: str | None = None
    tool_calls: list[LLMToolCall] = field(default_factory=list)
    model: str = ""


class LLMProvider(Protocol):
    """Minimal provider-agnostic interface for tool-calling chat completion."""

    async def complete(
        self,
        *,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        timeout_s: float,
    ) -> LLMResponse: ...


class OpenAICompatibleProvider:
    """Direct httpx client for OpenAI-compatible `/chat/completions` with tool calling."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        base_url: str = "https://api.openai.com/v1",
    ) -> None:
        self._api_key = api_key
        self._model = model
        self._base_url = base_url.rstrip("/")

    async def complete(
        self,
        *,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        timeout_s: float,
    ) -> LLMResponse:
        payload: dict[str, Any] = {
            "model": self._model,
            "messages": messages,
            "temperature": 0.0,
        }
        if tools:
            payload["tools"] = [{"type": "function", "function": t} for t in tools]
            payload["tool_choice"] = "auto"

        async with httpx.AsyncClient(timeout=timeout_s) as client:
            resp = await client.post(
                f"{self._base_url}/chat/completions",
                headers={
                    "Authorization": f"Bearer {self._api_key}",
                    "Content-Type": "application/json",
                },
                json=payload,
            )
            resp.raise_for_status()
            data = resp.json()

        choice = data["choices"][0]["message"]
        raw_calls = choice.get("tool_calls") or []
        parsed_calls: list[LLMToolCall] = []
        for idx, tc in enumerate(raw_calls):
            fn = tc.get("function", {})
            raw_args = fn.get("arguments", "{}")
            args_dict = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args or {})
            parsed_calls.append(
                LLMToolCall(
                    id=str(tc.get("id") or f"tc_{idx + 1}"),
                    name=str(fn.get("name", "")),
                    arguments=args_dict,
                )
            )
        return LLMResponse(
            content=choice.get("content"),
            tool_calls=parsed_calls,
            model=str(data.get("model", self._model)),
        )


class GeminiProvider:
    """Direct httpx client for Google Gemini REST generateContent with function calling."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str = "gemini-2.5-flash",
        base_url: str = "https://generativelanguage.googleapis.com/v1beta",
    ) -> None:
        self._api_key = api_key
        self._model = model
        self._base_url = base_url.rstrip("/")

    async def complete(
        self,
        *,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        timeout_s: float,
    ) -> LLMResponse:
        system_parts: list[dict[str, str]] = []
        contents: list[dict[str, Any]] = []
        for msg in messages:
            role = msg.get("role", "user")
            if role == "system":
                system_parts.append({"text": str(msg.get("content", ""))})
            elif role == "assistant":
                parts: list[dict[str, Any]] = []
                if msg.get("content"):
                    parts.append({"text": str(msg["content"])})
                for tc in msg.get("tool_calls", []):
                    fn = tc.get("function", {})
                    raw_args = fn.get("arguments", "{}")
                    args_obj = (
                        json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args or {})
                    )
                    parts.append({"functionCall": {"name": fn.get("name", ""), "args": args_obj}})
                if parts:
                    contents.append({"role": "model", "parts": parts})
            elif role == "tool":
                contents.append(
                    {
                        "role": "user",
                        "parts": [
                            {
                                "functionResponse": {
                                    "name": str(msg.get("name", "")),
                                    "response": {
                                        "result": json.loads(str(msg.get("content", "{}")))
                                    },
                                }
                            }
                        ],
                    }
                )
            else:
                contents.append({"role": "user", "parts": [{"text": str(msg.get("content", ""))}]})

        body: dict[str, Any] = {
            "contents": contents,
            "generationConfig": {"temperature": 0.0},
        }
        if system_parts:
            body["systemInstruction"] = {"parts": system_parts}
        if tools:
            body["tools"] = [{"functionDeclarations": tools}]

        url = f"{self._base_url}/models/{self._model}:generateContent"
        async with httpx.AsyncClient(timeout=timeout_s) as client:
            resp = await client.post(
                url,
                headers={
                    "x-goog-api-key": self._api_key,
                    "Content-Type": "application/json",
                },
                json=body,
            )
            resp.raise_for_status()
            data = resp.json()

        parts_out = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
        text_chunks: list[str] = []
        tool_calls: list[LLMToolCall] = []
        for idx, part in enumerate(parts_out):
            if "text" in part:
                text_chunks.append(str(part["text"]))
            elif "functionCall" in part:
                fc = part["functionCall"]
                tool_calls.append(
                    LLMToolCall(
                        id=f"tc_gem_{idx + 1}",
                        name=str(fc.get("name", "")),
                        arguments=dict(fc.get("args") or {}),
                    )
                )
        return LLMResponse(
            content="\n".join(text_chunks) if text_chunks else None,
            tool_calls=tool_calls,
            model=self._model,
        )


def build_provider_from_env() -> LLMProvider | None:
    """Build configured LLM provider from environment variables, or None if disabled/unset."""
    provider_name = os.environ.get("LLM_PROVIDER", "openai").strip().lower()
    if provider_name in ("", "none", "off", "disabled"):
        return None
    if os.environ.get("LLM_DISABLED", "").strip().lower() in ("1", "true", "yes"):
        return None

    api_key = os.environ.get("LLM_API_KEY", "").strip()
    model = os.environ.get("LLM_MODEL", "").strip()
    if not api_key or not model:
        return None

    if provider_name == "gemini":
        base_url = os.environ.get(
            "LLM_BASE_URL",
            "https://generativelanguage.googleapis.com/v1beta",
        )
        return GeminiProvider(api_key=api_key, model=model, base_url=base_url)

    base_url = os.environ.get("LLM_BASE_URL", "https://api.openai.com/v1")
    return OpenAICompatibleProvider(api_key=api_key, model=model, base_url=base_url)
