"""05_letter — Claude sole cover-letter writer → letter.json.

Standalone or via run_agents / after_cv_choice option 2:

  python agents/05_letter/run.py Applications/<Company>-<Job>
  python pipeline/run_agents.py Applications/<Company>-<Job> --from 05
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

_AGENT_DIR = Path(__file__).resolve().parent
_PIPELINE = _AGENT_DIR.parents[1]
if str(_PIPELINE) not in sys.path:
    sys.path.insert(0, str(_PIPELINE))

from config import (  # noqa: E402
    COMPANY_RESEARCH_JSON,
    COMPANY_RESEARCH_SELECTOR_KEYS,
    CV_BULLETS_JSON,
    CV_NAME,
    JOB_DESCRIPTION_NAME,
    LETTER_JSON,
    META_JSON,
    anthropic_draft_model,
    ensure_job_experiences_1,
    latest_job_experiences_path,
    load_env,
    read_latest_job_experiences,
    read_static_cv,
    resolve_job_folder,
)
from json_io import load_json, save_json  # noqa: E402
from jsonschema import Draft202012Validator  # noqa: E402
from ui_io import ui_ask  # noqa: E402
from language import (  # noqa: E402
    add_language_argument,
    apply_cli_language,
    get_job_language,
    language_label,
    load_prompt,
)
from llm.clients import anthropic_client  # noqa: E402
from llm.conversations import (  # noqa: E402
    append_conversation,
    get_conversation,
    load_session,
    mark_step,
    save_session,
    set_conversation,
    write_export_for_chat,
)
from llm.usage import usage_context  # noqa: E402

STEP_ID = "05_letter"
PROMPT_PATH = _AGENT_DIR / "prompt.txt"
SCHEMA_PATH = _AGENT_DIR / "schema.json"
LETTER_DRAFT_JSON = "letter_draft.json"

# How many times to ask Claude to fix an empty/invalid required paragraph
# before giving up and raising the schema-validation error.
_VALIDATION_REPAIR_MAX = 2

P1 = "Why_specific_company_position_and_its_responsibilities"
P1_A = f"{P1}_option_a"
P1_B = f"{P1}_option_b"
P2 = "Why_my_previous_experience_prepares_me_for_the_role"
P3 = "How_I_work_learn_and_collaborate"
P4 = "Why_the_company_and_I_are_a_strong_mutual_match"

LETTER_RESEARCH_KEYS = COMPANY_RESEARCH_SELECTOR_KEYS + (
    "why_apply_hooks",
)


def _load_prompt(job_folder: Path) -> str:
    return load_prompt(PROMPT_PATH, job_folder=job_folder)


def _load_schema() -> dict[str, Any]:
    if not SCHEMA_PATH.is_file():
        raise FileNotFoundError(f"Schema missing: {SCHEMA_PATH}")
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    if not isinstance(schema, dict):
        raise ValueError(f"Schema root must be an object: {SCHEMA_PATH}")
    return schema


def _schema_errors(data: dict[str, Any], schema: dict[str, Any]) -> list[tuple[str, str]]:
    """Return [(location, message)] for each schema violation (empty if valid)."""
    validator = Draft202012Validator(schema)
    errors = sorted(validator.iter_errors(data), key=lambda e: list(e.path))
    return [
        (".".join(str(p) for p in err.path) or "(root)", err.message)
        for err in errors
    ]


def _validate(data: dict[str, Any], schema: dict[str, Any]) -> None:
    errors = _schema_errors(data, schema)
    if not errors:
        return
    lines = [f"JSON failed schema {SCHEMA_PATH.name}:"]
    for loc, msg in errors[:12]:
        lines.append(f"  - {loc}: {msg}")
    raise ValueError("\n".join(lines))


def _load_job_description(job_folder: Path) -> str:
    path = job_folder / JOB_DESCRIPTION_NAME
    if not path.is_file():
        raise FileNotFoundError(f"Missing {JOB_DESCRIPTION_NAME} in {job_folder}")
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        raise ValueError(f"{path} is empty")
    return text


def _read_experiences(job_folder: Path) -> tuple[str, str]:
    ensure_job_experiences_1(job_folder)
    path = latest_job_experiences_path(job_folder)
    if path is None or not path.is_file():
        raise FileNotFoundError(f"No all_experiences_*.md found in {job_folder}")
    text = read_latest_job_experiences(job_folder)
    if text is None or not text.strip():
        raise ValueError(f"{path} is empty")
    return text, path.name


def load_company_research_for_letter(job_folder: Path) -> dict[str, Any] | None:
    """Curated company_research.json for letter writing (selector keys + hooks)."""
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
    for key in LETTER_RESEARCH_KEYS:
        if key in data:
            curated[key] = data[key]
    return curated or None


def _docx_to_text(path: Path) -> str:
    from docx import Document

    doc = Document(path)
    parts: list[str] = []
    for para in doc.paragraphs:
        text = para.text.strip()
        if text:
            parts.append(text)
    return "\n".join(parts).strip()


def load_cv_for_alignment(job_folder: Path) -> str:
    """Prefer rendered Lebenslauf.docx; else cv_bullets.json + static_cv skeleton."""
    cv_path = job_folder / CV_NAME
    if cv_path.is_file():
        try:
            text = _docx_to_text(cv_path)
            if text:
                return f"(from {CV_NAME})\n{text}"
        except Exception as exc:  # noqa: BLE001 — fall back to bullets
            print(f"Warning: could not read {CV_NAME} ({exc}); using cv_bullets.json")

    bullets_path = job_folder / CV_BULLETS_JSON
    chunks: list[str] = []
    if bullets_path.is_file():
        try:
            bullets = load_json(bullets_path)
            chunks.append(
                "cv_bullets.json:\n"
                + json.dumps(bullets, ensure_ascii=False, indent=2)
            )
        except (OSError, ValueError, json.JSONDecodeError):
            pass
    try:
        chunks.append("static_cv_part.JSON (skeleton):\n" + read_static_cv())
    except (OSError, FileNotFoundError, ValueError):
        pass
    if chunks:
        return "\n\n".join(chunks)
    return "(no Nassib Aboud - Lebenslauf 2026.docx or cv_bullets.json available)"


def _build_user_message(
    *,
    job_description: str,
    experiences: str,
    experiences_name: str,
    company_research: dict[str, Any] | None,
    cv_for_alignment: str,
    language_name: str,
) -> str:
    if company_research is None:
        company_block = (
            "## company_research\n"
            "**Company background:** not available"
        )
    else:
        company_block = (
            "## company_research\n"
            "**Company background:**\n"
            f"{json.dumps(company_research, ensure_ascii=False, indent=2)}"
        )
    return (
        f"Create the tailored {language_name} cover-letter body for this application.\n"
        "Follow the system instructions. Return ONLY the JSON object.\n\n"
        f"## job_description.txt\n"
        f"**Target job:**\n{job_description}\n\n"
        f"## {experiences_name}\n"
        f"**My background:** (job-local facts — use only these)\n{experiences}\n\n"
        f"{company_block}\n\n"
        f"## cv_for_alignment\n"
        f"**CV content (letter must complement, not copy):**\n{cv_for_alignment}\n"
    )


def _word_count(text: str) -> int:
    return len([w for w in text.split() if w.strip()])


def print_draft(draft: dict[str, Any]) -> None:
    """Pretty-print dual openings + remaining paragraphs."""
    sep = "=" * 72
    mid = "-" * 72
    print(f"\n{sep}")
    print("COVER LETTER DRAFT — pick opener A, B, or both")
    print(sep)

    a = str(draft.get(P1_A) or "").strip()
    b = str(draft.get(P1_B) or "").strip()
    print(f"\n[Option A] Company + position  ({_word_count(a)} words)")
    print(mid)
    print(a or "(empty)")

    print(f"\n[Option B] Company + position  ({_word_count(b)} words)")
    print(mid)
    if b:
        print(b)
    else:
        print("(empty — no second company hook)")

    for label, key in (
        ("Experience & professional fit", P2),
        ("Learning & work ethic", P3),
        ("Mutual fit & expectations", P4),
    ):
        text = str(draft.get(key) or "").strip()
        print(f"\n[{label}]  ({_word_count(text)} words)")
        print(mid)
        print(text or "(empty)")

    notes = str(draft.get("notes") or "").strip()
    if notes:
        print(f"\n[Notes]\n{mid}\n{notes}")

    chosen_preview = a  # default for count
    rest = (
        _word_count(str(draft.get(P2) or ""))
        + _word_count(str(draft.get(P3) or ""))
        + _word_count(str(draft.get(P4) or ""))
    )
    total_a = _word_count(a) + rest
    print(f"\n{sep}")
    print(f"Approx. words if Option A is chosen: {total_a}")
    if b:
        print(f"Approx. words if Option B is chosen: {_word_count(b) + rest}")
        print(
            f"Approx. words if Both (A+B) are chosen: "
            f"{_word_count(a) + _word_count(b) + rest}"
        )
    print(sep)


def draft_to_letter(draft: dict[str, Any], choice: str) -> dict[str, Any]:
    """Map draft + A/B/both choice → selected letter.json body."""
    choice = choice.strip().lower()
    a = str(draft.get(P1_A) or "").strip()
    b = str(draft.get(P1_B) or "").strip()
    if choice in ("a", "1"):
        p1 = a
    elif choice in ("b", "2"):
        p1 = b
        if not p1:
            raise ValueError("Option B is empty; choose A instead.")
    elif choice in ("c", "0", "both", "ab", "a+b", "a+b both"):
        if not b:
            raise ValueError("Option B is empty; cannot use Both — choose A.")
        p1 = f"{a}\n\n{b}"
    else:
        raise ValueError(f"Invalid P1 choice: {choice!r} (use a, b, or c/both)")

    letter = {
        P1: p1,
        P2: str(draft.get(P2) or "").strip(),
        P3: str(draft.get(P3) or "").strip(),
        P4: str(draft.get(P4) or "").strip(),
    }
    for key, value in letter.items():
        if not value:
            raise ValueError(f"Selected letter missing non-empty {key}")
    return letter


def prompt_p1_choice(draft: dict[str, Any]) -> str:
    has_b = bool(str(draft.get(P1_B) or "").strip())
    return ui_ask("opener", {"has_b": has_b})

def load_meta(job_folder: Path) -> dict[str, Any]:
    path = job_folder / META_JSON
    if not path.is_file():
        return {}
    meta = load_json(path)
    if not isinstance(meta, dict):
        return {}
    return meta


def paste_ready(meta: dict[str, Any], letter: dict[str, Any]) -> dict[str, Any]:
    overlap = set(meta) & set(letter)
    if overlap:
        raise ValueError(f"meta/letter key clash: {sorted(overlap)}")
    return {**meta, **letter}


def print_paste_ready(data: dict[str, Any]) -> None:
    sep = "=" * 72
    print(f"\n{sep}")
    print("PASTE-READY JSON (meta + letter body)")
    print(sep)
    print(json.dumps(data, ensure_ascii=False, indent=2))
    print(sep)


def save_draft(job_folder: Path, draft: dict[str, Any]) -> Path:
    path = job_folder / LETTER_DRAFT_JSON
    save_json(path, draft)
    return path


def save_letter(job_folder: Path, letter: dict[str, Any]) -> Path:
    path = job_folder / LETTER_JSON
    save_json(path, letter, schema_name="letter.schema.json")
    return path


def select_and_save(
    job_folder: Path,
    draft: dict[str, Any],
    *,
    choice: str | None = None,
) -> dict[str, Any]:
    """Pick A/B (interactive if needed), write letter.json, print paste-ready."""
    if choice is None:
        choice = prompt_p1_choice(draft)
    letter = draft_to_letter(draft, choice)
    save_letter(job_folder, letter)
    ready = paste_ready(load_meta(job_folder), letter)
    if not (job_folder / META_JSON).is_file():
        print(
            f"Warning: {META_JSON} missing — paste-ready JSON has letter body only."
        )
    print_paste_ready(ready)
    return letter


def _call_claude(
    messages: list[dict[str, Any]],
    schema: dict[str, Any],
    *,
    language_name: str = "German",
) -> dict[str, Any]:
    """Draft via Claude and validate; on an empty/invalid required paragraph,
    re-prompt the same conversation to fix it before giving up.

    Structured outputs (when used) guarantee the object shape but cannot enforce
    non-empty strings, so Claude can return a required paragraph as "". Rather
    than crash, ask it to fill the failing fields, up to _VALIDATION_REPAIR_MAX
    times, then raise the standard validation error if it still won't.
    """
    model = anthropic_draft_model()
    convo = list(messages)
    raw: dict[str, Any] = {}
    for attempt in range(_VALIDATION_REPAIR_MAX + 1):
        result = anthropic_client.complete(convo, model=model, schema=schema)
        if not isinstance(result, dict):
            raise ValueError(
                f"Expected JSON object from Claude, got {type(result).__name__}"
            )
        raw = result
        errors = _schema_errors(raw, schema)
        if not errors:
            return raw
        if attempt >= _VALIDATION_REPAIR_MAX:
            break
        bad_fields = ", ".join(loc for loc, _ in errors)
        convo = convo + [
            {"role": "assistant", "content": json.dumps(raw, ensure_ascii=False)},
            {
                "role": "user",
                "content": (
                    "These fields in your JSON are empty or invalid: "
                    f"{bad_fields}. Return ONLY a corrected, complete JSON object "
                    "matching the same schema — every required paragraph must be a "
                    f"non-empty {language_name} string. Do not leave any required field blank."
                ),
            },
        ]
    # Repair attempts exhausted — raise the standard schema-validation error.
    _validate(raw, schema)
    return raw


def generate_draft(job_folder: Path, job_description: str | None = None) -> dict[str, Any]:
    """Fresh Claude draft; write letter_draft.json; reset 05_letter conversation."""
    load_env()
    folder = job_folder.resolve()
    if not folder.is_dir():
        raise FileNotFoundError(f"Job folder not found: {folder}")

    with usage_context(folder, STEP_ID):
        return _generate_draft(folder, job_description)


def _generate_draft(folder: Path, job_description: str | None) -> dict[str, Any]:
    jd = job_description if job_description is not None else _load_job_description(folder)
    experiences, experiences_name = _read_experiences(folder)
    company_research = load_company_research_for_letter(folder)
    cv_for_alignment = load_cv_for_alignment(folder)

    prompt = _load_prompt(folder)
    schema = _load_schema()
    lang_name = language_label(get_job_language(folder))

    user = _build_user_message(
        job_description=jd,
        experiences=experiences,
        experiences_name=experiences_name,
        company_research=company_research,
        cv_for_alignment=cv_for_alignment,
        language_name=lang_name,
    )
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": prompt},
        {"role": "user", "content": user},
    ]

    raw = _call_claude(messages, schema, language_name=lang_name)
    save_draft(folder, raw)

    session = load_session(folder)
    set_conversation(session, STEP_ID, [])
    append_conversation(
        session,
        STEP_ID,
        messages[0],
        messages[1],
        {"role": "assistant", "content": json.dumps(raw, ensure_ascii=False)},
    )
    mark_step(session, STEP_ID, artifact=LETTER_DRAFT_JSON)
    save_session(folder, session)
    write_export_for_chat(folder, session)
    return raw


def refine_draft(job_folder: Path, feedback: str) -> dict[str, Any]:
    """Continue 05_letter conversation with user feedback; return updated draft."""
    load_env()
    folder = job_folder.resolve()
    feedback = feedback.strip()
    if not feedback:
        raise ValueError("Feedback is empty")

    with usage_context(folder, STEP_ID, override=False):
        return _refine_draft(folder, feedback)


def _refine_draft(folder: Path, feedback: str) -> dict[str, Any]:
    schema = _load_schema()
    session = load_session(folder)
    history = get_conversation(session, STEP_ID)
    if not history:
        raise RuntimeError(
            "No 05_letter conversation in session.json — run a fresh draft first."
        )

    user_msg = {
        "role": "user",
        "content": (
            "Revise the cover-letter JSON based on this feedback. "
            "Return ONLY the full updated JSON object (same keys as before).\n\n"
            f"{feedback}"
        ),
    }
    messages = list(history) + [user_msg]
    raw = _call_claude(
        messages,
        schema,
        language_name=language_label(get_job_language(folder)),
    )
    save_draft(folder, raw)

    append_conversation(
        session,
        STEP_ID,
        user_msg,
        {"role": "assistant", "content": json.dumps(raw, ensure_ascii=False)},
    )
    mark_step(session, STEP_ID, artifact=LETTER_DRAFT_JSON, note="refine")
    save_session(folder, session)
    write_export_for_chat(folder, session)
    return raw


def run(
    job_folder: Path, job_description: str | None = None
) -> dict[str, Any] | str:
    """Generate draft, pretty-print, select A/B, save letter.json; then menu.

    Returns letter dict, or ``jump:NN`` if the after-letter menu jumps.
    """
    folder = job_folder.resolve()
    draft = generate_draft(folder, job_description=job_description)
    print_draft(draft)
    letter = select_and_save(folder, draft)

    from steps.after_letter_choice import run as after_letter_choice

    branch = after_letter_choice(folder)
    if isinstance(branch, str) and branch.startswith("jump:"):
        return branch
    return letter


def main() -> None:
    parser = argparse.ArgumentParser(
        description="05_letter → letter.json (Claude sole cover-letter writer)"
    )
    parser.add_argument(
        "job_folder",
        help="Path to Applications/<Company>-<Job>/ (relative to own_project/ is OK)",
    )
    add_language_argument(parser)
    args = parser.parse_args()
    load_env()
    folder = resolve_job_folder(args.job_folder)
    print(f"Job folder: {folder}")
    apply_cli_language(folder, args.language)
    run(folder)


if __name__ == "__main__":
    main()
