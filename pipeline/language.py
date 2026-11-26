"""Per-job CV/letter output language (de default, en when needed)."""

from __future__ import annotations

import argparse
import re
from pathlib import Path

LANGUAGES = ("de", "en")
DEFAULT_LANGUAGE = "de"

_TOKEN = re.compile(r"\{\{lang\.([a-z_]+)\}\}")

_ALIASES = {
    "de": "de",
    "german": "de",
    "deutsch": "de",
    "en": "en",
    "english": "en",
    "englisch": "en",
}

# Strings interpolated into agent prompts via {{lang.*}} tokens.
PACKS: dict[str, dict[str, str]] = {
    "de": {
        "code": "de",
        "name": "German",
        "title_rule": (
            "  * Extract the job title from the job description.\n"
            "  * Write: `Bewerbung als {Job Title}`\n"
            "  * Adjust or translate the title when needed so it sounds natural "
            "in German."
        ),
        "greeting_rules": (
            "  * If the person’s last name and gender are reliably known, "
            "always use the formal greeting:\n"
            "    * Male: `Sehr geehrter Herr {Last Name},`\n"
            "    * Female: `Sehr geehrte Frau {Last Name},`\n"
            "  * Use only the last name in formal greetings.\n"
            "  * If only a first name is provided and no last name can be found, "
            "use: `Hallo {First Name},`\n"
            "  * Do not use the informal greeting when a last name is available.\n"
            "  * If no reliable contact person or gender can be identified, use: "
            "`Sehr geehrte Damen und Herren,`"
        ),
        "quote_rule": (
            "Inside JSON string values, do not use ASCII double quotes around "
            "names or titles. Use German quotes („…“) or no quotes. If an ASCII "
            '`" must appear, escape it as `\\"`.'
        ),
        "write_directly": (
            "Employer-facing bullet text must be German. Write German directly "
            "(no EN→DE translation stage). Facts may be English in the "
            "background file."
        ),
        "favorite_bullets_note": "",
        "write_style": "Write in professional, natural, idiomatic German.",
        "style_verbs": (
            "Prefer precise verbs such as „analysieren“, „ableiten“, "
            "„strukturieren“, „entwickeln“, „priorisieren“, „umsetzen“ and "
            "„zusammenführen“."
        ),
        "avoid_words": (
            "Do not overuse „spannend“, „besonders“, „begeistert“ or "
            "„interessant“."
        ),
        "terminology_rule": (
            "Use English terminology only when established in the industry or "
            "used in the job advertisement."
        ),
        "paragraph_strings": "All paragraph values must be German strings.",
    },
    "en": {
        "code": "en",
        "name": "English",
        "title_rule": (
            "  * Extract the job title from the job description.\n"
            "  * Write: `Application as {Job Title}`\n"
            "  * Keep the title in English as used in the job advertisement. "
            "Do not translate it into German."
        ),
        "greeting_rules": (
            "  * If the person’s last name and gender are reliably known, "
            "always use the formal greeting:\n"
            "    * Male: `Dear Mr {Last Name},`\n"
            "    * Female: `Dear Ms {Last Name},`\n"
            "  * Use only the last name in formal greetings.\n"
            "  * If only a first name is provided and no last name can be found, "
            "use: `Dear {First Name},`\n"
            "  * Do not use the informal greeting when a last name is available.\n"
            "  * If no reliable contact person or gender can be identified, use: "
            "`Dear Sir or Madam,`"
        ),
        "quote_rule": (
            "Inside JSON string values, do not use ASCII double quotes around "
            "names or titles. Use typographic quotes (“…”) or no quotes. If an "
            'ASCII `" must appear, escape it as `\\"`.'
        ),
        "write_directly": (
            "Employer-facing bullet text must be English. Write English "
            "directly. Facts in the background file are already English; do "
            "not leave German wording in the bullets."
        ),
        "favorite_bullets_note": (
            "The example bullets below are German source material. Adapt them "
            "into English rather than copying German wording."
        ),
        "write_style": "Write in professional, natural, idiomatic English.",
        "style_verbs": (
            'Prefer precise verbs such as “analyze”, “derive”, “structure”, '
            '“develop”, “prioritize”, “implement”, and “synthesize”.'
        ),
        "avoid_words": (
            'Do not overuse “exciting”, “especially”, “passionate”, or '
            '“interesting”.'
        ),
        "terminology_rule": (
            "Use German or other-language terms only when established in the "
            "industry or used in the job advertisement."
        ),
        "paragraph_strings": "All paragraph values must be English strings.",
    },
}


def normalize_language(raw: str | None) -> str:
    text = (raw or "").strip().lower()
    if not text:
        return DEFAULT_LANGUAGE
    lang = _ALIASES.get(text)
    if lang is None:
        raise ValueError(
            f"Unknown language {raw!r}. Use de (German) or en (English)."
        )
    return lang


def language_pack(lang: str | None = None) -> dict[str, str]:
    code = normalize_language(lang) if lang else DEFAULT_LANGUAGE
    return PACKS[code]


def language_label(lang: str | None = None) -> str:
    return language_pack(lang)["name"]


def apply_language(
    template: str,
    lang: str | None = None,
    *,
    job_folder: Path | None = None,
) -> str:
    """Replace {{lang.key}} tokens. Does not touch other braces (JSON examples)."""
    if lang is None and job_folder is not None:
        lang = get_job_language(job_folder)
    pack = language_pack(lang)

    def _repl(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in pack:
            raise KeyError(f"Unknown language token {{{{lang.{key}}}}}")
        return pack[key]

    return _TOKEN.sub(_repl, template)


def load_prompt(path: Path, *, job_folder: Path) -> str:
    if not path.is_file():
        raise FileNotFoundError(f"Prompt missing: {path}")
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        raise ValueError(f"Prompt is empty: {path}")
    return apply_language(text, job_folder=job_folder)


def get_job_language(job_folder: Path) -> str:
    from llm.conversations import load_session

    session = load_session(job_folder)
    raw = session.get("output_language")
    try:
        return normalize_language(raw if isinstance(raw, str) else None)
    except ValueError:
        return DEFAULT_LANGUAGE


def set_job_language(job_folder: Path, lang: str) -> str:
    from llm.conversations import load_session, save_session

    code = normalize_language(lang)
    session = load_session(job_folder)
    if session.get("output_language") == code:
        return code
    session["output_language"] = code
    save_session(job_folder, session)
    return code


def add_language_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--language",
        choices=LANGUAGES,
        default=None,
        help="CV/letter output language: de (German, default) or en (English).",
    )


def apply_cli_language(job_folder: Path, language: str | None) -> str:
    if language:
        lang = set_job_language(job_folder, language)
    else:
        lang = get_job_language(job_folder)
    print(f"Output language: {language_label(lang)}")
    return lang


def prompt_output_language(job_folder: Path) -> str:
    """Interactive one-shot: Enter keeps the stored/default language."""
    from ui_io import ui_ask

    current = get_job_language(job_folder)
    raw = ui_ask(
        "line",
        {
            "message": (
                f"CV/letter language [de/en] (current: {current}): "
            )
        },
    ).strip()
    if not raw:
        print(f"Output language: {language_label(current)}")
        return current
    try:
        lang = set_job_language(job_folder, raw)
    except ValueError as exc:
        print(f"{exc} — keeping {language_label(current)}.")
        return current
    print(f"Output language: {language_label(lang)}")
    return lang


def ensure_output_language(
    job_folder: Path,
    *,
    language: str | None = None,
    interactive: bool = False,
) -> str:
    """CLI flag wins; else prompt when interactive; else stored/default."""
    if language:
        return apply_cli_language(job_folder, language)
    if interactive:
        return prompt_output_language(job_folder)
    return apply_cli_language(job_folder, None)
