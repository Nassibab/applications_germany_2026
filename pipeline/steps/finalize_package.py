"""Finalize application package helpers.

`render_word_package` fills Anschreiben/Lebenslauf from JSON (menus / auto-save).
Pipeline step 06 `run()` exports PDF only from existing Word files (no re-render).

  python steps/finalize_package.py Applications/<Company>-<Job>
"""

from __future__ import annotations

import json
import sys
from pathlib import Path as _Path

_PIPELINE = _Path(__file__).resolve().parents[1]
if str(_PIPELINE) not in sys.path:
    sys.path.insert(0, str(_PIPELINE))

from pathlib import Path
from typing import Any, Literal

from config import (
    CONTEXT_JSON,
    COVER_LETTER_NAME,
    CV_BULLETS_JSON,
    CV_NAME,
    LETTER_JSON,
    META_JSON,
)
from json_io import load_json, save_json
from steps.g_render_docx import run as render_docx
from steps.h_export_pdf import run as export_pdf

DocsChoice = Literal["cv", "letter", "both"]


def build_package_context(job_folder: Path) -> dict[str, Any]:
    """Merge letter + meta + CV bullets into one docxtpl context."""
    folder = Path(job_folder)
    letter_path = folder / LETTER_JSON
    if not letter_path.is_file():
        raise FileNotFoundError(f"Missing {LETTER_JSON}: {letter_path}")
    letter = load_json(letter_path)
    if not isinstance(letter, dict):
        raise ValueError(f"{LETTER_JSON} must be a JSON object")

    context: dict[str, Any] = dict(letter)
    meta_path = folder / META_JSON
    if meta_path.is_file():
        meta = load_json(meta_path)
        if isinstance(meta, dict):
            overlap = set(meta) & set(letter)
            if overlap:
                print(
                    f"Warning: meta/letter key clash {sorted(overlap)}; "
                    "using letter values for clashes."
                )
            context = {**meta, **letter}
        else:
            print(f"Warning: {META_JSON} is not an object; rendering letter body only.")
    else:
        print(f"Warning: {META_JSON} missing; rendering letter body only.")

    ctx_path = folder / CONTEXT_JSON
    if ctx_path.is_file():
        try:
            existing = load_json(ctx_path)
            if isinstance(existing, dict):
                for key, value in existing.items():
                    if key.startswith("bullets_") and key not in context:
                        context[key] = value
        except (OSError, ValueError, json.JSONDecodeError):
            pass

    bullets_path = folder / CV_BULLETS_JSON
    if bullets_path.is_file():
        try:
            bullets = load_json(bullets_path)
            if isinstance(bullets, dict):
                for key, value in bullets.items():
                    if key not in context:
                        context[key] = value
        except (OSError, ValueError, json.JSONDecodeError):
            pass

    return context


def docs_for_context(context: dict[str, Any]) -> DocsChoice:
    if any(k.startswith("bullets_") for k in context):
        return "both"
    return "letter"


def render_word_package(job_folder: Path, context: dict[str, Any] | None = None) -> DocsChoice:
    """Write context.json and render Word docs. Returns which docs were rendered."""
    folder = Path(job_folder).resolve()
    context = context if context is not None else build_package_context(folder)
    docs = docs_for_context(context)
    save_json(folder / CONTEXT_JSON, context)
    render_docx(folder, context=context, docs=docs)
    print(f"Saved cover letter: {folder / COVER_LETTER_NAME}")
    if docs == "both":
        print(f"Saved CV: {folder / CV_NAME}")
    return docs


def docs_present(job_folder: Path) -> DocsChoice | None:
    """Which Word deliverables exist on disk, or None if neither."""
    folder = Path(job_folder)
    has_letter = (folder / COVER_LETTER_NAME).is_file()
    has_cv = (folder / CV_NAME).is_file()
    if has_letter and has_cv:
        return "both"
    if has_letter:
        return "letter"
    if has_cv:
        return "cv"
    return None


def run(job_folder: Path) -> list[Path]:
    """Export PDFs from existing Word docs only (does not re-render from JSON)."""
    folder = Path(job_folder).resolve()
    if not folder.is_dir():
        raise FileNotFoundError(f"Job folder not found: {folder}")

    docs = docs_present(folder)
    if docs is None:
        raise FileNotFoundError(
            f"No Word files to export "
            f"({COVER_LETTER_NAME} / {CV_NAME} missing in {folder})"
        )
    return export_pdf(folder, docs=docs)


if __name__ == "__main__":
    from cli import parse_job_folder

    run(parse_job_folder("Export PDF from existing Word docs"))
