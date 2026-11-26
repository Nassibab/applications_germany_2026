"""Shared CLI bootstrap so you can run any step file alone."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


def ensure_pipeline_on_path() -> Path:
    pipeline_dir = Path(__file__).resolve().parents[1]
    if str(pipeline_dir) not in sys.path:
        sys.path.insert(0, str(pipeline_dir))
    return pipeline_dir


def parse_job_folder(description: str) -> Path:
    ensure_pipeline_on_path()
    from config import load_env, resolve_job_folder

    parser = argparse.ArgumentParser(description=description)
    parser.add_argument(
        "job_folder",
        help="Path to Applications/<Company>/<Job>/ (or S7/… / HD/…; relative paths OK)",
    )
    args = parser.parse_args()
    load_env()
    folder = resolve_job_folder(args.job_folder)
    print(f"Job folder: {folder}")
    return folder
