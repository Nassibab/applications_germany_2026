"""04_cv_draft — Claude sole CV writer → cv_bullets.json.

Via run_agents.py or standalone:

  python agents/04_cv_draft/run.py Applications/Celonis-Application_Product_Manager_-_AI_System_Transformations
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

_AGENT_DIR = Path(__file__).resolve().parent
_PIPELINE = _AGENT_DIR.parents[1]
if str(_PIPELINE) not in sys.path:
    sys.path.insert(0, str(_PIPELINE))

from config import (  # noqa: E402
    CV_BULLETS_JSON,
    JOB_DESCRIPTION_NAME,
    anthropic_draft_model,
    ensure_job_experiences_1,
    latest_job_experiences_path,
    load_company_research_for_selector,
    load_env,
    read_latest_job_experiences,
    read_static_cv,
    resolve_job_folder,
)
from json_io import load_json, save_json  # noqa: E402
from jsonschema import Draft202012Validator  # noqa: E402
from language import (  # noqa: E402
    add_language_argument,
    apply_cli_language,
    get_job_language,
    language_label,
    load_prompt,
)
from llm.clients import anthropic_client  # noqa: E402
from llm.conversations import (  # noqa: E402
    append_conversation,
    get_conversation,
    load_session,
    mark_step,
    save_session,
    set_conversation,
    write_export_for_chat,
)
from llm.usage import usage_context  # noqa: E402

STEP_ID = "04_cv"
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


def _load_job_description(job_folder: Path) -> str:
    path = job_folder / JOB_DESCRIPTION_NAME
    if not path.is_file():
        raise FileNotFoundError(f"Missing {JOB_DESCRIPTION_NAME} in {job_folder}")
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        raise ValueError(f"{path} is empty")
    return text


def _read_experiences(job_folder: Path) -> tuple[str, str]:
    """Return (markdown text, filename) for the latest all_experiences_N.md."""
    ensure_job_experiences_1(job_folder)
    path = latest_job_experiences_path(job_folder)
    if path is None or not path.is_file():
        raise FileNotFoundError(
            f"No all_experiences_*.md found in {job_folder}"
        )
    text = read_latest_job_experiences(job_folder)
    if text is None or not text.strip():
        raise ValueError(f"{path} is empty")
    return text, path.name


def _build_user_message(
    *,
    job_description: str,
    experiences: str,
    experiences_name: str,
    static_cv: str,
    company_research: dict[str, Any] | None,
    language_name: str,
) -> str:
    if company_research is None:
        company_block = (
            "## company_research\n"
            "**Company background:** not available"
        )
    else:
        company_block = (
            "## company_research (curated fields only)\n"
            "**Company background:**\n"
            f"{json.dumps(company_research, ensure_ascii=False, indent=2)}"
        )
    return (
        f"Create the tailored {language_name} CV bullets for this application.\n"
        "Follow the system instructions. Return ONLY the JSON object.\n\n"
        f"## job_description.txt\n"
        f"**Target job:**\n{job_description}\n\n"
        f"## {experiences_name}\n"
        f"**My background:** (job-local facts — use only these)\n{experiences}\n\n"
        f"## static_cv_part.JSON\n"
        f"**Editable positions:** (shared; role → bullets_* keys; do not modify)\n"
        f"{static_cv}\n\n"
        f"{company_block}\n"
    )


def _call_claude(
    messages: list[dict[str, Any]],
    schema: dict[str, Any],
) -> dict[str, Any]:
    model = anthropic_draft_model()
    raw = anthropic_client.complete(messages, model=model, schema=schema)
    if not isinstance(raw, dict):
        raise ValueError(
            f"Expected JSON object from Claude, got {type(raw).__name__}"
        )
    _validate(raw, schema)
    return raw


def print_bullets(bullets: dict[str, Any]) -> None:
    """Pretty-print CV bullet keys for the terminal."""
    sep = "=" * 72
    mid = "-" * 72
    print(f"\n{sep}")
    print("CV BULLETS — for the Lebenslauf")
    print(sep)
    for key, value in bullets.items():
        print(f"\n[{key}]")
        print(mid)
        if isinstance(value, list):
            for i, bullet in enumerate(value, 1):
                print(f"  {i}. {bullet}")
        else:
            print(f"  {value}")
    print(f"\n{sep}")


def load_bullets(job_folder: Path) -> dict[str, Any]:
    path = Path(job_folder) / CV_BULLETS_JSON
    if not path.is_file():
        raise FileNotFoundError(f"Missing {CV_BULLETS_JSON}: {path}")
    data = load_json(path)
    if not isinstance(data, dict):
        raise ValueError(f"{CV_BULLETS_JSON} must be a JSON object")
    return data


def save_bullets(job_folder: Path, bullets: dict[str, Any]) -> Path:
    path = Path(job_folder) / CV_BULLETS_JSON
    save_json(path, bullets)
    return path


def run(job_folder: Path, job_description: str | None = None) -> dict[str, Any]:
    """Fresh Claude draft; write cv_bullets.json; reset 04_cv conversation."""
    load_env()
    folder = job_folder.resolve()
    if not folder.is_dir():
        raise FileNotFoundError(f"Job folder not found: {folder}")

    with usage_context(folder, STEP_ID):
        return _run(folder, job_description)


def _run(folder: Path, job_description: str | None) -> dict[str, Any]:
    jd = job_description if job_description is not None else _load_job_description(folder)
    experiences, experiences_name = _read_experiences(folder)
    static_cv = read_static_cv()
    company_research = load_company_research_for_selector(folder)

    prompt = _load_prompt(folder)
    schema = _load_schema()
    user = _build_user_message(
        job_description=jd,
        experiences=experiences,
        experiences_name=experiences_name,
        static_cv=static_cv,
        company_research=company_research,
        language_name=language_label(get_job_language(folder)),
    )
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": prompt},
        {"role": "user", "content": user},
    ]

    raw = _call_claude(messages, schema)
    save_bullets(folder, raw)

    session = load_session(folder)
    set_conversation(session, STEP_ID, [])
    append_conversation(
        session,
        STEP_ID,
        messages[0],
        messages[1],
        {"role": "assistant", "content": json.dumps(raw, ensure_ascii=False)},
    )
    mark_step(session, STEP_ID, artifact=CV_BULLETS_JSON)
    save_session(folder, session)
    write_export_for_chat(folder, session)

    return raw


def refine_bullets(job_folder: Path, feedback: str) -> dict[str, Any]:
    """Continue 04_cv conversation with user/GPT feedback; return updated bullets."""
    load_env()
    folder = job_folder.resolve()
    feedback = feedback.strip()
    if not feedback:
        raise ValueError("Feedback is empty")

    # Keep outer 08_refine step when called from refine; otherwise attribute to 04_cv.
    with usage_context(folder, STEP_ID, override=False):
        return _refine_bullets(folder, feedback)


def _refine_bullets(folder: Path, feedback: str) -> dict[str, Any]:
    schema = _load_schema()
    session = load_session(folder)
    history = get_conversation(session, STEP_ID)
    if not history:
        raise RuntimeError(
            "No 04_cv conversation in session.json — run a fresh CV draft first."
        )

    user_msg = {
        "role": "user",
        "content": (
            "Revise the CV bullets JSON based on this feedback. "
            "Return ONLY the full updated JSON object (same keys as before). "
            "Keep facts grounded in the experience bank; do not invent metrics.\n\n"
            f"{feedback}"
        ),
    }
    messages = list(history) + [user_msg]
    raw = _call_claude(messages, schema)
    save_bullets(folder, raw)

    append_conversation(
        session,
        STEP_ID,
        user_msg,
        {"role": "assistant", "content": json.dumps(raw, ensure_ascii=False)},
    )
    mark_step(session, STEP_ID, artifact=CV_BULLETS_JSON, note="refine")
    save_session(folder, session)
    write_export_for_chat(folder, session)
    return raw


def main() -> None:
    parser = argparse.ArgumentParser(
        description="04_cv_draft → cv_bullets.json (Claude sole CV writer)"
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
    data = run(folder)
    print_bullets(data)

    from steps.after_cv_choice import run as after_cv_choice

    after_cv_choice(folder)


if __name__ == "__main__":
    main()
