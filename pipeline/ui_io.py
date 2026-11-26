"""Shared prompt + log routing for terminal and browser UI."""

from __future__ import annotations

import sys
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from queue import Empty, Queue
from typing import Any, Protocol


class PromptProvider(Protocol):
    """Ask the user for input; kind + payload describe the UI to show."""

    def ask(self, kind: str, payload: dict[str, Any] | None = None) -> str: ...


@dataclass
class TerminalPromptProvider:
    """Default: stdin/stdout like the original pipeline."""

    def ask(self, kind: str, payload: dict[str, Any] | None = None) -> str:
        payload = payload or {}
        if kind == "line":
            message = str(payload.get("message", ""))
            try:
                return input(message).strip()
            except EOFError:
                print("\nNo input; aborting.")
                raise SystemExit(1) from None

        if kind == "multiline":
            prompt = str(payload.get("message", ""))
            if prompt:
                print(prompt)
            print("(End with an empty line.)")
            lines: list[str] = []
            while True:
                try:
                    line = input()
                except EOFError:
                    break
                if line == "" and lines:
                    break
                if line == "" and not lines:
                    continue
                lines.append(line)
            return "\n".join(lines).strip()

        if kind == "choice":
            message = str(payload.get("message", "Choice: "))
            valid = payload.get("valid") or []
            while True:
                try:
                    raw = input(message).strip().lower()
                except EOFError:
                    print("\nNo input; aborting.")
                    raise SystemExit(1) from None
                if not valid or raw in valid:
                    return raw
                print(f"Please enter one of: {', '.join(valid)}.")

        if kind == "step_confirm":
            message = str(
                payload.get(
                    "message",
                    "Run this step? [Enter=yes / s=skip / j=jump / q=quit]: ",
                )
            )
            while True:
                try:
                    raw = input(message).strip().lower()
                except EOFError:
                    print("\nNo input; aborting.")
                    raise SystemExit(1) from None
                if raw in ("", "y", "yes"):
                    return "y"
                if raw in ("s", "skip"):
                    return "s"
                if raw in ("j", "jump"):
                    from jump_nav import prompt_jump_step

                    return prompt_jump_step()
                if raw in ("q", "quit"):
                    return "q"
                print("Please press Enter, s, j, or q.")

        if kind == "jump_step":
            from jump_nav import VALID_STEPS, normalize_step

            message = str(payload.get("message", "Jump to step [01-06]: "))
            while True:
                try:
                    raw = input(message).strip()
                except EOFError:
                    print("\nNo input; aborting.")
                    raise SystemExit(1) from None
                num = normalize_step(raw)
                if num is not None:
                    return num
                print(
                    "Please enter "
                    + ", ".join(sorted(VALID_STEPS))
                    + "."
                )

        if kind == "yes_no":
            message = str(payload.get("message", "[y/N]: "))
            default = str(payload.get("default", "n")).lower()
            try:
                raw = input(message).strip().lower()
            except EOFError:
                return default
            if not raw:
                return default
            return raw

        if kind == "opener":
            has_b = bool(payload.get("has_b"))
            while True:
                try:
                    if has_b:
                        raw = input(
                            "\nChoose opening paragraph: "
                            "[A] Option A  [B] Option B  [C] Both: "
                        ).strip().lower()
                    else:
                        raw = input(
                            "\nOnly Option A is available. Press Enter to use A "
                            "(or type A): "
                        ).strip().lower()
                        if raw == "":
                            raw = "a"
                except EOFError:
                    print("\nNo input; using Option A.")
                    return "a"
                if raw in ("a", "1", "option a", "option_a"):
                    return "a"
                if has_b and raw in ("b", "2", "option b", "option_b"):
                    return "b"
                if has_b and raw in ("c", "0", "3", "both", "ab", "a+b"):
                    return "c"
                print("Please enter A" + (", B, or C (Both)." if has_b else "."))

        raise ValueError(f"Unknown prompt kind: {kind!r}")


@dataclass
class WebPromptProvider:
    """Blocks until the browser POSTs a response via respond()."""

    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _pending: dict[str, Any] | None = field(default=None, repr=False)
    _event: threading.Event = field(default_factory=threading.Event, repr=False)
    _response: str = field(default="", repr=False)
    _cancelled: bool = field(default=False, repr=False)

    def cancel(self) -> None:
        with self._lock:
            self._cancelled = True
            self._pending = None
            self._response = ""
        self._event.set()

    def pending_prompt(self) -> dict[str, Any] | None:
        with self._lock:
            return dict(self._pending) if self._pending else None

    def respond(self, value: str) -> bool:
        with self._lock:
            if self._pending is None:
                return False
            self._response = value
            self._pending = None
        self._event.set()
        return True

    def ask(self, kind: str, payload: dict[str, Any] | None = None) -> str:
        payload = dict(payload or {})
        payload["kind"] = kind
        with self._lock:
            if self._cancelled:
                raise SystemExit("Run cancelled.")
            self._event.clear()
            self._pending = payload
            self._response = ""

        self._event.wait()
        with self._lock:
            if self._cancelled:
                raise SystemExit("Run cancelled.")
            return self._response


_prompt_provider: ContextVar[PromptProvider] = ContextVar(
    "prompt_provider",
    default=TerminalPromptProvider(),
)

# Per-thread log target so parallel pipeline runs do not stomp sys.stdout.
_current_log: ContextVar["LogRouter | None"] = ContextVar("current_log", default=None)
_stdout_lock = threading.Lock()
_stdout_installed = False
_original_stdout: Any = None
_thread_buffers: dict[int, str] = {}


class _MultiplexStdout:
    """Route writes to the LogRouter bound to the current thread/context."""

    def write(self, text: str) -> int:
        if not text:
            return 0
        router = _current_log.get()
        if router is None:
            assert _original_stdout is not None
            return _original_stdout.write(text)
        tid = threading.get_ident()
        with _stdout_lock:
            buf = _thread_buffers.get(tid, "") + text
            while "\n" in buf:
                line, buf = buf.split("\n", 1)
                router.emit(line + "\n")
            _thread_buffers[tid] = buf
        return len(text)

    def flush(self) -> None:
        tid = threading.get_ident()
        router = _current_log.get()
        with _stdout_lock:
            buf = _thread_buffers.pop(tid, "")
            if buf and router is not None:
                router.emit(buf)
        if _original_stdout is not None and hasattr(_original_stdout, "flush"):
            _original_stdout.flush()

    def fileno(self) -> int:
        assert _original_stdout is not None
        return _original_stdout.fileno()

    def isatty(self) -> bool:
        return False


def _ensure_multiplex_stdout() -> None:
    global _stdout_installed, _original_stdout
    with _stdout_lock:
        if _stdout_installed:
            return
        _original_stdout = sys.stdout
        sys.stdout = _MultiplexStdout()  # type: ignore[assignment]
        _stdout_installed = True


def get_prompt_provider() -> PromptProvider:
    return _prompt_provider.get()


def set_prompt_provider(provider: PromptProvider) -> None:
    _prompt_provider.set(provider)


@contextmanager
def use_prompt_provider(provider: PromptProvider) -> Iterator[None]:
    token = _prompt_provider.set(provider)
    try:
        yield
    finally:
        _prompt_provider.reset(token)


def ui_ask(kind: str, payload: dict[str, Any] | None = None) -> str:
    return get_prompt_provider().ask(kind, payload)


@dataclass
class LogRouter:
    """Capture stdout into a queue for SSE streaming."""

    queue: Queue[str] = field(default_factory=Queue)
    run_id: str = ""
    label: str = ""

    def emit(self, line: str) -> None:
        text = line if line.endswith("\n") else line + "\n"
        if self.label:
            prefix = f"[{self.label}] "
            text = "".join(
                (prefix + part if part else part)
                for part in text.splitlines(keepends=True)
            )
        self.queue.put(text)

    def drain(self, timeout: float = 0.0) -> list[str]:
        lines: list[str] = []
        while True:
            try:
                lines.append(self.queue.get(timeout=timeout))
            except Empty:
                break
        return lines

    @contextmanager
    def capture_stdout(self) -> Iterator[None]:
        """Bind this router as the stdout target for the current thread."""
        _ensure_multiplex_stdout()
        token = _current_log.set(self)
        try:
            yield
        finally:
            tid = threading.get_ident()
            with _stdout_lock:
                buf = _thread_buffers.pop(tid, "")
            if buf:
                self.emit(buf)
            _current_log.reset(token)


def subscribe_logs(
    queue: Queue[str],
    *,
    stop: Callable[[], bool] | None = None,
    poll_timeout: float = 0.5,
) -> Iterator[str]:
    """Yield log lines until stop() returns True and queue is empty."""
    while True:
        if stop and stop():
            drained = True
            while True:
                try:
                    yield queue.get_nowait()
                    drained = False
                except Empty:
                    break
            if drained:
                break
        try:
            yield queue.get(timeout=poll_timeout)
        except Empty:
            continue
