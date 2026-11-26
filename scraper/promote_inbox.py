#!/usr/bin/env python3
"""Promote Mode C inbox jobs into nested <root>/<Company>/<Job>/ folders.

After scrape_linkedin_search.py fills <root>/_inbox/<run_id>/ with numbered
.txt files (flat), pick the jobs you want and promote them (copies Word
templates + master portfolio via Mode B's setup_job_folder).

Legacy per-job subfolders are still supported for older inbox runs.

  python3 scraper/promote_inbox.py Applications/_inbox/20260808_163045 --list
  python3 scraper/promote_inbox.py S7/_inbox/20260808_163045 --numbers 1,3,5
  python3 scraper/promote_inbox.py Applications/_inbox/20260808_163045/001_Acme-PO.txt
  python3 scraper/promote_inbox.py Applications/_inbox/20260808_163045 --all

Then run the pipeline on a promoted folder:
  python3 pipeline/run_agents.py Applications/<Company>/<Job>
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

SCRAPER_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRAPER_DIR.parent
if str(SCRAPER_DIR) not in sys.path:
    sys.path.insert(0, str(SCRAPER_DIR))
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from apps_storage import (  # noqa: E402
    LOCAL_APPLICATIONS_DIR,
    applications_search_roots,
    display_job_path,
    inbox_search_dirs,
    inbox_write_dir,
)
from scrape_linkedin import (  # noqa: E402
    JOB_DESCRIPTION_NAME,
    duplicate_info,
    folder_for_url,
    load_registry,
    normalize_job_url,
    register_job,
    registry_lock,
    setup_job_folder,
)

_NUM_PREFIX_RE = re.compile(r"^(\d{3})_")


def parse_job_description(text: str) -> dict[str, str]:
    """Recover title/company/url/description/hiring_team from inbox JD text."""
    lines = text.splitlines()
    title = ""
    company = ""
    url = ""
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("Position:"):
            title = line.split(":", 1)[1].strip()
        elif line.startswith("Company:"):
            company = line.split(":", 1)[1].strip()
        elif line.startswith("URL:"):
            url = line.split(":", 1)[1].strip()
        elif set(line.strip()) == {"-"} and len(line.strip()) >= 10:
            i += 1
            break
        i += 1

    rest = "\n".join(lines[i:]).strip()
    description = rest
    hiring_team = ""

    if rest.upper().startswith("JOB DESCRIPTION:"):
        rest = rest.split(":", 1)[1].lstrip("\n")

    hiring_markers = ("\nHIRING TEAM:\n", "\nHIRING TEAM:")
    for marker in hiring_markers:
        if marker in rest:
            description, hiring_raw = rest.split(marker, 1)
            hiring_team = hiring_raw.strip()
            # Drop trailing separator line(s)
            if "\n---" in hiring_team:
                hiring_team = hiring_team.split("\n---", 1)[0].strip()
            break
    else:
        if "\n---" in description:
            description = description.rsplit("\n---", 1)[0].strip()

    description = description.strip()
    if description.endswith("\n" + ("-" * 40)):
        description = description[: -(len("-" * 40) + 1)].rstrip()

    return {
        "title": title or "Unknown Position",
        "company": company or "Unknown Company",
        "url": normalize_job_url(url) if url else "",
        "description": description,
        "hiring_team": hiring_team,
    }


def load_inbox_job(path: Path) -> dict[str, str]:
    """Load from a flat numbered .txt file or a legacy per-job folder."""
    if path.is_file():
        job = parse_job_description(path.read_text(encoding="utf-8"))
    else:
        jd = path / JOB_DESCRIPTION_NAME
        if not jd.exists():
            raise FileNotFoundError(f"Missing {JOB_DESCRIPTION_NAME} in {path}")
        job = parse_job_description(jd.read_text(encoding="utf-8"))
        meta_path = path / "meta.json"
        if meta_path.exists():
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            job["title"] = (meta.get("title") or job["title"]).strip() or job["title"]
            job["company"] = (meta.get("company") or job["company"]).strip() or job["company"]
            if meta.get("url"):
                job["url"] = normalize_job_url(meta["url"])
    if not job["url"]:
        raise ValueError(f"No job URL in {path}")
    return job


def inbox_item_number(path: Path) -> int | None:
    name = path.stem if path.is_file() else path.name
    m = _NUM_PREFIX_RE.match(name)
    return int(m.group(1)) if m else None


def list_inbox_items(run_dir: Path) -> list[Path]:
    """Numbered flat .txt files, plus legacy numbered job folders if present."""
    items: list[Path] = []
    for p in sorted(run_dir.iterdir()):
        if p.is_file() and p.suffix.lower() == ".txt" and inbox_item_number(p) is not None:
            items.append(p)
        elif (
            p.is_dir()
            and (p / JOB_DESCRIPTION_NAME).exists()
            and inbox_item_number(p) is not None
        ):
            items.append(p)
    return sorted(items, key=lambda p: (inbox_item_number(p) or 0, p.name))


def resolve_run_dir(path: Path) -> Path:
    path = path.expanduser()
    if path.is_file():
        # Allow promoting one flat inbox .txt by path.
        if path.suffix.lower() == ".txt" and inbox_item_number(path) is not None:
            if path.exists():
                return path.resolve()
        raise ValueError(f"Expected an inbox run folder or numbered job .txt, got: {path}")
    if path.exists():
        return path.resolve()

    raw = str(path).replace("\\", "/")
    # Accept S7/_inbox/... or HD/_inbox/... display paths from Mode C output.
    for prefix in ("S7/", "HD/", "Applications/", "application/"):
        if raw.startswith(prefix):
            raw = raw[len(prefix) :]
            break

    rel = Path(raw)
    candidates: list[Path] = [
        (PROJECT_ROOT / path).resolve(),
        (LOCAL_APPLICATIONS_DIR / path).resolve(),
        (PROJECT_ROOT / "Applications" / rel).resolve(),
    ]
    for root in applications_search_roots():
        candidates.append((root / rel).resolve())
        candidates.append((root / "_inbox" / rel.name).resolve())
        if rel.parts and rel.parts[0] == "_inbox":
            candidates.append((root / rel).resolve())
    for inbox in inbox_search_dirs():
        candidates.append((inbox / rel.name).resolve())
        candidates.append((inbox / rel).resolve())
    # Active write inbox (may not exist yet in search list)
    candidates.append((inbox_write_dir() / rel.name).resolve())

    for candidate in candidates:
        if candidate.exists():
            return candidate
    raise FileNotFoundError(f"Inbox path not found: {path}")


def is_numbered_inbox_job(path: Path) -> bool:
    """True for one numbered inbox job (.txt file or legacy folder)."""
    if path.is_file():
        return path.suffix.lower() == ".txt" and inbox_item_number(path) is not None
    return (
        path.is_dir()
        and (path / JOB_DESCRIPTION_NAME).is_file()
        and inbox_item_number(path) is not None
    )


def print_list(run_dir: Path) -> None:
    items = list_inbox_items(run_dir)
    if not items:
        print(f"No inbox jobs in {display_job_path(run_dir)}")
        return
    print(f"Inbox: {display_job_path(run_dir)} ({len(items)} job(s))\n")
    for item in items:
        num = inbox_item_number(item)
        try:
            job = load_inbox_job(item)
            label = f"{job['company']} — {job['title']}"
            url = job.get("url") or ""
        except (OSError, ValueError, json.JSONDecodeError):
            label = "(unreadable)"
            url = ""
        prefix = f"{num:03d}" if num is not None else "???"
        print(f"  {prefix}  {item.name}")
        print(f"       {label}")
        if url:
            print(f"       {url}")


def promote_one(item: Path, *, force: bool) -> Path:
    job = load_inbox_job(item)
    with registry_lock():
        registry = load_registry()
        is_dup, reason = duplicate_info(job["url"], registry)
        if is_dup and not force:
            existing = folder_for_url(job["url"])
            if existing is not None:
                print(f"SKIP {item.name}\n  → already promoted / scraped: {reason}")
                return existing
            print(f"SKIP {item.name}\n  → {reason}")
            raise RuntimeError(reason)

        out = setup_job_folder(job)
        register_job(job, out, registry)
    print(f"PROMOTED {item.name}")
    print(f"  → {display_job_path(out)}/")
    print(f"    {job['company']} / {job['title']}")
    return out


def parse_numbers(raw: str) -> set[int]:
    nums: set[int] = set()
    for part in raw.replace(" ", "").split(","):
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            start, end = int(a), int(b)
            if end < start:
                start, end = end, start
            nums.update(range(start, end + 1))
        else:
            nums.add(int(part))
    return nums


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 scraper/promote_inbox.py",
        description=(
            "Promote Mode C inbox jobs into <root>/<Company>/<Job>/ "
            "(Word templates + all_experiences_1.md)."
        ),
        epilog=(
            "Examples:\n"
            "  python3 scraper/promote_inbox.py Applications/_inbox/20260808_163045 --list\n"
            "  python3 scraper/promote_inbox.py S7/_inbox/20260808_163045 --numbers 1,3,5\n"
            "  python3 scraper/promote_inbox.py Applications/_inbox/20260808_163045 --all\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "path",
        type=Path,
        help="Inbox run folder (<root>/_inbox/<run_id>) or one numbered job .txt / legacy folder",
    )
    action = parser.add_mutually_exclusive_group()
    action.add_argument(
        "--list",
        action="store_true",
        help="List jobs in the inbox run; do not promote",
    )
    action.add_argument(
        "--numbers",
        default="",
        help="Comma-separated numbers / ranges to promote (e.g. 1,3,5-8)",
    )
    action.add_argument(
        "--all",
        action="store_true",
        help="Promote every job in the inbox run",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Promote even if URL already exists in registry / Applications",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    path = resolve_run_dir(args.path)

    if is_numbered_inbox_job(path):
        if args.list:
            print_list(path.parent)
            return 0
        if args.all or args.numbers:
            print("Path is a single inbox job — ignoring --all/--numbers.")
        try:
            out = promote_one(path, force=args.force)
        except RuntimeError:
            return 1
        print(f"\nNext: python3 pipeline/run_agents.py {display_job_path(out)}")
        return 0

    run_dir = path
    if not run_dir.is_dir():
        raise FileNotFoundError(f"Inbox run not found: {run_dir}")

    if args.list or (not args.all and not args.numbers):
        print_list(run_dir)
        if not args.list and not args.all and not args.numbers:
            print("\nPass --numbers …, --all, or --list.")
        return 0

    items = list_inbox_items(run_dir)
    if args.numbers:
        wanted = parse_numbers(args.numbers)
        items = [p for p in items if inbox_item_number(p) in wanted]
        missing = wanted - {inbox_item_number(p) for p in items if inbox_item_number(p)}
        if missing:
            print(f"Warning: numbers not found: {sorted(missing)}")

    if not items:
        print("Nothing to promote.")
        return 1

    ok = 0
    failed = 0
    last: Path | None = None
    for item in items:
        try:
            last = promote_one(item, force=args.force)
            ok += 1
        except RuntimeError:
            failed += 1
    print(f"\nPromoted {ok}, skipped/failed {failed}.")
    if last is not None:
        print(f"Next: python3 pipeline/run_agents.py {display_job_path(last)}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
