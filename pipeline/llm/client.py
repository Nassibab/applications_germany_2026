"""OpenAI-compatible chat client for the NHR gateway → JSON dicts."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from openai import OpenAI

from config import PROMPTS_DIR, load_env, nhr_api_key, nhr_base_url


def load_prompt(name: str) -> str:
    path = PROMPTS_DIR / name
    if not path.is_file():
        raise FileNotFoundError(f"Prompt missing: {path}")
    return path.read_text(encoding="utf-8").strip()


def _escape_interior_json_quotes(text: str) -> str:
    """Escape ASCII double quotes that appear inside JSON string values.

    Models often write German prose like ``"NVIDIA-Partner"`` inside a JSON
    string, which breaks json.loads with 'Expecting ',' delimiter'.
    """
    out: list[str] = []
    in_string = False
    escape = False
    n = len(text)
    i = 0
    while i < n:
        ch = text[i]
        if not in_string:
            out.append(ch)
            if ch == '"':
                in_string = True
            i += 1
            continue
        if escape:
            out.append(ch)
            escape = False
            i += 1
            continue
        if ch == "\\":
            out.append(ch)
            escape = True
            i += 1
            continue
        if ch == '"':
            j = i + 1
            while j < n and text[j] in " \t\r\n":
                j += 1
            if j >= n or text[j] in ",:}]":
                in_string = False
                out.append(ch)
            else:
                out.append("\\")
                out.append('"')
            i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _loads_object(text: str) -> dict[str, Any] | None:
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start < 0 or end <= start:
            return None
        try:
            data = json.loads(text[start : end + 1])
        except json.JSONDecodeError:
            return None
    return data if isinstance(data, dict) else None


def extract_json_object(text: str) -> dict[str, Any]:
    """Parse a JSON object from model text (allows markdown fences)."""
    cleaned = text.strip()
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", cleaned, re.IGNORECASE)
    if fence:
        cleaned = fence.group(1).strip()
    try:
        data = json.loads(cleaned)
        if isinstance(data, dict):
            return data
    except json.JSONDecodeError:
        pass
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start < 0 or end <= start:
        raise ValueError(f"Model did not return JSON object. Got:\n{text[:800]}")
    try:
        data = json.loads(cleaned[start : end + 1])
    except json.JSONDecodeError:
        # German prose often contains ASCII quotes inside string values
        # (e.g. "NVIDIA-Partner"), which break json.loads. Escape them and retry.
        repaired = _escape_interior_json_quotes(cleaned[start : end + 1])
        data = _loads_object(repaired)
        if data is None:
            raise
        return data
    if not isinstance(data, dict):
        raise ValueError("JSON root must be an object")
    return data


def _client() -> OpenAI:
    load_env()
    base = nhr_base_url()
    key = nhr_api_key()
    if not base or not key:
        raise RuntimeError(
            "Missing NHR_LLM_BASE_URL or NHR_LLM_API_KEY in own_project/.env"
        )
    return OpenAI(base_url=base, api_key=key)


def ask_json(
    *,
    system: str,
    user: str,
    model: str,
    temperature: float = 0.3,
) -> dict[str, Any]:
    """One chat completion; return parsed JSON object."""
    client = _client()
    response = client.chat.completions.create(
        model=model,
        temperature=temperature,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    )
    content = (response.choices[0].message.content or "").strip()
    if not content:
        raise ValueError("Empty model response")
    return extract_json_object(content)


def read_prompt_file(filename: str) -> str:
    return load_prompt(filename)
