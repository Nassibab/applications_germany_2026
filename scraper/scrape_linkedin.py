#!/usr/bin/env python3
"""LinkedIn job scraper → application folders under Company/Job layout.

Mode B — batch from explicit job URLs (this file):
  python scrape_linkedin.py              # reads scraper/links.txt
  python scrape_linkedin.py links.txt
  python scrape_linkedin.py --check-only
  python scrape_linkedin.py --visible    # on-screen (login / 2FA)
  python scrape_linkedin.py --headless   # true headless (often blocked)

Mode A — one job URL + interactive pipeline (not this file):
  python3 pipeline/run_agents.py --url 'https://www.linkedin.com/jobs/view/…'

Mode C — one search URL → scrape all results into <root>/_inbox/ (not this file):
  python3 scraper/scrape_linkedin_search.py
  python3 scraper/promote_inbox.py …     # later: move chosen jobs into Applications/

Default browser mode is headed but off-screen/minimized (background) so you can
keep working. Use --visible for first login / checkpoints.

Each scraped job creates:
  <root>/<Company>/<Job>/
    job_description.txt
    all_experiences_1.md      (copy of master portfolio)
    {APPLICANT_NAME} - Anschreiben 2026.docx
    {APPLICANT_NAME} - Lebenslauf 2026.docx

<root> is /Volumes/S7/application when S7 is connected (Plan A), else
/Volumes/HD/application (Plan B), else own_project/Applications/.
Templates stay local.

Duplicate URLs are skipped (tracked in scraped_registry.tsv).
Credentials: own_project/.env  (LINKEDIN_EMAIL, LINKEDIN_PASSWORD)
"""

from __future__ import annotations

import argparse
import csv
import fcntl
import json
import os
import random
import re
import shutil
import signal
import sys
import time
import urllib.request
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from bs4 import BeautifulSoup
from dotenv import load_dotenv
from selenium import webdriver
from selenium.common.exceptions import TimeoutException, WebDriverException
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait
from webdriver_manager.chrome import ChromeDriverManager

BrowserMode = str  # "background" | "visible" | "headless"
VALID_BROWSER_MODES = frozenset({"background", "visible", "headless"})

SCRAPER_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRAPER_DIR.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
if str(SCRAPER_DIR) not in sys.path:
    sys.path.insert(0, str(SCRAPER_DIR))

from drivers import (  # noqa: E402
    RunProfileSession,
    prepare_run_profile,
    reclaim_profile,
    start_chrome,
)
from apps_storage import (  # noqa: E402
    LOCAL_APPLICATIONS_DIR,
    applications_write_dir,
    describe_write_root,
    display_job_path,
    inbox_write_dir,
    iter_job_folders,
    job_folder_key,
    resolve_under_applications,
    safe_folder_part,
    unique_job_folder,
)

ENV_FILE = PROJECT_ROOT / ".env"
DEFAULT_PROFILE = SCRAPER_DIR / ".linkedin_profile"
DEFAULT_LINKS = SCRAPER_DIR / "links.txt"
REGISTRY_FILE = SCRAPER_DIR / "scraped_registry.tsv"
REGISTRY_LOCK_FILE = SCRAPER_DIR / "scraped_registry.tsv.lock"
# Remembers which LinkedIn email the saved Chrome profile was last logged in as.
SESSION_EMAIL_FILE = SCRAPER_DIR / ".linkedin_session_email"
# Templates + Mode D starter always on the MacBook project tree.
APPLICATIONS_DIR = LOCAL_APPLICATIONS_DIR
TEMPLATE_DIR = APPLICATIONS_DIR / "template_application"
COVER_LETTER_TEMPLATE = TEMPLATE_DIR / "template_cover_letter_notfilled.docx"
CV_TEMPLATE = TEMPLATE_DIR / "template_CV_add_bulletPoints.docx"
MASTER_EXPERIENCES_PATH = TEMPLATE_DIR / "Career_Experience_Portfolio_edited(1).md"
JOB_DESCRIPTION_NAME = "job_description.txt"
JOB_EXPERIENCES_1_NAME = "all_experiences_1.md"
# Same stems as pipeline/config.py — Word on duplicate; PDF after step 06.
def _applicant_stem() -> str:
    name = (os.getenv("APPLICANT_NAME") or "Applicant").strip() or "Applicant"
    return name


COVER_LETTER_NAME = f"{_applicant_stem()} - Anschreiben 2026.docx"
CV_NAME = f"{_applicant_stem()} - Lebenslauf 2026.docx"

# Prefer inbox_write_dir() — resolves to HD or local at call time.
INBOX_DIR = inbox_write_dir  # callable alias for Mode C imports

REGISTRY_FIELDS = ("url", "company", "title", "folder", "scraped_at")

# Debug logging (NDJSON) for this interactive session.
# Write-only file: lets us inspect runtime evidence after the user reproduces the bug.
_DEBUG_LOG_PATH = Path(
    "/Library/Projects/Agents/applications 2026/.cursor/debug-6987ee.log"
)

def _debug_log(
    hypothesisId: str,
    location: str,
    message: str,
    data: dict[str, object] | None = None,
) -> None:
    """Append one NDJSON log line (best-effort; never raises)."""
    try:
        import json as _json
        import time as _time

        payload = {
            "sessionId": "6987ee",
            "runId": "pre-fix",
            "hypothesisId": hypothesisId,
            "location": location,
            "message": message,
            "data": data or {},
            "timestamp": int(_time.time() * 1000),
        }
        _DEBUG_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with _DEBUG_LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(_json.dumps(payload) + "\n")
    except Exception:
        # Debug logging must never break scraping.
        return

SHOW_MORE_SELECTORS = [
    "button.show-more-less-html__button",
    "button[aria-label*='more' i]",
    "button[aria-label*='Mehr' i]",
    ".jobs-description__footer-button",
    ".jobs-box__show-more-button",
]

DESC_SELECTORS = [
    "div.jobs-description__content",
    "div.jobs-box__html-content",
    "div.show-more-less-html__markup",
    "div.description__text",
    "article.jobs-description__container",
    "div#job-details",
]

DESC_MIN_LENGTH = 200

SEARCH_LIST_MARKERS = (
    "are these results helpful?",
    "how promoted jobs are ranked",
    "99+ results",
)

VIEW_CHROME_MARKERS = (
    "try premium",
    "use ai to assess how you fit",
    "select language",
    "building a team?",
    "see how you compare to",
    "get job alerts for this search",
)

JOB_BODY_SIGNALS = (
    "about the job",
    "über das stellenangebot",
    "about this job",
)

GUEST_JOB_POSTING_URL = "https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{job_id}"

JOB_BODY_WAIT_SELECTORS = [
    "div.show-more-less-html__markup",
    "div.jobs-description__content",
    "div.jobs-box__html-content",
    "div#job-details",
]

COMPANY_SELECTORS = [
    "a.topcard__org-name-link",
    "a.job-details-jobs-unified-top-card__company-name",
    ".job-details-jobs-unified-top-card__company-name a",
    ".topcard__flavor a",
    "a[href*='/company/']",
]

HIRING_TEAM_HEADINGS = (
    "meet the hiring team",
    "lernen sie das hiring-team kennen",
    "lernen sie das einstellungsteam kennen",
)

_DEGREE_RE = re.compile(r"^[•·]\s*(1st|2nd|3rd)$", re.I)
_SKIP_TITLE_RE = re.compile(
    r"^(message|nachricht|job poster|jobposter|connect|verbinden)$",
    re.I,
)


def load_env() -> None:
    load_dotenv(ENV_FILE)


def _mask_email(v: str) -> str:
    if not v:
        return ""
    local, _, domain = v.partition("@")
    return f"{local[:4]}***@{domain}" if domain else f"{v[:4]}***"


def linkedin_credentials() -> tuple[str, str]:
    """Primary LinkedIn account from LINKEDIN_EMAIL / LINKEDIN_PASSWORD."""
    email = (os.getenv("LINKEDIN_EMAIL") or os.getenv("LINKEDIN_USER") or "").strip()
    password = (os.getenv("LINKEDIN_PASSWORD") or "").strip()
    # #region agent log
    try:
        import json as _json
        from pathlib import Path as _Path

        fb = (os.getenv("fallback_email") or os.getenv("FALLBACK_EMAIL") or "").strip()
        payload = {
            "sessionId": "6e4b9c",
            "runId": "post-fix",
            "hypothesisId": "C",
            "location": "linkedin_credentials",
            "message": "credential env keys present (masked)",
            "data": {
                "primary_email_masked": _mask_email(email),
                "has_primary_password": bool(password),
                "fallback_email_masked": _mask_email(fb),
                "has_fallback_password": bool(
                    (
                        os.getenv("fallback_LINKEDIN_PASSWORD")
                        or os.getenv("FALLBACK_LINKEDIN_PASSWORD")
                        or ""
                    ).strip()
                ),
                "uses_fallback_in_return": False,
            },
            "timestamp": int(time.time() * 1000),
        }
        with _Path("/Library/Projects/Agents/applications 2026/.cursor/debug-6e4b9c.log").open(
            "a", encoding="utf-8"
        ) as f:
            f.write(_json.dumps(payload, ensure_ascii=False) + "\n")
    except Exception:
        pass
    # #endregion
    return email, password


def linkedin_fallback_credentials() -> tuple[str, str]:
    """Optional second account; used only if primary login fails."""
    email = (os.getenv("fallback_email") or os.getenv("FALLBACK_EMAIL") or "").strip()
    password = (
        os.getenv("fallback_LINKEDIN_PASSWORD")
        or os.getenv("FALLBACK_LINKEDIN_PASSWORD")
        or ""
    ).strip()
    return email, password


def read_session_email() -> str:
    try:
        if SESSION_EMAIL_FILE.is_file():
            return SESSION_EMAIL_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        pass
    return ""


def write_session_email(email: str) -> None:
    try:
        SESSION_EMAIL_FILE.write_text(email.strip() + "\n", encoding="utf-8")
    except OSError:
        pass


def linkedin_logout(driver: webdriver.Chrome) -> None:
    """End the current LinkedIn session in this Chrome profile."""
    try:
        driver.get("https://www.linkedin.com/m/logout")
        time.sleep(2)
    except WebDriverException:
        pass
    try:
        driver.delete_all_cookies()
    except WebDriverException:
        pass
    try:
        if SESSION_EMAIL_FILE.is_file():
            SESSION_EMAIL_FILE.unlink()
    except OSError:
        pass


def normalize_job_url(url: str) -> str:
    """Turn search-result links with currentJobId into /jobs/view/<id>."""
    parsed = urlparse(url)
    if "/jobs/view/" in (parsed.path or ""):
        job_id = (parsed.path or "").rstrip("/").split("/")[-1]
        if job_id.isdigit():
            return f"https://www.linkedin.com/jobs/view/{job_id}"
        return url

    qs = parse_qs(parsed.query or "")
    job_ids = qs.get("currentJobId") or []
    if job_ids and job_ids[0].isdigit():
        return f"https://www.linkedin.com/jobs/view/{job_ids[0]}"
    return url


def job_id_from_url(url: str) -> str | None:
    normalized = normalize_job_url(url)
    parsed = urlparse(normalized)
    if "/jobs/view/" not in (parsed.path or ""):
        return None
    job_id = (parsed.path or "").rstrip("/").split("/")[-1]
    return job_id if job_id.isdigit() else None


def job_folder_name(company: str, title: str) -> str:
    """Legacy flat name; new folders use unique_job_folder (Company/Job)."""
    return f"{safe_folder_part(company)}-{safe_folder_part(title)}"


def load_links(path: Path) -> list[str]:
    if not path.exists():
        raise FileNotFoundError(
            f"Links file not found: {path}\n"
            "Add one LinkedIn job URL per line, then run:\n"
            f"  python scrape_linkedin.py {path.name}"
        )
    urls: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        urls.append(normalize_job_url(line))
    seen: set[str] = set()
    unique: list[str] = []
    for u in urls:
        if u not in seen:
            seen.add(u)
            unique.append(u)
    return unique


def load_registry() -> list[dict[str, str]]:
    """Load registry rows. Caller should hold registry_lock() when mutating."""
    if not REGISTRY_FILE.exists():
        return []
    rows: list[dict[str, str]] = []
    with REGISTRY_FILE.open(encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f, delimiter="\t")
        for row in reader:
            if row.get("url"):
                rows.append({k: (row.get(k) or "").strip() for k in REGISTRY_FIELDS})
    return rows


def save_registry(rows: list[dict[str, str]]) -> None:
    """Write registry rows. Caller should hold registry_lock()."""
    REGISTRY_FILE.parent.mkdir(parents=True, exist_ok=True)
    with REGISTRY_FILE.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=REGISTRY_FIELDS, delimiter="\t")
        writer.writeheader()
        writer.writerows(rows)


@contextmanager
def registry_lock():
    """Exclusive lock for scraped_registry.tsv read-modify-write."""
    REGISTRY_LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
    with REGISTRY_LOCK_FILE.open("w", encoding="utf-8") as lockf:
        fcntl.flock(lockf.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lockf.fileno(), fcntl.LOCK_UN)


def registry_urls(rows: list[dict[str, str]]) -> set[str]:
    return {normalize_job_url(r["url"]) for r in rows if r.get("url")}


def registry_job_ids(rows: list[dict[str, str]]) -> set[str]:
    ids: set[str] = set()
    for row in rows:
        jid = job_id_from_url(row.get("url", ""))
        if jid:
            ids.add(jid)
    return ids


def find_url_in_applications(url: str) -> Path | None:
    """Scan existing job folders (local + HD, flat + nested) for a matching URL."""
    needle = normalize_job_url(url)
    job_id = job_id_from_url(needle)
    for folder in iter_job_folders():
        jd = folder / JOB_DESCRIPTION_NAME
        try:
            text = jd.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if needle in text:
            return folder
        if job_id and f"/jobs/view/{job_id}" in text:
            return folder
    return None


def duplicate_info(url: str, registry: list[dict[str, str]]) -> tuple[bool, str]:
    """Return (is_duplicate, reason)."""
    normalized = normalize_job_url(url)
    job_id = job_id_from_url(normalized)

    for row in registry:
        reg_url = normalize_job_url(row.get("url", ""))
        if reg_url == normalized:
            folder = row.get("folder") or "?"
            return True, f"already in registry → {folder}"
        if job_id and job_id_from_url(reg_url) == job_id:
            folder = row.get("folder") or "?"
            return True, f"same job ID in registry → {folder}"

    existing = find_url_in_applications(normalized)
    if existing:
        return True, f"folder already exists → {display_job_path(existing)}"

    return False, ""


def filter_urls(
    urls: list[str],
    *,
    force: bool,
) -> tuple[list[str], list[tuple[str, str]]]:
    registry = load_registry()
    pending: list[str] = []
    skipped: list[tuple[str, str]] = []

    for url in urls:
        is_dup, reason = duplicate_info(url, registry)
        if is_dup and not force:
            skipped.append((url, reason))
        else:
            pending.append(url)
    return pending, skipped


def register_job(job: dict[str, str], folder: Path, registry: list[dict[str, str]]) -> None:
    normalized = normalize_job_url(job["url"])
    registry[:] = [r for r in registry if normalize_job_url(r.get("url", "")) != normalized]
    registry.append(
        {
            "url": normalized,
            "company": job["company"],
            "title": job["title"],
            "folder": job_folder_key(folder),
            "scraped_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
    )
    save_registry(registry)


def unique_folder_path(base_name: str) -> Path:
    """Legacy flat unique path under the active write root (prefer unique_job_folder)."""
    root = applications_write_dir()
    path = root / base_name
    if not path.exists():
        return path
    counter = 2
    while True:
        candidate = root / f"{base_name}_{counter}"
        if not candidate.exists():
            return candidate
        counter += 1


def setup_job_folder(job: dict[str, str]) -> Path:
    if not COVER_LETTER_TEMPLATE.exists():
        raise FileNotFoundError(f"Cover letter template missing: {COVER_LETTER_TEMPLATE}")
    if not CV_TEMPLATE.exists():
        raise FileNotFoundError(f"CV template missing: {CV_TEMPLATE}")
    if not MASTER_EXPERIENCES_PATH.exists():
        raise FileNotFoundError(
            f"Master experience portfolio missing: {MASTER_EXPERIENCES_PATH}"
        )

    folder = unique_job_folder(job["company"], job["title"])
    folder.mkdir(parents=True, exist_ok=True)

    hiring_block = (job.get("hiring_team") or "").strip()
    hiring_section = f"HIRING TEAM:\n{hiring_block}\n\n" if hiring_block else ""

    (folder / JOB_DESCRIPTION_NAME).write_text(
        f"Position: {job['title']}\n"
        f"Company: {job['company']}\n"
        f"URL: {job['url']}\n"
        f"{'-' * 40}\n\n"
        f"JOB DESCRIPTION:\n"
        f"{job['description']}\n\n"
        f"{hiring_section}"
        f"{'-' * 40}\n",
        encoding="utf-8",
    )

    # Deliverable names match pipeline/config.py (Word + later PDF stems).
    shutil.copy2(COVER_LETTER_TEMPLATE, folder / COVER_LETTER_NAME)
    shutil.copy2(CV_TEMPLATE, folder / CV_NAME)
    shutil.copy2(MASTER_EXPERIENCES_PATH, folder / JOB_EXPERIENCES_1_NAME)
    return folder


def folder_for_url(url: str) -> Path | None:
    """Return existing Applications folder for this job URL, if any."""
    normalized = normalize_job_url(url.strip())
    if not normalized:
        return None

    registry = load_registry()
    job_id = job_id_from_url(normalized)
    for row in registry:
        reg_url = normalize_job_url(row.get("url", ""))
        folder_name = (row.get("folder") or "").strip()
        if not folder_name:
            continue
        same = reg_url == normalized or (
            job_id is not None and job_id_from_url(reg_url) == job_id
        )
        if same:
            path = resolve_under_applications(folder_name)
            if path is not None:
                return path

    return find_url_in_applications(normalized)


def is_job_view_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    if "linkedin.com" not in (parsed.netloc or ""):
        return False
    return "/jobs/view/" in (parsed.path or "")


def _hide_webdriver(driver: webdriver.Chrome) -> None:
    """Light CDP patch so navigator.webdriver is undefined on new documents."""
    try:
        driver.execute_cdp_cmd(
            "Page.addScriptToEvaluateOnNewDocument",
            {
                "source": (
                    "Object.defineProperty(navigator, 'webdriver', "
                    "{get: () => undefined});"
                )
            },
        )
    except WebDriverException:
        pass


def build_driver(
    *,
    mode: BrowserMode,
    profile_dir: Path,
    reclaim: bool = True,
) -> tuple[webdriver.Chrome, RunProfileSession]:
    """Launch Chrome on a clone of the gold LinkedIn profile (parallel-safe)."""
    if mode not in VALID_BROWSER_MODES:
        raise ValueError(f"Unknown browser mode: {mode!r}")

    gold_profile = profile_dir.expanduser().resolve()
    session = prepare_run_profile(gold_profile)
    run_profile = session.run
    run_profile.mkdir(parents=True, exist_ok=True)
    reclaim_profile(run_profile, kill=reclaim)
    options = Options()
    options.add_argument(f"--user-data-dir={run_profile}")
    options.add_argument("--window-size=1920,1080")
    options.add_argument("--disable-blink-features=AutomationControlled")
    options.add_argument(
        "user-agent=Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
    )
    options.add_experimental_option("excludeSwitches", ["enable-automation"])
    options.add_experimental_option("useAutomationExtension", False)

    if mode == "headless":
        options.add_argument("--headless=new")
    elif mode == "background":
        # Off primary display; minimize after launch so work stays uninterrupted.
        options.add_argument("--window-position=-2400,-2400")

    service = Service(ChromeDriverManager().install())
    driver = start_chrome(service=service, options=options, profile_dir=run_profile)
    _hide_webdriver(driver)

    if mode == "background":
        try:
            driver.minimize_window()
        except WebDriverException:
            pass

    return driver, session


def click_show_more(driver: webdriver.Chrome) -> None:
    for selector in SHOW_MORE_SELECTORS:
        try:
            buttons = driver.find_elements(By.CSS_SELECTOR, selector)
        except WebDriverException:
            continue
        for button in buttons:
            try:
                if button.is_displayed() and button.is_enabled():
                    driver.execute_script("arguments[0].click();", button)
                    time.sleep(0.8)
            except WebDriverException:
                continue


def wait_for_page(driver: webdriver.Chrome, timeout: float = 15.0) -> None:
    try:
        WebDriverWait(driver, timeout).until(
            EC.any_of(
                EC.presence_of_element_located((By.CSS_SELECTOR, "h1")),
                EC.presence_of_element_located(
                    (By.CSS_SELECTOR, "div.show-more-less-html__markup")
                ),
                EC.presence_of_element_located(
                    (By.CSS_SELECTOR, "div.jobs-description__content")
                ),
            )
        )
    except TimeoutException:
        pass


def first_text(soup: BeautifulSoup, selectors: list[str]) -> str | None:
    for selector in selectors:
        tag = soup.select_one(selector)
        if tag:
            text = tag.get_text(" ", strip=True)
            if text:
                return text
    return None


def description_is_real(text: str | None) -> bool:
    """True when scraped text looks like a job body, not search chrome or view shell."""
    cleaned = (text or "").strip()
    if len(cleaned) < DESC_MIN_LENGTH:
        return False
    lower = cleaned.casefold()
    if "description text could not be found" in lower:
        return False
    if any(marker in lower for marker in SEARCH_LIST_MARKERS):
        return False
    has_body = any(signal in lower for signal in JOB_BODY_SIGNALS)
    chrome_hits = sum(1 for marker in VIEW_CHROME_MARKERS if marker in lower)
    if chrome_hits >= 2 and not has_body:
        return False
    if chrome_hits >= 1 and not has_body and len(cleaned) < 2500:
        return False
    if has_body:
        return True
    if chrome_hits == 0 and len(cleaned) >= 400:
        return True
    return False


def extract_description_from_json_ld(soup: BeautifulSoup) -> str:
    for script in soup.find_all("script", type="application/ld+json"):
        if not script.string:
            continue
        try:
            data = json.loads(script.string)
        except (json.JSONDecodeError, TypeError):
            continue
        items = data if isinstance(data, list) else [data]
        for item in items:
            if not isinstance(item, dict) or item.get("@type") != "JobPosting":
                continue
            desc_html = item.get("description") or ""
            if not desc_html:
                continue
            text = BeautifulSoup(desc_html, "html.parser").get_text("\n", strip=True)
            if description_is_real(text):
                return text
    return ""


def extract_description(soup: BeautifulSoup) -> str:
    for selector in DESC_SELECTORS:
        tag = soup.select_one(selector)
        if tag:
            text = tag.get_text("\n", strip=True)
            if description_is_real(text):
                return text

    json_ld = extract_description_from_json_ld(soup)
    if json_ld:
        return json_ld

    return (
        "Description text could not be found. "
        "You may need to log in (visible Chrome), or LinkedIn blocked the page."
    )


def description_from_html(html: str) -> str:
    """Parse description from guest API HTML or a full job page."""
    soup = BeautifulSoup(html, "html.parser")
    for selector in DESC_SELECTORS:
        tag = soup.select_one(selector)
        if tag:
            text = tag.get_text("\n", strip=True)
            if description_is_real(text):
                return text
    return extract_description_from_json_ld(soup)


def scroll_job_detail_pane(driver: webdriver.Chrome) -> None:
    """Scroll window and lazy-column detail panes so the job body hydrates."""
    try:
        driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
    except WebDriverException:
        pass
    time.sleep(0.4)
    for selector in (
        "div[data-testid='lazy-column']",
        "div.jobs-search__job-details",
        "div.jobs-details",
        "div.scaffold-layout__detail",
    ):
        try:
            for el in driver.find_elements(By.CSS_SELECTOR, selector):
                if not el.is_displayed():
                    continue
                driver.execute_script(
                    "arguments[0].scrollTop = arguments[0].scrollHeight;",
                    el,
                )
        except WebDriverException:
            continue
    try:
        driver.execute_script("window.scrollTo(0, 0);")
        time.sleep(0.2)
        driver.execute_script("window.scrollTo(0, document.body.scrollHeight / 2);")
    except WebDriverException:
        pass


def _job_body_visible(driver: webdriver.Chrome) -> bool:
    for selector in JOB_BODY_WAIT_SELECTORS:
        try:
            for el in driver.find_elements(By.CSS_SELECTOR, selector):
                if el.is_displayed() and len((el.text or "").strip()) > 80:
                    return True
        except WebDriverException:
            continue
    try:
        body_text = driver.find_element(By.TAG_NAME, "body").text or ""
        if any(signal in body_text.casefold() for signal in JOB_BODY_SIGNALS):
            return True
    except WebDriverException:
        pass
    return False


def wait_for_job_body(driver: webdriver.Chrome, timeout: float = 8.0) -> bool:
    """Wait for job description body (not just the top-card h1)."""
    scroll_job_detail_pane(driver)
    try:
        WebDriverWait(driver, timeout).until(lambda d: _job_body_visible(d))
        return True
    except TimeoutException:
        scroll_job_detail_pane(driver)
        return _job_body_visible(driver)


def prepare_job_detail_page(driver: webdriver.Chrome, *, body_timeout: float = 8.0) -> None:
    wait_for_page(driver, timeout=10.0)
    wait_for_job_body(driver, timeout=body_timeout)
    click_show_more(driver)


def fetch_guest_job_html(driver: webdriver.Chrome, job_id: str) -> str:
    """Public guest endpoint — classic markup when the logged-in SPA has no body yet."""
    url = GUEST_JOB_POSTING_URL.format(job_id=job_id)
    try:
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
                ),
            },
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.read().decode("utf-8", errors="replace")
    except Exception:
        pass
    try:
        html = driver.execute_async_script(
            """
            const url = arguments[0];
            const done = arguments[arguments.length - 1];
            fetch(url, {credentials: 'omit'})
              .then(r => r.ok ? r.text() : '')
              .then(t => done(t))
              .catch(() => done(''));
            """,
            url,
        )
        return html if isinstance(html, str) else ""
    except WebDriverException:
        return ""


def enrich_job_description(
    driver: webdriver.Chrome,
    job: dict[str, str],
    job_id: str | None,
    *,
    pause: float = 0.0,
) -> dict[str, str]:
    if description_is_real(job.get("description")):
        return job
    jid = job_id or job_id_from_url(job.get("url", ""))
    if not jid:
        return job
    if pause > 0:
        time.sleep(pause)
    guest_html = fetch_guest_job_html(driver, jid)
    if guest_html:
        guest_desc = description_from_html(guest_html)
        if description_is_real(guest_desc):
            enriched = dict(job)
            enriched["description"] = guest_desc
            guest_job = parse_job(guest_html, job.get("url", ""))
            if not enriched.get("hiring_team") and guest_job.get("hiring_team"):
                enriched["hiring_team"] = guest_job["hiring_team"]
            return enriched
    return job


def save_debug_job_html(
    driver: webdriver.Chrome,
    debug_dir: Path | None,
    job_id: str,
    *,
    prefix: str = "debug_job",
) -> None:
    if debug_dir is None:
        return
    debug_dir.mkdir(parents=True, exist_ok=True)
    path = debug_dir / f"{prefix}_{job_id}.html"
    try:
        path.write_text(driver.page_source, encoding="utf-8")
        print(f"  Saved debug HTML → {display_job_path(path)}")
    except (WebDriverException, OSError) as exc:
        print(f"  (could not save debug HTML: {exc})")


def scrape_job_page(
    driver: webdriver.Chrome,
    url: str,
    *,
    job_id: str | None = None,
    pause: float = 2.0,
    debug_dir: Path | None = None,
) -> dict[str, str]:
    """Load a job view page, wait for body, parse, guest-fallback if needed."""
    normalized = normalize_job_url(url)
    jid = job_id or job_id_from_url(normalized) or "unknown"
    prepare_job_detail_page(driver)
    time.sleep(pause)
    job = parse_job(driver.page_source, normalized)
    job["url"] = normalized
    job = enrich_job_description(driver, job, jid if jid != "unknown" else None, pause=0.5)
    if not description_is_real(job.get("description")):
        save_debug_job_html(driver, debug_dir, jid)
    return job


def normalize_profile_url(href: str) -> str | None:
    if not href or "/in/" not in href:
        return None
    if href.startswith("/"):
        href = "https://www.linkedin.com" + href
    parsed = urlparse(href)
    if "linkedin.com" not in (parsed.netloc or "").lower():
        return None
    path = (parsed.path or "").rstrip("/")
    if "/in/" not in path:
        return None
    return f"https://www.linkedin.com{path}"


def _is_hiring_team_heading(text: str) -> bool:
    normalized = " ".join(text.split()).casefold()
    return normalized in HIRING_TEAM_HEADINGS


def _profile_key(url: str) -> str:
    path = urlparse(url).path.rstrip("/").casefold()
    # Drop optional locale suffix like /en
    parts = path.split("/")
    if len(parts) >= 4 and len(parts[-1]) <= 5:
        path = "/".join(parts[:-1])
    return path


def _card_name(card) -> str:
    for link in card.select('a[href*="/in/"]'):
        name = link.get_text(" ", strip=True)
        if name and len(name) < 80 and not _DEGREE_RE.match(name):
            return name
    # Outer card may itself be the profile link with mixed text — take first line-ish chunk
    text = card.get_text("\n", strip=True)
    for line in text.split("\n"):
        line = line.strip()
        if line and not _DEGREE_RE.match(line) and not _SKIP_TITLE_RE.match(line):
            return line
    return ""


def _card_title(card, name: str) -> str:
    skip = {name.casefold()} if name else set()
    for node in card.find_all(["p", "span", "div"]):
        text = node.get_text(" ", strip=True)
        if not text or len(text) > 200:
            continue
        if text.casefold() in skip:
            continue
        if _DEGREE_RE.match(text) or _SKIP_TITLE_RE.match(text):
            continue
        if "/in/" in text.casefold():
            continue
        # Prefer leaf-ish nodes (few nested elements)
        if len(list(node.find_all(True))) > 3:
            continue
        # Skip blocks that still contain the name plus extras
        if name and text.casefold().startswith(name.casefold()) and text.casefold() != name.casefold():
            remainder = text[len(name) :].strip(" •·|-")
            if remainder and not _DEGREE_RE.match(remainder):
                if not _SKIP_TITLE_RE.match(remainder):
                    return remainder
            continue
        if name and name.casefold() in text.casefold():
            continue
        return text
    return ""


def extract_hiring_team(soup: BeautifulSoup) -> list[dict[str, str]]:
    """Parse 'Meet the hiring team' only — not network reach-out people."""
    heading = None
    for tag in soup.find_all(["p", "h2", "h3", "h4", "span", "div"]):
        text = tag.get_text(" ", strip=True)
        if not text or len(text) > 80:
            continue
        if _is_hiring_team_heading(text):
            heading = tag
            break
    if heading is None or heading.parent is None:
        return []

    section = heading.parent
    people: list[dict[str, str]] = []
    seen: set[str] = set()

    # Prefer outer card anchors (profile link wrapping the whole card)
    candidates = []
    for link in section.select('a[href*="/in/"]'):
        url = normalize_profile_url(link.get("href", ""))
        if not url:
            continue
        # Prefer cards that contain nested structure over bare name links
        depth = len(list(link.find_all(True)))
        candidates.append((depth, link, url))
    candidates.sort(key=lambda x: -x[0])

    for _depth, card, url in candidates:
        key = _profile_key(url)
        if key in seen:
            continue
        name = _card_name(card)
        if not name:
            continue
        seen.add(key)
        title = _card_title(card, name)
        people.append({"name": name, "title": title, "url": url})

    return people


def format_hiring_team(people: list[dict[str, str]]) -> str:
    if not people:
        return ""
    lines = []
    for person in people:
        name = person.get("name", "").strip()
        title = person.get("title", "").strip()
        url = person.get("url", "").strip()
        if not name:
            continue
        lines.append(f"- {name} | {title} | {url}")
    return "\n".join(lines)


def parse_job(page_source: str, url: str) -> dict[str, str]:
    soup = BeautifulSoup(page_source, "html.parser")
    page_title = soup.title.string.strip() if soup.title and soup.title.string else ""
    parts = [p.strip() for p in page_title.split("|") if p.strip()]

    title_tag = soup.find("h1")
    title = title_tag.get_text(strip=True) if title_tag else ""
    if not title and parts:
        title = parts[0]
    if not title:
        title = "Unknown Position"

    company = first_text(soup, COMPANY_SELECTORS) or ""
    if not company and len(parts) >= 2:
        company = parts[1] if parts[1].lower() != "linkedin" else ""
    if not company:
        company = "Unknown Company"

    return {
        "title": title,
        "company": company,
        "url": normalize_job_url(url),
        "description": extract_description(soup),
        "hiring_team": format_hiring_team(extract_hiring_team(soup)),
    }


def append_error(message: str) -> None:
    log_path = SCRAPER_DIR / "scrape_errors.log"
    with log_path.open("a", encoding="utf-8") as f:
        f.write(message.rstrip() + "\n")


def is_logged_in(driver: webdriver.Chrome) -> bool:
    url = (driver.current_url or "").lower()
    if any(x in url for x in ("/login", "/uas/login", "/checkpoint", "/authwall")):
        return False
    if "linkedin.com" in url:
        try:
            li_at_cookie = driver.get_cookie("li_at")
            if li_at_cookie and li_at_cookie.get("value"):
                return True
        except WebDriverException:
            pass
    selectors = [
        "#global-nav",
        "input.search-global-typeahead__input",
        ".global-nav__me",
        "img.global-nav__me-photo",
        "a[data-test-global-nav-link='messaging']",
        "a[href*='/mynetwork/']",
    ]
    for selector in selectors:
        try:
            if driver.find_elements(By.CSS_SELECTOR, selector):
                return True
        except WebDriverException:
            continue
    return False


def needs_manual_challenge(driver: webdriver.Chrome) -> bool:
    url = (driver.current_url or "").lower()
    if any(x in url for x in ("/checkpoint", "challenge", "captcha", "two-step")):
        return True
    challenge_selectors = [
        "#input__email_verification_pin",
        "input[name='pin']",
        "#captcha-internal",
        ".challenge-dialog",
    ]
    for selector in challenge_selectors:
        try:
            if driver.find_elements(By.CSS_SELECTOR, selector):
                return True
        except WebDriverException:
            continue
    return False


def auto_login(driver: webdriver.Chrome, email: str, password: str, *, label: str = "primary") -> bool:
    print(f"Auto-login ({label}) with email={_mask_email(email)}")
    try:
        driver.get("https://www.linkedin.com/login")
    except WebDriverException as exc:
        print(f"Could not open LinkedIn login ({exc.__class__.__name__}).")
        return False
    wait = WebDriverWait(driver, 20)
    try:
        user_el = wait.until(EC.presence_of_element_located((By.ID, "username")))
        pass_el = driver.find_element(By.ID, "password")
    except TimeoutException:
        try:
            driver.get("https://www.linkedin.com/feed/")
            time.sleep(2)
            ok = is_logged_in(driver)
            if ok:
                write_session_email(email)
            return ok
        except WebDriverException:
            return False
    except WebDriverException:
        return False

    try:
        user_el.clear()
        user_el.send_keys(email)
        pass_el.clear()
        pass_el.send_keys(password)
        pass_el.send_keys(Keys.RETURN)
        time.sleep(4)
    except WebDriverException:
        return False

    try:
        if needs_manual_challenge(driver):
            print(
                "LinkedIn asked for extra verification (captcha / 2FA / checkpoint).\n"
                "Complete it in the browser window."
            )
            return False

        driver.get("https://www.linkedin.com/feed/")
        time.sleep(3)
        ok = is_logged_in(driver)
        if ok:
            write_session_email(email)
        return ok
    except WebDriverException:
        return False


def _wait_for_login(
    driver: webdriver.Chrome,
    *,
    login_wait: float,
    mode: BrowserMode,
    preferred_email: str,
) -> bool:
    if login_wait <= 0:
        print("Skipping login wait (--no-login-wait). Scraping may fail if not logged in.")
        try:
            return is_logged_in(driver)
        except WebDriverException:
            return False

    if mode != "visible":
        print(
            f"Browser mode is {mode!r}: cannot complete manual login / 2FA / checkpoint.\n"
            "Re-run with --visible, finish login once, then use the default background mode."
        )
        try:
            return is_logged_in(driver)
        except WebDriverException:
            return False

    print(f"Waiting up to {int(login_wait)}s for login...")
    deadline = time.time() + login_wait
    while time.time() < deadline:
        try:
            if is_logged_in(driver):
                if preferred_email:
                    write_session_email(preferred_email)
                print("Login detected.")
                return True
        except WebDriverException:
            print("Browser window closed during login wait.")
            return False
        time.sleep(2)

    try:
        if is_logged_in(driver):
            if preferred_email:
                write_session_email(preferred_email)
            print("Login detected.")
            return True
    except WebDriverException:
        print("Browser window closed during login wait.")
        return False
    print("Warning: still not logged in. Job pages may be incomplete.")
    return False


def ensure_logged_in(
    driver: webdriver.Chrome,
    *,
    login_wait: float,
    mode: BrowserMode,
) -> None:
    driver.get("https://www.linkedin.com/feed/")
    time.sleep(2)

    email, password = linkedin_credentials()
    fallback_email, fallback_password = linkedin_fallback_credentials()
    session_email = read_session_email()
    logged_in = is_logged_in(driver)

    # #region agent log
    try:
        import json as _json
        from pathlib import Path as _Path

        payload = {
            "sessionId": "6e4b9c",
            "runId": "post-fix",
            "hypothesisId": "B",
            "location": "ensure_logged_in:entry",
            "message": "login state after feed load",
            "data": {
                "already_logged_in": logged_in,
                "url": (driver.current_url or "")[:180],
                "configured_primary_masked": _mask_email(email),
                "session_marker_masked": _mask_email(session_email),
                "session_matches_primary": bool(
                    email and session_email and session_email.lower() == email.lower()
                ),
                "will_skip_auto_login": bool(
                    logged_in
                    and email
                    and session_email
                    and session_email.lower() == email.lower()
                ),
            },
            "timestamp": int(time.time() * 1000),
        }
        with _Path("/Library/Projects/Agents/applications 2026/.cursor/debug-6e4b9c.log").open(
            "a", encoding="utf-8"
        ) as f:
            f.write(_json.dumps(payload, ensure_ascii=False) + "\n")
    except Exception:
        pass
    # #endregion

    # Keep session only when it is known to be the primary account.
    if logged_in and email and session_email and session_email.lower() == email.lower():
        print(f"Already logged in as primary ({_mask_email(email)}).")
        return

    if logged_in:
        if email:
            print(
                "Chrome profile session is not the primary LINKEDIN_EMAIL "
                f"({_mask_email(email)}); logging out to switch…"
            )
        else:
            print("Logged in, but no LINKEDIN_EMAIL configured — keeping session.")
            return
        linkedin_logout(driver)
        driver.get("https://www.linkedin.com/feed/")
        time.sleep(2)

    def _try_account(acc_email: str, acc_password: str, *, label: str) -> bool:
        if not (acc_email and acc_password):
            return False
        # #region agent log
        try:
            import json as _json
            from pathlib import Path as _Path

            payload = {
                "sessionId": "6e4b9c",
                "runId": "post-fix",
                "hypothesisId": "B",
                "location": "ensure_logged_in:auto_login",
                "message": "attempting auto_login",
                "data": {"email_masked": _mask_email(acc_email), "label": label},
                "timestamp": int(time.time() * 1000),
            }
            with _Path("/Library/Projects/Agents/applications 2026/.cursor/debug-6e4b9c.log").open(
                "a", encoding="utf-8"
            ) as f:
                f.write(_json.dumps(payload, ensure_ascii=False) + "\n")
        except Exception:
            pass
        # #endregion
        if auto_login(driver, acc_email, acc_password, label=label):
            print(f"Auto-login succeeded ({label}).")
            return True
        try:
            if is_logged_in(driver):
                write_session_email(acc_email)
                print(f"Logged in after auto-login ({label}).")
                return True
            driver.get("https://www.linkedin.com/feed/")
            time.sleep(2)
            if is_logged_in(driver):
                write_session_email(acc_email)
                print(f"Login detected after redirect ({label}).")
                return True
        except WebDriverException as exc:
            print(f"Browser unavailable during {label} login check ({exc.__class__.__name__}).")
            return False
        return False

    if email and password:
        if _try_account(email, password, label="primary"):
            return
        print("Primary LinkedIn login did not finish automatically.")
        # Prefer finishing primary (2FA) before any fallback account.
        if _wait_for_login(driver, login_wait=login_wait, mode=mode, preferred_email=email):
            return
        if fallback_email and fallback_password:
            print(
                f"Trying fallback LinkedIn account ({_mask_email(fallback_email)})…"
            )
            if _try_account(fallback_email, fallback_password, label="fallback"):
                return
            print("Fallback LinkedIn login did not finish — complete login in Chrome if needed...")
            _wait_for_login(
                driver,
                login_wait=login_wait,
                mode=mode,
                preferred_email=fallback_email,
            )
            return
        print("No fallback_email / fallback_LINKEDIN_PASSWORD configured.")
        return

    print(
        f"No LINKEDIN_EMAIL / LINKEDIN_PASSWORD in {ENV_FILE}.\n"
        "Add them there, or log in manually in the browser."
    )
    _wait_for_login(driver, login_wait=login_wait, mode=mode, preferred_email=email)



def print_duplicate_report(urls: list[str]) -> int:
    registry = load_registry()
    print(f"Registry: {REGISTRY_FILE} ({len(registry)} scraped job(s))")
    print(f"Applications write root: {describe_write_root()}\n")

    dup_count = 0
    for url in urls:
        is_dup, reason = duplicate_info(url, registry)
        if is_dup:
            dup_count += 1
            print(f"SKIP  {url}\n      → {reason}")
        else:
            print(f"NEW   {url}")

    if registry:
        print("\n--- Previously scraped ---")
        for row in registry:
            print(
                f"  {row.get('folder', '?')} | "
                f"{row.get('company', '?')} / {row.get('title', '?')} | "
                f"{row.get('url', '')}"
            )
    return dup_count


def scrape_urls(
    urls: list[str],
    *,
    profile_dir: Path,
    mode: BrowserMode,
    pause: float,
    login_wait: float,
    force: bool,
    reclaim: bool = True,
) -> tuple[int, int, int, list[Path]]:
    """Scrape URLs. Returns (ok, failed, skipped, created_folders)."""
    if not urls:
        print("No URLs to scrape.")
        return 0, 0, 0, []

    pending, skipped = filter_urls(urls, force=force)
    for url, reason in skipped:
        print(f"SKIP (duplicate): {url}\n  → {reason}")

    if not pending:
        print("Nothing new to scrape.")
        return 0, 0, len(skipped), []

    bad = [u for u in pending if not is_job_view_url(u)]
    if bad:
        print("Warning: these do not look like /jobs/view/ URLs (may fail):")
        for u in bad:
            print(f"  - {u}")

    print("Initializing Chrome...")
    print(f"Login snapshot: {profile_dir}")
    print(f"Browser mode: {mode}")
    driver, profile_session = build_driver(mode=mode, profile_dir=profile_dir, reclaim=reclaim)
    ok = 0
    failed = 0
    created: list[Path] = []

    try:
        ensure_logged_in(driver, login_wait=login_wait, mode=mode)

        for i, url in enumerate(pending, start=1):
            print(f"[{i}/{len(pending)}] Scraping: {url}")
            try:
                driver.get(url)
                job = scrape_job_page(driver, url, pause=pause)
                with registry_lock():
                    registry = load_registry()
                    is_dup, reason = duplicate_info(url, registry)
                    if is_dup and not force:
                        print(f"  SKIP (duplicate under lock): {reason}")
                        continue
                    folder = setup_job_folder(job)
                    register_job(job, folder, registry)

                blocked = not description_is_real(job.get("description"))
                if blocked:
                    failed += 1
                    msg = f"FAIL (empty description): {url} → {folder.name}"
                    print(f"  {msg}")
                    append_error(msg)
                else:
                    ok += 1
                    created.append(folder)
                    print(
                        f"  Created {display_job_path(folder)}/\n"
                        f"    {JOB_DESCRIPTION_NAME}, {JOB_EXPERIENCES_1_NAME}, "
                        f"{COVER_LETTER_NAME}, {CV_NAME}\n"
                        f"    ({job['company']} / {job['title']}, "
                        f"{len(job['description'])} chars)"
                    )
            except Exception as exc:  # noqa: BLE001 — continue batch
                failed += 1
                msg = f"FAIL {url}: {exc}"
                print(f"  {msg}")
                append_error(msg)
            # Jittered pause between jobs (less robotic than a fixed interval).
            time.sleep(pause + random.uniform(0, pause))
    finally:
        try:
            driver.quit()
        finally:
            profile_session.release()

    return ok, failed, len(skipped), created


def scrape_single(
    url: str,
    *,
    profile_dir: Path | None = None,
    mode: BrowserMode = "background",
    pause: float = 2.0,
    login_wait: float = 15.0,
    force: bool = False,
) -> Path:
    """Scrape one LinkedIn job URL; return its <root>/<Company>/<Job>/ folder.

    If the URL was scraped before and force is False, returns the existing folder.
    """
    load_env()
    normalized = normalize_job_url(url.strip())
    if not normalized:
        raise ValueError("Empty LinkedIn job URL")

    if not force:
        existing = folder_for_url(normalized)
        if existing is not None:
            print(f"Already scraped → {display_job_path(existing)}/")
            return existing

    ok, failed, _skipped, created = scrape_urls(
        [normalized],
        profile_dir=(profile_dir or DEFAULT_PROFILE).expanduser().resolve(),
        mode=mode,
        pause=pause,
        login_wait=login_wait,
        force=force,
    )
    if created:
        return created[0]
    if failed:
        raise RuntimeError(f"Scrape failed for {normalized} (see scrape_errors.log)")
    existing = folder_for_url(normalized)
    if existing is not None:
        return existing
    raise RuntimeError(f"Scrape produced no folder for {normalized}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python scrape_linkedin.py",
        description=(
            "Mode B — batch-scrape LinkedIn jobs from a links file into "
            "<root>/<Company>/<Job>/ folders (scrape only; no pipeline).\n"
            "root = S7 → HD → Applications (first usable).\n"
            "Default browser mode is headed but off-screen/minimized.\n\n"
            "Other modes (separate scripts):\n"
            "  Mode A: python3 pipeline/run_agents.py --url '…/jobs/view/…'\n"
            "  Mode C: python3 scraper/scrape_linkedin_search.py"
        ),
        epilog=(
            "Credentials (optional auto-login) in own_project/.env:\n"
            "  LINKEDIN_EMAIL=...\n"
            "  LINKEDIN_PASSWORD=...\n\n"
            "Examples:\n"
            "  python scrape_linkedin.py\n"
            "  python scrape_linkedin.py links.txt\n"
            "  python scrape_linkedin.py --visible\n"
            "  python scrape_linkedin.py --check-only\n"
            "  python scrape_linkedin.py links.txt --force\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "links_file",
        nargs="?",
        type=Path,
        default=DEFAULT_LINKS,
        help=f"URLs to scrape (default: {DEFAULT_LINKS.name})",
    )
    parser.add_argument(
        "--profile",
        type=Path,
        default=DEFAULT_PROFILE,
        help=(
            f"Gold Chrome login snapshot (cloned per run; default: {DEFAULT_PROFILE})"
        ),
    )
    browser = parser.add_mutually_exclusive_group()
    browser.add_argument(
        "--visible",
        action="store_true",
        help="Show Chrome on-screen (use for login / 2FA / debugging)",
    )
    browser.add_argument(
        "--headless",
        action="store_true",
        help="Run Chrome headless (often blocked by LinkedIn)",
    )
    parser.add_argument(
        "--pause",
        type=float,
        default=2.0,
        help="Base seconds to wait after load / between jobs (default: 2; jittered)",
    )
    parser.add_argument(
        "--login-wait",
        type=float,
        default=15.0,
        help="Seconds to wait for manual login / 2FA if needed (default: 15)",
    )
    parser.add_argument(
        "--no-login-wait",
        action="store_true",
        help="Skip waiting for manual login / 2FA",
    )
    parser.add_argument(
        "--check-only",
        action="store_true",
        help="Show which links are new vs already scraped; do not scrape",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Re-scrape URLs even if already in registry or Applications/",
    )
    parser.add_argument(
        "--no-reclaim-profile",
        action="store_true",
        help="Fail instead of killing a leftover Chrome that holds the run clone",
    )
    return parser


def install_sigterm_handler() -> None:
    """Turn SIGTERM into SystemExit so `finally: driver.quit()` still runs.

    Default SIGTERM handling kills the interpreter without unwinding, which
    strands the Chrome process and leaves it holding the profile lock.
    """

    def _handler(signum: int, _frame: object) -> None:
        raise SystemExit(128 + signum)

    try:
        signal.signal(signal.SIGTERM, _handler)
        signal.signal(signal.SIGHUP, _handler)
    except (ValueError, OSError):
        pass  # Not on the main thread (e.g. imported by the UI runner).


def resolve_browser_mode(*, visible: bool, headless: bool) -> BrowserMode:
    if headless:
        return "headless"
    if visible:
        return "visible"
    return "background"


def main(argv: list[str] | None = None) -> int:
    install_sigterm_handler()
    load_env()
    args = build_parser().parse_args(argv)
    links_file = args.links_file.expanduser().resolve()
    urls = load_links(links_file)
    if not urls:
        print(f"No URLs found in {links_file}")
        return 1

    print(f"Links file: {links_file}")
    print(f"Loaded {len(urls)} URL(s)")

    if args.check_only:
        dup_count = print_duplicate_report(urls)
        new_count = len(urls) - dup_count
        print(f"\nSummary: {new_count} new, {dup_count} duplicate(s)")
        return 0

    if ENV_FILE.exists():
        email, password = linkedin_credentials()
        if email and password:
            print(f"Loaded LinkedIn credentials from {ENV_FILE}")
        else:
            print(f"Found {ENV_FILE} but LINKEDIN_EMAIL / LINKEDIN_PASSWORD are missing.")
    else:
        print(f"No {ENV_FILE} yet — copy from .env.example to enable auto-login.")

    login_wait = 0.0 if args.no_login_wait else args.login_wait
    mode = resolve_browser_mode(visible=args.visible, headless=args.headless)
    ok, failed, skipped, created = scrape_urls(
        urls,
        profile_dir=args.profile.expanduser().resolve(),
        mode=mode,
        pause=args.pause,
        login_wait=login_wait,
        force=args.force,
        reclaim=not args.no_reclaim_profile,
    )
    print(f"Scraping complete. ok={ok} failed={failed} skipped={skipped}")
    if created:
        print("Created folders:")
        for folder in created:
            print(f"  - {display_job_path(folder)}/")
        print("Stopped after scrape (no pipeline). Run agents later per folder, e.g.:")
        print(f"  python3 pipeline/run_agents.py {display_job_path(created[0])}")
    if failed:
        print(f"See {SCRAPER_DIR / 'scrape_errors.log'}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())