"""Shared jump-to-step prompts for the interactive pipeline."""

from __future__ import annotations

JUMP_PREFIX = "jump:"
VALID_STEPS = frozenset({"01", "02", "03", "04", "05", "06"})


def normalize_step(raw: str) -> str | None:
    """Normalize user input to 01–06, or None if invalid."""
    text = raw.strip().lower()
    if not text:
        return None
    if text.isdigit():
        num = f"{int(text):02d}"
        return num if num in VALID_STEPS else None
    if text in VALID_STEPS:
        return text
    return None


def parse_jump(action: str) -> str | None:
    """Return step num if action is jump:NN, else None."""
    if not action.startswith(JUMP_PREFIX):
        return None
    return normalize_step(action[len(JUMP_PREFIX) :])


def is_jump(action: str) -> bool:
    return parse_jump(action) is not None


def prompt_jump_step() -> str:
    """Ask for a step number; return ``jump:01`` … ``jump:06``."""
    from ui_io import ui_ask

    while True:
        raw = ui_ask(
            "jump_step",
            {"message": "Jump to step [01-06]: ", "valid_steps": sorted(VALID_STEPS)},
        )
        num = normalize_step(raw)
        if num is not None:
            return f"{JUMP_PREFIX}{num}"
        print("Please enter 01, 02, 03, 04, 05, or 06.")
