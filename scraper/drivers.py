"""Shared Chrome WebDriver helpers for job scrapers."""

from __future__ import annotations

import fcntl
import os
import shutil
import signal
import subprocess
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from selenium import webdriver
from selenium.common.exceptions import SessionNotCreatedException, WebDriverException
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from webdriver_manager.chrome import ChromeDriverManager

BrowserMode = str  # "background" | "visible" | "headless"
VALID_BROWSER_MODES = frozenset({"background", "visible", "headless"})

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
)

# Chrome writes these when it takes ownership of a --user-data-dir; they are
# symlinks left behind when a browser dies without shutting down cleanly.
SINGLETON_FILES = ("SingletonLock", "SingletonCookie", "SingletonSocket")

# Gold login snapshot is never opened directly — each scrape clones into here.
PROFILE_RUNS_DIRNAME = ".linkedin_profile_runs"
GOLD_PROFILE_LOCK_NAME = ".linkedin_profile.lock"


class ProfileLockedError(RuntimeError):
    """Another live Chrome process already owns the requested profile."""


def chrome_pids_for_profile(profile_dir: Path) -> list[int]:
    """PIDs of main Chrome browser processes holding this --user-data-dir.

    Renderer / GPU / utility helpers inherit the flag too, so anything with a
    --type= switch is skipped and only the browser process is reported.
    """
    needle = f"--user-data-dir={profile_dir}"
    try:
        result = subprocess.run(
            ["ps", "-axo", "pid=,command="],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return []

    pids: list[int] = []
    for line in result.stdout.splitlines():
        line = line.strip()
        if needle not in line or "--type=" in line:
            continue
        try:
            pid = int(line.split(None, 1)[0])
        except (ValueError, IndexError):
            continue
        if pid != os.getpid():
            pids.append(pid)
    return pids


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _clear_singleton_files(profile_dir: Path) -> None:
    for name in SINGLETON_FILES:
        path = profile_dir / name
        try:
            # Broken symlinks report exists() == False, so test both.
            if path.is_symlink() or path.exists():
                path.unlink()
        except OSError:
            pass


def _profile_skip_name(name: str) -> bool:
    return name in SINGLETON_FILES or name.endswith(".lock")


def _profile_copy_ignore(_dirpath: str, names: list[str]) -> set[str]:
    return {name for name in names if _profile_skip_name(name)}


def profile_runs_dir(gold: Path) -> Path:
    return gold.parent / PROFILE_RUNS_DIRNAME


def gold_profile_lock_path(gold: Path) -> Path:
    return gold.parent / GOLD_PROFILE_LOCK_NAME


def _sync_profile_tree(src: Path, dst: Path) -> None:
    """Merge src Chrome profile into dst, skipping singleton/lock files."""
    if not src.is_dir():
        return
    dst.mkdir(parents=True, exist_ok=True)
    for root, _dirs, files in os.walk(src):
        rel = Path(root).relative_to(src)
        target_root = dst / rel
        target_root.mkdir(parents=True, exist_ok=True)
        for fname in files:
            if _profile_skip_name(fname):
                continue
            shutil.copy2(Path(root) / fname, target_root / fname)


def prune_stale_run_profiles(runs_parent: Path | None = None, *, gold: Path) -> None:
    """Delete orphaned run profile dirs (not held by a live Chrome)."""
    parent = runs_parent if runs_parent is not None else profile_runs_dir(gold)
    if not parent.is_dir():
        return
    for child in parent.iterdir():
        if not child.is_dir():
            continue
        if chrome_pids_for_profile(child):
            continue
        shutil.rmtree(child, ignore_errors=True)


def clone_profile(gold: Path) -> Path:
    """Copy gold login snapshot into a unique run dir for one Chrome session."""
    runs_parent = profile_runs_dir(gold)
    runs_parent.mkdir(parents=True, exist_ok=True)
    prune_stale_run_profiles(runs_parent, gold=gold)

    if chrome_pids_for_profile(gold):
        print(
            f"Warning: Chrome still attached to gold profile {gold}; "
            "copying snapshot without reclaiming."
        )

    run_dir = runs_parent / f"{os.getpid()}-{uuid.uuid4().hex[:8]}"
    if gold.is_dir():
        shutil.copytree(gold, run_dir, ignore=_profile_copy_ignore)
    else:
        run_dir.mkdir(parents=True, exist_ok=True)
    return run_dir


def release_run_profile(run: Path, gold: Path) -> None:
    """Copy run profile cookies back to gold, then delete the run dir."""
    lock_path = gold_profile_lock_path(gold)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("w", encoding="utf-8") as lockf:
        fcntl.flock(lockf.fileno(), fcntl.LOCK_EX)
        try:
            _sync_profile_tree(run, gold)
        finally:
            fcntl.flock(lockf.fileno(), fcntl.LOCK_UN)
    shutil.rmtree(run, ignore_errors=True)


@dataclass(frozen=True)
class RunProfileSession:
    """Per-scrape Chrome profile clone; release after driver.quit()."""

    gold: Path
    run: Path

    def release(self) -> None:
        release_run_profile(self.run, self.gold)


def prepare_run_profile(gold: Path) -> RunProfileSession:
    """Clone gold profile for a parallel-safe Chrome session."""
    return RunProfileSession(gold=gold, run=clone_profile(gold))


def reclaim_profile(
    profile_dir: Path,
    *,
    kill: bool = True,
    timeout: float = 5.0,
) -> None:
    """Make profile_dir usable by a new Chrome session.

    Chrome allows exactly one process per --user-data-dir: a second launch hands
    off to the incumbent and exits, which chromedriver reports as the opaque
    "Chrome instance exited". Orphans outlive their scraper whenever the Python
    process is killed without unwinding, so clear them before launching.
    """
    pids = chrome_pids_for_profile(profile_dir)
    if pids:
        listed = ", ".join(str(pid) for pid in pids)
        if not kill:
            raise ProfileLockedError(
                f"Chrome is already running with this profile: {profile_dir}\n"
                f"  Blocking PID(s): {listed}\n"
                "Chrome allows only one process per --user-data-dir.\n"
                "Quit that browser, drop --no-reclaim-profile, or run:\n"
                f"  kill {listed}"
            )

        print(f"Reclaiming Chrome profile {profile_dir} from PID(s): {listed}")
        for pid in pids:
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass

        deadline = time.time() + timeout
        while time.time() < deadline and any(_pid_alive(pid) for pid in pids):
            time.sleep(0.25)

        for pid in pids:
            if _pid_alive(pid):
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass
        time.sleep(0.5)

    if chrome_pids_for_profile(profile_dir):
        return  # Still owned (e.g. another user's process) — leave the locks be.
    _clear_singleton_files(profile_dir)


def start_chrome(
    *,
    service: Service,
    options: Options,
    profile_dir: Path | None,
) -> webdriver.Chrome:
    """webdriver.Chrome(...) with a diagnosable failure message."""
    try:
        return webdriver.Chrome(service=service, options=options)
    except SessionNotCreatedException as exc:
        raise SessionNotCreatedException(
            _session_failure_message(exc, profile_dir)
        ) from exc


def _session_failure_message(
    exc: SessionNotCreatedException,
    profile_dir: Path | None,
) -> str:
    lines = [str(exc).strip()]
    if profile_dir is None:
        return "\n".join(lines)

    lines.append(f"Chrome profile: {profile_dir}")
    pids = chrome_pids_for_profile(profile_dir)
    if pids:
        listed = ", ".join(str(pid) for pid in pids)
        lines.append(
            f"Another Chrome still owns this profile (PID {listed}) — Chrome "
            "allows only one process per --user-data-dir."
        )
        lines.append(f"Fix: kill {listed}")
    else:
        lines.append(
            "No other Chrome owns this profile, so this is not a lock conflict. "
            "Check that Chrome and chromedriver majors match "
            "(`~/.wdm/drivers/chromedriver/`), or delete the profile dir to reset it."
        )
    return "\n".join(lines)


def _hide_webdriver(driver: webdriver.Chrome) -> None:
    try:
        driver.execute_cdp_cmd(
            "Page.addScriptToEvaluateOnNewDocument",
            {
                "source": (
                    "Object.defineProperty(navigator, 'webdriver', "
                    "{get: () => undefined});"
                )
            },
        )
    except WebDriverException:
        pass


def build_chrome_driver(
    *,
    profile_dir: Path | None = None,
    mode: BrowserMode = "visible",
    maximize: bool = False,
    reclaim: bool = True,
) -> webdriver.Chrome:
    """Create a Chrome WebDriver with anti-automation defaults."""
    if mode not in VALID_BROWSER_MODES:
        raise ValueError(f"Unknown browser mode: {mode!r}")

    options = Options()
    options.add_argument("--window-size=1920,1080")
    options.add_argument("--disable-blink-features=AutomationControlled")
    options.add_argument(f"user-agent={DEFAULT_USER_AGENT}")
    options.add_experimental_option("excludeSwitches", ["enable-automation"])
    options.add_experimental_option("useAutomationExtension", False)

    if profile_dir is not None:
        profile_dir.mkdir(parents=True, exist_ok=True)
        reclaim_profile(profile_dir, kill=reclaim)
        options.add_argument(f"--user-data-dir={profile_dir}")

    if mode == "headless":
        options.add_argument("--headless=new")
    elif mode == "background":
        options.add_argument("--window-position=-2400,-2400")
    elif maximize:
        options.add_argument("--start-maximized")

    service = Service(ChromeDriverManager().install())
    driver = start_chrome(service=service, options=options, profile_dir=profile_dir)
    _hide_webdriver(driver)

    if mode == "background":
        try:
            driver.minimize_window()
        except WebDriverException:
            pass

    return driver
