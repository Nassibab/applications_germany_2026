"""Gemini via OpenAI SDK (compat) or native generateContent (Search grounding)."""

from __future__ import annotations

import logging
from typing import Any, Callable, TypeVar

import httpx
from openai import APIStatusError, OpenAI

from config import (
    GEMINI_OPENAI_BASE_URL,
    fallback_gemini_model,
    fallback_google_api_key,
    google_api_key,
)
from llm.client import extract_json_object
from llm.usage import record_gemini_native, record_openai_chat_completion

_GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta"
_FALLBACK_HTTP_STATUSES = frozenset({401, 403, 429, 503})
_REQUEST_TIMEOUT_S = 180.0
_SEARCH_TIMEOUT_S = 240.0
_TIMEOUT_RETRIES = 1
_log = logging.getLogger(__name__)

T = TypeVar("T")


def _client(api_key: str) -> OpenAI:
    return OpenAI(api_key=api_key, base_url=GEMINI_OPENAI_BASE_URL)


def _with_key_fallback(call: Callable[[str], T]) -> T:
    """Try primary GOOGLE_API_KEY; on auth/quota/overload, retry once with fallback."""
    primary = google_api_key()
    try:
        return call(primary)
    except Exception as exc:
        if not _is_fallback_worthy(exc):
            raise
        fallback = fallback_google_api_key()
        if not fallback or fallback == primary:
            raise
        _log.warning(
            "Gemini primary key failed (%s); retrying with FALLBACK_GOOGLE_API_KEY",
            exc,
        )
        return call(fallback)


def _with_model_fallback(
    primary_model: str, call: Callable[[str], T]
) -> T:
    """Try primary model (with key fallback); on failure, retry FALLBACK_GEMINI_MODEL."""
    try:
        return call(primary_model)
    except Exception as exc:
        if not _is_fallback_worthy(exc):
            raise
        fallback = fallback_gemini_model()
        if not fallback or fallback == primary_model:
            raise
        _log.warning(
            "Gemini model %s failed (%s); retrying with FALLBACK_GEMINI_MODEL=%s",
            primary_model,
            exc,
            fallback,
        )
        return call(fallback)


def _is_fallback_worthy(exc: BaseException) -> bool:
    if isinstance(exc, httpx.TimeoutException):
        return True
    if isinstance(exc, APIStatusError):
        return exc.status_code in _FALLBACK_HTTP_STATUSES
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in _FALLBACK_HTTP_STATUSES
    if isinstance(exc, RuntimeError):
        text = str(exc)
        return any(f"Gemini native error {code}" in text for code in _FALLBACK_HTTP_STATUSES)
    return False


def _response_format(schema: dict[str, Any]) -> dict[str, Any]:
    name = str(schema.get("title") or "response")
    return {
        "type": "json_schema",
        "json_schema": {
            "name": name,
            "schema": schema,
            "strict": False,
        },
    }


def _schema_for_gemini(schema: dict[str, Any]) -> dict[str, Any]:
    """Drop JSON Schema keywords Gemini responseSchema rejects."""
    drop = {"$schema", "title", "additionalProperties", "minLength", "maxLength"}

    def walk(node: Any) -> Any:
        if isinstance(node, dict):
            return {
                k: walk(v)
                for k, v in node.items()
                if k not in drop
            }
        if isinstance(node, list):
            return [walk(x) for x in node]
        return node

    cleaned = walk(schema)
    if not isinstance(cleaned, dict):
        raise ValueError("Schema root must be an object")
    return cleaned


def _messages_to_native(
    messages: list[dict[str, Any]],
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """Split OpenAI-style messages into systemInstruction + contents."""
    system_parts: list[str] = []
    contents: list[dict[str, Any]] = []
    for msg in messages:
        role = str(msg.get("role") or "")
        content = msg.get("content")
        if content is None:
            continue
        text = content if isinstance(content, str) else str(content)
        if role == "system":
            system_parts.append(text)
            continue
        gemini_role = "model" if role == "assistant" else "user"
        contents.append({"role": gemini_role, "parts": [{"text": text}]})
    system_instruction = (
        {"parts": [{"text": "\n\n".join(system_parts)}]} if system_parts else None
    )
    return system_instruction, contents


def _complete_native(
    messages: list[dict[str, Any]],
    *,
    model: str,
    schema: dict[str, Any] | None,
    tools: list[str],
    api_key: str,
) -> str | dict[str, Any]:
    """Native generateContent — required for google_search grounding."""
    unknown = [t for t in tools if t != "google_search"]
    if unknown:
        raise ValueError(f"Unsupported Gemini tools: {unknown}")

    system_instruction, contents = _messages_to_native(messages)
    if not contents:
        raise ValueError("Gemini request needs at least one non-system message")

    body: dict[str, Any] = {"contents": contents}
    if system_instruction is not None:
        body["systemInstruction"] = system_instruction
    if "google_search" in tools:
        body["tools"] = [{"google_search": {}}]

    generation_config: dict[str, Any] = {}
    if schema is not None:
        generation_config["responseMimeType"] = "application/json"
        generation_config["responseSchema"] = _schema_for_gemini(schema)
    if generation_config:
        body["generationConfig"] = generation_config

    url = f"{_GEMINI_API_BASE}/models/{model}:generateContent"
    timeout = _SEARCH_TIMEOUT_S if "google_search" in tools else _REQUEST_TIMEOUT_S
    response: httpx.Response | None = None
    for attempt in range(_TIMEOUT_RETRIES + 1):
        try:
            response = httpx.post(
                url,
                params={"key": api_key},
                json=body,
                timeout=timeout,
            )
            break
        except httpx.TimeoutException:
            if attempt >= _TIMEOUT_RETRIES:
                raise
            _log.warning(
                "Gemini %s timed out after %.0fs (attempt %s); retrying same key",
                model,
                timeout,
                attempt + 1,
            )
    if response is None:
        raise RuntimeError("Gemini request produced no response")
    if response.status_code >= 400:
        raise RuntimeError(
            f"Gemini native error {response.status_code}: {response.text[:800]}"
        )
    payload = response.json()
    record_gemini_native(payload, model=model)
    candidates = payload.get("candidates") or []
    if not candidates:
        raise ValueError(f"Empty Gemini candidates: {payload!r}"[:800])
    parts = ((candidates[0].get("content") or {}).get("parts")) or []
    text_bits = [
        str(p.get("text") or "")
        for p in parts
        if isinstance(p, dict) and p.get("text")
    ]
    content = "\n".join(bit for bit in text_bits if bit).strip()
    if not content:
        raise ValueError("Empty Gemini response")
    if schema is not None:
        return extract_json_object(content)
    return content


def complete(
    messages: list[dict[str, Any]],
    *,
    model: str,
    schema: dict[str, Any] | None = None,
    tools: list[str] | None = None,
) -> str | dict[str, Any]:
    """Chat completion against Gemini. Returns dict if schema else str.

    When ``tools`` includes ``google_search``, uses the native generateContent
    API (OpenAI-compat chat does not accept Search grounding).
    """
    if tools:

        def _native_with_keys(use_model: str) -> str | dict[str, Any]:
            return _with_key_fallback(
                lambda key: _complete_native(
                    messages,
                    model=use_model,
                    schema=schema,
                    tools=tools,
                    api_key=key,
                )
            )

        return _with_model_fallback(model, _native_with_keys)

    def _openai_with_keys(use_model: str) -> str | dict[str, Any]:
        def _openai_call(api_key: str) -> str | dict[str, Any]:
            kwargs: dict[str, Any] = {
                "model": use_model,
                "messages": messages,
            }
            if schema is not None:
                kwargs["response_format"] = _response_format(schema)

            response = _client(api_key).chat.completions.create(**kwargs)
            record_openai_chat_completion(
                response, model=use_model, provider="gemini"
            )
            content = (response.choices[0].message.content or "").strip()
            if not content:
                raise ValueError("Empty Gemini response")
            if schema is not None:
                return extract_json_object(content)
            return content

        return _with_key_fallback(_openai_call)

    return _with_model_fallback(model, _openai_with_keys)


def ask_json_with_search(
    *,
    system: str,
    user: str,
    model: str,
) -> dict[str, Any]:
    """One grounded completion; parse JSON from text (no responseSchema + Search)."""
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]

    def _search_with_keys(use_model: str) -> str | dict[str, Any]:
        return _with_key_fallback(
            lambda key: _complete_native(
                messages,
                model=use_model,
                schema=None,
                tools=["google_search"],
                api_key=key,
            )
        )

    raw = _with_model_fallback(model, _search_with_keys)
    if isinstance(raw, dict):
        return raw
    return extract_json_object(str(raw))
