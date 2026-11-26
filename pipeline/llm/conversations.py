"""Per-job session, message histories, and export_for_chat.json."""

from __future__ import annotations

import json
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from config import (
    COMPANY_INFO_JSON,
    CONVERSATION_KEYS,
    EXPORT_ARTIFACT_FILES,
    EXPORT_FOR_CHAT_JSON,
    JOB_DESCRIPTION_NAME,
    SESSION_JSON,
    latest_job_experiences_path,
    read_latest_job_experiences,
)
from json_io import atomic_write_json, load_json

EXPORT_HINT = (
    "Paste this whole JSON into ChatGPT or Claude. Ask to revise CV bullets, "
    "letter, or both. Keep facts grounded in company_info / experience_map / "
    "all_experiences_*.md / bank constraints described here."
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def load(path: Path) -> list[dict[str, Any]]:
    """Load a message-list JSON file (array of {role, content, ...})."""
    path = Path(path)
    if not path.is_file():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError(f"Message file must be a JSON array: {path}")
    return data


def save(path: Path, messages: list[dict[str, Any]]) -> None:
    """Atomically save a message-list JSON file."""
    atomic_write_json(Path(path), list(messages))


def append(path: Path, *messages: dict[str, Any]) -> list[dict[str, Any]]:
    """Append messages to a message-list file; return the full list."""
    path = Path(path)
    current = load(path)
    current.extend(messages)
    save(path, current)
    return current


def empty_session() -> dict[str, Any]:
    return {
        "output_language": "de",
        "conversations": {key: [] for key in CONVERSATION_KEYS},
        "trace": {
            "steps_done": [],
            "loop_count": 0,
            "updated_at": _utc_now(),
            "artifacts": {
                **{k: v for k, v in EXPORT_ARTIFACT_FILES.items()},
                "all_experiences": "all_experiences_*.md",
                "export_for_chat": EXPORT_FOR_CHAT_JSON,
            },
            "latest_scores": None,
            "timeline": [],
        },
    }


def _normalize_session(raw: dict[str, Any]) -> dict[str, Any]:
    """Fill missing keys so older/partial session files still work."""
    base = empty_session()
    conversations = raw.get("conversations") or {}
    if not isinstance(conversations, dict):
        conversations = {}
    for key in CONVERSATION_KEYS:
        msgs = conversations.get(key, [])
        base["conversations"][key] = list(msgs) if isinstance(msgs, list) else []

    trace_in = raw.get("trace") or {}
    if not isinstance(trace_in, dict):
        trace_in = {}
    trace = base["trace"]
    steps = trace_in.get("steps_done", [])
    trace["steps_done"] = list(steps) if isinstance(steps, list) else []
    trace["loop_count"] = int(trace_in.get("loop_count") or 0)
    trace["updated_at"] = str(trace_in.get("updated_at") or _utc_now())
    artifacts = trace_in.get("artifacts")
    if isinstance(artifacts, dict) and artifacts:
        merged = dict(trace["artifacts"])
        merged.update({k: v for k, v in artifacts.items() if isinstance(v, str)})
        trace["artifacts"] = merged
    trace["latest_scores"] = trace_in.get("latest_scores")
    timeline = trace_in.get("timeline", [])
    trace["timeline"] = list(timeline) if isinstance(timeline, list) else []
    raw_lang = raw.get("output_language")
    if isinstance(raw_lang, str) and raw_lang.strip().lower() in ("en", "english"):
        base["output_language"] = "en"
    else:
        base["output_language"] = "de"
    return base


def load_session(job_folder: Path) -> dict[str, Any]:
    path = Path(job_folder) / SESSION_JSON
    if not path.is_file():
        return empty_session()
    return _normalize_session(load_json(path))


def save_session(job_folder: Path, session: dict[str, Any]) -> Path:
    session = _normalize_session(session)
    session["trace"]["updated_at"] = _utc_now()
    path = Path(job_folder) / SESSION_JSON
    atomic_write_json(path, session)
    print(f"Saved {path}")
    return path


def get_conversation(session: dict[str, Any], key: str) -> list[dict[str, Any]]:
    conv = session.setdefault("conversations", {})
    if key not in conv or not isinstance(conv[key], list):
        conv[key] = []
    return conv[key]


def set_conversation(
    session: dict[str, Any],
    key: str,
    messages: list[dict[str, Any]],
) -> None:
    session.setdefault("conversations", {})[key] = list(messages)


def append_conversation(
    session: dict[str, Any],
    key: str,
    *messages: dict[str, Any],
) -> list[dict[str, Any]]:
    current = get_conversation(session, key)
    current.extend(messages)
    return current


def mark_step(
    session: dict[str, Any],
    step_id: str,
    *,
    artifact: str | None = None,
    note: str | None = None,
    loop: int | None = None,
) -> None:
    trace = session.setdefault("trace", empty_session()["trace"])
    steps = trace.setdefault("steps_done", [])
    if step_id not in steps:
        steps.append(step_id)
    entry: dict[str, Any] = {
        "step": step_id,
        "at": _utc_now(),
        "loop": int(trace.get("loop_count") or 0) if loop is None else int(loop),
    }
    if artifact:
        entry["artifact"] = artifact
    if note:
        entry["note"] = note
    trace.setdefault("timeline", []).append(entry)
    trace["updated_at"] = entry["at"]


def set_loop_count(session: dict[str, Any], n: int) -> None:
    session.setdefault("trace", empty_session()["trace"])["loop_count"] = int(n)


def set_latest_scores(session: dict[str, Any], scores: dict[str, Any] | None) -> None:
    session.setdefault("trace", empty_session()["trace"])["latest_scores"] = scores


def merge_company_info(
    job_folder: Path,
    meta: dict[str, Any],
    research: dict[str, Any],
) -> Path:
    """Write company_info.json = meta + research (research nested under research)."""
    data = {
        **deepcopy(meta),
        "research": deepcopy(research),
    }
    path = Path(job_folder) / COMPANY_INFO_JSON
    atomic_write_json(path, data)
    print(f"Saved {path}")
    return path


def _read_optional_json(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        return load_json(path)
    except (OSError, ValueError, json.JSONDecodeError):
        return None


def write_export_for_chat(
    job_folder: Path,
    session: dict[str, Any] | None = None,
) -> Path:
    """Rebuild export_for_chat.json from session + all available result files."""
    job_folder = Path(job_folder)
    if session is None:
        session = load_session(job_folder)
    else:
        session = _normalize_session(session)

    jd_path = job_folder / JOB_DESCRIPTION_NAME
    job_description = (
        jd_path.read_text(encoding="utf-8") if jd_path.is_file() else ""
    )

    artifacts: dict[str, Any] = {}
    for key, filename in EXPORT_ARTIFACT_FILES.items():
        artifacts[key] = _read_optional_json(job_folder / filename)

    latest_exp = latest_job_experiences_path(job_folder)
    if latest_exp is not None:
        artifacts["all_experiences"] = {
            "filename": latest_exp.name,
            "content": read_latest_job_experiences(job_folder),
        }
    else:
        artifacts["all_experiences"] = None

    trace = session.get("trace") or {}
    export = {
        "hint": EXPORT_HINT,
        "updated_at": str(trace.get("updated_at") or _utc_now()),
        "loop_count": int(trace.get("loop_count") or 0),
        "job_description": job_description,
        "timeline": list(trace.get("timeline") or []),
        "artifacts": artifacts,
        "conversations": deepcopy(session.get("conversations") or {}),
        "latest_scores": trace.get("latest_scores"),
    }

    path = job_folder / EXPORT_FOR_CHAT_JSON
    atomic_write_json(path, export)
    print(f"Saved {path}")
    return path
