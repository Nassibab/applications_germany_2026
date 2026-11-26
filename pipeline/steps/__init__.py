"""Interactive branch helpers + Word/PDF render (used by run_agents.py).

After 04_cv_draft: auto Lebenslauf.docx, then after_cv_choice.
After 05_letter: auto Anschreiben (+ Lebenslauf), then after_letter_choice.

Render: g_render_docx / finalize_package.render_word_package.
Step 06: finalize_package.run → PDF only from existing Word (h_export_pdf).
"""

from __future__ import annotations

from . import (
    after_cv_choice,
    after_letter_choice,
    finalize_package,
    g_render_docx,
    h_export_pdf,
)

__all__ = [
    "after_cv_choice",
    "after_letter_choice",
    "finalize_package",
    "g_render_docx",
    "h_export_pdf",
]
