#!/usr/bin/env python3
"""Interactive multi-agent pipeline (scrape → 01 → 02 → 03 → 04 → optional 05 → 06).

Prompts in the terminal before each step so you can review artifacts,
skip, jump to another step (back or forward), or quit.

From own_project/:

  # Mode A: one LinkedIn URL → scrape that job → run agents step by step
  python3 pipeline/run_agents.py --url 'https://www.linkedin.com/jobs/view/…'
  python3 pipeline/run_agents.py   # paste URL or folder when prompted

  # Existing job folder (no scrape)
  python3 pipeline/run_agents.py Applications/<Company>/<Job>
  python3 pipeline/run_agents.py S7/<Company>/<Job> --from 02
  python3 pipeline/run_agents.py Applications/<Company>/<Job> --from 05
  python3 pipeline/run_agents.py Applications/<Company>/<Job> --from 06

  # One-click through CV (no per-step confirm; skip after-CV menu):
  python3 pipeline/run_agents.py Applications/<Company>/<Job> --until 04
  python3 pipeline/run_agents.py --url '…' --until 04

  # Mode B (batch scrape only — no agents): put URLs in scraper/links.txt, then:
  python3 scraper/scrape_linkedin.py

  # Mode C (search scrape → inbox text only; promote later):
  python3 scraper/scrape_linkedin_search.py
  python3 scraper/promote_inbox.py Applications/_inbox/<run_id> --numbers 1,3,5

Steps:
  00 scrape          LinkedIn URL → <root>/<Company>/<Job>/
  01 extract         → meta.json
  02 research        → company_research.json
  03 select          → all_experiences_{N}.md
  04 cv_draft        → cv_bullets.json (+ auto Lebenslauf Word; after_cv_choice)
  05 letter          → letter.json (+ auto Anschreiben Word; also via after_cv option 2)
  06 finalize        → PDF from existing Word (edit .docx first)
"""

from __future__ import annotations

import argparse
import importlib.util
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

PIPELINE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = PIPELINE_DIR.parent
SCRAPER_DIR = PROJECT_ROOT / "scraper"

if str(PIPELINE_DIR) not in sys.path:
    sys.path.insert(0, str(PIPELINE_DIR))

from config import display_job_path, load_env, resolve_job_folder  # noqa: E402
from jump_nav import is_jump, parse_jump, prompt_jump_step  # noqa: E402
from language import add_language_argument, ensure_output_language  # noqa: E402
from ui_io import ui_ask  # noqa: E402

StepFn = Callable[[Path], Any]

# (step_num, agent_folder, human_title, one-line blurb)
STEPS: list[tuple[str, str, str, str]] = [
    ("01", "01_extract", "Extract letter header", "Company address + greeting for the letter."),
    ("02", "02_research", "Research the company", "Facts and 'why this company' hooks."),
    ("03", "03_select_experience", "Select relevant experience", "Keep only experiences that fit this job."),
    ("04", "04_cv_draft", "Draft CV bullets", "Job-specific bullets for the Lebenslauf."),
    ("05", "05_letter", "Draft cover letter", "Cover letter draft (you pick the opener)."),
]

# Sentinel index: run step 06 (finalize), not an agent in STEPS.
FINALIZE_IDX = len(STEPS)

_PIPELINE_INTRO_SHOWN = False


def _print_pipeline_intro() -> None:
    """One-time compact overview."""
    global _PIPELINE_INTRO_SHOWN
    if _PIPELINE_INTRO_SHOWN:
        return
    _PIPELINE_INTRO_SHOWN = True
    sep = "=" * 60
    print()
    print(sep)
    print("Application pipeline — Anschreiben + CV for one job")
    print("  00 scrape → 01 header → 02 research → 03 experience")
    print("  → 04 CV → 05 letter → (edit Word) → 06 PDF")
    print("  At each step: Enter=run / s=skip / j=jump / q=quit")
    print(sep)


def _load_agent_run(agent_dir_name: str) -> StepFn:
    agent_path = PIPELINE_DIR / "agents" / agent_dir_name / "run.py"
    if not agent_path.is_file():
        raise FileNotFoundError(f"Agent missing: {agent_path}")
    mod_name = f"pipeline_agent_{agent_dir_name}"
    spec = importlib.util.spec_from_file_location(mod_name, agent_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load {agent_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = module
    spec.loader.exec_module(module)
    run = getattr(module, "run", None)
    if not callable(run):
        raise AttributeError(f"{agent_path} has no runnable run()")
    return run  # type: ignore[return-value]


def _load_agent_module(agent_dir_name: str) -> Any:
    """Load an agent module (for helpers like print_bullets)."""
    agent_path = PIPELINE_DIR / "agents" / agent_dir_name / "run.py"
    if not agent_path.is_file():
        raise FileNotFoundError(f"Agent missing: {agent_path}")
    mod_name = f"pipeline_agent_{agent_dir_name}"
    if mod_name in sys.modules:
        return sys.modules[mod_name]
    spec = importlib.util.spec_from_file_location(mod_name, agent_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load {agent_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = module
    spec.loader.exec_module(module)
    return module


def _prompt(message: str) -> str:
    return ui_ask("line", {"message": message})


def _normalize_step_num(raw: str) -> str:
    """Normalize user/CLI step to 01–06."""
    text = (raw or "").strip()
    if text.isdigit():
        return f"{int(text):02d}"
    aliases = {
        "extract": "01",
        "01_extract": "01",
        "research": "02",
        "02_research": "02",
        "select": "03",
        "03_select_experience": "03",
        "cv": "04",
        "04_cv_draft": "04",
        "letter": "05",
        "05_letter": "05",
        "finalize": "06",
        "finalize_package": "06",
        "pdf": "06",
        "export": "06",
        "06_finalize": "06",
    }
    key = text.casefold()
    if key in aliases:
        return aliases[key]
    raise SystemExit(
        f"Unknown step {raw!r}. Use 01–06 (or extract/research/select/cv/letter/pdf)."
    )


def _confirm_step(
    num: str,
    title: str,
    explanation: str,
    *,
    auto: bool = False,
) -> str:
    """Return 'y' (run), 's' (skip), 'q' (quit), or 'jump:NN'."""
    print()
    print("=" * 60)
    print(f"Step {num} — {title}")
    blurb = explanation.strip()
    if blurb:
        print(f"  {blurb}")
    print("=" * 60)
    if auto:
        print("(auto) Running without confirm…")
        return "y"
    while True:
        action = ui_ask(
            "step_confirm",
            {
                "message": "Run this step? [Enter=yes / s=skip / j=jump / q=quit]: ",
                "step_num": num,
                "title": title,
                "explanation": explanation,
            },
        ).lower()
        if action in ("", "y", "yes"):
            return "y"
        if action in ("s", "skip"):
            return "s"
        if is_jump(action):
            return action
        if action in ("j", "jump"):
            return prompt_jump_step()
        if action in ("q", "quit"):
            return "q"
        print("Please press Enter, s, j, or q.")


def _step_index(step_num: str) -> int:
    """Map 01–05 → STEPS index; 06 → FINALIZE_IDX."""
    if step_num == "06":
        return FINALIZE_IDX
    for i, (num, *_rest) in enumerate(STEPS):
        if num == step_num:
            return i
    raise ValueError(f"Unknown step: {step_num!r}")


def _resolve_start_idx(start_from: str) -> int:
    """Resolve --from / jump target to a loop index (incl. finalize)."""
    if start_from in ("06", "finalize", "finalize_package", "pdf", "export"):
        return FINALIZE_IDX
    for i, (num, name, _title, _expl) in enumerate(STEPS):
        if (
            num == start_from
            or name == start_from
            or name.startswith(f"{start_from}_")
            or start_from in name
        ):
            return i
    raise SystemExit(
        f"Unknown --from {start_from!r}. Use 01, 02, 03, 04, 05, or 06."
    )


def _rel_job(job_folder: Path) -> str:
    return display_job_path(job_folder)


def _ask_linkedin_url() -> str:
    print()
    print("Paste a LinkedIn job URL (/jobs/view/…),")
    print("or a path to an existing Applications/<Company>/<Job>/ folder.")
    while True:
        raw = _prompt("> ")
        if raw:
            return raw
        print("Please enter a URL or folder path.")


def _looks_like_url(value: str) -> bool:
    lower = value.casefold()
    return lower.startswith("http://") or lower.startswith("https://")


def _scrape_job(
    url: str,
    *,
    force: bool,
    auto: bool = False,
) -> tuple[Path, str | None]:
    """Scrape (or reuse) job folder. Optional jump target after confirm."""
    if str(SCRAPER_DIR) not in sys.path:
        sys.path.insert(0, str(SCRAPER_DIR))
    from scrape_linkedin import folder_for_url, scrape_single  # noqa: E402

    _print_pipeline_intro()
    while True:
        action = _confirm_step(
            "00",
            "Scrape job",
            f"Pull the LinkedIn ad into an application folder.  URL: {url}",
            auto=auto,
        )
        if action == "q":
            raise SystemExit(0)
        jump_to = parse_jump(action)
        if jump_to is not None:
            existing = folder_for_url(url)
            if existing is None:
                print(
                    "Jump needs an existing folder for this URL; "
                    "run or skip scrape first."
                )
                continue
            print(f"Using existing folder: {_rel_job(existing)}/")
            print(f"Jumping to step {jump_to}…")
            return existing, jump_to
        if action == "s":
            existing = folder_for_url(url)
            if existing is None:
                print("Skip scrape, but no existing folder for this URL.")
                raise SystemExit(1)
            print(f"Using existing folder: {_rel_job(existing)}/")
            return existing, None
        break

    print("Scraping the LinkedIn job ad…")
    try:
        folder = scrape_single(url, force=force)
    except FileNotFoundError as exc:
        msg = str(exc)
        if "Master experience portfolio missing" in msg:
            raise RuntimeError(
                "Scrape dependency missing: master experience portfolio file is required.\n"
                f"{msg}\n"
                "Expected location: "
                "Applications/template_application/"
                "Career_Experience_Portfolio_edited(1).md"
            ) from exc
        raise
    print(f"Job folder: {_rel_job(folder)}/")
    return folder, None


def _resolve_start(
    raw: str | None,
    *,
    url: str | None,
    force: bool,
    auto: bool = False,
) -> tuple[Path, str | None]:
    """Return (job_folder, optional jump-from-scrape step num)."""
    if url:
        return _scrape_job(url, force=force, auto=auto)

    if raw is None:
        _print_pipeline_intro()
        raw = _ask_linkedin_url()

    if _looks_like_url(raw):
        return _scrape_job(raw, force=force, auto=auto)

    folder = resolve_job_folder(raw)
    if not folder.is_dir():
        raise FileNotFoundError(f"Job folder not found: {folder}")
    _print_pipeline_intro()
    print(f"Job folder: {_rel_job(folder)}/")
    return folder, None


def _run_finalize_step(
    job_folder: Path,
    *,
    auto: bool = False,
) -> str | None:
    """Step 06 — export PDFs. Return jump step num, or None when done/quit/skip."""
    from config import COVER_LETTER_NAME, CV_NAME
    from steps.finalize_package import docs_present

    folder = Path(job_folder)
    if docs_present(folder) is None:
        print()
        print(
            f"Skip step 06 (Export PDF): missing {COVER_LETTER_NAME} "
            f"and {CV_NAME}."
        )
        return None

    action = _confirm_step(
        "06",
        "Export PDF from existing Word",
        "Convert Nassib Aboud - Anschreiben/Lebenslauf 2026.docx to PDF "
        "(does not re-fill Word — edit first).",
        auto=auto,
    )
    if action == "q":
        print("Stopped before PDF export.")
        return None
    jump_to = parse_jump(action)
    if jump_to is not None:
        print(f"Jumping to step {jump_to}…")
        return jump_to
    if action == "s":
        print("Skipped: Export PDF.")
        return None

    print("Running: Export PDF…")
    from steps.finalize_package import run as finalize_package

    try:
        paths = finalize_package(job_folder)
    except Exception as exc:  # noqa: BLE001
        print(f"PDF export failed: {exc}")
        return None
    if paths:
        print(f"Exported {len(paths)} PDF(s).")
    return None


def _run_agents(
    job_folder: Path,
    *,
    start_from: str,
    until: str | None = None,
) -> int:
    idx = _resolve_start_idx(start_from)
    # Explicit start/jump to 05 means run letter (do not auto-skip).
    force_letter = idx == _step_index("05") or start_from in (
        "05",
        "05_letter",
        "letter",
    )
    until_num = _normalize_step_num(until) if until else None
    if until_num is not None:
        print(f"Auto-run through step {until_num} (no per-step confirm).")

    _print_pipeline_intro()

    while True:
        if idx >= FINALIZE_IDX:
            if until_num is not None and until_num != "06":
                break
            jump_to = _run_finalize_step(
                job_folder,
                auto=until_num == "06",
            )
            if jump_to is None:
                break
            idx = _step_index(jump_to)
            force_letter = jump_to == "05"
            continue

        num, agent_name, title, explanation = STEPS[idx]

        # Letter is usually started from after_cv_choice option 2; only auto-offer
        # 05 when started/jumped to 05 (or user skipped past CV without letter).
        if agent_name == "05_letter" and not force_letter:
            idx += 1
            continue

        # --until N: stop before running steps after N
        if until_num is not None and int(num) > int(until_num):
            print(f"Reached --until {until_num}; stopping.")
            break

        auto = until_num is not None and int(num) <= int(until_num)
        action = _confirm_step(num, title, explanation, auto=auto)
        if action == "q":
            print("Stopped.")
            return 0
        jump_to = parse_jump(action)
        if jump_to is not None:
            print(f"Jumping to step {jump_to}…")
            idx = _step_index(jump_to)
            force_letter = jump_to == "05"
            continue
        if action == "s":
            print(f"Skipped: {title}.")
            if until_num is not None and num == until_num:
                break
            idx += 1
            continue

        print(f"Running: {title}…")
        run = _load_agent_run(agent_name)
        result = run(job_folder)

        if agent_name == "03_select_experience":
            print(f"Saved trimmed experience file: {Path(result).name}")
        elif agent_name == "01_extract":
            print(f"Saved letter header ({len(result)} fields).")
        elif agent_name == "02_research":
            print(f"Saved company research ({len(result)} fields).")
        elif agent_name == "04_cv_draft":
            print(f"Saved CV bullets ({len(result)} sections).")
            cv_mod = _load_agent_module("04_cv_draft")
            cv_mod.print_bullets(result)
            from steps.after_cv_choice import run as after_cv_choice

            print()
            if until_num is not None:
                after_cv_choice(job_folder, menu=False)
                if int(until_num) <= 4:
                    break
                # --until 05/06: continue without after-CV menu
                force_letter = int(until_num) >= 5
                idx += 1
                continue

            branch = after_cv_choice(job_folder)
            jump_to = parse_jump(branch)
            if jump_to is not None:
                print(f"Jumping to step {jump_to}…")
                idx = _step_index(jump_to)
                force_letter = jump_to == "05"
                continue
            if branch == "letter":
                # 05_letter already ran inside after_cv_choice; go to 06
                idx = FINALIZE_IDX
                continue
            # quit or other → still offer finalize
            idx = FINALIZE_IDX
            continue
        elif agent_name == "05_letter":
            # run() may return letter dict, or jump:NN from after_letter menu
            if isinstance(result, str) and is_jump(result):
                jump_to = parse_jump(result)
                assert jump_to is not None
                print(f"Jumping to step {jump_to}…")
                idx = _step_index(jump_to)
                force_letter = jump_to == "05"
                continue
            if isinstance(result, dict):
                print(f"Saved cover letter ({len(result)} sections).")
            force_letter = False

        if until_num is not None and num == until_num:
            print(f"Finished through step {until_num}.")
            break

        idx += 1

    print()
    print(f"Done. Job folder: {_rel_job(job_folder)}/")
    try:
        from llm.usage import print_job_summary

        print_job_summary(job_folder)
    except Exception as exc:
        print(f"(usage summary skipped: {exc})")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Interactive pipeline: scrape (optional) → 01_extract → "
            "02_research → 03_select_experience → 04_cv_draft "
            "(→ letter via menu or --from 05) → 06 PDF. "
            "Use --until 04 to auto-run extract→CV without confirms."
        )
    )
    parser.add_argument(
        "job_or_url",
        nargs="?",
        default=None,
        help="LinkedIn job URL or Applications/<Company>/<Job>/ (or S7/… / HD/…) path",
    )
    parser.add_argument(
        "--url",
        default="",
        help="LinkedIn job URL (alternative to positional)",
    )
    parser.add_argument(
        "--from",
        dest="start_from",
        default="01",
        metavar="STEP",
        help="First step to run (01–06). Default: 01",
    )
    parser.add_argument(
        "--until",
        dest="until",
        default="",
        metavar="STEP",
        help=(
            "Auto-confirm steps through STEP (01–06), then stop. "
            "With 04: draft CV + Lebenslauf.docx and skip after-CV menu."
        ),
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Re-scrape even if URL is already in the registry",
    )
    add_language_argument(parser)
    args = parser.parse_args(argv)

    load_env()
    start = (args.start_from or "01").strip().lstrip("0") or "0"
    # normalize: "1" → "01", "02" stays, "extract" etc. handled in _run_agents
    if start.isdigit():
        start_from = f"{int(start):02d}"
    else:
        start_from = args.start_from.strip()

    until_raw = (args.until or "").strip()
    until = _normalize_step_num(until_raw) if until_raw else None
    auto = until is not None

    job_folder, scrape_jump = _resolve_start(
        args.job_or_url,
        url=(args.url or "").strip() or None,
        force=args.force,
        auto=auto,
    )
    if scrape_jump is not None:
        start_from = scrape_jump
    ensure_output_language(
        job_folder,
        language=args.language,
        interactive=not auto,
    )
    return _run_agents(job_folder, start_from=start_from, until=until)

if __name__ == "__main__":
    raise SystemExit(main())
