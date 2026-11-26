"""Save / load / validate JSON against schemas."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from config import SCHEMAS_DIR


def load_schema(name: str) -> dict[str, Any]:
    path = SCHEMAS_DIR / name
    if not path.is_file():
        raise FileNotFoundError(f"Schema missing: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def load_schema_path(schema_path: Path) -> dict[str, Any]:
    path = Path(schema_path)
    if not path.is_file():
        raise FileNotFoundError(f"Schema missing: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def _format_errors(label: str, data: dict[str, Any], schema: dict[str, Any]) -> None:
    validator = Draft202012Validator(schema)
    errors = sorted(validator.iter_errors(data), key=lambda e: list(e.path))
    if not errors:
        return
    lines = [f"JSON failed schema {label}:"]
    for err in errors[:12]:
        loc = ".".join(str(p) for p in err.path) or "(root)"
        lines.append(f"  - {loc}: {err.message}")
    # #region agent log
    try:
        import time
        from pathlib import Path

        _path = Path("/Library/Projects/Agents/applications 2026/.cursor/debug-63825e.log")
        payload = {
            "sessionId": "63825e",
            "runId": "post-fix",
            "hypothesisId": "A,B",
            "location": "json_io.py:_format_errors",
            "message": "schema validator errors",
            "data": {
                "label": label,
                "data_keys": list(data.keys()) if isinstance(data, dict) else [],
                "schema_required": list(schema.get("required") or []),
                "schema_properties": list((schema.get("properties") or {}).keys()),
                "error_messages": [e.message for e in errors[:12]],
            },
            "timestamp": int(time.time() * 1000),
        }
        with _path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(payload, ensure_ascii=False) + "\n")
    except OSError:
        pass
    # #endregion
    raise ValueError("\n".join(lines))


def validate(data: dict[str, Any], schema_name: str) -> None:
    _format_errors(schema_name, data, load_schema(schema_name))


def validate_schema(data: dict[str, Any], schema_path: Path) -> None:
    path = Path(schema_path)
    _format_errors(str(path), data, load_schema_path(path))


def atomic_write_json(path: Path, data: Any) -> Path:
    """Write JSON via *.tmp then os.replace (safe for crash mid-write)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    os.replace(tmp, path)
    return path


def save_json(
    path: Path,
    data: dict[str, Any],
    *,
    schema_name: str | None = None,
    schema_path: Path | None = None,
) -> Path:
    if schema_name and schema_path:
        raise ValueError("Pass only one of schema_name or schema_path")
    if schema_name:
        validate(data, schema_name)
    if schema_path:
        validate_schema(data, schema_path)
    atomic_write_json(path, data)
    print(f"Saved {path}")
    return path


def load_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise FileNotFoundError(f"JSON missing: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"JSON root must be an object: {path}")
    return data
