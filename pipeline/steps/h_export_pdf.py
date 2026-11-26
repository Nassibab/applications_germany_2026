"""Export Nassib Aboud - Anschreiben/Lebenslauf 2026.docx to matching PDFs.

On macOS, drives Microsoft Word via AppleScript (reliable layout fidelity).
On Windows, uses docx2pdf (Word COM). Optional LibreOffice fallback elsewhere.

Run alone:
  python steps/h_export_pdf.py Applications/Brainlab-Product_Owner_Integrated_OR
"""

from __future__ import annotations

import platform
import shutil
import subprocess
import sys
from pathlib import Path as _Path

_PIPELINE = _Path(__file__).resolve().parents[1]
if str(_PIPELINE) not in sys.path:
    sys.path.insert(0, str(_PIPELINE))

from pathlib import Path
from typing import Literal

from config import (
    COVER_LETTER_NAME,
    COVER_LETTER_PDF_NAME,
    CV_NAME,
    CV_PDF_NAME,
)

DocsChoice = Literal["cv", "letter", "both"]


def _applescript_escape(path: Path) -> str:
    return str(path).replace("\\", "\\\\").replace('"', '\\"')


def _convert_macos_word(docx_path: Path, pdf_path: Path) -> None:
    """Export via Microsoft Word AppleScript (avoids fragile appscript/docx2pdf)."""
    word_app = Path("/Applications/Microsoft Word.app")
    if not word_app.is_dir():
        raise RuntimeError(
            "Microsoft Word.app not found in /Applications. "
            "Install Word, or convert the .docx files manually."
        )

    doc = _applescript_escape(docx_path)
    pdf = _applescript_escape(pdf_path)
    script = f'''
tell application "Microsoft Word"
  activate
  set docPath to POSIX file "{doc}"
  set pdfPath to POSIX file "{pdf}"
  open docPath
  set theDoc to active document
  save as theDoc file name pdfPath file format format PDF
  close theDoc saving no
end tell
'''
    result = subprocess.run(
        ["osascript", "-e", script],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        err = (result.stderr or result.stdout or "").strip()
        raise RuntimeError(
            f"Word PDF export failed for {docx_path.name}: {err or 'unknown error'}. "
            "Grant Terminal/Cursor Automation access to Microsoft Word "
            "(System Settings → Privacy & Security → Automation)."
        )


def _convert_docx2pdf(docx_path: Path, pdf_path: Path) -> None:
    try:
        from docx2pdf import convert
    except ImportError as exc:
        raise RuntimeError(
            "docx2pdf is not installed. From own_project/: "
            "python -m pip install docx2pdf  (needs Microsoft Word)"
        ) from exc
    convert(str(docx_path), str(pdf_path))


def _convert_libreoffice(docx_path: Path, pdf_path: Path) -> None:
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        mac_soffice = Path(
            "/Applications/LibreOffice.app/Contents/MacOS/soffice"
        )
        soffice = str(mac_soffice) if mac_soffice.is_file() else None
    if not soffice:
        raise RuntimeError("LibreOffice (soffice) not found on PATH.")

    out_dir = pdf_path.parent
    result = subprocess.run(
        [
            soffice,
            "--headless",
            "--convert-to",
            "pdf",
            "--outdir",
            str(out_dir),
            str(docx_path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        err = (result.stderr or result.stdout or "").strip()
        raise RuntimeError(f"LibreOffice PDF export failed: {err or 'unknown error'}")

    produced = out_dir / f"{docx_path.stem}.pdf"
    if produced.resolve() != pdf_path.resolve():
        if not produced.is_file():
            raise RuntimeError(f"LibreOffice did not create {produced}")
        produced.replace(pdf_path)


def _docx_to_pdf(docx_path: Path, pdf_path: Path) -> Path:
    if not docx_path.is_file():
        raise FileNotFoundError(f"Word file missing: {docx_path}")

    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    if pdf_path.exists():
        pdf_path.unlink()

    system = platform.system()
    errors: list[str] = []

    if system == "Darwin":
        try:
            _convert_macos_word(docx_path, pdf_path)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"Word: {exc}")
            try:
                _convert_libreoffice(docx_path, pdf_path)
            except Exception as lo_exc:  # noqa: BLE001
                errors.append(f"LibreOffice: {lo_exc}")
    elif system == "Windows":
        try:
            _convert_docx2pdf(docx_path, pdf_path)
        except Exception as exc:  # noqa: BLE001
            errors.append(str(exc))
    else:
        try:
            _convert_libreoffice(docx_path, pdf_path)
        except Exception as exc:  # noqa: BLE001
            errors.append(str(exc))

    if not pdf_path.is_file():
        detail = " | ".join(errors) if errors else "no converter succeeded"
        raise RuntimeError(f"PDF was not created at {pdf_path}. {detail}")

    print(f"Exported {pdf_path}")
    return pdf_path


def run(
    job_folder: Path,
    docs: DocsChoice = "both",
) -> list[Path]:
    if docs not in ("cv", "letter", "both"):
        raise ValueError(f"docs must be 'cv', 'letter', or 'both'; got {docs!r}")

    folder = Path(job_folder).resolve()
    if not folder.is_dir():
        raise FileNotFoundError(f"Job folder not found: {folder}")

    targets: list[tuple[Path, Path]] = []
    if docs in ("letter", "both"):
        targets.append(
            (folder / COVER_LETTER_NAME, folder / COVER_LETTER_PDF_NAME)
        )
    if docs in ("cv", "both"):
        targets.append((folder / CV_NAME, folder / CV_PDF_NAME))

    exported: list[Path] = []
    for docx_path, pdf_path in targets:
        if not docx_path.is_file():
            print(f"Skip PDF (missing Word file): {docx_path.name}")
            continue
        exported.append(_docx_to_pdf(docx_path, pdf_path))
    return exported


if __name__ == "__main__":
    from cli import parse_job_folder

    run(parse_job_folder("Export Word docs to PDF"))
