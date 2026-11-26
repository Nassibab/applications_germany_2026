"""Fill Nassib Aboud - Anschreiben/Lebenslauf 2026.docx from context.json via docxtpl.

Always starts from the Jinja masters under Applications/template_application/
so old job folders (pre-Jinja copies) still fill correctly.

Run alone (needs context.json):
  python steps/g_render_docx.py Applications/Brainlab-Product_Owner_Integrated_OR
"""

from __future__ import annotations

import sys
from pathlib import Path as _Path

_PIPELINE = _Path(__file__).resolve().parents[1]
if str(_PIPELINE) not in sys.path:
    sys.path.insert(0, str(_PIPELINE))

import shutil
from pathlib import Path
from typing import Any, Literal

from docxtpl import DocxTemplate

from config import (
    CONTEXT_JSON,
    COVER_LETTER_NAME,
    CV_NAME,
    cover_letter_template_for,
    cv_template_for,
)
from json_io import load_json
from language import get_job_language

DocsChoice = Literal["cv", "letter", "both"]


def _render_from_master(master: Path, dest: Path, context: dict[str, Any]) -> None:
    if not master.is_file():
        raise FileNotFoundError(f"Master template missing: {master}")
    shutil.copy2(master, dest)
    tpl = DocxTemplate(str(dest))
    tpl.render(context)
    tpl.save(str(dest))
    print(f"Rendered {dest} (from {master.name})")


def run(
    job_folder: Path,
    context: dict[str, Any] | None = None,
    docs: DocsChoice = "both",
) -> None:
    if docs not in ("cv", "letter", "both"):
        raise ValueError(f"docs must be 'cv', 'letter', or 'both'; got {docs!r}")
    context = context if context is not None else load_json(job_folder / CONTEXT_JSON)
    lang = get_job_language(job_folder)
    if docs in ("letter", "both"):
        _render_from_master(
            cover_letter_template_for(lang),
            job_folder / COVER_LETTER_NAME,
            context,
        )
    if docs in ("cv", "both"):
        _render_from_master(
            cv_template_for(lang), job_folder / CV_NAME, context
        )


if __name__ == "__main__":
    from cli import parse_job_folder

    run(parse_job_folder("Render Word docs from context.json"))
