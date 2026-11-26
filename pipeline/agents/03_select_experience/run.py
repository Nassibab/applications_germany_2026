"""03_select_experience — job-specific all_experiences_{N}.md (deletion + motivation).

Via run_agents.py or standalone:

  python agents/03_select_experience/run.py Applications/Celonis-Application_Product_Manager_-_AI_System_Transformations

Always reads all_experiences_1.md (full bank). Writes the next free
all_experiences_{N}.md — never overwrites existing versions.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

_AGENT_DIR = Path(__file__).resolve().parent
_PIPELINE = _AGENT_DIR.parents[1]
if str(_PIPELINE) not in sys.path:
    sys.path.insert(0, str(_PIPELINE))

from config import (  # noqa: E402
    JOB_DESCRIPTION_NAME,
    ensure_job_experiences_1,
    gemini_research_model,
    job_experiences_path,
    load_company_research_for_selector,
    load_env,
    next_job_experiences_n,
    read_job_experiences_1,
    read_static_cv,
    resolve_job_folder,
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

STEP_ID = "03_select_experience"
PROMPT_PATH = _AGENT_DIR / "prompt.txt"

_FENCE_RE = re.compile(
    r"^```(?:markdown|md)?\s*\n(?P<body>.*?)\n```\s*$",
    re.DOTALL | re.IGNORECASE,
)


def _load_prompt() -> str:
    if not PROMPT_PATH.is_file():
        raise FileNotFoundError(f"Prompt missing: {PROMPT_PATH}")
    text = PROMPT_PATH.read_text(encoding="utf-8").strip()
    if not text:
        raise ValueError(f"Prompt is empty: {PROMPT_PATH}")
    return text


def _load_job_description(job_folder: Path) -> str:
    path = job_folder / JOB_DESCRIPTION_NAME
    if not path.is_file():
        raise FileNotFoundError(f"Missing {JOB_DESCRIPTION_NAME} in {job_folder}")
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        raise ValueError(f"{path} is empty")
    return text


def _strip_fences(text: str) -> str:
    stripped = text.strip()
    match = _FENCE_RE.match(stripped)
    if match:
        return match.group("body").strip()
    if stripped.startswith("```") and stripped.endswith("```"):
        lines = stripped.split("\n")
        if len(lines) >= 2:
            return "\n".join(lines[1:-1]).strip()
    return stripped


def _build_user_message(
    *,
    job_description: str,
    experiences: str,
    static_cv: str,
    company_research: dict[str, Any] | None,
) -> str:
    if company_research is None:
        company_block = "company_research: not available"
    else:
        company_block = (
            "## company_research (curated fields only)\n"
            f"{json.dumps(company_research, ensure_ascii=False, indent=2)}"
        )
    return (
        "Create the job-specific experience bank markdown.\n"
        "Follow the system instructions. Return ONLY the edited markdown.\n\n"
        f"## job_description.txt\n{job_description}\n\n"
        f"## all_experiences_1.md (full bank — delete irrelevant parts only)\n"
        f"{experiences}\n\n"
        f"## static_cv_part.JSON (shared; do not modify)\n{static_cv}\n\n"
        f"{company_block}\n"
    )


def run(job_folder: Path, job_description: str | None = None) -> Path:
    """Select job-relevant experiences; write next all_experiences_{N}.md."""
    load_env()
    folder = job_folder.resolve()
    if not folder.is_dir():
        raise FileNotFoundError(f"Job folder not found: {folder}")

    with usage_context(folder, STEP_ID):
        return _run(folder, job_description)


def _run(folder: Path, job_description: str | None) -> Path:
    ensure_job_experiences_1(folder)
    jd = job_description if job_description is not None else _load_job_description(folder)
    bank = read_job_experiences_1(folder)
    static_cv = read_static_cv()
    company_research = load_company_research_for_selector(folder)

    prompt = _load_prompt()
    user = _build_user_message(
        job_description=jd,
        experiences=bank,
        static_cv=static_cv,
        company_research=company_research,
    )
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": prompt},
        {"role": "user", "content": user},
    ]

    model = gemini_research_model()
    raw = gemini.complete(messages, model=model, schema=None)
    if not isinstance(raw, str):
        raise ValueError(f"Expected markdown string from Gemini, got {type(raw).__name__}")
    edited = _strip_fences(raw)
    if not edited.strip():
        raise ValueError("Selector returned empty markdown")

    n = next_job_experiences_n(folder)
    if n < 2:
        n = 2
    out_path = job_experiences_path(folder, n)
    if out_path.is_file():
        raise FileExistsError(
            f"Refusing to overwrite existing experience file: {out_path}"
        )
    out_path.write_text(edited + ("\n" if not edited.endswith("\n") else ""), encoding="utf-8")
    print(f"Saved {out_path}")

    session = load_session(folder)
    set_conversation(session, STEP_ID, [])
    append_conversation(
        session,
        STEP_ID,
        messages[0],
        messages[1],
        {"role": "assistant", "content": edited},
    )
    mark_step(session, STEP_ID, artifact=out_path.name)
    artifacts = session.setdefault("trace", {}).setdefault("artifacts", {})
    if isinstance(artifacts, dict):
        artifacts["all_experiences"] = out_path.name
    save_session(folder, session)
    write_export_for_chat(folder, session)

    print_selection_summary(out_path, edited)
    return out_path


def print_selection_summary(out_path: Path, markdown: str) -> None:
    """Short terminal summary of the trimmed experience file (not full dump)."""
    sep = "=" * 72
    print(f"\n{sep}")
    print(f"RELEVANT EXPERIENCE — {out_path.name}")
    print("  Trimmed portfolio for this job (CV + letter use this file).")
    print(sep)


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "03_select_experience → all_experiences_{N}.md "
            "(reads _1, writes next counter)"
        )
    )
    parser.add_argument(
        "job_folder",
        help="Path to Applications/<Company>-<Job>/ (relative to own_project/ is OK)",
    )
    args = parser.parse_args()
    load_env()
    folder = resolve_job_folder(args.job_folder)
    print(f"Job folder: {folder}")
    path = run(folder)
    print(f"Wrote {path.name} ({path.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
