"""02_research — company facts for 'why this company' → company_research.json.

Via run_agents.py or standalone:

  python agents/02_research/run.py Applications/Brainlab-Product_Owner_Integrated_OR
  python agents/02_research/run.py Applications/... --website https://example.com
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

# #region agent log
_DEBUG_LOG = Path("/Library/Projects/Agents/applications 2026/.cursor/debug-63825e.log")


def _dbg(hypothesis_id: str, location: str, message: str, data: dict[str, Any]) -> None:
    try:
        payload = {
            "sessionId": "63825e",
            "runId": "post-fix",
            "hypothesisId": hypothesis_id,
            "location": location,
            "message": message,
            "data": data,
            "timestamp": int(time.time() * 1000),
        }
        with _DEBUG_LOG.open("a", encoding="utf-8") as f:
            f.write(json.dumps(payload, ensure_ascii=False) + "\n")
    except OSError:
        pass


# #endregion

_AGENT_DIR = Path(__file__).resolve().parent
_PIPELINE = _AGENT_DIR.parents[1]
if str(_PIPELINE) not in sys.path:
    sys.path.insert(0, str(_PIPELINE))

from config import (  # noqa: E402
    COMPANY_RESEARCH_JSON,
    JOB_DESCRIPTION_NAME,
    META_JSON,
    gemini_research_model,
    load_env,
    resolve_job_folder,
)
from json_io import load_json, save_json  # noqa: E402
from llm.clients import gemini  # noqa: E402
from llm.conversations import (  # noqa: E402
    append_conversation,
    load_session,
    mark_step,
    save_session,
    set_conversation,
    write_export_for_chat,
)
from llm.usage import usage_context  # noqa: E402

STEP_ID = "02_research"
PROMPT_PATH = _AGENT_DIR / "prompt.txt"
SCHEMA_PATH = _AGENT_DIR / "schema.json"
IMPRESSUM_NAME = "impressum.txt"


def _load_prompt() -> str:
    if not PROMPT_PATH.is_file():
        raise FileNotFoundError(f"Prompt missing: {PROMPT_PATH}")
    text = PROMPT_PATH.read_text(encoding="utf-8").strip()
    if not text:
        raise ValueError(f"Prompt is empty: {PROMPT_PATH}")
    return text


def _load_job_description(job_folder: Path) -> str:
    path = job_folder / JOB_DESCRIPTION_NAME
    if not path.is_file():
        raise FileNotFoundError(f"Missing {JOB_DESCRIPTION_NAME} in {job_folder}")
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        raise ValueError(f"{path} is empty")
    return text


def _optional_text(path: Path) -> str:
    if not path.is_file():
        return ""
    return path.read_text(encoding="utf-8").strip()


def _company_hint(job_folder: Path) -> str:
    meta_path = job_folder / META_JSON
    if not meta_path.is_file():
        return ""
    try:
        meta = load_json(meta_path)
    except (OSError, ValueError):
        return ""
    name = str(meta.get("company_name") or "").strip()
    return name


def _build_user_message(
    *,
    job_description: str,
    company_name: str,
    website: str,
    impressum: str,
) -> str:
    parts = [
        "Research this employer for cover-letter 'why this company' hooks.",
        "Follow the system instructions. Return ONLY the JSON object.",
        "",
    ]
    if company_name:
        parts.append(f"## Company name hint (from meta.json)\n{company_name}\n")
    if website:
        parts.append(f"## Official website hint\n{website}\n")
    if impressum:
        parts.append(f"## impressum.txt\n{impressum}\n")
    parts.append(f"## job_description.txt\n{job_description}\n")
    return "\n".join(parts)


_RESEARCH_SECTIONS = (
    ("company_name", "Company"),
    ("official_website", "Website"),
    ("industry", "Industry"),
    ("products_services", "Products / services"),
    ("customers", "Customers"),
    ("values_unique", "Values / unique"),
    ("working_style", "Working style"),
)


def print_research(data: dict[str, Any]) -> None:
    """Pretty-print company research for the terminal."""
    sep = "=" * 72
    mid = "-" * 72
    print(f"\n{sep}")
    print("COMPANY RESEARCH — hooks for the letter")
    print(sep)

    for key, label in _RESEARCH_SECTIONS:
        value = str(data.get(key) or "").strip() or "(empty)"
        print(f"\n[{label}]")
        print(mid)
        print(f"  {value}")

    developments = data.get("recent_developments")
    print("\n[Recent developments]")
    print(mid)
    if isinstance(developments, list) and developments:
        for i, item in enumerate(developments, 1):
            if isinstance(item, dict):
                fact = str(item.get("fact") or "").strip() or "(empty)"
                why = str(item.get("why_relevant") or "").strip() or "(empty)"
                source = str(item.get("source_url") or "").strip() or "(none)"
                print(f"  {i}. {fact}")
                print(f"     why:  {why}")
                print(f"     src:  {source}")
            else:
                print(f"  {i}. {item}")
    else:
        print("  (none)")

    hooks = data.get("why_apply_hooks")
    print("\n[Why-apply hooks]")
    print(mid)
    if isinstance(hooks, list) and hooks:
        for i, hook in enumerate(hooks, 1):
            print(f"  {i}. {hook}")
    else:
        print("  (none)")

    sources = data.get("sources_used")
    print("\n[Sources]")
    print(mid)
    if isinstance(sources, list) and sources:
        for i, url in enumerate(sources, 1):
            print(f"  {i}. {url}")
    else:
        print("  (none)")

    notes = str(data.get("confidence_notes") or "").strip()
    if notes:
        print("\n[Confidence notes]")
        print(mid)
        print(f"  {notes}")

    print(f"\n{sep}")


def run(
    job_folder: Path,
    job_description: str | None = None,
    *,
    website: str = "",
) -> dict[str, Any]:
    """Research employer; write company_research.json; record conversation."""
    load_env()
    folder = job_folder.resolve()
    if not folder.is_dir():
        raise FileNotFoundError(f"Job folder not found: {folder}")

    with usage_context(folder, STEP_ID):
        return _run(folder, job_description, website=website)


def _run(
    folder: Path,
    job_description: str | None,
    *,
    website: str = "",
) -> dict[str, Any]:
    jd = job_description if job_description is not None else _load_job_description(folder)
    company_name = _company_hint(folder)
    impressum = _optional_text(folder / IMPRESSUM_NAME)
    website = (website or "").strip()

    prompt = _load_prompt()
    model = gemini_research_model()
    user = _build_user_message(
        job_description=jd,
        company_name=company_name,
        website=website,
        impressum=impressum,
    )

    messages: list[dict[str, Any]] = [
        {"role": "system", "content": prompt},
        {"role": "user", "content": user},
    ]

    # #region agent log
    schema_obj = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    required = list(schema_obj.get("required") or [])
    props = list((schema_obj.get("properties") or {}).keys())
    orphan_required = [k for k in required if k not in props]
    prompt_asks_company = '"company_name"' in prompt
    prompt_asks_sizes = "customer_numbers/sizes" in prompt
    _dbg(
        "A,B,C",
        "02_research/run.py:pre_gemini",
        "schema vs prompt field check",
        {
            "required": required,
            "properties": props,
            "orphan_required": orphan_required,
            "company_name_in_required": "company_name" in required,
            "company_name_in_properties": "company_name" in props,
            "prompt_asks_company_name": prompt_asks_company,
            "prompt_asks_customer_numbers_sizes": prompt_asks_sizes,
            "model": model,
        },
    )
    # #endregion

    try:
        data = gemini.ask_json_with_search(system=prompt, user=user, model=model)
    except Exception as exc:
        # #region agent log
        _dbg(
            "D,E",
            "02_research/run.py:gemini_error",
            "gemini call failed before schema",
            {"error_type": type(exc).__name__, "error": str(exc)[:500]},
        )
        # #endregion
        raise
    if not isinstance(data, dict):
        raise ValueError(f"Expected JSON object from Gemini, got {type(data).__name__}")

    # #region agent log
    returned_keys = list(data.keys())
    _dbg(
        "A,B",
        "02_research/run.py:post_gemini",
        "gemini JSON keys before save_json",
        {
            "returned_keys": returned_keys,
            "has_company_name": "company_name" in data,
            "has_customer_numbers_sizes": "customer_numbers/sizes" in data,
            "missing_required": [k for k in required if k not in data],
            "extra_vs_properties": [k for k in returned_keys if k not in props],
        },
    )
    # #endregion

    try:
        save_json(folder / COMPANY_RESEARCH_JSON, data, schema_path=SCHEMA_PATH)
    except ValueError as exc:
        # #region agent log
        _dbg(
            "A,B",
            "02_research/run.py:schema_fail",
            "save_json schema validation failed",
            {"error": str(exc)[:800]},
        )
        # #endregion
        raise

    session = load_session(folder)
    set_conversation(session, STEP_ID, [])
    append_conversation(
        session,
        STEP_ID,
        messages[0],
        messages[1],
        {"role": "assistant", "content": json.dumps(data, ensure_ascii=False)},
    )
    mark_step(session, STEP_ID, artifact=COMPANY_RESEARCH_JSON)
    save_session(folder, session)
    write_export_for_chat(folder, session)

    print_research(data)
    return data


def main() -> None:
    parser = argparse.ArgumentParser(
        description="02_research → company_research.json (Gemini + Google Search)"
    )
    parser.add_argument(
        "job_folder",
        help="Path to Applications/<Company>-<Job>/ (relative to own_project/ is OK)",
    )
    parser.add_argument(
        "--website",
        default="",
        help="Optional official company website URL hint",
    )
    args = parser.parse_args()
    load_env()
    folder = resolve_job_folder(args.job_folder)
    print(f"Job folder: {folder}")
    run(folder, website=args.website)


if __name__ == "__main__":
    main()
