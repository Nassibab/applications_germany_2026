"""01_extract — company/header fields → meta.json (Gemini + Google Search).

Via run_agents.py or standalone:

  python agents/01_extract/run.py Applications/Brainlab-Product_Owner_Integrated_OR
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

_AGENT_DIR = Path(__file__).resolve().parent
_PIPELINE = _AGENT_DIR.parents[1]
if str(_PIPELINE) not in sys.path:
    sys.path.insert(0, str(_PIPELINE))

from config import (  # noqa: E402
    JOB_DESCRIPTION_NAME,
    META_JSON,
    gemini_extract_model,
    load_env,
    resolve_job_folder,
)
from json_io import save_json  # noqa: E402
from jsonschema import Draft202012Validator  # noqa: E402
from language import (  # noqa: E402
    add_language_argument,
    apply_cli_language,
    load_prompt,
)
from llm.clients import gemini  # noqa: E402
from llm.conversations import (  # noqa: E402
    append_conversation,
    load_session,
    mark_step,
    save_session,
    set_conversation,
    write_export_for_chat,
)
from llm.usage import usage_context  # noqa: E402

STEP_ID = "01_extract"
PROMPT_PATH = _AGENT_DIR / "prompt.txt"
SCHEMA_PATH = _AGENT_DIR / "schema.json"


def _load_prompt(job_folder: Path) -> str:
    return load_prompt(PROMPT_PATH, job_folder=job_folder)


def _load_schema() -> dict[str, Any]:
    if not SCHEMA_PATH.is_file():
        raise FileNotFoundError(f"Schema missing: {SCHEMA_PATH}")
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    if not isinstance(schema, dict):
        raise ValueError(f"Schema root must be an object: {SCHEMA_PATH}")
    return schema


def _validate(data: dict[str, Any], schema: dict[str, Any]) -> None:
    validator = Draft202012Validator(schema)
    errors = sorted(validator.iter_errors(data), key=lambda e: list(e.path))
    if not errors:
        return
    lines = [f"JSON failed schema {SCHEMA_PATH.name}:"]
    for err in errors[:12]:
        loc = ".".join(str(p) for p in err.path) or "(root)"
        lines.append(f"  - {loc}: {err.message}")
    raise ValueError("\n".join(lines))


def _normalize_keys(data: dict[str, Any]) -> dict[str, Any]:
    """Accept accidental Greeting capitalisation from the model."""
    out = dict(data)
    if "greeting" not in out and "Greeting" in out:
        out["greeting"] = out.pop("Greeting")
    return out


def _load_job_description(job_folder: Path) -> str:
    path = job_folder / JOB_DESCRIPTION_NAME
    if not path.is_file():
        raise FileNotFoundError(f"Missing {JOB_DESCRIPTION_NAME} in {job_folder}")
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        raise ValueError(f"{path} is empty")
    return text


_META_LABELS = (
    ("company_name", "Company"),
    ("company_address", "Address"),
    ("company_plz_city", "PLZ / City"),
    ("application_title", "Title"),
    ("greeting", "Greeting"),
)


def print_meta(data: dict[str, Any]) -> None:
    """Pretty-print cover-letter header fields for the terminal."""
    sep = "=" * 72
    print(f"\n{sep}")
    print("EXTRACTED HEADER — for the top of the Anschreiben")
    print(sep)
    width = max(len(label) for _, label in _META_LABELS)
    for key, label in _META_LABELS:
        value = str(data.get(key) or "").strip() or "(empty)"
        print(f"  {label:<{width}}  {value}")
    extras = [k for k in data if k not in {key for key, _ in _META_LABELS}]
    for key in extras:
        value = str(data.get(key) or "").strip() or "(empty)"
        print(f"  {key:<{width}}  {value}")
    print(sep)


def run(job_folder: Path, job_description: str | None = None) -> dict[str, Any]:
    """Extract header fields; write meta.json; record conversation in session."""
    load_env()
    folder = job_folder.resolve()
    if not folder.is_dir():
        raise FileNotFoundError(f"Job folder not found: {folder}")

    with usage_context(folder, STEP_ID):
        return _run(folder, job_description)


def _run(folder: Path, job_description: str | None) -> dict[str, Any]:
    jd = job_description if job_description is not None else _load_job_description(folder)
    prompt = _load_prompt(folder)
    schema = _load_schema()
    model = gemini_extract_model()

    messages: list[dict[str, Any]] = [
        {"role": "system", "content": prompt},
        {
            "role": "user",
            "content": (
                "Extract the cover-letter header fields from this job description.\n\n"
                f"## job_description.txt\n{jd}\n"
            ),
        },
    ]

    raw = gemini.complete(
        messages,
        model=model,
        schema=schema,
        tools=["google_search"],
    )
    if not isinstance(raw, dict):
        raise ValueError(f"Expected JSON object from Gemini, got {type(raw).__name__}")

    data = _normalize_keys(raw)
    _validate(data, schema)
    save_json(folder / META_JSON, data)

    session = load_session(folder)
    set_conversation(session, STEP_ID, [])
    append_conversation(
        session,
        STEP_ID,
        messages[0],
        messages[1],
        {"role": "assistant", "content": json.dumps(data, ensure_ascii=False)},
    )
    mark_step(session, STEP_ID, artifact=META_JSON)
    save_session(folder, session)
    write_export_for_chat(folder, session)

    print_meta(data)
    return data


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(
        description="01_extract → meta.json (Gemini + Google Search)"
    )
    parser.add_argument(
        "job_folder",
        help="Path to Applications/<Company>-<Job>/ (relative to own_project/ is OK)",
    )
    add_language_argument(parser)
    args = parser.parse_args()
    load_env()
    folder = resolve_job_folder(args.job_folder)
    print(f"Job folder: {folder}")
    apply_cli_language(folder, args.language)
    run(folder)


if __name__ == "__main__":
    main()
