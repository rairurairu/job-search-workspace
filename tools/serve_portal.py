"""Zero-dependency local server and CLI for the Copy-Easy Application Portal.

Serves portal/index.html on 127.0.0.1 and exposes POST /api/mark-sent,
POST /api/mark-expired, and POST /api/set-status so clicking "Mark Applied (SENT)"
or "Expired / Cannot Apply" updates applications/TRACKER.md directly and rebuilds
the static portal/index.html without needing an AI agent.

Usage:
  py tools/serve_portal.py [--port 8765] [--no-open]
  py tools/serve_portal.py --mark-sent <folder> [--date YYYY-MM-DD] [--note "..."] [--dry-run]
  py tools/serve_portal.py --mark-expired <folder> [--date YYYY-MM-DD] [--note "..."] [--dry-run]
"""
from __future__ import annotations

from datetime import date
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import argparse
import json
import os
import re
import socket
import sys
import tempfile
import threading
import urllib.parse
import webbrowser

ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = ROOT / "tools"
APPS_DIR = ROOT / "applications"
TRACKER = APPS_DIR / "TRACKER.md"
PORTAL_HTML = ROOT / "portal" / "index.html"

if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import build_portal  # noqa: E402

_WRITE_LOCK = threading.Lock()
_FOLDER_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_SENT_TOKENS = ("sent", "interview", "offer")
_EXPIRED_TOKENS = ("expired",)
_VALID_STATUSES = ("SENT", "EXPIRED")


def normalize_folder(raw: str) -> str:
    """Normalize and validate an application folder name (no path traversal)."""
    cleaned = raw.strip().replace("\\", "/").strip("/")
    if cleaned.startswith("applications/"):
        cleaned = cleaned[len("applications/"):].strip("/")
    if not cleaned or not _FOLDER_RE.match(cleaned) or cleaned in (".", ".."):
        raise ValueError(f"Invalid application folder name: {raw!r}")
    return cleaned


def _count_buckets(tracker_path: Path) -> dict[str, int]:
    """Compute current bucket counts using build_portal's exact classification."""
    old_tracker = build_portal.TRACKER
    try:
        build_portal.TRACKER = tracker_path
        tracker = build_portal.parse_tracker()
        apps = build_portal.collect_applications(tracker)
    finally:
        build_portal.TRACKER = old_tracker

    counts: dict[str, int] = {
        "all": len(apps),
        "ready": 0,
        "drafted": 0,
        "outreach": 0,
        "sent": 0,
        "reference": 0,
        "skipped": 0,
    }
    for app in apps:
        b = app["bucket"]
        counts[b] = counts.get(b, 0) + 1
    return counts


def _atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _clean_note(note: str | None) -> str:
    """Sanitize optional tracker note so it never breaks Markdown table columns."""
    if not note:
        return ""
    cleaned = re.sub(r"[\r\n]+", " ", note).replace("|", "/").strip()
    return re.sub(r"\s{2,}", " ", cleaned)


def _append_note(existing: str, extra: str) -> str:
    if not extra:
        return existing
    cur = existing.strip()
    if not cur or cur in ("—", "-"):
        return extra
    if cur.endswith((".", "!", "?")):
        return f"{cur} {extra}"
    return f"{cur}; {extra}"


def set_status_in_tracker(
    folder_raw: str,
    target_status: str = "SENT",
    *,
    tracker_path: Path = TRACKER,
    status_date: str | None = None,
    note: str | None = None,
    dry_run: bool = False,
    rebuild_portal: bool = True,
) -> dict:
    """Update a folder's status in TRACKER.md to `SENT (YYYY-MM-DD)` or `EXPIRED (YYYY-MM-DD)`."""
    folder = normalize_folder(folder_raw)
    status_key = target_status.strip().upper()
    if status_key not in _VALID_STATUSES:
        raise ValueError(f"Unsupported status {target_status!r} (expected one of {', '.join(_VALID_STATUSES)})")

    date_str = status_date or date.today().isoformat()
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", date_str):
        raise ValueError(f"Invalid date format (expected YYYY-MM-DD): {date_str!r}")

    clean_note = _clean_note(note)
    new_status = f"{status_key} ({date_str})"
    target_bucket = "sent" if status_key == "SENT" else "skipped"

    with _WRITE_LOCK:
        if not tracker_path.exists():
            raise FileNotFoundError(f"Tracker file not found: {tracker_path}")

        raw_text = tracker_path.read_text(encoding="utf-8")
        newline = "\r\n" if "\r\n" in raw_text else "\n"
        lines = raw_text.splitlines()

        matched_indices: list[int] = []
        updated_indices: list[int] = []
        previous_statuses: list[str] = []

        for idx, line in enumerate(lines):
            if not line.startswith("|"):
                continue
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if len(cells) < 7 or not cells[0][:4].isdigit():
                continue
            m = re.search(r"applications/([^/`\s]+)/?", cells[3])
            if not m or m.group(1) != folder:
                continue

            matched_indices.append(idx)
            prev = cells[4]
            prev_low = prev.lower()
            previous_statuses.append(prev)

            is_prev_sent = any(tok in prev_low for tok in _SENT_TOKENS)
            is_prev_expired = any(tok in prev_low for tok in _EXPIRED_TOKENS)

            if status_key == "SENT" and is_prev_sent:
                continue
            if status_key == "EXPIRED":
                if is_prev_sent:
                    raise ValueError(
                        f"Refusing to mark frozen SENT/interview application as EXPIRED: {folder} ({prev})"
                    )
                if is_prev_expired:
                    continue

            cells[4] = new_status
            if clean_note:
                cells[6] = _append_note(cells[6], clean_note)
            lines[idx] = "| " + " | ".join(cells) + " |"
            updated_indices.append(idx)

        if not matched_indices:
            raise KeyError(f"Application folder not found in {tracker_path.name}: {folder}")

        already_in_state = len(updated_indices) == 0
        final_status = previous_statuses[-1] if already_in_state else new_status

        if not already_in_state and not dry_run:
            out_text = newline.join(lines) + (newline if raw_text.endswith(("\n", "\r")) else "")
            _atomic_write(tracker_path, out_text)
        if not dry_run and rebuild_portal and tracker_path.resolve() == TRACKER.resolve():
            build_portal.main()

        if dry_run and not already_in_state:
            # Compute projected counts without modifying the real tracker file
            with tempfile.NamedTemporaryFile("w", suffix=".md", encoding="utf-8", delete=False) as tf:
                tf.write("\n".join(lines) + "\n")
                tmp_tracker = Path(tf.name)
            try:
                counts = _count_buckets(tmp_tracker)
            finally:
                tmp_tracker.unlink(missing_ok=True)
        else:
            counts = _count_buckets(tracker_path)

        return {
            "ok": True,
            "folder": folder,
            "status": final_status,
            "target_status": status_key,
            "bucket": target_bucket,
            "date": date_str,
            "note": clean_note,
            "already_sent": already_in_state if status_key == "SENT" else False,
            "already_expired": already_in_state if status_key == "EXPIRED" else False,
            "already_in_state": already_in_state,
            "updated_rows": len(updated_indices),
            "previous_statuses": previous_statuses,
            "dry_run": dry_run,
            "counts": counts,
        }


def mark_sent_in_tracker(
    folder_raw: str,
    *,
    tracker_path: Path = TRACKER,
    sent_date: str | None = None,
    note: str | None = None,
    dry_run: bool = False,
    rebuild_portal: bool = True,
) -> dict:
    """Update a folder's status in TRACKER.md to `SENT (YYYY-MM-DD)` and rebuild portal."""
    return set_status_in_tracker(
        folder_raw,
        "SENT",
        tracker_path=tracker_path,
        status_date=sent_date,
        note=note,
        dry_run=dry_run,
        rebuild_portal=rebuild_portal,
    )


def mark_expired_in_tracker(
    folder_raw: str,
    *,
    tracker_path: Path = TRACKER,
    expired_date: str | None = None,
    note: str | None = None,
    dry_run: bool = False,
    rebuild_portal: bool = True,
) -> dict:
    """Update a folder's status in TRACKER.md to `EXPIRED (YYYY-MM-DD)` and rebuild portal."""
    return set_status_in_tracker(
        folder_raw,
        "EXPIRED",
        tracker_path=tracker_path,
        status_date=expired_date,
        note=note,
        dry_run=dry_run,
        rebuild_portal=rebuild_portal,
    )


def find_available_port(host: str, preferred: int, span: int = 40) -> int:
    for port in range(preferred, preferred + span):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind((host, port))
                return port
            except OSError:
                continue
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((host, 0))
        return int(s.getsockname()[1])


def make_handler(server_port: int, tracker_path: Path, default_dry_run: bool = False):
    class PortalHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args) -> None:
            sys.stdout.write(f"[portal] {self.address_string()} - {fmt % args}\n")
            sys.stdout.flush()

        def _send_json(self, code: int, payload: dict) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _send_html(self, html_bytes: bytes) -> None:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html_bytes)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(html_bytes)

        def _check_local_request(self) -> bool:
            hosts = (f"127.0.0.1:{server_port}", f"localhost:{server_port}")
            return self.headers.get("Host") in hosts and self.headers.get("Origin") in (
                None, *(f"http://{host}" for host in hosts)
            )

        def do_GET(self) -> None:
            if not self._check_local_request():
                self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "Local requests only"})
                return
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path in ("/", "/index.html"):
                if not PORTAL_HTML.exists():
                    build_portal.main()
                self._send_html(PORTAL_HTML.read_bytes())
                return
            if parsed.path == "/api/health":
                self._send_json(HTTPStatus.OK, {
                    "ok": True,
                    "mode": "local-server",
                    "port": server_port,
                    "dry_run": default_dry_run,
                })
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "Not found"})

        def do_POST(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path not in ("/api/mark-sent", "/api/mark-expired", "/api/set-status"):
                self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "Not found"})
                return
            if not self._check_local_request():
                self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "Cross-origin request blocked"})
                return

            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length <= 0 or length > 65536:
                    raise ValueError("Invalid request body size")
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                if not isinstance(body, dict) or not isinstance(body.get("folder"), str):
                    raise ValueError('Request JSON must include string field "folder"')
                dry_run = bool(body.get("dry_run", default_dry_run))
                status_date = body.get("date")
                if status_date is not None and not isinstance(status_date, str):
                    raise ValueError('"date" must be a YYYY-MM-DD string')
                note = body.get("note")
                if note is not None and not isinstance(note, str):
                    raise ValueError('"note" must be a string')

                if parsed.path == "/api/mark-sent":
                    target_status = "SENT"
                elif parsed.path == "/api/mark-expired":
                    target_status = "EXPIRED"
                else:
                    raw_status = body.get("status")
                    if not isinstance(raw_status, str):
                        raise ValueError('Request JSON must include string field "status" ("SENT" or "EXPIRED")')
                    target_status = raw_status
            except (ValueError, json.JSONDecodeError) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
                return

            try:
                result = set_status_in_tracker(
                    body["folder"],
                    target_status,
                    tracker_path=tracker_path,
                    status_date=status_date,
                    note=note,
                    dry_run=dry_run,
                    rebuild_portal=True,
                )
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
                return
            except KeyError as exc:
                self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": str(exc)})
                return
            except Exception as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": str(exc)})
                return

            self._send_json(HTTPStatus.OK, result)

    return PortalHandler


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Serve Copy-Easy Portal locally with 1-click SENT / EXPIRED tracker updates."
    )
    parser.add_argument("--port", type=int, default=8765, help="Preferred local port (default: 8765)")
    parser.add_argument("--no-open", action="store_true", help="Do not auto-open the browser")
    parser.add_argument("--rebuild", action="store_true", help="Rebuild portal/index.html before serving")
    cli_group = parser.add_mutually_exclusive_group()
    cli_group.add_argument("--mark-sent", metavar="FOLDER", help="CLI mode: mark a folder SENT and rebuild portal, then exit")
    cli_group.add_argument("--mark-expired", metavar="FOLDER", help="CLI mode: mark a folder EXPIRED and rebuild portal, then exit")
    parser.add_argument("--date", help="Override status date (YYYY-MM-DD); defaults to today")
    parser.add_argument("--note", help="Optional note to append to TRACKER.md Notes column")
    parser.add_argument("--tracker", type=Path, default=TRACKER, help="Path to TRACKER.md (for safe testing)")
    parser.add_argument("--dry-run", action="store_true", help="Simulate updates without modifying TRACKER.md or portal")
    args = parser.parse_args(argv)

    if args.mark_sent or args.mark_expired:
        target_folder = args.mark_sent or args.mark_expired
        target_status = "SENT" if args.mark_sent else "EXPIRED"
        try:
            res = set_status_in_tracker(
                target_folder,
                target_status,
                tracker_path=args.tracker,
                status_date=args.date,
                note=args.note,
                dry_run=args.dry_run,
                rebuild_portal=True,
            )
        except Exception as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1
        tag = "[dry-run] " if res["dry_run"] else ""
        summary = f"ready: {res['counts']['ready']}, sent: {res['counts']['sent']}, skipped: {res['counts']['skipped']}"
        if res["already_in_state"]:
            print(f"{tag}{res['folder']} is already marked {res['status']} ({summary})")
        else:
            print(f"{tag}Marked {res['folder']} -> {res['status']} ({summary})")
        return 0

    if args.rebuild or not PORTAL_HTML.exists():
        build_portal.main()

    host = "127.0.0.1"
    port = find_available_port(host, args.port)
    handler = make_handler(port, args.tracker, default_dry_run=args.dry_run)
    httpd = ThreadingHTTPServer((host, port), handler)
    url = f"http://{host}:{port}/"

    print(f"Copy-Easy Portal serving at {url}")
    if args.dry_run:
        print("  Mode: DRY-RUN (no files will be modified)")
    print("  Keep this window open for 1-click 'Mark Applied (SENT)' / 'Expired / Cannot Apply' updates. Press Ctrl+C to stop.")
    sys.stdout.flush()

    if not args.no_open:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nPortal server stopped.")
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
