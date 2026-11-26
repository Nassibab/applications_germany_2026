"""Per-call LLM usage capture, cost estimate, and persistence.

Providers return token counts (not dollars). Clients call ``record_*`` after
each successful API response; agents wrap work in ``usage_context`` so calls
are attributed to a job folder + step.
"""

from __future__ import annotations

import json
import threading
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from config import PROJECT_ROOT, USAGE_JSON, job_folder_key
from json_io import atomic_write_json, load_json
from llm.pricing import PRICING_AS_OF, estimate_usd

_LOCK = threading.Lock()
_CTX: ContextVar[dict[str, Any] | None] = ContextVar("llm_usage_ctx", default=None)

LEDGER_PATH = PROJECT_ROOT / "usage_ledger.json"


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _int(v: Any) -> int:
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        return 0


@contextmanager
def usage_context(
    job_folder: Path,
    step: str,
    run_id: str | None = None,
    *,
    override: bool = True,
) -> Iterator[dict[str, Any]]:
    """Attribute LLM calls in this block to ``job_folder`` / ``step``.

    When ``override=False`` and a context is already active (e.g. 08_refine
    wrapping refine_bullets), keep the outer step.
    """
    current = _CTX.get()
    if current is not None and not override:
        yield current
        return

    folder = Path(job_folder).resolve()
    ctx: dict[str, Any] = {
        "job_folder": folder,
        "job_key": job_folder_key(folder),
        "step": step,
        "run_id": run_id or uuid.uuid4().hex[:12],
    }
    token = _CTX.set(ctx)
    try:
        yield ctx
    finally:
        _CTX.reset(token)


def current_context() -> dict[str, Any] | None:
    return _CTX.get()


def empty_usage_file() -> dict[str, Any]:
    return {
        "pricing_as_of": PRICING_AS_OF,
        "totals": {
            "usd": 0.0,
            "by_provider": {},
            "by_step": {},
            "calls": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "search_queries": 0,
        },
        "calls": [],
    }


def _recompute_totals(calls: list[dict[str, Any]]) -> dict[str, Any]:
    by_provider: dict[str, float] = {}
    by_step: dict[str, float] = {}
    usd = 0.0
    input_tokens = 0
    output_tokens = 0
    search_queries = 0
    for c in calls:
        u = float(c.get("usd") or 0.0)
        usd += u
        prov = str(c.get("provider") or "unknown")
        step = str(c.get("step") or "unknown")
        by_provider[prov] = round(by_provider.get(prov, 0.0) + u, 6)
        by_step[step] = round(by_step.get(step, 0.0) + u, 6)
        input_tokens += _int(c.get("input_tokens"))
        output_tokens += _int(c.get("output_tokens"))
        search_queries += _int(c.get("search_queries"))
    return {
        "usd": round(usd, 6),
        "by_provider": by_provider,
        "by_step": by_step,
        "calls": len(calls),
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "search_queries": search_queries,
    }


def load_job_usage(job_folder: Path) -> dict[str, Any]:
    path = Path(job_folder) / USAGE_JSON
    if not path.is_file():
        return empty_usage_file()
    try:
        data = load_json(path)
    except (OSError, ValueError, json.JSONDecodeError):
        return empty_usage_file()
    if not isinstance(data.get("calls"), list):
        data["calls"] = []
    data["totals"] = _recompute_totals(data["calls"])
    data.setdefault("pricing_as_of", PRICING_AS_OF)
    return data


def _append_job_unlocked(job_folder: Path, record: dict[str, Any]) -> dict[str, Any]:
    path = Path(job_folder) / USAGE_JSON
    data = load_job_usage(job_folder)
    data["calls"].append(record)
    data["totals"] = _recompute_totals(data["calls"])
    data["pricing_as_of"] = PRICING_AS_OF
    data["updated_at"] = _utc_now()
    atomic_write_json(path, data)
    return data


def _append_ledger_unlocked(record: dict[str, Any]) -> None:
    path = LEDGER_PATH
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            raw = {"pricing_as_of": PRICING_AS_OF, "calls": []}
    else:
        raw = {"pricing_as_of": PRICING_AS_OF, "calls": []}
    if not isinstance(raw.get("calls"), list):
        raw["calls"] = []
    raw["calls"].append(record)
    raw["pricing_as_of"] = PRICING_AS_OF
    raw["updated_at"] = _utc_now()
    raw["totals"] = _recompute_totals(raw["calls"])
    atomic_write_json(path, raw)


def record(
    *,
    provider: str,
    model: str,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cache_read_tokens: int = 0,
    cache_write_tokens: int = 0,
    cache_write_5m_tokens: int = 0,
    cache_write_1h_tokens: int = 0,
    reasoning_tokens: int = 0,
    search_queries: int = 0,
    note: str | None = None,
) -> dict[str, Any] | None:
    """Persist one call. No-op (returns None) if no usage_context is active."""
    ctx = _CTX.get()
    if ctx is None:
        return None

    usd, price_note = estimate_usd(
        model=model,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cache_read_tokens=cache_read_tokens,
        cache_write_tokens=cache_write_tokens,
        cache_write_5m_tokens=cache_write_5m_tokens,
        cache_write_1h_tokens=cache_write_1h_tokens,
        search_queries=search_queries,
    )
    notes = [n for n in (note, price_note) if n]

    record_row: dict[str, Any] = {
        "ts": _utc_now(),
        "job_key": ctx["job_key"],
        "job_folder": str(ctx["job_folder"]),
        "run_id": ctx["run_id"],
        "step": ctx["step"],
        "provider": provider,
        "model": model,
        "input_tokens": int(input_tokens),
        "output_tokens": int(output_tokens),
        "cache_read_tokens": int(cache_read_tokens),
        "cache_write_tokens": int(cache_write_tokens),
        "cache_write_5m_tokens": int(cache_write_5m_tokens),
        "cache_write_1h_tokens": int(cache_write_1h_tokens),
        "reasoning_tokens": int(reasoning_tokens),
        "search_queries": int(search_queries),
        "usd": usd,
        "pricing_as_of": PRICING_AS_OF,
    }
    if notes:
        record_row["note"] = "; ".join(notes)

    with _LOCK:
        _append_job_unlocked(ctx["job_folder"], record_row)
        _append_ledger_unlocked(record_row)
    _print_line(record_row)
    return record_row


def _print_line(r: dict[str, Any]) -> None:
    parts = [
        f"[usage] {r.get('step')}",
        f"{r.get('provider')}/{r.get('model')}",
        f"in={r.get('input_tokens')}",
        f"out={r.get('output_tokens')}",
    ]
    if r.get("cache_read_tokens"):
        parts.append(f"cache_r={r['cache_read_tokens']}")
    if r.get("reasoning_tokens"):
        parts.append(f"reason={r['reasoning_tokens']}")
    if r.get("search_queries"):
        parts.append(f"search={r['search_queries']}")
    parts.append(f"${r.get('usd'):.4f}")
    print("  ".join(str(p) for p in parts))


# --- extractors from provider response objects ---


def record_anthropic(response: Any, *, model: str, note: str | None = None) -> None:
    usage = getattr(response, "usage", None)
    if usage is None:
        return
    input_tokens = _int(getattr(usage, "input_tokens", 0))
    output_tokens = _int(getattr(usage, "output_tokens", 0))
    cache_read = _int(getattr(usage, "cache_read_input_tokens", 0))
    # cache_creation_input_tokens is the common field; also check nested
    cache_write_5m = _int(getattr(usage, "cache_creation_input_tokens", 0))
    cache_write_1h = 0
    creation = getattr(usage, "cache_creation", None)
    if creation is not None:
        cache_write_5m = _int(getattr(creation, "ephemeral_5m_input_tokens", cache_write_5m))
        cache_write_1h = _int(getattr(creation, "ephemeral_1h_input_tokens", 0))
    served = getattr(response, "model", None) or model
    record(
        provider="anthropic",
        model=str(served),
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cache_read_tokens=cache_read,
        cache_write_5m_tokens=cache_write_5m,
        cache_write_1h_tokens=cache_write_1h,
        note=note,
    )


def record_openai_responses(response: Any, *, model: str, note: str | None = None) -> None:
    usage = getattr(response, "usage", None)
    if usage is None:
        return
    input_tokens = _int(getattr(usage, "input_tokens", 0))
    output_tokens = _int(getattr(usage, "output_tokens", 0))
    cache_read = 0
    cache_write = 0
    reasoning = 0
    details_in = getattr(usage, "input_tokens_details", None)
    if details_in is not None:
        cache_read = _int(getattr(details_in, "cached_tokens", 0))
        cache_write = _int(getattr(details_in, "cache_write_tokens", 0))
    details_out = getattr(usage, "output_tokens_details", None)
    if details_out is not None:
        reasoning = _int(getattr(details_out, "reasoning_tokens", 0))
    served = getattr(response, "model", None) or model
    record(
        provider="openai",
        model=str(served),
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cache_read_tokens=cache_read,
        cache_write_tokens=cache_write,
        reasoning_tokens=reasoning,
        note=note,
    )


def record_openai_chat_completion(
    response: Any, *, model: str, provider: str = "gemini", note: str | None = None
) -> None:
    """OpenAI-compat chat.completions usage (Gemini compat path)."""
    usage = getattr(response, "usage", None)
    if usage is None:
        return
    served = getattr(response, "model", None) or model
    record(
        provider=provider,
        model=str(served),
        input_tokens=_int(getattr(usage, "prompt_tokens", 0)),
        output_tokens=_int(getattr(usage, "completion_tokens", 0)),
        note=note,
    )


def record_gemini_native(
    payload: dict[str, Any], *, model: str, note: str | None = None
) -> None:
    meta = payload.get("usageMetadata") or {}
    if not isinstance(meta, dict):
        meta = {}
    input_tokens = _int(meta.get("promptTokenCount"))
    # candidates + thoughts billed as output
    candidates = _int(meta.get("candidatesTokenCount"))
    thoughts = _int(meta.get("thoughtsTokenCount"))
    output_tokens = candidates + thoughts
    cache_read = _int(meta.get("cachedContentTokenCount"))
    search_queries = _count_gemini_search_queries(payload)
    served = payload.get("modelVersion") or model
    record(
        provider="gemini",
        model=str(served),
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cache_read_tokens=cache_read,
        reasoning_tokens=thoughts,
        search_queries=search_queries,
        note=note,
    )


def _count_gemini_search_queries(payload: dict[str, Any]) -> int:
    candidates = payload.get("candidates") or []
    if not candidates or not isinstance(candidates[0], dict):
        return 0
    gm = candidates[0].get("groundingMetadata") or {}
    if not isinstance(gm, dict):
        return 0
    queries = gm.get("webSearchQueries")
    if isinstance(queries, list):
        return len(queries)
    # Fallback: count grounding chunks that look like search
    chunks = gm.get("groundingChunks") or []
    if isinstance(chunks, list) and chunks:
        return len(chunks)
    return 0


def format_job_summary(job_folder: Path) -> str:
    """Multi-line cost summary for one job (or empty string if no usage)."""
    data = load_job_usage(job_folder)
    calls = data.get("calls") or []
    if not calls:
        return ""
    key = job_folder_key(Path(job_folder))
    totals = data.get("totals") or {}
    lines = [f"=== Cost for {key} ==="]
    by_step = totals.get("by_step") or {}
    # Preserve first-seen step order from calls
    seen: list[str] = []
    for c in calls:
        s = str(c.get("step") or "?")
        if s not in seen:
            seen.append(s)
    for step in seen:
        usd = float(by_step.get(step, 0.0))
        # provider hint: majority provider for that step
        provs: dict[str, float] = {}
        for c in calls:
            if c.get("step") == step:
                p = str(c.get("provider") or "?")
                provs[p] = provs.get(p, 0.0) + float(c.get("usd") or 0)
        prov = max(provs, key=provs.get) if provs else "?"
        lines.append(f"{step:<22} {prov:<10} ${usd:.4f}")
    bp = totals.get("by_provider") or {}
    parts = " / ".join(f"{p} ${v:.4f}" for p, v in sorted(bp.items()))
    lines.append(f"Total ${float(totals.get('usd') or 0):.4f}   ({parts})")
    if data.get("pricing_as_of"):
        lines.append(f"(pricing as of {data['pricing_as_of']}; estimate)")
    return "\n".join(lines)


def print_job_summary(job_folder: Path) -> None:
    text = format_job_summary(job_folder)
    if text:
        print()
        print(text)


def load_ledger() -> dict[str, Any]:
    if not LEDGER_PATH.is_file():
        return {"pricing_as_of": PRICING_AS_OF, "totals": _recompute_totals([]), "calls": []}
    try:
        raw = json.loads(LEDGER_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"pricing_as_of": PRICING_AS_OF, "totals": _recompute_totals([]), "calls": []}
    if not isinstance(raw.get("calls"), list):
        raw["calls"] = []
    raw["totals"] = _recompute_totals(raw["calls"])
    return raw
