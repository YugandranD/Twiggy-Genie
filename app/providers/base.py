"""Shared abstractions and JSON schema helpers for native tool-calling LLM providers."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


class ProviderError(Exception):
    """Raised when an LLM provider is unavailable, times out, rate-limits, or returns invalid output."""

    def __init__(self, message: str, *, retryable: bool = False, kind: str = "error"):
        super().__init__(message)
        self.retryable = retryable
        self.kind = kind


@dataclass
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]


@dataclass
class ToolCallRequest:
    id: str
    name: str
    args: dict[str, Any]


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0

    def add(self, other: "Usage") -> None:
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens


@dataclass
class ProviderResponse:
    text: str = ""
    tool_calls: list[ToolCallRequest] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    raw: Any = None


def clean_json_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Normalize Pydantic/MCP JSON schemas so both Gemini and Groq accept them cleanly."""
    if not isinstance(schema, dict):
        return {"type": "object", "properties": {}}

    defs = schema.get("$defs", {})

    def resolve(node: Any) -> Any:
        if isinstance(node, list):
            return [resolve(x) for x in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            ref_name = str(node["$ref"]).split("/")[-1]
            if ref_name in defs:
                return resolve(defs[ref_name])
            return {"type": "string"}
        if "anyOf" in node:
            options = [o for o in node["anyOf"] if not (isinstance(o, dict) and o.get("type") == "null")]
            if options:
                picked = resolve(options[0])
                if isinstance(picked, dict) and "description" in node and "description" not in picked:
                    picked["description"] = node["description"]
                return picked
            return {"type": "string"}

        out: dict[str, Any] = {}
        for k, v in node.items():
            if k in ("$defs", "title", "additionalProperties", "default"):
                continue
            if k == "properties" and isinstance(v, dict):
                out[k] = {pk: resolve(pv) for pk, pv in v.items()}
            elif k == "items":
                out[k] = resolve(v)
            else:
                out[k] = v
        return out

    cleaned = resolve(schema)
    if "type" not in cleaned:
        cleaned["type"] = "object"
    if cleaned.get("type") == "object" and "properties" not in cleaned:
        cleaned["properties"] = {}
    return cleaned


class LLMProvider(ABC):
    name: str
    model: str

    @abstractmethod
    async def generate(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[ToolSpec],
        timeout: float,
    ) -> ProviderResponse:
        """Execute one chat/tool-calling completion round using canonical messages.

        Canonical message format:
        - {"role": "user", "content": "..."}
        - {"role": "assistant", "content": "...", "tool_calls": [{"id": ..., "name": ..., "args": {...}}]}
        - {"role": "tool", "tool_call_id": ..., "name": ..., "content": "<json string>"}
        """
