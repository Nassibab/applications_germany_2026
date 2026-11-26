"""Multi-run worker for pipeline and scraper jobs.

Pipeline agent runs and Chrome scrapers can execute in parallel (one thread per job).
LinkedIn scrapers clone the gold login profile per run.

Builds the same argv you would run in a terminal from ``own_project/``:

  python3 pipeline/run_agents.py …
  python3 scraper/scrape_linkedin.py
  python3 scraper/scrape_linkedin_search.py …
  python3 scraper/scrape_stepstone.py …
  python3 scraper/promote_inbox.py …
  python3 scraper/new_application.py …
"""

from __future__ import annotations

import os
import shlex
import subprocess
import sys
import threading
import traceback
import uuid
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from queue import Empty
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PIPELINE_DIR = PROJECT_ROOT / "pipeline"
SCRAPER_DIR = PROJECT_ROOT / "scraper"
LINKS_FILE = SCRAPER_DIR / "links.txt"

if str(PIPELINE_DIR) not in sys.path:
    sys.path.insert(0, str(PIPELINE_DIR))
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
if str(SCRAPER_DIR) not in sys.path:
    sys.path.insert(0, str(SCRAPER_DIR))

from apps_storage import display_job_path  # noqa: E402
from ui_io import (  # noqa: E402
    LogRouter,
    WebPromptProvider,
    use_prompt_provider,
)


# Seconds a scraper gets to unwind (closing Chrome) after SIGTERM before SIGKILL.
STOP_GRACE_SECONDS = 15.0


def _terminate(proc: subprocess.Popen | None) -> None:
    """Stop a run without stranding its browser.

    The scrapers turn SIGTERM into SystemExit so their `finally: driver.quit()`
    runs; killing outright leaves a Chrome holding the profile's SingletonLock,
    which then blocks every later run with "Chrome instance exited".
    """
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=STOP_GRACE_SECONDS)
    except subprocess.TimeoutExpired:
        proc.kill()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass


def _cli_display(argv: list[str]) -> str:
    """Pretty-print argv the way you'd type it from own_project/."""
    parts: list[str] = []
    for i, arg in enumerate(argv):
        if i == 0:
            name = Path(arg).name
            if name.startswith("python"):
                parts.append("python3")
                continue
        path = Path(arg)
        try:
            if path.is_absolute():
                if path == PROJECT_ROOT or PROJECT_ROOT in path.parents:
                    parts.append(shlex.quote(path.relative_to(PROJECT_ROOT).as_posix()))
                    continue
        except (OSError, ValueError):
            pass
        parts.append(shlex.quote(arg))
    return " ".join(parts)


def _to_cli_job_path(raw: str) -> str:
    """Prefer S7/…, HD/…, or Applications/… so argv matches terminal usage."""
    text = (raw or "").strip()
    if not text:
        return text
    path = Path(text).expanduser()
    if path.is_absolute() and path.exists():
        return display_job_path(path)
    return text


def _short_label(text: str, *, max_len: int = 28) -> str:
    text = (text or "").strip() or "run"
    if len(text) <= max_len:
        return text
    return "…" + text[-(max_len - 1) :]


class RunState(str, Enum):
    IDLE = "idle"
    RUNNING = "running"
    WAITING = "waiting_for_input"
    DONE = "done"
    ERROR = "error"
    STOPPED = "stopped"


@dataclass
class RunHandle:
    """One in-flight or finished job."""

    id: str
    kind: str
    label: str
    job_path: str = ""
    state: RunState = RunState.RUNNING
    error: str = ""
    prompt: WebPromptProvider = field(default_factory=WebPromptProvider, repr=False)
    log: LogRouter = field(default_factory=LogRouter, repr=False)
    stop_requested: bool = field(default=False, repr=False)
    proc: subprocess.Popen[str] | None = field(default=None, repr=False)
    thread: threading.Thread | None = field(default=None, repr=False)

    def status_dict(self) -> dict[str, Any]:
        pending = self.prompt.pending_prompt()
        state = self.state.value
        if pending is not None and self.state == RunState.RUNNING:
            state = RunState.WAITING.value
        return {
            "id": self.id,
            "state": state,
            "kind": self.kind,
            "label": self.label,
            "job_path": self.job_path,
            "error": self.error,
            "prompt": pending,
        }


@dataclass
class RunManager:
    """Execute pipeline runs and scrapers in parallel (one thread per job)."""

    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _runs: dict[str, RunHandle] = field(default_factory=dict, repr=False)
    # Shared fan-in queue for SSE (all runs emit here via forwarding).
    _log: LogRouter = field(default_factory=LogRouter, repr=False)
    _forwarders: dict[str, threading.Thread] = field(default_factory=dict, repr=False)

    @property
    def log_router(self) -> LogRouter:
        return self._log

    def status(self) -> dict[str, Any]:
        with self._lock:
            runs = [r.status_dict() for r in self._runs.values()]
        active = [
            r
            for r in runs
            if r["state"] in (RunState.RUNNING.value, RunState.WAITING.value)
        ]
        # Compatibility: top-level fields mirror the "primary" active run
        # (oldest waiting, else oldest running, else latest finished).
        primary = None
        waiting = [r for r in active if r["state"] == RunState.WAITING.value]
        if waiting:
            primary = waiting[0]
        elif active:
            primary = active[0]
        elif runs:
            primary = runs[-1]
        base = {
            "state": primary["state"] if primary else RunState.IDLE.value,
            "kind": primary["kind"] if primary else "",
            "error": primary["error"] if primary else "",
            "prompt": primary["prompt"] if primary else None,
            "run_id": primary["id"] if primary else None,
            "runs": runs,
            "active_count": len(active),
        }
        return base

    def is_busy(self) -> bool:
        return self.status()["active_count"] > 0

    def respond(self, value: str, *, run_id: str | None = None) -> bool:
        with self._lock:
            run = self._resolve_run(run_id, prefer_waiting=True)
            if run is None:
                return False
            prompt = run.prompt
        return prompt.respond(value)

    def stop(self, *, run_id: str | None = None) -> None:
        with self._lock:
            if run_id:
                targets = [self._runs[run_id]] if run_id in self._runs else []
            else:
                targets = [
                    r
                    for r in self._runs.values()
                    if r.state in (RunState.RUNNING, RunState.WAITING)
                ]
            for run in targets:
                run.stop_requested = True
                proc = run.proc
                run.prompt.cancel()
                # Terminate outside lock below
                run._stop_proc = proc  # type: ignore[attr-defined]
        for run in targets:
            proc = getattr(run, "_stop_proc", None)
            _terminate(proc)

    def _resolve_run(
        self,
        run_id: str | None,
        *,
        prefer_waiting: bool = False,
    ) -> RunHandle | None:
        if run_id and run_id in self._runs:
            return self._runs[run_id]
        if prefer_waiting:
            for run in self._runs.values():
                if run.prompt.pending_prompt() is not None:
                    return run
        for run in self._runs.values():
            if run.state in (RunState.RUNNING, RunState.WAITING):
                return run
        return None

    def _forward_logs(self, run: RunHandle) -> None:
        """Copy per-run log lines into the shared SSE queue."""
        q = run.log.queue
        while True:
            try:
                line = q.get(timeout=0.5)
            except Empty:
                alive = run.thread is not None and run.thread.is_alive()
                if not alive and q.empty():
                    break
                continue
            self._log.queue.put(line)

    def _start_thread(
        self,
        target: Any,
        *,
        kind: str,
        label: str,
        job_path: str = "",
    ) -> tuple[bool, str, str | None]:
        with self._lock:
            # Same job folder: avoid two writers
            if job_path:
                for run in self._runs.values():
                    if run.state not in (RunState.RUNNING, RunState.WAITING):
                        continue
                    if run.job_path and run.job_path == job_path:
                        return (
                            False,
                            f"This job is already running ({run.label}).",
                            None,
                        )

            run_id = uuid.uuid4().hex[:8]
            short = _short_label(label)
            log = LogRouter(run_id=run_id, label=short)
            run = RunHandle(
                id=run_id,
                kind=kind,
                label=label,
                job_path=job_path,
                state=RunState.RUNNING,
                prompt=WebPromptProvider(),
                log=log,
            )
            self._runs[run_id] = run

        def runner() -> None:
            try:
                with run.log.capture_stdout():
                    with use_prompt_provider(run.prompt):
                        target(run)
                if run.stop_requested:
                    run.state = RunState.STOPPED
                    run.log.emit("\nRun stopped.\n")
                else:
                    run.state = RunState.DONE
            except SystemExit as exc:
                if run.stop_requested:
                    run.state = RunState.STOPPED
                    run.log.emit("\nRun stopped.\n")
                else:
                    code = exc.code if exc.code not in (None, 0) else 0
                    if code:
                        run.state = RunState.ERROR
                        run.error = f"Exit {code}"
                    else:
                        run.state = RunState.DONE
            except Exception as exc:  # noqa: BLE001
                run.state = RunState.ERROR
                run.error = str(exc)
                run.log.emit(f"\nError: {exc}\n")
                run.log.emit(traceback.format_exc())
            finally:
                run.proc = None

        thread = threading.Thread(target=runner, daemon=True, name=f"run-{run_id}")
        run.thread = thread
        fwd = threading.Thread(
            target=self._forward_logs,
            args=(run,),
            daemon=True,
            name=f"log-{run_id}",
        )
        with self._lock:
            self._forwarders[run_id] = fwd
        fwd.start()
        thread.start()
        return True, "", run_id

    def start_pipeline(
        self,
        *,
        job_path: str | None = None,
        url: str | None = None,
        start_from: str = "01",
        until: str | None = None,
        force: bool = False,
        language: str | None = None,
    ) -> tuple[bool, str]:
        import run_agents  # noqa: E402

        argv: list[str] = []
        if url:
            argv.extend(["--url", url])
        elif job_path:
            argv.append(_to_cli_job_path(job_path))
        if start_from and start_from != "01":
            argv.extend(["--from", start_from])
        if until:
            argv.extend(["--until", until])
        if force:
            argv.append("--force")
        if language:
            argv.extend(["--language", language])

        label = url or (job_path or "pipeline")
        cli_job = _to_cli_job_path(job_path) if job_path else ""
        kind = "pipeline_scrape" if url else "pipeline"

        def target(run: RunHandle) -> None:
            self._log_command(run, ["python3", "pipeline/run_agents.py", *argv])
            code = run_agents.main(argv)
            if code:
                raise SystemExit(code)

        ok, msg, _rid = self._start_thread(
            target,
            kind=kind,
            label=cli_job or label,
            job_path=cli_job,
        )
        return ok, msg

    def start_new_application(self, *, company: str, job: str) -> tuple[bool, str]:
        import new_application  # noqa: E402

        argv = [company, job]
        label = f"{company}/{job}"

        def target(run: RunHandle) -> None:
            self._log_command(run, ["python3", "scraper/new_application.py", *argv])
            code = new_application.main(argv)
            if code:
                raise SystemExit(code)

        ok, msg, _rid = self._start_thread(
            target, kind="new_application", label=label
        )
        return ok, msg

    def start_scrape(self, params: dict[str, Any]) -> tuple[bool, str]:
        mode = str(params.get("mode", "")).upper()
        if mode == "B":
            return self._start_scrape_b(params)
        if mode == "C":
            return self._start_scrape_c(params)
        if mode in ("STEPSTONE", "S"):
            return self._start_scrape_stepstone(params)
        if mode == "A":
            return self.start_pipeline(
                url=str(params.get("url", "")).strip(),
                force=bool(params.get("force")),
                until=str(params.get("until") or "").strip() or None,
                language=str(params.get("language") or "").strip() or None,
            )
        return False, f"Unknown scrape mode: {mode!r}"

    def _start_scrape_b(self, params: dict[str, Any]) -> tuple[bool, str]:
        """Match: edit scraper/links.txt, then ``python3 scraper/scrape_linkedin.py``."""
        links_text = params.get("links_text")
        urls = params.get("urls") or []
        if isinstance(urls, str):
            urls = [u.strip() for u in urls.splitlines() if u.strip()]

        if links_text is None and urls:
            links_text = "\n".join(urls) + "\n"
        if isinstance(links_text, str):
            links_text = links_text.strip()
            if links_text:
                links_text += "\n"

        if not (links_text or "").strip():
            if not LINKS_FILE.is_file() or not LINKS_FILE.read_text(encoding="utf-8").strip():
                return False, "No URLs provided for Mode B (and scraper/links.txt is empty)."

        visible = bool(params.get("visible"))
        force = bool(params.get("force"))

        def target(run: RunHandle) -> None:
            if links_text is not None and links_text.strip():
                LINKS_FILE.write_text(links_text, encoding="utf-8")
                run.log.emit(f"Wrote {LINKS_FILE.relative_to(PROJECT_ROOT)}\n")
            argv = [sys.executable, str(SCRAPER_DIR / "scrape_linkedin.py")]
            if visible:
                argv.append("--visible")
            if force:
                argv.append("--force")
            self._run_subprocess(run, argv)

        ok, msg, _rid = self._start_thread(
            target, kind="scrape_b", label="Mode B scrape"
        )
        return ok, msg

    def _start_scrape_c(self, params: dict[str, Any]) -> tuple[bool, str]:
        """Match: ``python3 scraper/scrape_linkedin_search.py [--url …]``."""
        url = str(params.get("url", "")).strip()
        visible = bool(params.get("visible"))
        max_jobs = params.get("max_jobs")
        max_pages = params.get("max_pages")

        def target(run: RunHandle) -> None:
            argv = [sys.executable, str(SCRAPER_DIR / "scrape_linkedin_search.py")]
            if url:
                argv.extend(["--url", url])
            if visible:
                argv.append("--visible")
            if max_jobs:
                argv.extend(["--max-jobs", str(int(max_jobs))])
            if max_pages:
                argv.extend(["--max-pages", str(int(max_pages))])
            self._run_subprocess(run, argv)

        ok, msg, _rid = self._start_thread(
            target, kind="scrape_c", label="Mode C search"
        )
        return ok, msg

    def _start_scrape_stepstone(self, params: dict[str, Any]) -> tuple[bool, str]:
        """Match: ``python3 scraper/scrape_stepstone.py`` (visible is CLI default)."""
        url = str(params.get("url", "")).strip()
        visible = params.get("visible")
        if visible is None:
            visible = True
        else:
            visible = bool(visible)
        background = bool(params.get("background"))
        headless = bool(params.get("headless"))
        max_jobs = params.get("max_jobs")
        max_pages = params.get("max_pages")

        def target(run: RunHandle) -> None:
            argv = [sys.executable, str(SCRAPER_DIR / "scrape_stepstone.py")]
            if url:
                argv.extend(["--url", url])
            if headless:
                argv.append("--headless")
            elif background or not visible:
                argv.append("--background")
            if max_jobs:
                argv.extend(["--max-jobs", str(int(max_jobs))])
            if max_pages:
                argv.extend(["--max-pages", str(int(max_pages))])
            self._run_subprocess(run, argv)

        ok, msg, _rid = self._start_thread(
            target,
            kind="scrape_stepstone",
            label="StepStone scrape",
        )
        return ok, msg

    def start_promote(
        self,
        *,
        inbox_path: str,
        numbers: list[int] | None = None,
        promote_all: bool = False,
        force: bool = False,
    ) -> tuple[bool, str]:
        raw = (inbox_path or "").strip()
        if not raw:
            return False, "Inbox path required."
        cli_path = _to_cli_job_path(raw)
        check = Path(raw).expanduser()
        if check.is_absolute() and not check.exists():
            return False, f"Inbox path not found: {inbox_path}"

        def target(run: RunHandle) -> None:
            argv = [
                sys.executable,
                str(SCRAPER_DIR / "promote_inbox.py"),
                cli_path,
            ]
            if promote_all:
                argv.append("--all")
            elif numbers:
                nums = ",".join(str(n) for n in sorted(set(numbers)))
                argv.extend(["--numbers", nums])
            else:
                raise ValueError("Provide numbers or promote_all.")
            if force:
                argv.append("--force")
            self._run_subprocess(run, argv)

        ok, msg, _rid = self._start_thread(
            target, kind="promote", label=f"promote {cli_path}"
        )
        return ok, msg

    def _log_command(self, run: RunHandle, argv: list[str]) -> None:
        run.log.emit(f"$ {_cli_display(argv)}\n")

    def _run_subprocess(self, run: RunHandle, argv: list[str]) -> None:
        if run.stop_requested:
            raise SystemExit("Cancelled")
        self._log_command(run, argv)
        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        proc = subprocess.Popen(
            argv,
            cwd=str(PROJECT_ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            env=env,
        )
        run.proc = proc
        assert proc.stdout is not None
        for line in proc.stdout:
            run.log.emit(line)
            if run.stop_requested:
                _terminate(proc)
                break
        code = proc.wait()
        if code != 0:
            raise SystemExit(code)
