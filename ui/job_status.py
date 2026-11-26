"""Derive pipeline step badges from existing job-folder artifacts."""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PIPELINE_DIR = PROJECT_ROOT / "pipeline"
SCRAPER_DIR = PROJECT_ROOT / "scraper"
if str(PIPELINE_DIR) not in sys.path:
    sys.path.insert(0, str(PIPELINE_DIR))
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from apps_storage import display_job_path, iter_job_folders, storage_label  # noqa: E402
from config import (  # noqa: E402
    COMPANY_RESEARCH_JSON,
    COVER_LETTER_NAME,
    COVER_LETTER_PDF_NAME,
    CV_BULLETS_JSON,
    CV_NAME,
    CV_PDF_NAME,
    LETTER_JSON,
    META_JSON,
    list_job_experience_versions,
)
from llm.usage import load_job_usage  # noqa: E402
from language import get_job_language  # noqa: E402


def _usage_summary(job_folder: Path) -> dict | None:
    """Compact cost estimate for the UI (None if nothing recorded yet)."""
    data = load_job_usage(job_folder)
    totals = data.get("totals") or {}
    calls = int(totals.get("calls") or 0)
    if calls <= 0:
        return None
    return {
        "usd": float(totals.get("usd") or 0.0),
        "calls": calls,
        "by_provider": dict(totals.get("by_provider") or {}),
        "by_step": dict(totals.get("by_step") or {}),
        "pricing_as_of": data.get("pricing_as_of"),
    }


def step_status(job_folder: Path) -> dict[str, str]:
    """Return step num → 'done' | 'partial' | 'missing'."""
    folder = Path(job_folder)
    status: dict[str, str] = {}

    status["01"] = "done" if (folder / META_JSON).is_file() else "missing"
    status["02"] = (
        "done" if (folder / COMPANY_RESEARCH_JSON).is_file() else "missing"
    )

    versions = list_job_experience_versions(folder)
    if len(versions) >= 2:
        status["03"] = "done"
    elif len(versions) == 1:
        status["03"] = "partial"
    else:
        status["03"] = "missing"

    has_cv_json = (folder / CV_BULLETS_JSON).is_file()
    has_cv_docx = (folder / CV_NAME).is_file()
    if has_cv_json and has_cv_docx:
        status["04"] = "done"
    elif has_cv_json or has_cv_docx:
        status["04"] = "partial"
    else:
        status["04"] = "missing"

    has_letter_json = (folder / LETTER_JSON).is_file()
    has_letter_docx = (folder / COVER_LETTER_NAME).is_file()
    if has_letter_json and has_letter_docx:
        status["05"] = "done"
    elif has_letter_json or has_letter_docx:
        status["05"] = "partial"
    else:
        status["05"] = "missing"

    has_pdfs = (folder / COVER_LETTER_PDF_NAME).is_file() and (
        folder / CV_PDF_NAME
    ).is_file()
    status["06"] = "done" if has_pdfs else "missing"
    return status


def job_summary(job_folder: Path) -> dict:
    folder = Path(job_folder).resolve()
    parts = folder.parts
    company = folder.parent.name if folder.parent else folder.name
    job = folder.name
    if "-" in folder.name and folder.parent.name == "Applications":
        company = folder.name.split("-", 1)[0]
        job = folder.name.split("-", 1)[1]

    label = "local"
    try:
        from apps_storage import applications_search_roots

        for root in applications_search_roots():
            try:
                folder.resolve().relative_to(root.resolve())
                label = storage_label(root)
                break
            except ValueError:
                continue
    except OSError:
        pass

    return {
        "path": str(folder),
        "display_path": display_job_path(folder),
        "storage": label,
        "company": company,
        "job": job,
        "steps": step_status(folder),
        "usage": _usage_summary(folder),
        "language": get_job_language(folder),
    }


def list_jobs() -> list[dict]:
    seen: set[str] = set()
    jobs: list[dict] = []
    for folder in iter_job_folders():
        key = str(folder.resolve())
        if key in seen:
            continue
        seen.add(key)
        jobs.append(job_summary(folder))
    jobs.sort(key=lambda j: (j["company"].casefold(), j["job"].casefold()))
    return jobs


def list_inbox_runs() -> list[dict]:
    from apps_storage import display_job_path, inbox_search_dirs

    if str(SCRAPER_DIR) not in sys.path:
        sys.path.insert(0, str(SCRAPER_DIR))
    from promote_inbox import inbox_item_number, list_inbox_items, parse_job_description  # noqa: E402

    runs: list[dict] = []
    seen: set[str] = set()
    for inbox_root in inbox_search_dirs():
        if not inbox_root.is_dir():
            continue
        for run_dir in sorted(inbox_root.iterdir(), reverse=True):
            if not run_dir.is_dir():
                continue
            key = str(run_dir.resolve())
            if key in seen:
                continue
            seen.add(key)
            items = list_inbox_items(run_dir)
            previews = []
            for item in items[:50]:
                num = inbox_item_number(item)
                try:
                    if item.is_file():
                        text = item.read_text(encoding="utf-8")
                        meta = parse_job_description(text)
                    else:
                        meta = {"title": item.name, "company": "", "url": ""}
                    previews.append(
                        {
                            "number": num,
                            "path": str(item),
                            "title": meta.get("title", ""),
                            "company": meta.get("company", ""),
                            "url": meta.get("url", ""),
                        }
                    )
                except OSError:
                    continue
            runs.append(
                {
                    "path": str(run_dir),
                    "display_path": display_job_path(run_dir),
                    "job_count": len(items),
                    "source": (
                        "stepstone"
                        if run_dir.name.startswith("stepstone_")
                        else "linkedin"
                    ),
                    "jobs": previews,
                }
            )
    return runs


def _first_url_line(path: Path) -> str:
    """Return the first non-comment line from a URL file (or empty)."""
    if not path.is_file():
        return ""
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            return line
    return ""


def scraper_defaults() -> dict[str, str]:
    links_path = SCRAPER_DIR / "links.txt"
    links = ""
    if links_path.is_file():
        links = links_path.read_text(encoding="utf-8")
    return {
        "links_txt": links,
        "search_url_txt": _first_url_line(SCRAPER_DIR / "search_url.txt"),
        "stepstone_url_txt": _first_url_line(SCRAPER_DIR / "stepstone_url.txt"),
    }
