"""Google Gemini provider using the official google-genai SDK with native function calling."""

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


class GeminiProvider(LLMProvider):
    name = "gemini"

    def __init__(self, api_key: str, model: str):
        self.api_key = api_key
        self.model = model
        self._client = None

    def _get_client(self):
        if self._client is None:
            try:
                from google import genai
            except ImportError as exc:
                raise ProviderError("google-genai SDK is not installed", kind="missing_sdk") from exc
            self._client = genai.Client(api_key=self.api_key)
        return self._client

    def _to_gemini_tools(self, tools: list[ToolSpec]):
        from google.genai import types

        declarations = [
            types.FunctionDeclaration(
                name=t.name,
                description=t.description,
                parameters_json_schema=clean_json_schema(t.parameters),
            )
            for t in tools
        ]
        return [types.Tool(function_declarations=declarations)] if declarations else None

    def _to_gemini_contents(self, messages: list[dict[str, Any]]):
        from google.genai import types

        contents: list[types.Content] = []
        for msg in messages:
            role = msg["role"]
            if role == "user":
                contents.append(
                    types.Content(
                        role="user",
                        parts=[types.Part.from_text(text=str(msg.get("content", "")))],
                    )
                )
            elif role == "assistant":
                parts: list[types.Part] = []
                raw_parts = msg.get("_gemini_parts")
                if raw_parts:
                    parts.extend(raw_parts)
                else:
                    if msg.get("content"):
                        parts.append(types.Part.from_text(text=str(msg["content"])))
                    for tc in msg.get("tool_calls") or []:
                        parts.append(
                            types.Part.from_function_call(
                                name=tc["name"], args=tc.get("args") or {}
                            )
                        )
                if parts:
                    contents.append(types.Content(role="model", parts=parts))
            elif role == "tool":
                raw_content = msg.get("content", "{}")
                try:
                    parsed = json.loads(raw_content) if isinstance(raw_content, str) else raw_content
                    if not isinstance(parsed, dict):
                        parsed = {"result": parsed}
                except Exception:
                    parsed = {"result": str(raw_content)}
                part = types.Part.from_function_response(
                    name=msg["name"], response=parsed
                )
                # Merge consecutive tool responses into one user Content turn for Gemini
                if (
                    contents
                    and contents[-1].role == "user"
                    and contents[-1].parts
                    and all(p.function_response is not None for p in contents[-1].parts)
                ):
                    contents[-1].parts.append(part)
                else:
                    contents.append(types.Content(role="user", parts=[part]))
        return contents

    async def generate(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[ToolSpec],
        timeout: float,
    ) -> ProviderResponse:
        from google.genai import types

        client = self._get_client()
        config = types.GenerateContentConfig(
            system_instruction=system_prompt,
            tools=self._to_gemini_tools(tools),
            temperature=0.2,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        )
        contents = self._to_gemini_contents(messages)

        last_exc: Exception | None = None
        for attempt in range(2):
            try:
                response = await asyncio.wait_for(
                    client.aio.models.generate_content(
                        model=self.model,
                        contents=contents,
                        config=config,
                    ),
                    timeout=timeout,
                )
                return self._parse_response(response)
            except asyncio.TimeoutError as exc:
                last_exc = exc
                raise ProviderError(
                    f"Gemini timed out after {timeout:.0f}s", retryable=True, kind="timeout"
                ) from exc
            except Exception as exc:
                last_exc = exc
                msg = str(exc)
                low = msg.lower()
                if "429" in low or "rate" in low or "quota" in low or "resource_exhausted" in low:
                    if attempt == 0:
                        await asyncio.sleep(0.8)
                        continue
                    raise ProviderError(
                        "Gemini rate limit or quota exceeded", retryable=True, kind="rate_limit"
                    ) from exc
                if "401" in low or "403" in low or "api_key" in low or "invalid" in low and "key" in low:
                    raise ProviderError(
                        "Gemini API key invalid or unauthorized", retryable=False, kind="auth"
                    ) from exc
                if attempt == 0 and any(code in low for code in ("500", "502", "503", "unavailable")):
                    await asyncio.sleep(0.6)
                    continue
                raise ProviderError(f"Gemini error: {msg[:180]}", kind="api_error") from exc
        raise ProviderError(f"Gemini failed: {last_exc}", kind="api_error")

    def _parse_response(self, response: Any) -> ProviderResponse:
        candidates = getattr(response, "candidates", None) or []
        if not candidates or not getattr(candidates[0], "content", None):
            raise ProviderError("Gemini returned an empty response", kind="invalid_response")
        parts = candidates[0].content.parts or []
        texts: list[str] = []
        calls: list[ToolCallRequest] = []
        for part in parts:
            fc = getattr(part, "function_call", None)
            if fc and getattr(fc, "name", None):
                raw_args = getattr(fc, "args", None) or {}
                args = dict(raw_args) if not isinstance(raw_args, dict) else raw_args
                calls.append(
                    ToolCallRequest(
                        id=getattr(fc, "id", None) or f"gem_{uuid.uuid4().hex[:10]}",
                        name=str(fc.name),
                        args=args,
                    )
                )
            elif getattr(part, "text", None) and not getattr(part, "thought", False):
                texts.append(part.text)

        usage_meta = getattr(response, "usage_metadata", None)
        usage = Usage(
            input_tokens=int(getattr(usage_meta, "prompt_token_count", 0) or 0),
            output_tokens=int(getattr(usage_meta, "candidates_token_count", 0) or 0),
        )
        return ProviderResponse(
            text="".join(texts).strip(),
            tool_calls=calls,
            usage=usage,
            raw=parts,
        )
