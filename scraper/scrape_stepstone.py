#!/usr/bin/env python3
"""StepStone job scraper — search/list URL → dated inbox run folder.

Each run creates:
  <root>/_inbox/stepstone_YYYYMMDD_HHMMSS/
    search_meta.json
    scraped_jobs.json
    manifest.tsv
    001_Company-Title.txt …

  python3 scraper/scrape_stepstone.py
  python3 scraper/scrape_stepstone.py --url 'https://www.stepstone.de/jobs/vollzeit'
  python3 scraper/scrape_stepstone.py --max-pages 5        # optional cap
  python3 scraper/scrape_stepstone.py --max-jobs 10        # optional cap
  python3 scraper/scrape_stepstone.py --visible

Default: scrape ALL result pages until StepStone has no “next” page.
Default URL: scraper/stepstone_url.txt
Write root: S7/application (Plan A) → HD/application (Plan B) → own_project/Applications/
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from bs4 import BeautifulSoup
from selenium.common.exceptions import TimeoutException
from selenium.webdriver.common.by import By
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

SCRAPER_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRAPER_DIR.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
if str(SCRAPER_DIR) not in sys.path:
    sys.path.insert(0, str(SCRAPER_DIR))

from apps_storage import (  # noqa: E402
    describe_write_root,
    display_job_path,
    inbox_write_dir,
    safe_folder_part,
)
from drivers import BrowserMode, VALID_BROWSER_MODES, build_chrome_driver  # noqa: E402
from scrape_linkedin import append_error  # noqa: E402

DEFAULT_URL_FILE = SCRAPER_DIR / "stepstone_url.txt"
SEARCH_META_NAME = "search_meta.json"
JOBS_JSON_NAME = "scraped_jobs.json"
MANIFEST_NAME = "manifest.tsv"
MANIFEST_FIELDS = ("number", "company", "title", "url", "file", "status", "scraped_at")

JOB_CARD_XPATH = '//article[contains(@data-at, "job-item")]'
JOB_TITLE_LINK_XPATH = ".//h2/a"
JOB_PAGE_READY_XPATH = (
    '//h1[@data-at="header-job-title"] | //script[@type="application/ld+json"]'
)
NEXT_PAGE_XPATH = (
    '//a[contains(@aria-label, "Next") or contains(@aria-label, "Nächste") or '
    'contains(@class, "pagination") and .//span[contains(text(), "Nächste")]] | '
    '//*[contains(@id, "genesis-pagination")]//ul/li[last()]/a'
)
COOKIE_BUTTON_XPATH = (
    '//button[contains(@id, "cc-accept") or contains(@aria-label, "Akzeptieren")]'
)


def load_start_url(path: Path) -> str:
    if not path.is_file():
        raise FileNotFoundError(
            f"StepStone URL file not found: {path}\n"
            "Add one search URL, then run:\n"
            f"  python3 scraper/scrape_stepstone.py --url 'https://www.stepstone.de/jobs/…'"
        )
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            return line
    raise ValueError(f"No URL found in {path}")


def is_stepstone_url(url: str) -> bool:
    try:
        host = (urlparse(url).netloc or "").casefold()
    except ValueError:
        return False
    return "stepstone." in host


def new_run_dir() -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = inbox_write_dir() / f"stepstone_{stamp}"
    path.mkdir(parents=True, exist_ok=False)
    return path


def write_search_meta(run_dir: Path, search_url: str, extra: dict | None = None) -> None:
    payload = {
        "mode": "stepstone_search",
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
    exists = path.is_file()
    with path.open("a", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=MANIFEST_FIELDS, delimiter="\t")
        if not exists:
            writer.writeheader()
        writer.writerow({k: row.get(k, "") for k in MANIFEST_FIELDS})


def format_job_text(job: dict[str, str | None]) -> str:
    extra_lines: list[str] = []
    if job.get("date_posted"):
        extra_lines.append(f"Date posted: {job['date_posted']}")
    if job.get("employment_type"):
        extra_lines.append(f"Employment type: {job['employment_type']}")
    extra_block = "\n".join(extra_lines)
    if extra_block:
        extra_block += "\n"

    description = (job.get("description") or "").strip()
    return (
        f"Position: {job.get('title') or 'Unknown Position'}\n"
        f"Company: {job.get('company') or 'Unknown Company'}\n"
        f"URL: {job.get('url') or ''}\n"
        f"{extra_block}"
        f"{'-' * 40}\n\n"
        f"JOB DESCRIPTION:\n"
        f"{description}\n\n"
        f"{'-' * 40}\n"
    )


def save_run_job(run_dir: Path, number: int, job: dict[str, str | None]) -> Path:
    name = (
        f"{number:03d}_{safe_folder_part(str(job.get('company') or 'Company'))}-"
        f"{safe_folder_part(str(job.get('title') or 'Title'))}.txt"
    )
    path = run_dir / name
    path.write_text(format_job_text(job), encoding="utf-8")
    return path


def handle_cookies(driver: WebDriver) -> None:
    try:
        cookie_btn = WebDriverWait(driver, 5).until(
            EC.element_to_be_clickable((By.XPATH, COOKIE_BUTTON_XPATH))
        )
        cookie_btn.click()
        time.sleep(1)
    except TimeoutException:
        pass


def parse_job_page_source(html_content: str, job_url: str) -> dict[str, str | None]:
    """Parse StepStone job HTML — JSON-LD first, DOM selectors as fallback."""
    soup = BeautifulSoup(html_content, "html.parser")

    json_ld = soup.find("script", type="application/ld+json")
    if json_ld and json_ld.string:
        try:
            data = json.loads(json_ld.string)
            if data.get("@type") == "JobPosting":
                description_html = data.get("description") or ""
                description = BeautifulSoup(description_html, "html.parser").get_text(
                    separator=" ", strip=True
                )
                org = data.get("hiringOrganization") or {}
                company = org.get("name") if isinstance(org, dict) else None
                return {
                    "url": job_url,
                    "title": data.get("title") or "Unknown Position",
                    "company": company or "Unknown Company",
                    "date_posted": data.get("datePosted"),
                    "employment_type": data.get("employmentType"),
                    "description": description,
                }
        except (json.JSONDecodeError, TypeError):
            pass

    title_elem = soup.find("h1", {"data-at": "header-job-title"})
    company_elem = soup.find("span", {"data-at": "metadata-company-name"})
    desc_elem = soup.find("div", {"data-at": "job-ad-content"})

    return {
        "url": job_url,
        "title": title_elem.get_text(strip=True) if title_elem else "Unknown Position",
        "company": company_elem.get_text(strip=True) if company_elem else "Unknown Company",
        "description": (
            desc_elem.get_text(separator=" ", strip=True) if desc_elem else ""
        ),
        "date_posted": None,
        "employment_type": None,
    }


def description_ok(job: dict[str, str | None]) -> bool:
    text = (job.get("description") or "").strip()
    return len(text) > 80


def scrape_stepstone(
    start_url: str,
    *,
    driver: WebDriver,
    max_pages: int | None = None,
    max_jobs: int | None = None,
) -> list[dict[str, str | None]]:
    """Scrape StepStone search results until limits or pagination ends."""
    scraped_jobs: list[dict[str, str | None]] = []

    driver.get(start_url)
    handle_cookies(driver)

    current_page = 1
    while True:
        if max_pages is not None and current_page > max_pages:
            print(f"Reached --max-pages={max_pages}")
            break
        if max_jobs is not None and len(scraped_jobs) >= max_jobs:
            print(f"Reached --max-jobs={max_jobs}")
            break

        print(f"--- Scraping page {current_page} ---")

        WebDriverWait(driver, 10).until(
            EC.presence_of_element_located((By.XPATH, JOB_CARD_XPATH))
        )

        job_cards = driver.find_elements(By.XPATH, JOB_CARD_XPATH)
        print(f"Found {len(job_cards)} job(s) on page {current_page}.")

        main_window = driver.current_window_handle

        for index in range(len(job_cards)):
            if max_jobs is not None and len(scraped_jobs) >= max_jobs:
                print(f"Reached --max-jobs={max_jobs}")
                return scraped_jobs

            cards = driver.find_elements(By.XPATH, JOB_CARD_XPATH)
            if index >= len(cards):
                break
            card = cards[index]

            try:
                link_elem = card.find_element(By.XPATH, JOB_TITLE_LINK_XPATH)
                job_url = link_elem.get_attribute("href") or ""
                if not job_url:
                    continue

                driver.execute_script(
                    "arguments[0].scrollIntoView({block: 'center'});", link_elem
                )
                time.sleep(0.5)
                driver.execute_script("window.open(arguments[0], '_blank');", job_url)
                driver.switch_to.window(driver.window_handles[-1])

                WebDriverWait(driver, 10).until(
                    EC.presence_of_element_located((By.XPATH, JOB_PAGE_READY_XPATH))
                )

                parsed_job = parse_job_page_source(driver.page_source, job_url)
                scraped_jobs.append(parsed_job)
                print(
                    f"Scraped ({index + 1}/{len(job_cards)}): "
                    f"{parsed_job.get('title')} @ {parsed_job.get('company')}"
                )

                driver.close()
                driver.switch_to.window(main_window)

            except Exception as exc:  # noqa: BLE001 — continue batch
                print(f"Error processing job item {index + 1}: {exc}")
                append_error(f"StepStone job {index + 1} page {current_page}: {exc}")
                if len(driver.window_handles) > 1:
                    driver.close()
                    driver.switch_to.window(main_window)

        if max_jobs is not None and len(scraped_jobs) >= max_jobs:
            break

        try:
            next_button = WebDriverWait(driver, 5).until(
                EC.presence_of_element_located((By.XPATH, NEXT_PAGE_XPATH))
            )
            driver.execute_script(
                "arguments[0].scrollIntoView({block: 'center'});", next_button
            )
            time.sleep(1)
            driver.execute_script("arguments[0].click();", next_button)
            current_page += 1
            time.sleep(3)
        except TimeoutException:
            print("No more pages available. Stopping pagination.")
            break

    return scraped_jobs


def save_run_results(
    run_dir: Path,
    jobs: list[dict[str, str | None]],
) -> tuple[int, int]:
    """Write JSON, manifest, and numbered text files into the run folder."""
    (run_dir / JOBS_JSON_NAME).write_text(
        json.dumps(jobs, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    ok = 0
    failed = 0
    for number, job in enumerate(jobs, start=1):
        saved = save_run_job(run_dir, number, job)
        status = "ok" if description_ok(job) else "empty"
        if status == "ok":
            ok += 1
        else:
            failed += 1
            append_error(f"StepStone empty description: {job.get('url')}")
        append_manifest(
            run_dir,
            {
                "number": str(number),
                "company": str(job.get("company") or ""),
                "title": str(job.get("title") or ""),
                "url": str(job.get("url") or ""),
                "file": saved.name,
                "status": status,
                "scraped_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            },
        )
    return ok, failed


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Scrape StepStone search/list pages into a dated inbox run folder.\n"
            f"Write root: {describe_write_root()}"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  python3 scraper/scrape_stepstone.py\n"
            "  python3 scraper/scrape_stepstone.py --url 'https://www.stepstone.de/jobs/vollzeit'\n"
            "  python3 scraper/scrape_stepstone.py --max-pages 5\n"
            "  python3 scraper/scrape_stepstone.py --max-jobs 10\n"
        ),
    )
    parser.add_argument(
        "--url",
        help=f"StepStone search URL (default: read from {DEFAULT_URL_FILE.name})",
    )
    parser.add_argument(
        "--url-file",
        type=Path,
        default=DEFAULT_URL_FILE,
        help=f"File with one StepStone URL (default: {DEFAULT_URL_FILE.name})",
    )
    parser.add_argument(
        "--max-pages",
        type=int,
        default=None,
        help="Stop after this many result pages (default: no limit — all pages)",
    )
    parser.add_argument(
        "--max-jobs",
        type=int,
        default=None,
        help="Stop after this many jobs (default: no limit — all jobs on scraped pages)",
    )
    browser = parser.add_mutually_exclusive_group()
    browser.add_argument(
        "--visible",
        action="store_true",
        help="Show Chrome on-screen (default for StepStone)",
    )
    browser.add_argument(
        "--background",
        action="store_true",
        help="Run Chrome off-screen/minimized",
    )
    browser.add_argument(
        "--headless",
        action="store_true",
        help="Run Chrome headless (may be blocked)",
    )
    return parser


def resolve_stepstone_mode(*, visible: bool, background: bool, headless: bool) -> BrowserMode:
    if headless:
        return "headless"
    if background:
        return "background"
    if visible:
        return "visible"
    return "visible"


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    start_url = (args.url or "").strip()
    if not start_url:
        start_url = load_start_url(args.url_file.expanduser().resolve())

    if not is_stepstone_url(start_url):
        print(f"Warning: URL does not look like StepStone: {start_url}")

    mode = resolve_stepstone_mode(
        visible=args.visible,
        background=args.background,
        headless=args.headless,
    )
    if mode not in VALID_BROWSER_MODES:
        return 1

    run_dir = new_run_dir()
    write_search_meta(run_dir, start_url)

    print("StepStone search scrape")
    print(f"Search URL: {start_url}")
    print(f"Write root: {describe_write_root()}")
    print(f"Inbox run:  {display_job_path(run_dir)}")
    print(f"Browser mode: {mode}")
    if args.max_pages is None:
        print("Max pages: all (until no next page)")
    else:
        print(f"Max pages: {args.max_pages}")
    if args.max_jobs is not None:
        print(f"Max jobs: {args.max_jobs}")

    driver = build_chrome_driver(mode=mode, maximize=(mode == "visible"))
    try:
        jobs = scrape_stepstone(
            start_url,
            driver=driver,
            max_pages=args.max_pages,
            max_jobs=args.max_jobs,
        )
    finally:
        driver.quit()

    ok, failed = save_run_results(run_dir, jobs)

    finished_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    meta_path = run_dir / SEARCH_META_NAME
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta.update(
        {
            "finished_at": finished_at,
            "jobs_scraped": len(jobs),
            "ok": ok,
            "failed": failed,
        }
    )
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"\nScraped {len(jobs)} job(s) → {display_job_path(run_dir)}/")
    print(f"  {JOBS_JSON_NAME}, {MANIFEST_NAME}, numbered .txt files")
    print(f"Summary: ok={ok} failed={failed}")
    if failed:
        print(f"See {SCRAPER_DIR / 'scrape_errors.log'}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
