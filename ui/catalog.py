"""Machine-readable catalog of pipeline steps, menus, and scraper modes."""

from __future__ import annotations

PIPELINE_STEPS = [
    {
        "num": "00",
        "id": "scrape",
        "title": "Scrape job",
        "description": "Pull the LinkedIn ad into an application folder.",
    },
    {
        "num": "01",
        "id": "01_extract",
        "title": "Extract letter header",
        "description": "Company address + greeting for the letter.",
    },
    {
        "num": "02",
        "id": "02_research",
        "title": "Research the company",
        "description": "Facts and 'why this company' hooks.",
    },
    {
        "num": "03",
        "id": "03_select_experience",
        "title": "Select relevant experience",
        "description": "Keep only experiences that fit this job.",
    },
    {
        "num": "04",
        "id": "04_cv_draft",
        "title": "Draft CV bullets",
        "description": "Job-specific bullets for the Lebenslauf.",
    },
    {
        "num": "05",
        "id": "05_letter",
        "title": "Draft cover letter",
        "description": "Cover letter draft (you pick the opener).",
    },
    {
        "num": "06",
        "id": "06_finalize",
        "title": "Export PDF from existing Word",
        "description": "Convert Anschreiben/Lebenslauf .docx to PDF (edit Word first).",
    },
]

AFTER_CV_MENU = [
    {"key": "1", "label": "Feedback on CV bullets (OpenAI review)"},
    {"key": "2", "label": "Write cover letter"},
    {"key": "3", "label": "Re-render Lebenslauf from JSON"},
    {"key": "4", "label": "My feedback (adjust with same Claude chat)"},
    {"key": "5", "label": "Regenerate CV bullets from scratch"},
    {"key": "j", "label": "Jump to step…"},
    {"key": "q", "label": "Quit"},
]

AFTER_LETTER_MENU = [
    {"key": "1", "label": "Re-render Word from JSON (Anschreiben + Lebenslauf)"},
    {"key": "2", "label": "Letter feedback (OpenAI) → paste refine"},
    {"key": "3", "label": "Repeat (regenerate letter from scratch)"},
    {"key": "4", "label": "My feedback (adjust with same Claude chat)"},
    {"key": "5", "label": "Package review (OpenAI: CV + letter) → paste refine"},
    {"key": "6", "label": "CV feedback (OpenAI) → paste refine"},
    {"key": "j", "label": "Jump to step…"},
    {"key": "q", "label": "Quit"},
]

STEP_CONFIRM_ACTIONS = [
    {"key": "y", "label": "Run step"},
    {"key": "s", "label": "Skip"},
    {"key": "j", "label": "Jump to step…"},
    {"key": "q", "label": "Quit"},
]

REFINE_TARGET_OPTIONS = [
    {"key": "1", "label": "CV", "value": "cv"},
    {"key": "2", "label": "Cover letter", "value": "letter"},
    {"key": "3", "label": "Both", "value": "both"},
    {"key": "s", "label": "Skip refine", "value": "skip"},
]

OPENER_OPTIONS = [
    {"key": "a", "label": "Option A"},
    {"key": "b", "label": "Option B"},
    {"key": "c", "label": "Both (A + B)"},
]

SCRAPER_MODES = [
    {
        "mode": "A",
        "title": "One job URL + pipeline",
        "description": "Scrape one LinkedIn job and run the interactive pipeline.",
        "cli": "python3 pipeline/run_agents.py --url '…'",
    },
    {
        "mode": "B",
        "title": "Batch scrape (links.txt)",
        "description": "Scrape many job URLs into application folders (no agents).",
        "cli": "python3 scraper/scrape_linkedin.py",
    },
    {
        "mode": "C",
        "title": "Search scrape → inbox",
        "description": "Scrape all jobs from a LinkedIn search URL into _inbox/.",
        "cli": "python3 scraper/scrape_linkedin_search.py",
    },
    {
        "mode": "D",
        "title": "Manual new application",
        "description": "Create folder from starter template; paste job description yourself.",
        "cli": 'python3 scraper/new_application.py "Company" "Job Title"',
    },
    {
        "mode": "stepstone",
        "title": "StepStone search → inbox",
        "description": "Scrape StepStone search/list pages into _inbox/stepstone_…/",
        "cli": "python3 scraper/scrape_stepstone.py",
    },
]


def catalog_dict() -> dict:
    return {
        "pipeline_steps": PIPELINE_STEPS,
        "after_cv_menu": AFTER_CV_MENU,
        "after_letter_menu": AFTER_LETTER_MENU,
        "step_confirm_actions": STEP_CONFIRM_ACTIONS,
        "refine_target_options": REFINE_TARGET_OPTIONS,
        "opener_options": OPENER_OPTIONS,
        "scraper_modes": SCRAPER_MODES,
        "jump_steps": [s["num"] for s in PIPELINE_STEPS if s["num"] != "00"],
    }
