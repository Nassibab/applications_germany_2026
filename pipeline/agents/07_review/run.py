"""07_review — OpenAI reviews (never Claude) in a fresh conversation each run.

Modes:
  package (default) → review.json (structured)
  cv                 → free-text CV feedback
  letter             → free-text letter feedback

  python agents/07_review/run.py Applications/<Company>-<Job>
  python agents/07_review/run.py Applications/<Company>-<Job> --mode cv
  python agents/07_review/run.py Applications/<Company>-<Job> --mode letter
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
    LETTER_JSON,
    REVIEW_JSON,
    load_env,
    openai_reasoning_model,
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
from llm.clients import openai_client  # noqa: E402
from llm.conversations import (  # noqa: E402
    append_conversation,
    load_session,
    mark_step,
    save_session,
    set_conversation,
    set_latest_scores,
    write_export_for_chat,
)
from llm.usage import usage_context  # noqa: E402

STEP_ID = "07_review"
PROMPT_PACKAGE = _AGENT_DIR / "prompt.txt"
PROMPT_CV = _AGENT_DIR / "prompt_cv.txt"
PROMPT_LETTER = _AGENT_DIR / "prompt_letter.txt"
SCHEMA_PATH = _AGENT_DIR / "schema.json"

MODES = ("package", "cv", "letter")


def _load_text(path: Path, job_folder: Path) -> str:
    return load_prompt(path, job_folder=job_folder)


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


def _load_cv_bullets(job_folder: Path) -> dict[str, Any]:
    path = job_folder / CV_BULLETS_JSON
    if not path.is_file():
        raise FileNotFoundError(f"Missing {CV_BULLETS_JSON}: {path}")
    data = load_json(path)
    if not isinstance(data, dict):
        raise ValueError(f"{CV_BULLETS_JSON} must be a JSON object")
    return data


def _load_letter(job_folder: Path) -> dict[str, Any]:
    path = job_folder / LETTER_JSON
    if not path.is_file():
        raise FileNotFoundError(f"Missing {LETTER_JSON}: {path}")
    data = load_json(path)
    if not isinstance(data, dict):
        raise ValueError(f"{LETTER_JSON} must be a JSON object")
    return data


def bullets_as_prose(bullets: dict[str, Any]) -> str:
    parts: list[str] = []
    for key, value in bullets.items():
        if isinstance(value, list):
            lines = "\n".join(f"- {item}" for item in value)
            parts.append(f"## {key}\n{lines}")
        elif isinstance(value, str) and value.strip():
            parts.append(f"## {key}\n{value.strip()}")
        else:
            parts.append(
                f"## {key}\n{json.dumps(value, ensure_ascii=False, indent=2)}"
            )
    return "\n\n".join(parts)


def letter_as_prose(letter: dict[str, Any]) -> str:
    order = [
        "Why_specific_company_position_and_its_responsibilities",
        "Why_my_previous_experience_prepares_me_for_the_role",
        "How_I_work_learn_and_collaborate",
        "Why_the_company_and_I_are_a_strong_mutual_match",
    ]
    parts: list[str] = []
    for key in order:
        text = str(letter.get(key) or "").strip()
        if text:
            parts.append(f"## {key}\n{text}")
    for key, value in letter.items():
        if key in order:
            continue
        if isinstance(value, str) and value.strip():
            parts.append(f"## {key}\n{value.strip()}")
    return "\n\n".join(parts)


def _openai_fresh(
    *,
    system: str,
    user: str,
    schema: dict[str, Any] | None = None,
) -> str | dict[str, Any]:
    """New OpenAI conversation each call — never Claude, never writer history."""
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]
    model = openai_reasoning_model()
    return openai_client.complete(messages, model=model, schema=schema)


def _log_review_exchange(
    job_folder: Path,
    *,
    system: str,
    user: str,
    assistant: str,
    artifact: str | None = None,
    scores: dict[str, Any] | None = None,
    note: str | None = None,
) -> None:
    session = load_session(job_folder)
    set_conversation(session, STEP_ID, [])
    append_conversation(
        session,
        STEP_ID,
        {"role": "system", "content": system},
        {"role": "user", "content": user},
        {"role": "assistant", "content": assistant},
    )
    mark_step(session, STEP_ID, artifact=artifact, note=note)
    if scores is not None:
        set_latest_scores(session, scores)
    save_session(job_folder, session)
    write_export_for_chat(job_folder, session)


_REFINE_FOOTER = (
    "COPY WHAT YOU WANT INTO REFINE BELOW\n"
    "(Refine uses ONLY what you paste — not this full review.)"
)


def print_review(data: dict[str, Any], *, show_full_json: bool = False) -> None:
    """Important-only digest for package review (scoreboard + priority fixes)."""
    sep = "=" * 72
    print(sep)
    print("PACKAGE REVIEW — IMPORTANT DIGEST (OpenAI)")
    print(sep)
    print(f"Hiring-manager persona: {data.get('inferred_hiring_manager_persona')}")
    print(
        f"CV AI fit: {data.get('cv_ai_fit_score')}/10 | "
        f"CV human skim: {data.get('cv_human_fit_score')}/10"
    )
    print(
        f"Letter recruiter: {data.get('letter_recruiter_score')}/10 | "
        f"Letter HM: {data.get('letter_hiring_manager_score')}/10"
    )
    print(
        f"Package AI: {data.get('package_ai_match_score')}/10 | "
        f"Package human: {data.get('package_human_match_score')}/10"
    )
    print(
        f"Interview outlook: {data.get('interview_outlook')} — "
        f"{data.get('interview_outlook_rationale')}"
    )

    overlaps = data.get("overlap_and_contradictions") or []
    important = [
        item
        for item in overlaps
        if isinstance(item, dict) and item.get("severity") in ("high", "medium")
    ]
    print("\nOverlap / contradictions (high + medium only):")
    if not important:
        if overlaps:
            print("  (none high/medium; only low-severity flags in full review.json)")
        else:
            print("  (none)")
    else:
        for item in important:
            print(
                f"  [{item.get('severity')}] {item.get('where')}: {item.get('what')}"
            )
            fix = str(item.get("fix") or "").strip()
            if fix:
                print(f"    fix: {fix}")

    print("\nHighest-leverage improvements:")
    leverage = data.get("highest_leverage_improvements") or []
    if not leverage:
        print("  (none)")
    else:
        for i, item in enumerate(leverage, 1):
            print(f"  {i}. {item}")

    print("\nTop CV improvements (max 5):")
    cv_items = list(data.get("cv_improvements") or [])[:5]
    if not cv_items:
        print("  (none)")
    else:
        for i, item in enumerate(cv_items, 1):
            print(f"  {i}. {item}")

    print("\nTop cover-letter improvements (max 5):")
    letter_items = list(data.get("cover_letter_improvements") or [])[:5]
    if not letter_items:
        print("  (none)")
    else:
        for i, item in enumerate(letter_items, 1):
            print(f"  {i}. {item}")

    notes = str(data.get("notes") or "").strip()
    if notes:
        print(f"\nNotes: {notes}")

    print(sep)
    print(_REFINE_FOOTER)
    print(sep)

    if show_full_json:
        print(json.dumps(data, ensure_ascii=False, indent=2))


def print_freetext_review(feedback: str, *, label: str) -> None:
    """Print full free-text CV/letter review, then refine-only-paste reminder."""
    sep = "=" * 72
    print(f"\n{sep}")
    print(f"GPT FEEDBACK ({label})")
    print(sep)
    print(feedback.strip())
    print(sep)
    print(_REFINE_FOOTER)
    print(sep)


def run_cv(job_folder: Path) -> str:
    """CV-only OpenAI review (fresh chat). Returns free-text feedback."""
    load_env()
    folder = Path(job_folder).resolve()
    if not folder.is_dir():
        raise FileNotFoundError(f"Job folder not found: {folder}")

    with usage_context(folder, STEP_ID):
        return _run_cv(folder)


def _run_cv(folder: Path) -> str:
    jd = _load_job_description(folder)
    bullets = _load_cv_bullets(folder)
    system = _load_text(PROMPT_CV, folder)
    lang_name = language_label(get_job_language(folder))
    user = (
        f"Review these {lang_name} CV bullets against the job description.\n\n"
        f"## job_description.txt\n{jd}\n\n"
        f"## cv_bullets.json\n{bullets_as_prose(bullets)}\n"
    )
    raw = _openai_fresh(system=system, user=user, schema=None)
    if not isinstance(raw, str):
        raw = json.dumps(raw, ensure_ascii=False, indent=2)
    feedback = raw.strip()
    _log_review_exchange(
        folder,
        system=system,
        user=user,
        assistant=feedback,
        note="cv",
    )
    return feedback


def run_letter(job_folder: Path) -> str:
    """Letter-only OpenAI review (fresh chat). Returns free-text feedback."""
    load_env()
    folder = Path(job_folder).resolve()
    if not folder.is_dir():
        raise FileNotFoundError(f"Job folder not found: {folder}")

    with usage_context(folder, STEP_ID):
        return _run_letter(folder)


def _run_letter(folder: Path) -> str:
    jd = _load_job_description(folder)
    letter = _load_letter(folder)
    system = _load_text(PROMPT_LETTER, folder)
    lang_name = language_label(get_job_language(folder))
    user = (
        f"Review this {lang_name} cover letter against the job description.\n\n"
        f"## job_description.txt\n{jd}\n\n"
        f"## letter.json\n{letter_as_prose(letter)}\n"
    )
    raw = _openai_fresh(system=system, user=user, schema=None)
    if not isinstance(raw, str):
        raw = json.dumps(raw, ensure_ascii=False, indent=2)
    feedback = raw.strip()
    _log_review_exchange(
        folder,
        system=system,
        user=user,
        assistant=feedback,
        note="letter",
    )
    return feedback


def run_package(job_folder: Path) -> dict[str, Any]:
    """Package OpenAI review → review.json (fresh chat, structured)."""
    load_env()
    folder = Path(job_folder).resolve()
    if not folder.is_dir():
        raise FileNotFoundError(f"Job folder not found: {folder}")

    with usage_context(folder, STEP_ID):
        return _run_package(folder)


def _run_package(folder: Path) -> dict[str, Any]:
    jd = _load_job_description(folder)
    bullets = _load_cv_bullets(folder)
    letter = _load_letter(folder)
    system = _load_text(PROMPT_PACKAGE, folder)
    schema = _load_schema()
    lang_name = language_label(get_job_language(folder))
    user = (
        f"Review this {lang_name} application package (CV bullets + cover letter) "
        "against the job description. Return ONLY the JSON object.\n\n"
        f"## job_description.txt\n{jd}\n\n"
        f"## cv_bullets.json\n{bullets_as_prose(bullets)}\n\n"
        f"## letter.json\n{letter_as_prose(letter)}\n"
    )

    raw = _openai_fresh(system=system, user=user, schema=schema)
    if not isinstance(raw, dict):
        raise ValueError(f"Expected JSON object from OpenAI, got {type(raw).__name__}")

    _validate(raw, schema)
    save_json(folder / REVIEW_JSON, raw)

    scores = {
        "cv_ai_fit_score": raw.get("cv_ai_fit_score"),
        "cv_human_fit_score": raw.get("cv_human_fit_score"),
        "letter_recruiter_score": raw.get("letter_recruiter_score"),
        "letter_hiring_manager_score": raw.get("letter_hiring_manager_score"),
        "package_ai_match_score": raw.get("package_ai_match_score"),
        "package_human_match_score": raw.get("package_human_match_score"),
        "interview_outlook": raw.get("interview_outlook"),
    }
    _log_review_exchange(
        folder,
        system=system,
        user=user,
        assistant=json.dumps(raw, ensure_ascii=False),
        artifact=REVIEW_JSON,
        scores=scores,
        note="package",
    )
    return raw


def run(job_folder: Path, *, mode: str = "package") -> str | dict[str, Any]:
    mode = (mode or "package").strip().lower()
    if mode not in MODES:
        raise ValueError(f"Unknown mode {mode!r}; use one of {MODES}")
    if mode == "cv":
        return run_cv(job_folder)
    if mode == "letter":
        return run_letter(job_folder)
    return run_package(job_folder)


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "07_review — OpenAI reviews CV, letter, or full package "
            "(fresh chat; never Claude)"
        )
    )
    parser.add_argument(
        "job_folder",
        help="Path to Applications/<Company>-<Job>/ (relative to own_project/ is OK)",
    )
    parser.add_argument(
        "--mode",
        choices=MODES,
        default="package",
        help="package (default) | cv | letter",
    )
    add_language_argument(parser)
    args = parser.parse_args()
    load_env()
    folder = resolve_job_folder(args.job_folder)
    print(f"Job folder: {folder}")
    apply_cli_language(folder, args.language)
    print(f"Mode: {args.mode} (OpenAI / {openai_reasoning_model()})")

    result = run(folder, mode=args.mode)
    if args.mode == "package":
        assert isinstance(result, dict)
        print_review(result)
        print(f"\nFull review saved: {folder / REVIEW_JSON}")
    else:
        label = "CV" if args.mode == "cv" else "LETTER"
        assert isinstance(result, str)
        print_freetext_review(result, label=label)


if __name__ == "__main__":
    main()
