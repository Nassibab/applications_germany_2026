"""OpenAI Responses API client (reasoning models)."""

from __future__ import annotations

from typing import Any

from openai import OpenAI

from config import openai_api_key
from llm.client import extract_json_object
from llm.usage import record_openai_responses


def _client() -> OpenAI:
    return OpenAI(api_key=openai_api_key())


def _text_format(schema: dict[str, Any]) -> dict[str, Any]:
    name = str(schema.get("title") or "response")
    return {
        "format": {
            "type": "json_schema",
            "name": name,
            "schema": schema,
            "strict": True,
        }
    }


def complete(
    messages: list[dict[str, Any]],
    *,
    model: str,
    schema: dict[str, Any] | None = None,
    tools: list[str] | None = None,
) -> str | dict[str, Any]:
    """Responses API call. Returns dict if schema else str.

    ``tools`` is accepted for API symmetry and ignored for now.
    """
    del tools  # unused in Phase 0
    kwargs: dict[str, Any] = {
        "model": model,
        "input": messages,
        "reasoning": {"effort": "medium"},
    }
    if schema is not None:
        kwargs["text"] = _text_format(schema)

    response = _client().responses.create(**kwargs)
    record_openai_responses(response, model=model)
    content = (getattr(response, "output_text", None) or "").strip()
    if not content:
        raise ValueError("Empty OpenAI response")
    if schema is not None:
        return extract_json_object(content)
    return content
