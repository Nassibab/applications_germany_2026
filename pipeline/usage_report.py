"""Report LLM cost estimates from per-job usage.json and the project ledger.

  python3 pipeline/usage_report.py                          # all jobs (ledger)
  python3 pipeline/usage_report.py Applications/CHECK24/PO  # one job
  python3 pipeline/usage_report.py --by-provider            # ledger by provider
  python3 pipeline/usage_report.py --by-job                 # ledger by job_key
"""

from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

_PIPELINE = Path(__file__).resolve().parent
if str(_PIPELINE) not in sys.path:
    sys.path.insert(0, str(_PIPELINE))

from config import load_env, resolve_job_folder  # noqa: E402
from llm.usage import (  # noqa: E402
    LEDGER_PATH,
    format_job_summary,
    load_job_usage,
    load_ledger,
)


def _fmt_usd(v: float) -> str:
    return f"${v:.4f}"


def _print_ledger_overview(ledger: dict[str, Any]) -> None:
    calls = ledger.get("calls") or []
    totals = ledger.get("totals") or {}
    print(f"Ledger: {LEDGER_PATH}")
    print(f"Calls: {len(calls)}")
    print(f"Total: {_fmt_usd(float(totals.get('usd') or 0))}")
    if ledger.get("pricing_as_of"):
        print(f"Pricing as of: {ledger['pricing_as_of']} (estimate)")


def _print_by_provider(ledger: dict[str, Any]) -> None:
    by: dict[str, dict[str, float | int]] = defaultdict(
        lambda: {"usd": 0.0, "calls": 0, "input_tokens": 0, "output_tokens": 0}
    )
    for c in ledger.get("calls") or []:
        p = str(c.get("provider") or "?")
        by[p]["usd"] = float(by[p]["usd"]) + float(c.get("usd") or 0)
        by[p]["calls"] = int(by[p]["calls"]) + 1
        by[p]["input_tokens"] = int(by[p]["input_tokens"]) + int(
            c.get("input_tokens") or 0
        )
        by[p]["output_tokens"] = int(by[p]["output_tokens"]) + int(
            c.get("output_tokens") or 0
        )
    print("By provider:")
    print(f"{'provider':<12} {'calls':>6} {'in_tok':>10} {'out_tok':>10} {'usd':>10}")
    for p, row in sorted(by.items(), key=lambda x: -float(x[1]["usd"])):
        print(
            f"{p:<12} {int(row['calls']):>6} {int(row['input_tokens']):>10} "
            f"{int(row['output_tokens']):>10} {_fmt_usd(float(row['usd'])):>10}"
        )


def _print_by_job(ledger: dict[str, Any]) -> None:
    by: dict[str, dict[str, float | int]] = defaultdict(
        lambda: {"usd": 0.0, "calls": 0}
    )
    for c in ledger.get("calls") or []:
        key = str(c.get("job_key") or c.get("job_folder") or "?")
        by[key]["usd"] = float(by[key]["usd"]) + float(c.get("usd") or 0)
        by[key]["calls"] = int(by[key]["calls"]) + 1
    print("By job:")
    print(f"{'job':<48} {'calls':>6} {'usd':>10}")
    for key, row in sorted(by.items(), key=lambda x: -float(x[1]["usd"])):
        print(f"{key:<48} {int(row['calls']):>6} {_fmt_usd(float(row['usd'])):>10}")


def _print_job(folder: Path) -> None:
    text = format_job_summary(folder)
    if text:
        print(text)
        data = load_job_usage(folder)
        print(f"\nDetail ({len(data.get('calls') or [])} calls):")
        for c in data.get("calls") or []:
            extra = ""
            if c.get("search_queries"):
                extra += f" search={c['search_queries']}"
            if c.get("note"):
                extra += f" ({c['note']})"
            print(
                f"  {c.get('ts')}  {c.get('step'):<18} {c.get('provider')}/"
                f"{c.get('model')}  in={c.get('input_tokens')} out={c.get('output_tokens')}"
                f"{extra}  {_fmt_usd(float(c.get('usd') or 0))}"
            )
    else:
        print(f"No usage recorded yet for {folder}")
        print(f"(expected file: {folder / 'usage.json'})")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Show estimated LLM costs per job or across the project ledger"
    )
    parser.add_argument(
        "job_folder",
        nargs="?",
        help="Optional job folder (Applications/… or S7/… / HD/…). Omit for full ledger.",
    )
    parser.add_argument(
        "--by-provider",
        action="store_true",
        help="Break down the project ledger by provider only",
    )
    parser.add_argument(
        "--by-job",
        action="store_true",
        help="Break down the project ledger by job_key only",
    )
    args = parser.parse_args(argv)
    load_env()

    if args.job_folder:
        folder = resolve_job_folder(args.job_folder)
        _print_job(folder)
        return 0

    ledger = load_ledger()
    _print_ledger_overview(ledger)
    show_provider = args.by_provider or not args.by_job
    show_job = args.by_job or not args.by_provider
    # With no flags: show both. With one flag: show that only.
    if args.by_provider and not args.by_job:
        show_provider, show_job = True, False
    elif args.by_job and not args.by_provider:
        show_provider, show_job = False, True
    else:
        show_provider, show_job = True, True

    if show_provider:
        print()
        _print_by_provider(ledger)
    if show_job:
        print()
        _print_by_job(ledger)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
