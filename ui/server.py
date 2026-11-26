#!/usr/bin/env python3
"""Local browser UI for the cover letter pipeline.

  cd own_project && python3 ui/server.py
  → http://127.0.0.1:8765
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import sys
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

UI_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = UI_DIR.parent

if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
if str(PROJECT_ROOT / "pipeline") not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT / "pipeline"))

from apps_storage import describe_write_root  # noqa: E402
from ui.catalog import catalog_dict  # noqa: E402
from ui.job_status import (  # noqa: E402
    job_summary,
    list_inbox_runs,
    list_jobs,
    scraper_defaults,
)
from ui.run_manager import RunManager  # noqa: E402
from ui_io import subscribe_logs  # noqa: E402

STATIC_DIR = UI_DIR / "static"
RUNNER = RunManager()
DEFAULT_PORT = 8765


def _json_response(handler: BaseHTTPRequestHandler, data: object, status: int = 200) -> None:
    body = json.dumps(data, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Access-Control-Allow-Origin", "*")
    handler.end_headers()
    handler.wfile.write(body)


def _read_json(handler: BaseHTTPRequestHandler) -> dict:
    length = int(handler.headers.get("Content-Length", 0))
    raw = handler.rfile.read(length) if length else b"{}"
    data = json.loads(raw.decode("utf-8") or "{}")
    if not isinstance(data, dict):
        raise ValueError("Expected JSON object")
    return data


class UIHandler(BaseHTTPRequestHandler):
    server_version = "CoverLetterUI/1.0"

    def log_message(self, fmt: str, *args) -> None:
        return

    def do_OPTIONS(self) -> None:
        self.send_response(HTTPStatus.NO_CONTENT)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/":
            return self._serve_static("index.html")

        if path.startswith("/static/"):
            rel = path[len("/static/") :]
            return self._serve_static(rel)

        if path == "/api/jobs":
            return _json_response(self, {"jobs": list_jobs()})

        if path == "/api/inbox":
            return _json_response(
                self,
                {"runs": list_inbox_runs(), "defaults": scraper_defaults()},
            )

        if path == "/api/catalog":
            return _json_response(self, catalog_dict())

        if path == "/api/storage":
            return _json_response(
                self,
                {"write_root": describe_write_root()},
            )

        if path == "/api/run/status":
            return _json_response(self, RUNNER.status())

        if path == "/events/logs":
            return self._sse_logs()

        if path.startswith("/api/job/"):
            # /api/job/status?path=...
            qs = parse_qs(parsed.query)
            job_path = (qs.get("path") or [""])[0]
            if not job_path:
                return _json_response(self, {"error": "path required"}, 400)
            try:
                return _json_response(self, job_summary(Path(job_path)))
            except OSError as exc:
                return _json_response(self, {"error": str(exc)}, 404)

        self.send_error(HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path

        try:
            if path == "/api/run/pipeline":
                data = _read_json(self)
                until_raw = data.get("until")
                until = str(until_raw).strip() if until_raw else None
                ok, msg = RUNNER.start_pipeline(
                    job_path=data.get("job_path"),
                    url=data.get("url"),
                    start_from=str(data.get("start_from") or "01"),
                    until=until or None,
                    force=bool(data.get("force")),
                    language=str(data.get("language") or "").strip() or None,
                )
                return _json_response(
                    self,
                    {"ok": ok, "message": msg, "status": RUNNER.status()},
                    200 if ok else 409,
                )

            if path == "/api/run/scrape":
                data = _read_json(self)
                ok, msg = RUNNER.start_scrape(data)
                return _json_response(
                    self,
                    {"ok": ok, "message": msg, "status": RUNNER.status()},
                    200 if ok else 409,
                )

            if path == "/api/run/promote":
                data = _read_json(self)
                numbers = data.get("numbers")
                if isinstance(numbers, str):
                    numbers = [
                        int(n.strip())
                        for n in numbers.replace(" ", "").split(",")
                        if n.strip()
                    ]
                ok, msg = RUNNER.start_promote(
                    inbox_path=str(data.get("inbox_path", "")),
                    numbers=numbers,
                    promote_all=bool(data.get("promote_all")),
                    force=bool(data.get("force")),
                )
                return _json_response(
                    self,
                    {"ok": ok, "message": msg, "status": RUNNER.status()},
                    200 if ok else 409,
                )

            if path == "/api/run/new-application":
                data = _read_json(self)
                ok, msg = RUNNER.start_new_application(
                    company=str(data.get("company", "")).strip(),
                    job=str(data.get("job", "")).strip(),
                )
                return _json_response(
                    self,
                    {"ok": ok, "message": msg, "status": RUNNER.status()},
                    200 if ok else 409,
                )

            if path == "/api/job/language":
                data = _read_json(self)
                from config import resolve_job_folder  # noqa: E402
                from language import (  # noqa: E402
                    get_job_language,
                    language_label,
                    set_job_language,
                )

                raw_path = str(
                    data.get("path") or data.get("job_path") or ""
                ).strip()
                if not raw_path:
                    return _json_response(self, {"error": "path required"}, 400)
                folder = resolve_job_folder(raw_path)
                lang_raw = data.get("language")
                if lang_raw:
                    lang = set_job_language(folder, str(lang_raw))
                else:
                    lang = get_job_language(folder)
                return _json_response(
                    self,
                    {
                        "ok": True,
                        "language": lang,
                        "label": language_label(lang),
                    },
                )

            if path == "/api/prompt/respond":
                data = _read_json(self)
                value = str(data.get("value", ""))
                run_id = data.get("run_id")
                ok = RUNNER.respond(
                    value,
                    run_id=str(run_id) if run_id else None,
                )
                return _json_response(
                    self,
                    {"ok": ok, "status": RUNNER.status()},
                    200 if ok else 409,
                )

            if path == "/api/run/stop":
                data = _read_json(self)
                run_id = data.get("run_id")
                RUNNER.stop(run_id=str(run_id) if run_id else None)
                return _json_response(self, {"ok": True, "status": RUNNER.status()})

        except (json.JSONDecodeError, ValueError) as exc:
            return _json_response(self, {"error": str(exc)}, 400)

        self.send_error(HTTPStatus.NOT_FOUND)

    def _serve_static(self, rel: str) -> None:
        rel = rel.lstrip("/")
        file_path = (STATIC_DIR / rel).resolve()
        if not str(file_path).startswith(str(STATIC_DIR.resolve())):
            self.send_error(HTTPStatus.FORBIDDEN)
            return
        if not file_path.is_file():
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        content_type, _ = mimetypes.guess_type(str(file_path))
        content_type = content_type or "application/octet-stream"
        data = file_path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _sse_logs(self) -> None:
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()

        queue = RUNNER.log_router.queue
        for line in subscribe_logs(queue, stop=lambda: False, poll_timeout=1.0):
            try:
                payload = line.rstrip("\n")
                msg = f"data: {json.dumps({'line': payload}, ensure_ascii=False)}\n\n"
                self.wfile.write(msg.encode("utf-8"))
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                break


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Cover letter pipeline browser UI")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args(argv)

    if not STATIC_DIR.is_dir():
        raise SystemExit(f"Static files missing: {STATIC_DIR}")

    server = ThreadingHTTPServer(("127.0.0.1", args.port), UIHandler)
    url = f"http://127.0.0.1:{args.port}/"
    print(f"Cover letter UI: {url}")
    print(f"Write root: {describe_write_root()}")
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping UI server.")
        RUNNER.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
