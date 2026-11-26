"""Paths, models, and env for the fill pipeline."""

from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

import sys

PIPELINE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = PIPELINE_DIR.parent
REPO_ROOT = PROJECT_ROOT.parent

# Shared storage helpers (HD vs local + nested Company/Job).
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
from apps_storage import (  # noqa: E402
    LOCAL_APPLICATIONS_DIR,
    applications_search_roots,
    applications_write_dir,
    describe_write_root,
    display_job_path,
    external_applications_dir,
    external_usable,
    inbox_write_dir,
    iter_job_folders,
    job_folder_key,
    resolve_job_folder as _resolve_job_folder_storage,
    unique_job_folder,
)

# Templates + Mode D starter always stay on the MacBook project tree.
APPLICATIONS_DIR = LOCAL_APPLICATIONS_DIR
TEMPLATE_DIR = APPLICATIONS_DIR / "template_application"
COVER_LETTER_TEMPLATE = TEMPLATE_DIR / "template_cover_letter_notfilled.docx"
CV_TEMPLATE = TEMPLATE_DIR / "template_CV_add_bulletPoints.docx"
COVER_LETTER_TEMPLATE_EN = TEMPLATE_DIR / "cover_letter_template_English_REDONE.docx"
CV_TEMPLATE_EN = TEMPLATE_DIR / "template_CV_add_bulletPoints_EN.docx"
MASTER_EXPERIENCES_PATH = (
    TEMPLATE_DIR / "Career_Experience_Portfolio_edited(1).md"
)
BANK_PATH = MASTER_EXPERIENCES_PATH
STATIC_CV_PATH = TEMPLATE_DIR / "static_cv_part.JSON"
JOB_EXPERIENCES_PREFIX = "all_experiences_"
JOB_EXPERIENCES_SUFFIX = ".md"
ENV_FILE = PROJECT_ROOT / ".env"
PROMPTS_DIR = PIPELINE_DIR / "llm" / "prompts"
SCHEMAS_DIR = PIPELINE_DIR / "schemas"
STEPS_DIR = PIPELINE_DIR / "steps"

JOB_DESCRIPTION_NAME = "job_description.txt"


def _applicant_stem() -> str:
    """Output Word/PDF stem: '{APPLICANT_NAME} - Anschreiben/Lebenslauf 2026'."""
    name = (os.getenv("APPLICANT_NAME") or "Applicant").strip() or "Applicant"
    return name


# Per-job Word deliverables (copied from template_application masters, then filled).
# Override display name via APPLICANT_NAME in .env
COVER_LETTER_NAME = f"{_applicant_stem()} - Anschreiben 2026.docx"
CV_NAME = f"{_applicant_stem()} - Lebenslauf 2026.docx"
COVER_LETTER_PDF_NAME = f"{_applicant_stem()} - Anschreiben 2026.pdf"
CV_PDF_NAME = f"{_applicant_stem()} - Lebenslauf 2026.pdf"

FIT_JSON = "fit.json"
META_JSON = "meta.json"
CV_BULLETS_JSON = "cv_bullets.json"
LETTER_JSON = "letter.json"
CONTEXT_JSON = "context.json"
COMPANY_RESEARCH_JSON = "company_research.json"
COMPANY_INFO_JSON = "company_info.json"
EXPERIENCE_MAP_JSON = "experience_map.json"
REVIEW_JSON = "review.json"
SESSION_JSON = "session.json"
EXPORT_FOR_CHAT_JSON = "export_for_chat.json"
USAGE_JSON = "usage.json"  # per-job LLM token/cost log (append-only)

_JOB_EXPERIENCES_RE = re.compile(
    rf"^{re.escape(JOB_EXPERIENCES_PREFIX)}(\d+){re.escape(JOB_EXPERIENCES_SUFFIX)}$"
)

# Curated company_research.json keys for 03_select_experience
COMPANY_RESEARCH_SELECTOR_KEYS = (
    "company_name",
    "industry",
    "products_services",
    "customers",
    "working_style",
    "values_unique",
    "recent_developments",
)

GEMINI_OPENAI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"

# Conversation keys stored under session.json → conversations
CONVERSATION_KEYS = (
    "01_extract",
    "02_research",
    "03_select_experience",
    "04_cv",
    "05_letter",
    "07_review",
    "08_refine",
)

# Artifact filenames embedded into export_for_chat.json when present.
# all_experiences is handled specially (latest numbered .md, text not JSON).
EXPORT_ARTIFACT_FILES = {
    "company_info": COMPANY_INFO_JSON,
    "experience_map": EXPERIENCE_MAP_JSON,
    "cv_bullets": CV_BULLETS_JSON,
    "letter": LETTER_JSON,
    "review": REVIEW_JSON,
}


def load_env() -> None:
    load_dotenv(ENV_FILE)


def _require_env(name: str) -> str:
    load_env()
    value = (os.getenv(name) or "").strip()
    if not value:
        raise RuntimeError(f"Set {name} in {ENV_FILE}.")
    return value


def nhr_base_url() -> str:
    return (os.getenv("NHR_LLM_BASE_URL") or "").strip().rstrip("/")


def nhr_api_key() -> str:
    return (os.getenv("NHR_LLM_API_KEY") or "").strip()


def cheap_model() -> str:
    model = (os.getenv("CHEAP_MODEL") or "").strip()
    if not model:
        raise RuntimeError(
            f"Set CHEAP_MODEL in {ENV_FILE} (model name on the NHR gateway)."
        )
    return model


def strong_model() -> str:
    model = (os.getenv("STRONG_MODEL") or "").strip()
    if not model:
        raise RuntimeError(
            f"Set STRONG_MODEL in {ENV_FILE} (model name on the NHR gateway)."
        )
    return model


def google_api_key() -> str:
    return _require_env("GOOGLE_API_KEY")


def fallback_google_api_key() -> str | None:
    """Optional second Gemini key when the primary hits auth/quota/overload."""
    load_env()
    for name in ("FALLBACK_GOOGLE_API_KEY", "Fall_Back_Google_API_KEY"):
        value = (os.getenv(name) or "").strip()
        if value:
            return value
    return None


def openai_api_key() -> str:
    return _require_env("OPENAI_API_KEY")


def anthropic_api_key() -> str:
    return _require_env("ANTHROPIC_API_KEY")


def gemini_extract_model() -> str:
    return _require_env("GEMINI_EXTRACT_MODEL")


def gemini_research_model() -> str:
    return _require_env("GEMINI_RESEARCH_MODEL")


def fallback_gemini_model() -> str | None:
    """Optional second Gemini model when the primary hits auth/quota/overload."""
    load_env()
    value = (os.getenv("FALLBACK_GEMINI_MODEL") or "").strip()
    return value or None


def openai_reasoning_model() -> str:
    return _require_env("OPENAI_REASONING_MODEL")


def anthropic_draft_model() -> str:
    return _require_env("ANTHROPIC_DRAFT_MODEL")


def job_experiences_path(job_folder: Path, n: int) -> Path:
    if n < 1:
        raise ValueError(f"Experience version must be >= 1, got {n}")
    return Path(job_folder) / f"{JOB_EXPERIENCES_PREFIX}{n}{JOB_EXPERIENCES_SUFFIX}"


def list_job_experience_versions(job_folder: Path) -> list[int]:
    folder = Path(job_folder)
    if not folder.is_dir():
        return []
    versions: list[int] = []
    for path in folder.iterdir():
        if not path.is_file():
            continue
        match = _JOB_EXPERIENCES_RE.match(path.name)
        if match:
            versions.append(int(match.group(1)))
    return sorted(versions)


def next_job_experiences_n(job_folder: Path) -> int:
    versions = list_job_experience_versions(job_folder)
    if not versions:
        return 1
    return max(versions) + 1


def ensure_job_experiences_1(job_folder: Path) -> Path:
    """Ensure all_experiences_1.md exists (copy from master if missing)."""
    folder = Path(job_folder)
    path = job_experiences_path(folder, 1)
    if path.is_file():
        return path
    if not MASTER_EXPERIENCES_PATH.is_file():
        raise FileNotFoundError(
            f"Master experience portfolio missing: {MASTER_EXPERIENCES_PATH}"
        )
    folder.mkdir(parents=True, exist_ok=True)
    shutil.copy2(MASTER_EXPERIENCES_PATH, path)
    return path


def read_job_experiences_1(job_folder: Path) -> str:
    path = ensure_job_experiences_1(job_folder)
    text = path.read_text(encoding="utf-8")
    if not text.strip():
        raise ValueError(f"{path} is empty")
    return text


def latest_job_experiences_path(job_folder: Path) -> Path | None:
    versions = list_job_experience_versions(job_folder)
    if not versions:
        return None
    return job_experiences_path(job_folder, max(versions))


def read_latest_job_experiences(job_folder: Path) -> str | None:
    path = latest_job_experiences_path(job_folder)
    if path is None or not path.is_file():
        return None
    return path.read_text(encoding="utf-8")


def read_static_cv() -> str:
    if not STATIC_CV_PATH.is_file():
        raise FileNotFoundError(f"Static CV missing: {STATIC_CV_PATH}")
    text = STATIC_CV_PATH.read_text(encoding="utf-8")
    if not text.strip():
        raise ValueError(f"{STATIC_CV_PATH} is empty")
    return text


def load_company_research_for_selector(job_folder: Path) -> dict[str, Any] | None:
    """Curated subset of company_research.json, or None if missing."""
    path = Path(job_folder) / COMPANY_RESEARCH_JSON
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    curated: dict[str, Any] = {}
    for key in COMPANY_RESEARCH_SELECTOR_KEYS:
        if key in data:
            curated[key] = data[key]
    return curated or None


def read_bank() -> str:
    """Read the master experience portfolio (template; never job-local)."""
    if not BANK_PATH.is_file():
        raise FileNotFoundError(f"Experience bank missing: {BANK_PATH}")
    return BANK_PATH.read_text(encoding="utf-8")


def resolve_job_folder(raw: str) -> Path:
    """Resolve Applications/<Company>/<Job>/ (or legacy flat) from cwd / project / HD."""
    return _resolve_job_folder_storage(raw)


def cover_letter_template_for(lang: str | None) -> Path:
    """Jinja cover-letter master for de (default) or en."""
    if (lang or "").strip().lower() == "en":
        return COVER_LETTER_TEMPLATE_EN
    return COVER_LETTER_TEMPLATE


def cv_template_for(lang: str | None) -> Path:
    """Jinja CV master for de (default) or en."""
    if (lang or "").strip().lower() == "en":
        return CV_TEMPLATE_EN
    return CV_TEMPLATE
