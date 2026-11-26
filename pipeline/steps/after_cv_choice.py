"""Interactive branch after CV bullets: review / letter / own input.

Nassib Aboud - Lebenslauf 2026.docx is written automatically after each CV
generate/refine. PDF export is pipeline step 06 (after you edit Word).

Run alone (needs cv_bullets.json):
  python steps/after_cv_choice.py Applications/<Company>-<Job>
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path as _Path

_PIPELINE = _Path(__file__).resolve().parents[1]
if str(_PIPELINE) not in sys.path:
    sys.path.insert(0, str(_PIPELINE))

from pathlib import Path
from typing import Any

from config import (
    CONTEXT_JSON,
    CV_BULLETS_JSON,
    CV_NAME,
    META_JSON,
)
from json_io import load_json, save_json
from jump_nav import prompt_jump_step
from ui_io import ui_ask
from steps.g_render_docx import run as render_docx

MENU = f"""
Next step?
  1) Feedback on CV bullets (OpenAI review)
  2) Write cover letter
  3) Re-render {CV_NAME} from JSON
  4) My feedback (adjust with same Claude chat)
  5) Regenerate CV bullets from scratch
  j) Jump to step…
  q) Quit
Choice [1-5 / j / q]: """


def _load_cv_agent():
    """Load agents/04_cv_draft/run.py as a module."""
    path = _PIPELINE / "agents" / "04_cv_draft" / "run.py"
    spec = importlib.util.spec_from_file_location("agent_04_cv_draft", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load CV agent from {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _load_letter_agent():
    """Load agents/05_letter/run.py as a module."""
    path = _PIPELINE / "agents" / "05_letter" / "run.py"
    spec = importlib.util.spec_from_file_location("agent_05_letter", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load letter agent from {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _load_review_agent():
    """Load agents/07_review/run.py as a module."""
    path = _PIPELINE / "agents" / "07_review" / "run.py"
    spec = importlib.util.spec_from_file_location("agent_07_review", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load review agent from {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _prompt_choice() -> str:
    while True:
        raw = ui_ask(
            "choice",
            {
                "message": MENU,
                "valid": ("1", "2", "3", "4", "5", "j", "jump", "q", "quit"),
                "menu": "after_cv",
            },
        )
        if raw in ("1", "2", "3", "4", "5", "j", "jump", "q", "quit"):
            return raw
        print("Please enter 1, 2, 3, 4, 5, j, or q.")


def _read_multiline(prompt: str) -> str:
    return ui_ask("multiline", {"message": prompt})


def _build_cv_context(job_folder: Path) -> dict[str, Any]:
    bullets_path = job_folder / CV_BULLETS_JSON
    if not bullets_path.is_file():
        raise FileNotFoundError(f"Missing {CV_BULLETS_JSON}: {bullets_path}")
    cv_bullets = load_json(bullets_path)
    if not isinstance(cv_bullets, dict):
        raise ValueError(f"{CV_BULLETS_JSON} must be a JSON object")

    meta_path = job_folder / META_JSON
    if not meta_path.is_file():
        return dict(cv_bullets)

    meta = load_json(meta_path)
    if not isinstance(meta, dict):
        return dict(cv_bullets)

    overlap = set(meta) & set(cv_bullets)
    if overlap:
        print(
            f"Warning: skipping meta.json (key clash with cv_bullets: {sorted(overlap)})"
        )
        return dict(cv_bullets)

    return {**meta, **cv_bullets}


def _save_cv_to_word(job_folder: Path) -> Path:
    """Render Nassib Aboud - Lebenslauf 2026.docx only; PDF is pipeline step 06."""
    context = _build_cv_context(job_folder)
    save_json(job_folder / CONTEXT_JSON, context)
    render_docx(job_folder, context=context, docs="cv")
    out = job_folder / CV_NAME
    print(f"Saved CV: {out}")
    return out


def _try_save_cv_to_word(job_folder: Path) -> None:
    try:
        _save_cv_to_word(job_folder)
    except Exception as exc:  # noqa: BLE001
        print(f"Save CV to Word failed: {exc}")


def render_cv_only(job_folder: Path) -> None:
    """Write Lebenslauf.docx from cv_bullets.json; no after-CV menu."""
    folder = Path(job_folder).resolve()
    if not folder.is_dir():
        raise FileNotFoundError(f"Job folder not found: {folder}")
    print(f"\nWriting CV into {CV_NAME}…")
    _try_save_cv_to_word(folder)


def run(job_folder: Path, *, menu: bool = True) -> str:
    """Show menu until letter, quit, or user stops. May refine/regenerate CV.

    When ``menu=False``, only render the Lebenslauf Word file and return ``quit``
    (used by ``run_agents.py --until 04``).
    """
    folder = Path(job_folder).resolve()
    if not folder.is_dir():
        raise FileNotFoundError(f"Job folder not found: {folder}")

    print(f"\nWriting CV into {CV_NAME}…")
    _try_save_cv_to_word(folder)

    if not menu:
        print("Done (CV drafted; skipping after-CV menu).")
        return "quit"

    cv_agent = _load_cv_agent()
    review_agent = _load_review_agent()

    while True:
        choice = _prompt_choice()

        if choice in ("q", "quit"):
            print("Done (CV branch).")
            return "quit"

        if choice in ("j", "jump"):
            jump = prompt_jump_step()
            return jump

        if choice == "1":
            print("\nRequesting OpenAI feedback on CV bullets (fresh chat)…")
            try:
                feedback = review_agent.run_cv(folder)
            except Exception as exc:  # noqa: BLE001
                print(f"Feedback failed: {exc}")
                continue
            sep = "=" * 72
            print(f"\n{sep}")
            print("GPT FEEDBACK (CV)")
            print(sep)
            print(feedback)
            print(sep)
            send = ui_ask(
                "yes_no",
                {
                    "message": "\nSend this feedback to Claude to revise bullets? [y/N]: ",
                    "default": "n",
                },
            ).lower()
            if send in ("y", "yes"):
                print("\nRevising CV bullets with Claude…")
                try:
                    bullets = cv_agent.refine_bullets(folder, feedback)
                except Exception as exc:  # noqa: BLE001
                    print(f"Refine failed: {exc}")
                    continue
                cv_agent.print_bullets(bullets)
                print(f"\nUpdating {CV_NAME}…")
                _try_save_cv_to_word(folder)
            continue

        if choice == "2":
            print("\nStarting cover letter (05_letter)…")
            letter_agent = _load_letter_agent()
            result = letter_agent.run(folder)
            if isinstance(result, str) and result.startswith("jump:"):
                return result
            return "letter"

        if choice == "3":
            _try_save_cv_to_word(folder)
            continue

        if choice == "4":
            feedback = _read_multiline("\nYour feedback for Claude (CV bullets):")
            if not feedback:
                print("No feedback entered; returning to menu.")
                continue
            print("\nRevising CV bullets with Claude…")
            try:
                bullets = cv_agent.refine_bullets(folder, feedback)
            except Exception as exc:  # noqa: BLE001
                print(f"Refine failed: {exc}")
                continue
            cv_agent.print_bullets(bullets)
            print(f"\nUpdating {CV_NAME}…")
            _try_save_cv_to_word(folder)
            continue

        if choice == "5":
            print("\nRegenerating CV bullets…")
            try:
                bullets = cv_agent.run(folder)
            except Exception as exc:  # noqa: BLE001
                print(f"Regenerate failed: {exc}")
                continue
            cv_agent.print_bullets(bullets)
            print(f"\nUpdating {CV_NAME}…")
            _try_save_cv_to_word(folder)
            continue


if __name__ == "__main__":
    from cli import parse_job_folder

    run(parse_job_folder("After-CV branch: review / letter / refine"))
