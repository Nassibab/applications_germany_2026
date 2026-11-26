"""08_refine — paste curated feedback into the same Claude writer chats.

Continues 04_cv and/or 05_letter conversations (never a new writer chat).

  python agents/08_refine/run.py Applications/<Company>-<Job> --target letter
  python agents/08_refine/run.py Applications/<Company>-<Job> --target cv --feedback-file note.txt
  python agents/08_refine/run.py Applications/<Company>-<Job> --target both
  # (no --feedback-file → read multiline from stdin until empty line / EOF)
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

_AGENT_DIR = Path(__file__).resolve().parent
_PIPELINE = _AGENT_DIR.parents[1]
if str(_PIPELINE) not in sys.path:
    sys.path.insert(0, str(_PIPELINE))

from config import (  # noqa: E402
    load_env,
    resolve_job_folder,
)
from language import (  # noqa: E402
    add_language_argument,
    apply_cli_language,
    apply_language,
)
from llm.conversations import (  # noqa: E402
    append_conversation,
    load_session,
    mark_step,
    save_session,
    write_export_for_chat,
)
from llm.usage import usage_context  # noqa: E402
from ui_io import ui_ask  # noqa: E402

STEP_ID = "08_refine"
TARGETS = ("cv", "letter", "both")
PROMPT_CV = _AGENT_DIR / "prompt_revise_cv.txt"
PROMPT_LETTER = _AGENT_DIR / "prompt_revise_letter.txt"


def _load_module(agent_dir_name: str, mod_name: str):
    path = _PIPELINE / "agents" / agent_dir_name / "run.py"
    spec = importlib.util.spec_from_file_location(mod_name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _load_prefix(path: Path) -> str:
    if not path.is_file():
        return ""
    return path.read_text(encoding="utf-8").strip()


def wrap_feedback(feedback: str, *, target: str, job_folder: Path) -> str:
    """Prefix pasted user feedback with the revise instruction for that artifact."""
    feedback = feedback.strip()
    if not feedback:
        raise ValueError("Feedback is empty")
    if target == "cv":
        prefix = _load_prefix(PROMPT_CV)
    elif target == "letter":
        prefix = _load_prefix(PROMPT_LETTER)
    else:
        raise ValueError(f"wrap_feedback target must be cv or letter, got {target!r}")
    if prefix:
        prefix = apply_language(prefix, job_folder=job_folder)
        return f"{prefix}\n\n## Feedback to apply\n{feedback}"
    return feedback


def _read_multiline_stdin(prompt: str | None = None) -> str:
    return ui_ask("multiline", {"message": prompt or ""})


def _log_refine(
    job_folder: Path,
    *,
    feedback: str,
    target: str,
    note: str | None = None,
) -> None:
    session = load_session(job_folder)
    # Bookkeeping only — do not wipe prior 08_refine logs; append a short record.
    record = {
        "role": "user",
        "content": json.dumps(
            {"target": target, "feedback": feedback},
            ensure_ascii=False,
        ),
    }
    append_conversation(session, STEP_ID, record)
    mark_step(session, STEP_ID, note=note or target)
    save_session(job_folder, session)
    write_export_for_chat(job_folder, session)


def run(
    job_folder: Path,
    feedback: str,
    target: str,
    *,
    letter_choice: str | None = None,
) -> dict[str, Any]:
    """Apply pasted feedback to cv, letter, or both via same-chat Claude refine.

    ``letter_choice``: ``a`` / ``b`` / ``both``, or None for interactive prompt.
    Returns a dict with keys present for each target run (cv_bullets / letter / draft).
    """
    load_env()
    folder = Path(job_folder).resolve()
    if not folder.is_dir():
        raise FileNotFoundError(f"Job folder not found: {folder}")

    target = (target or "").strip().lower()
    if target not in TARGETS:
        raise ValueError(f"Unknown target {target!r}; use one of {TARGETS}")

    feedback = feedback.strip()
    if not feedback:
        raise ValueError("Feedback is empty")

    with usage_context(folder, STEP_ID):
        return _run(folder, feedback, target, letter_choice=letter_choice)


def _run(
    folder: Path,
    feedback: str,
    target: str,
    *,
    letter_choice: str | None = None,
) -> dict[str, Any]:
    _log_refine(folder, feedback=feedback, target=target)

    results: dict[str, Any] = {"target": target}

    if target in ("cv", "both"):
        cv_agent = _load_module("04_cv_draft", "agent_04_cv_draft")
        wrapped = wrap_feedback(feedback, target="cv", job_folder=folder)
        print("\nRefining CV bullets in existing Claude chat (04_cv)…")
        bullets = cv_agent.refine_bullets(folder, wrapped)
        cv_agent.print_bullets(bullets)
        results["cv_bullets"] = bullets

    if target in ("letter", "both"):
        letter_agent = _load_module("05_letter", "agent_05_letter")
        wrapped = wrap_feedback(feedback, target="letter", job_folder=folder)
        print("\nRefining cover letter in existing Claude chat (05_letter)…")
        draft = letter_agent.refine_draft(folder, wrapped)
        letter_agent.print_draft(draft)
        letter = letter_agent.select_and_save(folder, draft, choice=letter_choice)
        results["draft"] = draft
        results["letter"] = letter

    return results


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "08_refine — paste feedback into the same Claude CV and/or letter chat"
        )
    )
    parser.add_argument(
        "job_folder",
        help="Path to Applications/<Company>-<Job>/",
    )
    parser.add_argument(
        "--target",
        choices=TARGETS,
        required=True,
        help="cv | letter | both",
    )
    parser.add_argument(
        "--feedback-file",
        help="File with curated feedback (otherwise read multiline stdin)",
    )
    parser.add_argument(
        "--choice",
        choices=("a", "b", "both"),
        default=None,
        help="Letter opener choice after refine (skip interactive prompt)",
    )
    add_language_argument(parser)
    args = parser.parse_args()
    load_env()
    folder = resolve_job_folder(args.job_folder)
    print(f"Job folder: {folder}")
    apply_cli_language(folder, args.language)
    print(f"Target: {args.target}")

    if args.feedback_file:
        path = Path(args.feedback_file).expanduser()
        feedback = path.read_text(encoding="utf-8").strip()
    else:
        feedback = _read_multiline_stdin("\nPaste curated feedback for Claude:")

    if not feedback:
        print("No feedback entered; nothing to refine.")
        raise SystemExit(1)

    run(folder, feedback, args.target, letter_choice=args.choice)
    print("\nRefine done.")


if __name__ == "__main__":
    main()
