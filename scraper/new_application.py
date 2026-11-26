#!/usr/bin/env python3
"""Mode D — create a nested Company/Job application folder from the starter.

Copies Applications/folder_to_duplicate/ into the active write root:

  <root>/<Company>/<Job>/

<root> priority: /Volumes/S7/application (Plan A) → /Volumes/HD/application
(Plan B) → own_project/Applications/ (laptop).

  python3 scraper/new_application.py "Brainlab" "Product Owner Integrated OR"
  python3 pipeline/run_agents.py S7/Brainlab/Product_Owner_Integrated_OR
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

SCRAPER_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRAPER_DIR.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from apps_storage import (  # noqa: E402
    LOCAL_APPLICATIONS_DIR,
    describe_write_root,
    display_job_path,
    unique_job_folder,
)

STARTER = LOCAL_APPLICATIONS_DIR / "folder_to_duplicate"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 scraper/new_application.py",
        description=(
            "Mode D — duplicate folder_to_duplicate into <root>/<Company>/<Job>/."
        ),
    )
    parser.add_argument("company", help="Company name (becomes the parent folder)")
    parser.add_argument("job", help="Job / position title (becomes the job folder)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not STARTER.is_dir():
        raise SystemExit(f"Starter folder missing: {STARTER}")

    dest = unique_job_folder(args.company, args.job)
    if dest.exists():
        raise SystemExit(f"Already exists: {display_job_path(dest)}")

    print(f"Write root: {describe_write_root()}")
    shutil.copytree(STARTER, dest)
    print(f"Created {display_job_path(dest)}/")
    print("Fill job_description.txt (Position / Company / JOB DESCRIPTION), then:")
    print(f"  python3 pipeline/run_agents.py {display_job_path(dest)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
