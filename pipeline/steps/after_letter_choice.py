"""Interactive branch after cover-letter draft: review / repeat / refine.

Anschreiben (+ Lebenslauf when bullets exist) is written automatically after
each letter generate/refine. PDF export is pipeline step 06 (after you edit Word).

Run alone (needs letter.json + preferably letter_draft.json / session):
  python steps/after_letter_choice.py Applications/<Company>-<Job>
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path as _Path

_PIPELINE = _Path(__file__).resolve().parents[1]
if str(_PIPELINE) not in sys.path:
    sys.path.insert(0, str(_PIPELINE))

from pathlib import Path

from config import REVIEW_JSON
from jump_nav import prompt_jump_step
from ui_io import ui_ask
from steps.finalize_package import render_word_package

MENU = """
Next step?
  1) Re-render Word from JSON (Anschreiben + Lebenslauf)
  2) Letter feedback (OpenAI) → paste refine
  3) Repeat (regenerate letter from scratch)
  4) My feedback (adjust with same Claude chat)
  5) Package review (OpenAI: CV + letter) → paste refine
  6) CV feedback (OpenAI) → paste refine
  j) Jump to step…
  q) Quit
Choice [1-6 / j / q]: """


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


def _load_refine_agent():
    """Load agents/08_refine/run.py as a module."""
    path = _PIPELINE / "agents" / "08_refine" / "run.py"
    spec = importlib.util.spec_from_file_location("agent_08_refine", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load refine agent from {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _prompt_choice() -> str:
    while True:
        raw = ui_ask(
            "choice",
            {
                "message": MENU,
                "valid": (
                    "1",
                    "2",
                    "3",
                    "4",
                    "5",
                    "6",
                    "j",
                    "jump",
                    "q",
                    "quit",
                ),
                "menu": "after_letter",
            },
        )
        if raw in ("1", "2", "3", "4", "5", "6", "j", "jump", "q", "quit"):
            return raw
        print("Please enter 1, 2, 3, 4, 5, 6, j, or q.")


def _read_multiline(prompt: str) -> str:
    return ui_ask("multiline", {"message": prompt})


def _prompt_refine_target() -> str | None:
    """Return cv | letter | both, or None to skip."""
    prompt = (
        "\nApply pasted feedback to?\n"
        "  1) CV\n"
        "  2) Cover letter\n"
        "  3) Both\n"
        "  s) Skip refine\n"
        "Choice [1-3 / s]: "
    )
    while True:
        raw = ui_ask(
            "choice",
            {
                "message": prompt,
                "valid": ("1", "2", "3", "s", "skip", "", "cv", "letter", "both"),
                "menu": "refine_target",
            },
        )
        if raw in ("1", "cv"):
            return "cv"
        if raw in ("2", "letter"):
            return "letter"
        if raw in ("3", "both"):
            return "both"
        if raw in ("s", "skip", ""):
            return None
        print("Please enter 1, 2, 3, or s.")


def _save_letter_to_word(job_folder: Path) -> None:
    """Render Word docs only; PDF export is pipeline step 06."""
    render_word_package(job_folder)


def _try_save_letter_to_word(job_folder: Path) -> None:
    try:
        _save_letter_to_word(job_folder)
    except Exception as exc:  # noqa: BLE001
        print(f"Save letter to Word failed: {exc}")


def _offer_paste_refine(folder: Path, refine_agent) -> None:
    """Paste curated feedback → choose CV/letter/both → same Claude chats."""
    feedback = _read_multiline(
        "\nPaste ONLY the feedback you want Claude to apply "
        "(leave empty to skip refine):"
    )
    if not feedback:
        print("No feedback pasted; skipping refine.")
        return

    target = _prompt_refine_target()
    if target is None:
        print("Refine skipped.")
        return

    try:
        refine_agent.run(folder, feedback, target)
    except Exception as exc:  # noqa: BLE001
        print(f"Refine failed: {exc}")
        return

    print("\nUpdating Word docs from JSON…")
    _try_save_letter_to_word(folder)


def run(job_folder: Path) -> str:
    """Show menu until quit. May regenerate/refine letter in-loop."""
    folder = Path(job_folder).resolve()
    if not folder.is_dir():
        raise FileNotFoundError(f"Job folder not found: {folder}")

    print("\nWriting letter into Word…")
    _try_save_letter_to_word(folder)

    letter_agent = _load_letter_agent()
    review_agent = _load_review_agent()
    refine_agent = _load_refine_agent()

    while True:
        choice = _prompt_choice()

        if choice in ("q", "quit"):
            print("Done (letter branch).")
            return "quit"

        if choice in ("j", "jump"):
            jump = prompt_jump_step()
            return jump

        if choice == "1":
            _try_save_letter_to_word(folder)
            continue

        if choice == "2":
            print("\nRequesting OpenAI letter feedback (fresh chat)…")
            try:
                feedback = review_agent.run_letter(folder)
            except Exception as exc:  # noqa: BLE001
                print(f"Feedback failed: {exc}")
                continue
            review_agent.print_freetext_review(feedback, label="LETTER")
            _offer_paste_refine(folder, refine_agent)
            continue

        if choice == "3":
            print("\nRegenerating cover letter…")
            draft = letter_agent.generate_draft(folder)
            letter_agent.print_draft(draft)
            letter_agent.select_and_save(folder, draft)
            print("\nUpdating Word docs…")
            _try_save_letter_to_word(folder)
            continue

        if choice == "4":
            feedback = _read_multiline("\nYour feedback for Claude:")
            if not feedback:
                print("No feedback entered; returning to menu.")
                continue
            print("\nRevising with Claude…")
            draft = letter_agent.refine_draft(folder, feedback)
            letter_agent.print_draft(draft)
            letter_agent.select_and_save(folder, draft)
            print("\nUpdating Word docs…")
            _try_save_letter_to_word(folder)
            continue

        if choice == "5":
            print("\nRequesting OpenAI package review (CV + letter, fresh chat)…")
            try:
                data = review_agent.run_package(folder)
            except Exception as exc:  # noqa: BLE001
                print(f"Package review failed: {exc}")
                continue
            print()
            review_agent.print_review(data)
            print(f"Full review saved: {folder / REVIEW_JSON}")
            _offer_paste_refine(folder, refine_agent)
            continue

        if choice == "6":
            print("\nRequesting OpenAI CV feedback (fresh chat)…")
            try:
                feedback = review_agent.run_cv(folder)
            except Exception as exc:  # noqa: BLE001
                print(f"Feedback failed: {exc}")
                continue
            review_agent.print_freetext_review(feedback, label="CV")
            _offer_paste_refine(folder, refine_agent)
            continue


if __name__ == "__main__":
    from cli import parse_job_folder

    run(parse_job_folder("After-letter branch: review / repeat / refine"))
