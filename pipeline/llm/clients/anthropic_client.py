"""Anthropic Messages API client."""

from __future__ import annotations

import json
import time
from typing import Any

from anthropic import Anthropic, APIConnectionError

from config import anthropic_api_key
from llm.client import extract_json_object
from llm.usage import record_anthropic

_DEFAULT_MAX_TOKENS = 16384
# Wall-clock cap for a streamed request (a full letter draft at 16k tokens).
_REQUEST_TIMEOUT_S = 900.0
_CONTINUATION_USER = (
    "Your previous reply was cut off before the JSON finished. "
    "Continue EXACTLY from where you stopped — output only the remainder "
    "needed to complete the same JSON object (no restart, no markdown)."
)
_JSON_REPAIR_USER = (
    "Your previous JSON could not be parsed (invalid syntax). "
    "Return ONLY a corrected JSON object matching the same schema. "
    "Escape any double quotes inside string values. "
    "Prefer typographic quotes inside prose instead of ASCII double quotes."
)


def _client() -> Anthropic:
    return Anthropic(api_key=anthropic_api_key())


def _split_system(
    messages: list[dict[str, Any]],
) -> tuple[str | None, list[dict[str, Any]]]:
    system_parts: list[str] = []
    rest: list[dict[str, Any]] = []
    for msg in messages:
        role = msg.get("role")
        content = msg.get("content", "")
        if role == "system":
            if isinstance(content, str) and content.strip():
                system_parts.append(content.strip())
            continue
        rest.append({"role": role, "content": content})
    system = "\n\n".join(system_parts) if system_parts else None
    return system, rest


def _response_text(response: Any) -> str:
    parts: list[str] = []
    for block in response.content:
        text = getattr(block, "text", None)
        if text:
            parts.append(text)
    return "".join(parts).strip()


def _create_message(**kwargs: Any) -> Any:
    """Stream one message, returning the accumulated final Message.

    Streaming avoids the SDK's non-streaming timeout guard and the idle-
    connection drops a long, high-``max_tokens`` generation can trigger, and
    lets the model finish long JSON so the continuation path rarely fires.
    ``get_final_message()`` returns a Message with the same ``.content`` /
    ``.stop_reason`` / ``.usage`` shape as ``messages.create()``. Retries
    briefly on transient connection drops.
    """
    last_exc: Exception | None = None
    for attempt in range(3):
        try:
            with _client().messages.stream(**kwargs) as stream:
                return stream.get_final_message()
        except APIConnectionError as exc:
            last_exc = exc
            if attempt >= 2:
                break
            time.sleep(2 * (attempt + 1))
    assert last_exc is not None
    raise last_exc


def complete(
    messages: list[dict[str, Any]],
    *,
    model: str,
    schema: dict[str, Any] | None = None,
    tools: list[str] | None = None,
) -> str | dict[str, Any]:
    """Messages API call. Returns dict if schema else str.

    ``tools`` is accepted for API symmetry and ignored for now.
    """
    del tools  # unused in Phase 0
    system, anthropic_messages = _split_system(messages)
    if not anthropic_messages:
        raise ValueError("Anthropic complete() needs at least one non-system message")

    if schema is not None:
        schema_hint = (
            "Respond with ONLY a JSON object that matches this schema "
            "(no markdown fences). Escape every ASCII double quote inside "
            "string values as \\\". Do not put unescaped \" around names "
            f"inside paragraph text.\n{schema}"
        )
        if system:
            system = f"{system}\n\n{schema_hint}"
        else:
            system = schema_hint

    kwargs: dict[str, Any] = {
        "model": model,
        "max_tokens": _DEFAULT_MAX_TOKENS,
        "messages": anthropic_messages,
        "timeout": _REQUEST_TIMEOUT_S,
    }
    if system:
        kwargs["system"] = system

    response = _create_message(**kwargs)
    record_anthropic(response, model=model)
    content = _response_text(response)
    stop_reason = getattr(response, "stop_reason", None)

    incomplete = bool(content) and (
        stop_reason == "max_tokens" or (content.lstrip().startswith("{") and "}" not in content)
    )
    if schema is not None and incomplete:
        cont_messages = list(anthropic_messages) + [
            {"role": "assistant", "content": content},
            {"role": "user", "content": _CONTINUATION_USER},
        ]
        cont_kwargs: dict[str, Any] = {
            "model": model,
            "max_tokens": _DEFAULT_MAX_TOKENS,
            "messages": cont_messages,
            "timeout": _REQUEST_TIMEOUT_S,
        }
        if system:
            cont_kwargs["system"] = system
        cont_response = _create_message(**cont_kwargs)
        record_anthropic(cont_response, model=model, note="continuation")
        cont_text = _response_text(cont_response)
        content = (content + cont_text).strip()
        stop_reason = getattr(cont_response, "stop_reason", None)

    if not content:
        raise ValueError("Empty Anthropic response")
    if schema is not None:
        if content.lstrip().startswith("{") and "}" not in content:
            raise ValueError(
                "Anthropic response truncated before JSON completed "
                f"(stop_reason={stop_reason!r}, len={len(content)}). "
                "Try again or raise max_tokens further."
            )
        try:
            parsed = extract_json_object(content)
        except (json.JSONDecodeError, ValueError):
            repair_messages = list(anthropic_messages) + [
                {"role": "assistant", "content": content},
                {"role": "user", "content": _JSON_REPAIR_USER},
            ]
            repair_kwargs: dict[str, Any] = {
                "model": model,
                "max_tokens": _DEFAULT_MAX_TOKENS,
                "messages": repair_messages,
                "timeout": _REQUEST_TIMEOUT_S,
            }
            if system:
                repair_kwargs["system"] = system
            repair_response = _create_message(**repair_kwargs)
            record_anthropic(repair_response, model=model, note="json_repair")
            content = _response_text(repair_response)
            parsed = extract_json_object(content)
        return parsed
    return content
