#!/usr/bin/env python3
"""Mode C — scrape all jobs from one LinkedIn search URL into Applications/_inbox/.

Does NOT create Applications/<Company>-<Job>/ folders or Word templates.
Jobs are saved as numbered .txt files in one run folder (no per-job subfolders).
Use promote_inbox.py later to move chosen jobs into the normal application layout.

  python3 scraper/scrape_linkedin_search.py
  python3 scraper/scrape_linkedin_search.py --url 'https://www.linkedin.com/jobs/search-results/?…'
  python3 scraper/scrape_linkedin_search.py --visible
  python3 scraper/scrape_linkedin_search.py --max-jobs 50 --max-pages 5

Accepts any LinkedIn results route: /jobs/search/, /jobs/search-results/ and
/jobs/collections/<name>/ all render the same job-card list.

Other modes (unchanged):
  Mode A: python3 pipeline/run_agents.py --url '…/jobs/view/…'
  Mode B: python3 scraper/scrape_linkedin.py   # links.txt → Applications/
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse

# #region agent log
_DEBUG_LOG = Path("/Library/Projects/Agents/applications 2026/.cursor/debug-6e4b9c.log")
_DEBUG_RUN_ID = "post-fix"


def _dbg(hypothesis_id: str, location: str, message: str, data: dict | None = None) -> None:
    try:
        payload = {
            "sessionId": "6e4b9c",
            "runId": _DEBUG_RUN_ID,
            "hypothesisId": hypothesis_id,
            "location": location,
            "message": message,
            "data": data or {},
            "timestamp": int(time.time() * 1000),
        }
        with _DEBUG_LOG.open("a", encoding="utf-8") as f:
            f.write(json.dumps(payload, ensure_ascii=False) + "\n")
    except Exception:
        pass


# #endregion

from selenium.common.exceptions import (
    ElementClickInterceptedException,
    StaleElementReferenceException,
    TimeoutException,
    WebDriverException,
)
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.remote.webelement import WebElement
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

# Same package dir as Mode B scraper.
SCRAPER_DIR = Path(__file__).resolve().parent
if str(SCRAPER_DIR) not in sys.path:
    sys.path.insert(0, str(SCRAPER_DIR))

from scrape_linkedin import (  # noqa: E402
    DEFAULT_PROFILE,
    ENV_FILE,
    BrowserMode,
    append_error,
    build_driver,
    description_is_real,
    enrich_job_description,
    ensure_logged_in,
    install_sigterm_handler,
    job_id_from_url,
    linkedin_credentials,
    load_env,
    normalize_job_url,
    parse_job,
    prepare_job_detail_page,
    resolve_browser_mode,
    safe_folder_part,
    save_debug_job_html,
    scrape_job_page,
)
from apps_storage import describe_write_root, display_job_path, inbox_write_dir  # noqa: E402

DEFAULT_SEARCH_FILE = SCRAPER_DIR / "search_url.txt"
MANIFEST_NAME = "manifest.tsv"
MANIFEST_FIELDS = (
    "number",
    "job_id",
    "company",
    "title",
    "url",
    "file",
    "chars",
    "status",
    "scraped_at",
)
SEARCH_META_NAME = "search_meta.json"

LIST_CONTAINER_SELECTORS = [
    "div[data-testid='lazy-column'][componentkey='SearchResultsMainContent']",
    "div[data-testid='lazy-column']",
    "div.scaffold-layout__list > div",
    "div.scaffold-layout__list",
    "div.jobs-search-results-list",
    "ul.scaffold-layout__list",
    "div.jobs-search__left-rail",
]

# LinkedIn's current search-results frontend (as of 2026-08) renders job cards
# as `<div role="button" componentkey="job-card-component-ref-<jobId>">` with
# fully hashed/unstable CSS classes — no semantic class names or data-job-id
# attrs survive. componentkey is the one stable hook. The legacy
# scaffold-layout/job-card-container selectors are kept as a fallback in case
# LinkedIn serves the older layout to some accounts/experiments.
JOB_CARD_SELECTORS = [
    "div[componentkey^='job-card-component-ref-']",
    "li.scaffold-layout__list-item",
    "li.jobs-search-results__list-item",
    "div.job-card-container",
    "li[data-occludable-job-id]",
    "div[data-job-id]",
]

JOB_ID_ATTRS = ("data-occludable-job-id", "data-job-id", "data-entity-urn")

_COMPONENTKEY_JOB_ID_RE = re.compile(r"job-card-component-ref-(\d+)")

NEXT_PAGE_SELECTORS = [
    "button.jobs-search-pagination__button--next",
    "button[aria-label='Next']",
    "button[aria-label='Weiter']",
    "button[aria-label*='Next' i]",
    "button[aria-label*='Weiter' i]",
]


def is_search_url(url: str) -> bool:
    """True for any LinkedIn jobs *results* route.

    LinkedIn serves the same results list under several paths: the classic
    /jobs/search/, the newer /jobs/search-results/ (what the job-filter UI puts
    in the address bar) and the curated /jobs/collections/<name>/ pages. All
    render the same job-card DOM, so all are scrapeable here.
    """
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    if "linkedin.com" not in (parsed.netloc or ""):
        return False
    path = (parsed.path or "").rstrip("/")
    return (
        path.endswith("/jobs/search")
        or path.endswith("/jobs/search-results")
        or "/jobs/collections" in path
    )


def load_search_url(path: Path) -> str:
    if not path.exists():
        raise FileNotFoundError(
            f"Search URL file not found: {path}\n"
            "Add one LinkedIn jobs/search URL, then run:\n"
            f"  python3 scraper/scrape_linkedin_search.py"
        )
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        return line
    raise ValueError(f"No search URL found in {path}")


def new_run_dir() -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = inbox_write_dir() / stamp
    path.mkdir(parents=True, exist_ok=False)
    return path


def write_search_meta(run_dir: Path, search_url: str, extra: dict | None = None) -> None:
    payload = {
        "mode": "C_search",
        "search_url": search_url,
        "started_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    if extra:
        payload.update(extra)
    (run_dir / SEARCH_META_NAME).write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def append_manifest(run_dir: Path, row: dict[str, str]) -> None:
    path = run_dir / MANIFEST_NAME
    exists = path.exists()
    with path.open("a", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=MANIFEST_FIELDS, delimiter="\t")
        if not exists:
            writer.writeheader()
        writer.writerow({k: row.get(k, "") for k in MANIFEST_FIELDS})


def format_job_text(job: dict[str, str]) -> str:
    hiring_block = (job.get("hiring_team") or "").strip()
    hiring_section = f"HIRING TEAM:\n{hiring_block}\n\n" if hiring_block else ""
    return (
        f"Position: {job['title']}\n"
        f"Company: {job['company']}\n"
        f"URL: {job['url']}\n"
        f"{'-' * 40}\n\n"
        f"JOB DESCRIPTION:\n"
        f"{job['description']}\n\n"
        f"{hiring_section}"
        f"{'-' * 40}\n"
    )


def save_inbox_job(run_dir: Path, number: int, job: dict[str, str]) -> Path:
    """Save one job as a flat text file inside the run folder (no per-job subdir)."""
    name = f"{number:03d}_{safe_folder_part(job['company'])}-{safe_folder_part(job['title'])}.txt"
    path = run_dir / name
    path.write_text(format_job_text(job), encoding="utf-8")
    # #region agent log
    _dbg(
        "F",
        "save_inbox_job",
        "saved flat inbox text file",
        {
            "file": name,
            "parent_is_run_dir": path.parent == run_dir,
            "created_subdir": False,
            "chars": len(job.get("description") or ""),
        },
    )
    # #endregion
    return path


def _job_id_from_attr(value: str) -> str | None:
    if not value:
        return None
    # urn:li:jobPosting:123456 → 123456
    m = re.search(r"(\d{6,})", value)
    return m.group(1) if m else None


def job_id_from_card(card: WebElement) -> str | None:
    try:
        componentkey = card.get_attribute("componentkey") or ""
    except StaleElementReferenceException:
        return None
    m = _COMPONENTKEY_JOB_ID_RE.search(componentkey)
    if m:
        return m.group(1)
    for attr in JOB_ID_ATTRS:
        try:
            raw = card.get_attribute(attr) or ""
        except StaleElementReferenceException:
            return None
        jid = _job_id_from_attr(raw)
        if jid:
            return jid
    try:
        links = card.find_elements(By.CSS_SELECTOR, "a[href*='/jobs/view/'], a[href*='currentJobId=']")
    except StaleElementReferenceException:
        return None
    for link in links:
        try:
            href = link.get_attribute("href") or ""
        except StaleElementReferenceException:
            continue
        jid = job_id_from_url(normalize_job_url(href))
        if jid:
            return jid
        qs = parse_qs(urlparse(href).query or "")
        for candidate in qs.get("currentJobId") or []:
            if candidate.isdigit():
                return candidate
    return None


def find_list_container(driver: WebDriver) -> WebElement | None:
    for selector in LIST_CONTAINER_SELECTORS:
        try:
            els = driver.find_elements(By.CSS_SELECTOR, selector)
        except WebDriverException:
            continue
        for el in els:
            try:
                if el.is_displayed():
                    return el
            except WebDriverException:
                continue
    return None


def find_job_cards(driver: WebDriver) -> list[WebElement]:
    for selector in JOB_CARD_SELECTORS:
        try:
            cards = driver.find_elements(By.CSS_SELECTOR, selector)
        except WebDriverException:
            continue
        visible = []
        for card in cards:
            try:
                if card.is_displayed() and job_id_from_card(card):
                    visible.append(card)
            except StaleElementReferenceException:
                continue
            except WebDriverException:
                continue
        if visible:
            return visible
    return []


def scroll_job_list(driver: WebDriver, *, rounds: int = 12, pause: float = 0.7) -> int:
    """Scroll the left results list so lazy-loaded cards appear. Returns card count."""
    container = find_list_container(driver)
    last_count = 0
    stable = 0
    for _ in range(rounds):
        cards = find_job_cards(driver)
        count = len(cards)
        if count == last_count:
            stable += 1
            if stable >= 2:
                break
        else:
            stable = 0
            last_count = count

        if container is not None:
            try:
                driver.execute_script(
                    "arguments[0].scrollTop = arguments[0].scrollHeight;",
                    container,
                )
            except WebDriverException:
                pass
        if cards:
            try:
                driver.execute_script(
                    "arguments[0].scrollIntoView({block: 'end'});",
                    cards[-1],
                )
            except WebDriverException:
                pass
        time.sleep(pause)
    return len(find_job_cards(driver))


def wait_for_search_results(driver: WebDriver, timeout: float = 20.0) -> bool:
    """Wait for the results list to render. Returns False (and prints a
    warning) if none of the known selectors ever appeared — a strong signal
    that LinkedIn served a different page/template than expected."""
    try:
        WebDriverWait(driver, timeout).until(
            EC.any_of(
                EC.presence_of_element_located(
                    (By.CSS_SELECTOR, "div[componentkey^='job-card-component-ref-']")
                ),
                EC.presence_of_element_located(
                    (By.CSS_SELECTOR, "li.scaffold-layout__list-item")
                ),
                EC.presence_of_element_located(
                    (By.CSS_SELECTOR, "div.job-card-container")
                ),
                EC.presence_of_element_located(
                    (By.CSS_SELECTOR, "li.jobs-search-results__list-item")
                ),
                EC.presence_of_element_located(
                    (By.CSS_SELECTOR, "div.jobs-search-results-list")
                ),
            )
        )
        return True
    except TimeoutException:
        print(
            f"Warning: timed out after {timeout:.0f}s waiting for search-results "
            "selectors to appear — page may have a different layout than expected."
        )
        return False


def dismiss_overlays(driver: WebDriver) -> None:
    """Close common LinkedIn modals / cookie banners that block clicks.

    Never click messaging "new conversation" controls — that opens compose.
    """
    selectors = [
        "button[aria-label='Dismiss']",
        "button[aria-label='Schließen']",
        "button.artdeco-modal__dismiss",
        "button[data-test-modal-close-btn]",
        # Close / minimize messaging overlays only (not new-convo).
        "button[data-control-name='overlay.close_conversation_window']",
        "button[data-control-name='overlay.minimize_connection_list_or_conversation']",
        "button[aria-label*='Close your conversation' i]",
        "button[aria-label*='Minimize your conversation' i]",
        "button[aria-label*='Close your messages' i]",
        "button[aria-label*='Minimize your messages' i]",
        "button[aria-label*='Konversation schließen' i]",
        "button[aria-label*='Konversation minimieren' i]",
        "button[aria-label*='Nachrichten schließen' i]",
        "button[aria-label*='Nachrichten minimieren' i]",
    ]
    # #region agent log
    url_before = (driver.current_url or "")[:180]
    msg_ui = []
    try:
        for sel in (
            "aside.msg-overlay-list-bubble",
            "div.msg-form",
            "div.msg-overlay-conversation-bubble",
            "button.msg-overlay-bubble-header__control--new-convo-btn",
        ):
            els = driver.find_elements(By.CSS_SELECTOR, sel)
            msg_ui.append({"selector": sel, "count": len(els), "displayed": sum(1 for e in els if e.is_displayed())})
    except WebDriverException:
        pass
    _dbg("A", "dismiss_overlays:before", "messaging UI before dismiss", {"url": url_before, "msg_ui": msg_ui})
    # #endregion
    for selector in selectors:
        try:
            for btn in driver.find_elements(By.CSS_SELECTOR, selector):
                if not (btn.is_displayed() and btn.is_enabled()):
                    continue
                cls = (btn.get_attribute("class") or "")
                # Hard skip: LinkedIn's compose/new-message control.
                if "new-convo" in cls:
                    continue
                # #region agent log
                aria = (btn.get_attribute("aria-label") or "")[:80]
                _dbg(
                    "A",
                    "dismiss_overlays:click",
                    "clicking overlay button",
                    {
                        "selector": selector,
                        "aria_label": aria,
                        "class": cls[:120],
                        "url": (driver.current_url or "")[:180],
                    },
                )
                # #endregion
                driver.execute_script("arguments[0].click();", btn)
                time.sleep(0.3)
        except WebDriverException:
            continue
    try:
        driver.find_element(By.TAG_NAME, "body").send_keys(Keys.ESCAPE)
    except WebDriverException:
        pass
    # #region agent log
    url_after = (driver.current_url or "")[:180]
    msg_after = []
    try:
        for sel in (
            "aside.msg-overlay-list-bubble",
            "div.msg-form",
            "div.msg-overlay-conversation-bubble",
        ):
            els = driver.find_elements(By.CSS_SELECTOR, sel)
            msg_after.append({"selector": sel, "count": len(els), "displayed": sum(1 for e in els if e.is_displayed())})
    except WebDriverException:
        pass
    _dbg("A", "dismiss_overlays:after", "messaging UI after dismiss", {"url": url_after, "msg_ui": msg_after})
    # #endregion


def click_card(driver: WebDriver, card: WebElement) -> bool:
    try:
        driver.execute_script(
            "arguments[0].scrollIntoView({block: 'center'});",
            card,
        )
        time.sleep(0.25)
    except WebDriverException:
        pass

    click_targets: list[WebElement] = []
    try:
        click_targets.extend(
            card.find_elements(
                By.CSS_SELECTOR,
                "a.job-card-list__title--link, a.job-card-container__link, "
                "a[href*='/jobs/view/'], a[href*='currentJobId=']",
            )
        )
    except WebDriverException:
        pass
    click_targets.append(card)

    for target in click_targets:
        try:
            # #region agent log
            href = (target.get_attribute("href") or "")[:160]
            tag = target.tag_name
            txt = (target.text or "")[:60].replace("\n", " ")
            _dbg(
                "D",
                "click_card:target",
                "about to click card target",
                {"tag": tag, "href": href, "text": txt, "url": (driver.current_url or "")[:180]},
            )
            # #endregion
            driver.execute_script("arguments[0].click();", target)
            # #region agent log
            _dbg(
                "E",
                "click_card:after",
                "url after card click",
                {"url": (driver.current_url or "")[:180]},
            )
            # #endregion
            return True
        except (ElementClickInterceptedException, StaleElementReferenceException, WebDriverException):
            try:
                target.click()
                return True
            except WebDriverException:
                continue
    return False


def wait_for_detail_job(driver: WebDriver, job_id: str, timeout: float = 12.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        url = driver.current_url or ""
        if job_id in url:
            prepare_job_detail_page(driver, body_timeout=6.0)
            return
        # Right-rail detail sometimes updates without changing URL quickly.
        try:
            if driver.find_elements(By.CSS_SELECTOR, "div.jobs-description__content, div#job-details"):
                prepare_job_detail_page(driver, body_timeout=6.0)
                return
        except WebDriverException:
            pass
        time.sleep(0.4)


def scrape_job_from_panel(
    driver: WebDriver,
    job_id: str,
    pause: float,
    *,
    debug_dir: Path | None = None,
) -> dict[str, str]:
    url = normalize_job_url(driver.current_url) or f"https://www.linkedin.com/jobs/view/{job_id}"
    if job_id_from_url(url) != job_id:
        url = f"https://www.linkedin.com/jobs/view/{job_id}"
    prepare_job_detail_page(driver, body_timeout=6.0)
    time.sleep(pause)
    job = parse_job(driver.page_source, url)
    job["url"] = url
    job = enrich_job_description(driver, job, job_id, pause=0.5)
    if not description_is_real(job.get("description")):
        save_debug_job_html(driver, debug_dir, job_id)
    return job


def scrape_job_via_view(
    driver: WebDriver,
    job_id: str,
    *,
    pause: float,
    return_url: str | None,
    debug_dir: Path | None = None,
) -> dict[str, str]:
    view_url = f"https://www.linkedin.com/jobs/view/{job_id}"
    driver.get(view_url)
    job = scrape_job_page(
        driver,
        view_url,
        job_id=job_id,
        pause=pause,
        debug_dir=debug_dir,
    )
    if return_url:
        driver.get(return_url)
        wait_for_search_results(driver, timeout=15.0)
        time.sleep(1.0)
    return job


def description_ok(job: dict[str, str]) -> bool:
    return description_is_real(job.get("description"))


def current_page_number(driver: WebDriver) -> int | None:
    try:
        active = driver.find_elements(
            By.CSS_SELECTOR,
            "button.jobs-search-pagination__indicator-button--active, "
            "li.artdeco-pagination__indicator--number.active button, "
            "button[aria-current='true']",
        )
        for btn in active:
            label = (btn.text or "").strip()
            if label.isdigit():
                return int(label)
    except WebDriverException:
        pass
    return None


def go_to_next_page(driver: WebDriver, *, pause: float) -> bool:
    before = current_page_number(driver)
    before_ids = {
        jid
        for card in find_job_cards(driver)
        if (jid := job_id_from_card(card))
    }

    for selector in NEXT_PAGE_SELECTORS:
        try:
            buttons = driver.find_elements(By.CSS_SELECTOR, selector)
        except WebDriverException:
            continue
        for btn in buttons:
            try:
                disabled = (btn.get_attribute("disabled") is not None) or (
                    (btn.get_attribute("aria-disabled") or "").lower() == "true"
                )
                if disabled or not btn.is_displayed():
                    continue
                driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", btn)
                time.sleep(0.3)
                driver.execute_script("arguments[0].click();", btn)
                time.sleep(pause + 1.0)
                wait_for_search_results(driver)
                after = current_page_number(driver)
                after_ids = {
                    jid
                    for card in find_job_cards(driver)
                    if (jid := job_id_from_card(card))
                }
                if after is not None and before is not None and after != before:
                    return True
                if after_ids and after_ids != before_ids:
                    return True
                # Still clicked something useful — give caller a chance.
                return True
            except WebDriverException:
                continue

    # Numbered pagination: click page = current + 1
    if before is not None:
        next_label = str(before + 1)
        try:
            for btn in driver.find_elements(
                By.CSS_SELECTOR,
                "button.jobs-search-pagination__indicator-button, "
                "li.artdeco-pagination__indicator--number button",
            ):
                if (btn.text or "").strip() == next_label and btn.is_displayed():
                    driver.execute_script("arguments[0].click();", btn)
                    time.sleep(pause + 1.0)
                    wait_for_search_results(driver)
                    return True
        except WebDriverException:
            pass
    return False


def dump_debug_snapshot(driver: WebDriver, run_dir: Path) -> None:
    """Save the current page's HTML and a screenshot into run_dir so a 0-card
    result can be diagnosed after the fact instead of leaving no trace."""
    html_path = run_dir / "debug_page_source.html"
    shot_path = run_dir / "debug_screenshot.png"
    try:
        html_path.write_text(driver.page_source, encoding="utf-8")
    except WebDriverException as exc:
        print(f"  (could not save page source: {exc})")
    else:
        print(f"  Saved page source to {display_job_path(html_path)}")
    try:
        driver.save_screenshot(str(shot_path))
    except WebDriverException as exc:
        print(f"  (could not save screenshot: {exc})")
    else:
        print(f"  Saved screenshot to {display_job_path(shot_path)}")


def collect_page_job_ids(driver: WebDriver) -> list[str]:
    scroll_job_list(driver)
    ordered: list[str] = []
    seen: set[str] = set()
    for card in find_job_cards(driver):
        jid = job_id_from_card(card)
        if jid and jid not in seen:
            seen.add(jid)
            ordered.append(jid)
    return ordered


def card_for_job_id(driver: WebDriver, job_id: str) -> WebElement | None:
    for card in find_job_cards(driver):
        if job_id_from_card(card) == job_id:
            return card
    return None


def scrape_search(
    search_url: str,
    *,
    profile_dir: Path,
    mode: BrowserMode,
    pause: float,
    login_wait: float,
    max_jobs: int | None,
    max_pages: int | None,
    prefer_view_page: bool,
    reclaim: bool = True,
) -> Path:
    run_dir = new_run_dir()
    write_search_meta(run_dir, search_url)
    print(f"Mode C — LinkedIn search scrape")
    print(f"Search URL: {search_url}")
    print(f"Write root: {describe_write_root()}")
    print(f"Inbox run:  {display_job_path(run_dir)}")
    print(f"Browser mode: {mode}")

    driver, profile_session = build_driver(mode=mode, profile_dir=profile_dir, reclaim=reclaim)
    ok = 0
    failed = 0
    number = 0
    seen_ids: set[str] = set()

    try:
        ensure_logged_in(driver, login_wait=login_wait, mode=mode)
        dismiss_overlays(driver)

        driver.get(search_url)
        wait_for_search_results(driver)
        time.sleep(pause)
        dismiss_overlays(driver)

        page = 1
        while True:
            if max_pages is not None and page > max_pages:
                print(f"Reached --max-pages={max_pages}")
                break
            if max_jobs is not None and number >= max_jobs:
                print(f"Reached --max-jobs={max_jobs}")
                break

            print(f"\n--- Search page {page} ---")
            page_ids = collect_page_job_ids(driver)
            print(f"Found {len(page_ids)} job card(s) on this page")
            if not page_ids:
                print("No job cards found — stopping.")
                dump_debug_snapshot(driver, run_dir)
                break

            search_page_url = driver.current_url

            for job_id in page_ids:
                if max_jobs is not None and number >= max_jobs:
                    break
                if job_id in seen_ids:
                    continue
                seen_ids.add(job_id)
                number += 1
                print(f"[{number}] job_id={job_id}")

                try:
                    dismiss_overlays(driver)
                    job: dict[str, str] | None = None

                    if prefer_view_page:
                        job = scrape_job_via_view(
                            driver,
                            job_id,
                            pause=pause,
                            return_url=search_page_url,
                            debug_dir=run_dir,
                        )
                    else:
                        card = card_for_job_id(driver, job_id)
                        if card is None:
                            # List may have re-rendered after a previous view-page hop.
                            scroll_job_list(driver, rounds=4)
                            card = card_for_job_id(driver, job_id)
                        if card is not None and click_card(driver, card):
                            wait_for_detail_job(driver, job_id)
                            job = scrape_job_from_panel(
                                driver,
                                job_id,
                                pause,
                                debug_dir=run_dir,
                            )
                            if not description_ok(job):
                                print("  Panel description thin — opening /jobs/view/…")
                                job = scrape_job_via_view(
                                    driver,
                                    job_id,
                                    pause=pause,
                                    return_url=search_page_url,
                                    debug_dir=run_dir,
                                )
                        else:
                            print("  Could not click card — opening /jobs/view/…")
                            job = scrape_job_via_view(
                                driver,
                                job_id,
                                pause=pause,
                                return_url=search_page_url,
                                debug_dir=run_dir,
                            )

                    assert job is not None
                    saved = save_inbox_job(run_dir, number, job)
                    status = "ok" if description_ok(job) else "empty"
                    if status == "ok":
                        ok += 1
                        print(
                            f"  Saved {saved.name} "
                            f"({job['company']} / {job['title']}, "
                            f"{len(job['description'])} chars)"
                        )
                    else:
                        failed += 1
                        msg = f"FAIL (empty description): {job['url']} → {saved.name}"
                        print(f"  {msg}")
                        append_error(msg)

                    append_manifest(
                        run_dir,
                        {
                            "number": str(number),
                            "job_id": job_id,
                            "company": job["company"],
                            "title": job["title"],
                            "url": job["url"],
                            "file": saved.name,
                            "chars": str(len(job.get("description") or "")),
                            "status": status,
                            "scraped_at": datetime.now(timezone.utc).strftime(
                                "%Y-%m-%dT%H:%M:%SZ"
                            ),
                        },
                    )
                except Exception as exc:  # noqa: BLE001 — continue batch
                    failed += 1
                    msg = f"FAIL search job_id={job_id}: {exc}"
                    print(f"  {msg}")
                    append_error(msg)
                    append_manifest(
                        run_dir,
                        {
                            "number": str(number),
                            "job_id": job_id,
                            "company": "",
                            "title": "",
                            "url": f"https://www.linkedin.com/jobs/view/{job_id}",
                            "file": "",
                            "chars": "0",
                            "status": "error",
                            "scraped_at": datetime.now(timezone.utc).strftime(
                                "%Y-%m-%dT%H:%M:%SZ"
                            ),
                        },
                    )
                    # Try to recover search page.
                    try:
                        if "jobs/search" not in (driver.current_url or ""):
                            driver.get(search_page_url)
                            wait_for_search_results(driver)
                    except WebDriverException:
                        pass

                time.sleep(pause + random.uniform(0, pause))

            if max_jobs is not None and number >= max_jobs:
                break

            print("Looking for next page…")
            if not go_to_next_page(driver, pause=pause):
                print("No further pages.")
                break
            page += 1
            dismiss_overlays(driver)
    finally:
        try:
            driver.quit()
        finally:
            profile_session.release()

    meta_path = run_dir / SEARCH_META_NAME
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    meta.update(
        {
            "finished_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "ok": ok,
            "failed": failed,
            "total_attempted": number,
            "unique_job_ids": len(seen_ids),
        }
    )
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(
        f"\nMode C complete. ok={ok} failed={failed} "
        f"→ {display_job_path(run_dir)}/"
    )
    print("Review text files there, then promote chosen ones:")
    print(f"  python3 scraper/promote_inbox.py {display_job_path(run_dir)} --list")
    print(
        f"  python3 scraper/promote_inbox.py {display_job_path(run_dir)} "
        f"--numbers 1,2,3"
    )
    return run_dir


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 scraper/scrape_linkedin_search.py",
        description=(
            "Mode C — scrape every job from one LinkedIn search URL into "
            "<root>/_inbox/<run_id>/ as flat numbered .txt files "
            "(no per-job subfolders; no Word templates).\n"
            "root = S7 → HD → Applications (first usable).\n"
            "Does not run the application pipeline.\n\n"
            "Other modes:\n"
            "  Mode A: python3 pipeline/run_agents.py --url '…/jobs/view/…'\n"
            "  Mode B: python3 scraper/scrape_linkedin.py"
        ),
        epilog=(
            "Examples:\n"
            "  python3 scraper/scrape_linkedin_search.py\n"
            "  python3 scraper/scrape_linkedin_search.py --visible\n"
            "  python3 scraper/scrape_linkedin_search.py --url 'https://www.linkedin.com/jobs/search-results/?…'\n"
            "  python3 scraper/scrape_linkedin_search.py --max-jobs 40 --max-pages 3\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--url",
        default="",
        help=(
            "LinkedIn jobs/search, jobs/search-results or jobs/collections URL "
            "(default: first non-comment line in search_url.txt)"
        ),
    )
    parser.add_argument(
        "--search-file",
        type=Path,
        default=DEFAULT_SEARCH_FILE,
        help=f"File with one search URL (default: {DEFAULT_SEARCH_FILE.name})",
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
        "--max-jobs",
        type=int,
        default=None,
        help="Stop after this many jobs (default: no limit)",
    )
    parser.add_argument(
        "--max-pages",
        type=int,
        default=None,
        help="Stop after this many search result pages (default: no limit)",
    )
    parser.add_argument(
        "--via-view",
        action="store_true",
        help="Always open /jobs/view/<id> for each job (slower, often fuller text)",
    )
    parser.add_argument(
        "--no-reclaim-profile",
        action="store_true",
        help="Fail instead of killing a leftover Chrome that holds the run clone",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    install_sigterm_handler()
    load_env()
    args = build_parser().parse_args(argv)

    search_url = (args.url or "").strip()
    if not search_url:
        search_url = load_search_url(args.search_file.expanduser().resolve())

    if not is_search_url(search_url):
        print(
            "Warning: URL does not look like a LinkedIn jobs results link.\n"
            f"  Got: {search_url}\n"
            "Mode C expects /jobs/search/, /jobs/search-results/ or "
            "/jobs/collections/ with your filters applied.\n"
            "For a single /jobs/view/ URL use Mode A or Mode B instead."
        )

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

    run_dir = scrape_search(
        search_url,
        profile_dir=args.profile.expanduser().resolve(),
        mode=mode,
        pause=args.pause,
        login_wait=login_wait,
        max_jobs=args.max_jobs,
        max_pages=args.max_pages,
        prefer_view_page=args.via_view,
        reclaim=not args.no_reclaim_profile,
    )

    meta = json.loads((run_dir / SEARCH_META_NAME).read_text(encoding="utf-8"))
    failed = int(meta.get("failed") or 0)
    if failed:
        print(f"See {SCRAPER_DIR / 'scrape_errors.log'}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
