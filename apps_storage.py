"""Job-application storage: nested Company/Job layout + external drive priority.

New jobs go under:
  <root>/<Company>/<Job>/

Write-root priority (first usable wins):
  1. /Volumes/S7/application   — Plan A (primary external)
  2. /Volumes/HD/application   — Plan B (secondary external)
  3. own_project/Applications/ — worst case (laptop)

A root is usable when its volume is mounted, writable, and has enough free space.
Templates (template_application/, folder_to_duplicate/) always stay local.
Existing flat Applications/<Company>-<Job>/ folders are left as-is and still
resolve for the pipeline.

CLI display paths: S7/…, HD/…, or Applications/….
"""

from __future__ import annotations

import os
import re
import shutil
from collections.abc import Iterator
from pathlib import Path

try:
    from dotenv import load_dotenv as _load_dotenv
except ImportError:  # pragma: no cover
    _load_dotenv = None

PROJECT_ROOT = Path(__file__).resolve().parent
LOCAL_APPLICATIONS_DIR = PROJECT_ROOT / "Applications"

# Plan A → Plan B. Local Applications/ is the final fallback (not listed here).
DEFAULT_EXTERNAL_APPLICATIONS_DIRS: tuple[Path, ...] = (
    Path("/Volumes/S7/application"),
    Path("/Volumes/HD/application"),
)

# Fall back to the next root when free space is below this.
MIN_FREE_BYTES = 500 * 1024 * 1024  # 500 MiB

SKIP_APPLICATION_FOLDERS = frozenset(
    {
        "template_application",
        "_inbox",
        "folder_to_duplicate",
        "OLD_folder_to_duplicate",
    }
)

JOB_DESCRIPTION_NAME = "job_description.txt"

_ENV_EXTERNAL = "APPLICATIONS_EXTERNAL_DIR"  # single-path override (legacy)
_ENV_EXTERNAL_DIRS = "APPLICATIONS_EXTERNAL_DIRS"  # colon/comma-separated priority
_ENV_MIN_FREE = "APPLICATIONS_MIN_FREE_MB"
_ENV_LOADED = False


def _load_env_once() -> None:
    global _ENV_LOADED
    if _ENV_LOADED:
        return
    if _load_dotenv is not None:
        _load_dotenv(PROJECT_ROOT / ".env")
    _ENV_LOADED = True


def local_applications_dir() -> Path:
    return LOCAL_APPLICATIONS_DIR


def _parse_external_dirs_env(raw: str) -> list[Path]:
    parts = [p.strip() for p in re.split(r"[,:;]", raw) if p.strip()]
    return [Path(p).expanduser() for p in parts]


def external_applications_dirs() -> list[Path]:
    """External roots in write-priority order (S7, then HD by default)."""
    _load_env_once()
    multi = (os.getenv(_ENV_EXTERNAL_DIRS) or "").strip()
    if multi:
        return _parse_external_dirs_env(multi)
    single = (os.getenv(_ENV_EXTERNAL) or "").strip()
    if single:
        return [Path(single).expanduser()]
    return list(DEFAULT_EXTERNAL_APPLICATIONS_DIRS)


def external_applications_dir() -> Path:
    """Primary external root (first in the priority list)."""
    dirs = external_applications_dirs()
    return dirs[0] if dirs else DEFAULT_EXTERNAL_APPLICATIONS_DIRS[0]


def _min_free_bytes() -> int:
    _load_env_once()
    raw = (os.getenv(_ENV_MIN_FREE) or "").strip()
    if raw:
        try:
            return max(0, int(raw)) * 1024 * 1024
        except ValueError:
            pass
    return MIN_FREE_BYTES


def _volume_for(path: Path) -> Path:
    """Nearest existing ancestor (volume mount or parent) for disk_usage."""
    cur = path
    for _ in range(8):
        if cur.exists():
            return cur
        if cur.parent == cur:
            break
        cur = cur.parent
    return path


def _volume_mount(path: Path) -> Path | None:
    """/Volumes/<Name> for a path under /Volumes, else None."""
    parts = path.parts
    try:
        i = parts.index("Volumes")
    except ValueError:
        return None
    if i + 1 >= len(parts):
        return None
    return Path(*parts[: i + 2])


def _label_for_external(root: Path) -> str:
    """Short CLI label from volume name (S7, HD, …)."""
    mount = _volume_mount(root)
    if mount is not None:
        return mount.name
    return "EXT"


def _root_usable(target: Path) -> bool:
    """True when this applications root can accept new folders."""
    mount = _volume_mount(target)
    if mount is not None and not mount.is_dir():
        return False
    volume = _volume_for(target)
    if not volume.exists():
        return False
    try:
        usage = shutil.disk_usage(volume)
    except OSError:
        return False
    if usage.free < _min_free_bytes():
        return False
    try:
        target.mkdir(parents=True, exist_ok=True)
        probe = target / ".write_probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
    except OSError:
        return False
    return True


def external_usable() -> bool:
    """True when at least one external applications root can accept new folders."""
    return any(_root_usable(d) for d in external_applications_dirs())


def applications_write_dir() -> Path:
    """Root for new job folders / inbox (first usable external, else local)."""
    for root in external_applications_dirs():
        if _root_usable(root):
            root.mkdir(parents=True, exist_ok=True)
            return root
    root = LOCAL_APPLICATIONS_DIR
    root.mkdir(parents=True, exist_ok=True)
    return root


def applications_search_roots() -> list[Path]:
    """Roots to scan for existing jobs (externals in priority order, then local)."""
    roots: list[Path] = []
    seen: set[Path] = set()
    for external in external_applications_dirs():
        if not external.is_dir():
            continue
        try:
            resolved = external.resolve()
        except OSError:
            continue
        if resolved in seen:
            continue
        seen.add(resolved)
        roots.append(resolved)
    local = LOCAL_APPLICATIONS_DIR
    if local.is_dir():
        try:
            resolved = local.resolve()
        except OSError:
            resolved = local
        if resolved not in seen:
            roots.append(resolved)
    elif not roots:
        roots.append(local)
    return roots


def inbox_write_dir() -> Path:
    path = applications_write_dir() / "_inbox"
    path.mkdir(parents=True, exist_ok=True)
    return path


def inbox_search_dirs() -> list[Path]:
    dirs: list[Path] = []
    for root in applications_search_roots():
        inbox = root / "_inbox"
        if inbox.is_dir():
            dirs.append(inbox)
    return dirs


def storage_label(root: Path) -> str:
    try:
        resolved = root.resolve()
    except OSError:
        resolved = Path(root)
    for external in external_applications_dirs():
        candidates = {external, Path(external)}
        try:
            if external.exists():
                candidates.add(external.resolve())
        except OSError:
            pass
        if root in candidates or resolved in candidates:
            return _label_for_external(external)
        for cand in candidates:
            if str(resolved) == str(cand) or str(resolved).startswith(str(cand) + os.sep):
                return _label_for_external(external)
    return "local"


def describe_write_root() -> str:
    root = applications_write_dir()
    label = storage_label(root)
    return f"{label}: {root}"


def is_job_folder(path: Path) -> bool:
    return path.is_dir() and (path / JOB_DESCRIPTION_NAME).is_file()


def iter_job_folders(root: Path | None = None) -> Iterator[Path]:
    """Yield job folders under one root or all search roots.

    Supports legacy flat `<Company>-<Job>/` and nested `<Company>/<Job>/`.
    """
    roots = [Path(root)] if root is not None else applications_search_roots()
    for apps in roots:
        if not apps.is_dir():
            continue
        try:
            children = sorted(apps.iterdir(), key=lambda p: p.name.casefold())
        except OSError:
            continue
        for child in children:
            if not child.is_dir() or child.name in SKIP_APPLICATION_FOLDERS:
                continue
            if is_job_folder(child):
                yield child
                continue
            # Nested company folder: one level of job folders.
            try:
                jobs = sorted(child.iterdir(), key=lambda p: p.name.casefold())
            except OSError:
                continue
            for job in jobs:
                if is_job_folder(job):
                    yield job


def safe_folder_part(text: str, max_len: int = 60) -> str:
    cleaned = "".join(c if c.isalnum() or c in (" ", "-", "_") else " " for c in text)
    cleaned = re.sub(r"\s+", "_", cleaned.strip())
    cleaned = re.sub(r"_+", "_", cleaned).strip("_")
    return (cleaned or "unknown")[:max_len]


def company_job_parts(company: str, title: str) -> tuple[str, str]:
    return safe_folder_part(company), safe_folder_part(title)


def unique_job_folder(company: str, title: str, *, root: Path | None = None) -> Path:
    """Return a new nested path <root>/<Company>/<Job>/ (with _2, _3… if needed)."""
    apps = Path(root) if root is not None else applications_write_dir()
    company_part, job_part = company_job_parts(company, title)
    company_dir = apps / company_part
    path = company_dir / job_part
    if not path.exists():
        return path
    counter = 2
    while True:
        candidate = company_dir / f"{job_part}_{counter}"
        if not candidate.exists():
            return candidate
        counter += 1


def job_folder_key(folder: Path) -> str:
    """Registry / display-relative key: Company/Job or legacy Company-Job."""
    resolved = Path(folder).resolve()
    for root in applications_search_roots():
        try:
            return str(resolved.relative_to(root.resolve())).replace("\\", "/")
        except ValueError:
            continue
    return resolved.name


def _known_cli_prefixes() -> list[str]:
    """Prefixes like S7/, HD/, Applications/, application/."""
    prefixes = ["Applications/", "application/"]
    for external in external_applications_dirs():
        label = _label_for_external(external)
        prefixes.append(f"{label}/")
    # Always accept legacy HD/ even if HD is dropped from the env list.
    if "HD/" not in prefixes:
        prefixes.append("HD/")
    if "S7/" not in prefixes:
        prefixes.append("S7/")
    return prefixes


def _strip_storage_prefix(text: str) -> str:
    text = text.strip().replace("\\", "/")
    for prefix in _known_cli_prefixes():
        if text.startswith(prefix):
            return text[len(prefix) :]
    return text


def resolve_under_applications(rel: str | Path) -> Path | None:
    """Resolve a relative job path against all application roots."""
    text = _strip_storage_prefix(str(rel))
    rel_path = Path(text)
    if not str(rel_path):
        return None
    for root in applications_search_roots():
        candidate = (root / rel_path).resolve()
        if candidate.is_dir():
            return candidate
    return None


def display_job_path(folder: Path) -> str:
    """Human path for logs/CLI (S7/…, HD/…, or Applications/…)."""
    resolved = Path(folder).resolve()
    for root in applications_search_roots():
        try:
            rel = resolved.relative_to(root.resolve())
        except ValueError:
            continue
        label = storage_label(root)
        if label != "local":
            return f"{label}/{rel.as_posix()}"
        return f"Applications/{rel.as_posix()}"
    try:
        return str(resolved.relative_to(PROJECT_ROOT))
    except ValueError:
        return str(resolved)


def resolve_job_folder(raw: str) -> Path:
    """Resolve a job folder from cwd, project, local Applications, or externals."""
    text = (raw or "").strip()
    if not text:
        raise ValueError("Empty job folder path")

    path = Path(text).expanduser()
    if path.is_absolute():
        return path.resolve()

    # Direct hits (cwd / project-relative).
    candidates = [
        (Path.cwd() / path).resolve(),
        (PROJECT_ROOT / path).resolve(),
    ]
    for candidate in candidates:
        if candidate.is_dir():
            return candidate

    found = resolve_under_applications(path)
    if found is not None:
        return found

    # Default: under the active write root (for creating / error messages).
    write_root = applications_write_dir()
    stripped = Path(_strip_storage_prefix(text))
    return (write_root / stripped).resolve()
