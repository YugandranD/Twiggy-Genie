"""Groq provider using the official groq SDK with native OpenAI-compatible tool calling."""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any

from .base import (
    LLMProvider,
    ProviderError,
    ProviderResponse,
    ToolCallRequest,
    ToolSpec,
    Usage,
    clean_json_schema,
)


class GroqProvider(LLMProvider):
    name = "groq"

    def __init__(self, api_key: str, model: str):
        self.api_key = api_key
        self.model = model
        self._client = None

    def _get_client(self):
        if self._client is None:
            try:
                from groq import AsyncGroq
            except ImportError as exc:
                raise ProviderError("groq SDK is not installed", kind="missing_sdk") from exc
            self._client = AsyncGroq(api_key=self.api_key)
        return self._client

    def _to_groq_tools(self, tools: list[ToolSpec]) -> list[dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {
                    "name": t.name,
                    "description": t.description,
                    "parameters": clean_json_schema(t.parameters),
                },
            }
            for t in tools
        ]

    def _to_groq_messages(
        self, system_prompt: str, messages: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
        for msg in messages:
            role = msg["role"]
            if role == "user":
                out.append({"role": "user", "content": str(msg.get("content", ""))})
            elif role == "assistant":
                entry: dict[str, Any] = {
                    "role": "assistant",
                    "content": str(msg.get("content", "") or ""),
                }
                tcs = msg.get("tool_calls") or []
                if tcs:
                    entry["tool_calls"] = [
                        {
                            "id": tc["id"],
                            "type": "function",
                            "function": {
                                "name": tc["name"],
                                "arguments": json.dumps(tc.get("args") or {}),
                            },
                        }
                        for tc in tcs
                    ]
                out.append(entry)
            elif role == "tool":
                out.append(
                    {
                        "role": "tool",
                        "tool_call_id": msg["tool_call_id"],
                        "name": msg["name"],
                        "content": str(msg.get("content", "{}")),
                    }
                )
        return out

    async def generate(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[ToolSpec],
        timeout: float,
    ) -> ProviderResponse:
        client = self._get_client()
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": self._to_groq_messages(system_prompt, messages),
            "temperature": 0.2,
        }
        if tools:
            kwargs["tools"] = self._to_groq_tools(tools)
            kwargs["tool_choice"] = "auto"

        for attempt in range(2):
            try:
                response = await asyncio.wait_for(
                    client.chat.completions.create(**kwargs),
                    timeout=timeout,
                )
                return self._parse_response(response)
            except asyncio.TimeoutError as exc:
                raise ProviderError(
                    f"Groq timed out after {timeout:.0f}s", retryable=True, kind="timeout"
                ) from exc
            except Exception as exc:
                msg = str(exc)
                low = msg.lower()
                if "429" in low or "rate" in low or "quota" in low:
                    if attempt == 0:
                        await asyncio.sleep(0.8)
                        continue
                    raise ProviderError(
                        "Groq rate limit exceeded", retryable=True, kind="rate_limit"
                    ) from exc
                if "401" in low or "403" in low or "invalid api key" in low:
                    raise ProviderError(
                        "Groq API key invalid or unauthorized", retryable=False, kind="auth"
                    ) from exc
                if attempt == 0 and any(code in low for code in ("500", "502", "503", "overloaded")):
                    await asyncio.sleep(0.6)
                    continue
                raise ProviderError(f"Groq error: {msg[:180]}", kind="api_error") from exc
        raise ProviderError("Groq request failed", kind="api_error")

    def _parse_response(self, response: Any) -> ProviderResponse:
        choices = getattr(response, "choices", None) or []
        if not choices or not getattr(choices[0], "message", None):
            raise ProviderError("Groq returned an empty response", kind="invalid_response")
        message = choices[0].message
        calls: list[ToolCallRequest] = []
        for tc in getattr(message, "tool_calls", None) or []:
            fn = getattr(tc, "function", None)
            if not fn or not getattr(fn, "name", None):
                continue
            raw_args = getattr(fn, "arguments", "{}") or "{}"
            try:
                args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
                if not isinstance(args, dict):
                    args = {}
            except Exception as exc:
                raise ProviderError(
                    f"Groq returned invalid tool arguments for {fn.name}",
                    kind="invalid_response",
                ) from exc
            calls.append(
                ToolCallRequest(
                    id=getattr(tc, "id", None) or f"grq_{uuid.uuid4().hex[:10]}",
                    name=str(fn.name),
                    args=args,
                )
            )

        usage_obj = getattr(response, "usage", None)
        usage = Usage(
            input_tokens=int(getattr(usage_obj, "prompt_tokens", 0) or 0),
            output_tokens=int(getattr(usage_obj, "completion_tokens", 0) or 0),
        )
        return ProviderResponse(
            text=(getattr(message, "content", None) or "").strip(),
            tool_calls=calls,
            usage=usage,
        )
