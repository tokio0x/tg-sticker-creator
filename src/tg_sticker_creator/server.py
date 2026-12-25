"""The local web server. It listens on 127.0.0.1 only and has no accounts: the page and the files stay on this computer."""
from __future__ import annotations

import argparse
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlparse

from . import __version__, media, packs, telegram

STATIC = Path(__file__).parent / "static"
MAX_UPLOAD = 2 << 30
TYPES = {".js": "text/javascript", ".webm": "video/webm", ".webp": "image/webp", ".svg": "image/svg+xml", ".mov": "video/quicktime"}


def open_folder(d: Path) -> None:
    if sys.platform == "win32":
        os.startfile(d)   # noqa: S606
    else:
        subprocess.run(["open" if sys.platform == "darwin" else "xdg-open", str(d)], check=False)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = f"tg-sticker-creator/{__version__}"

    def log_message(self, *args) -> None:
        pass

    def _local(self) -> bool:
        """Only this page may talk to the server: refuse other host names (DNS rebinding) and posts from other sites."""
        port = self.server.server_address[1]
        hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        origin = self.headers.get("Origin")
        ok = self.headers.get("Host") in hosts and (origin in {f"http://{h}" for h in hosts} if self.command == "POST" else True)
        if not ok:
            self.close_connection = True
            self.send_json({"ok": False, "error": "Forbidden"}, HTTPStatus.FORBIDDEN)
        return ok

    def send_bytes(self, body: bytes, ctype: str, status: int = HTTPStatus.OK) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, obj, status: int = HTTPStatus.OK) -> None:
        self.send_bytes(json.dumps(obj, ensure_ascii=False).encode(), "application/json", status)

    def send_file(self, f: Path, root: Path) -> None:
        """A file below root, with Range support (browsers need it to seek in videos)."""
        f = f.resolve()
        if not f.is_relative_to(root.resolve()) or not f.is_file():
            return self.send_json({"ok": False, "error": "Not found"}, HTTPStatus.NOT_FOUND)
        size = f.stat().st_size
        a, b, status = 0, size - 1, HTTPStatus.OK
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range") or "")
        if m and (m[1] or m[2]) and size:
            a, b = (int(m[1]), min(int(m[2] or b), b)) if m[1] else (max(0, size - int(m[2])), b)
            if a > b:
                self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            status = HTTPStatus.PARTIAL_CONTENT
        self.send_response(status)
        self.send_header("Content-Type", TYPES.get(f.suffix.lower()) or mimetypes.guess_type(f.name)[0] or "application/octet-stream")
        self.send_header("Content-Length", str(b - a + 1))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        if status == HTTPStatus.PARTIAL_CONTENT:
            self.send_header("Content-Range", f"bytes {a}-{b}/{size}")
        self.end_headers()
        with f.open("rb") as fh:
            fh.seek(a)
            left = b - a + 1
            while left > 0 and (chunk := fh.read(min(left, 1 << 20))):
                self.wfile.write(chunk)
                left -= len(chunk)

    def do_GET(self) -> None:
        if not self._local():
            return
        try:
            u = urlparse(self.path)
            path = unquote(u.path)
            if path == "/":
                html = (STATIC / "index.html").read_text(encoding="utf-8").replace("{{VERSION}}", __version__)
                self.send_bytes(html.encode(), "text/html; charset=utf-8")
            elif path == "/api/state":
                self.send_json(packs.view(dict(parse_qsl(u.query)).get("pack")))
            elif path.startswith("/files/"):
                self.send_file(packs.BASE / path.removeprefix("/files/"), packs.BASE)
            else:
                self.send_file(STATIC / path.lstrip("/"), STATIC)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True   # the browser went away, e.g. while seeking

    def do_POST(self) -> None:
        if not self._local():
            return
        u = urlparse(self.path)
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if u.path == "/api/upload":
                r = self.upload(dict(parse_qsl(u.query)), n)
            else:
                if n > 1 << 20:
                    raise ValueError("Request is too large")
                r = self.action(u.path.removeprefix("/api/"), json.loads(self.rfile.read(n) or b"{}"))
            self.send_json({"ok": True} | r)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except Exception as e:   # shown on the page
            self.close_connection = True   # part of the body may still be unread
            self.send_json({"ok": False, "error": str(e) or type(e).__name__}, HTTPStatus.BAD_REQUEST)

    def upload(self, q: dict, n: int) -> dict:
        name = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", q.get("name", "")).lstrip(".")
        ext = Path(name).suffix.lower()
        if ext not in media.ACCEPT:
            raise ValueError("Use an image (png, jpg, webp, gif) or a video (webm, mp4, mov, mkv)")
        if not 0 < n <= MAX_UPLOAD:
            raise ValueError("The file is empty or over 2 GB")
        slug = q.get("pack", "")
        packs.load(slug)
        dst = media.unique(Path(name).stem[:80], ext, packs.pack_dir(slug) / "in")
        left = n
        with dst.open("wb") as f:
            while left and (chunk := self.rfile.read(min(left, 1 << 20))):
                f.write(chunk)
                left -= len(chunk)
        if left:
            dst.unlink()
            raise ValueError("The upload was cut off")
        return {"item": packs.add(slug, dst.name)}

    def action(self, act: str, q: dict) -> dict:
        slug = str(q.get("pack") or "")
        ids = [str(x) for x in q.get("ids") or []]
        match act:
            case "new":
                return {"slug": packs.new_pack(str(q.get("title") or ""))}
            case "update":
                return {"item": packs.update(slug, str(q.get("id")), q.get("fields") or {})}
            case "remove":
                packs.remove(slug, ids)
            case "reorder":
                packs.reorder(slug, ids)
            case "meta":
                packs.set_meta(slug, q.get("title"), q.get("name"), q.get("emoji"))
            case "rerender-bad":
                return {"count": packs.rerender_bad(slug)}
            case "token":
                return {"bot": telegram.set_token(str(q.get("token") or ""))}
            case "owner-find":
                return {"people": telegram.find_owner()}
            case "owner":
                telegram.set_owner(int(q["id"]), str(q.get("name") or ""))
            case "sync":
                packs.sync_start(slug)
            case "sync-clear":
                packs.SYNCING.pop(slug, None)
            case "export":
                open_folder(packs.export(slug, bool(q.get("allVideo", True))))
            case "reveal":
                if q.get("dir") not in ("in", "out"):
                    raise ValueError("Cannot open that")
                open_folder(packs.pack_dir(slug) / q["dir"])
            case _:
                raise ValueError("Unknown action")
        return {}


def main() -> None:
    ap = argparse.ArgumentParser(prog="tg-sticker-creator", description="Make Telegram sticker packs from images, GIFs and videos.")
    ap.add_argument("--port", type=int, default=8766)
    ap.add_argument("--data", type=Path, default=Path(os.environ.get("TG_STICKER_DATA") or Path.home() / ".tg-sticker-creator"),
                    help="where packs and bot settings are kept (default: ~/.tg-sticker-creator)")
    ap.add_argument("--no-browser", action="store_true", help="do not open the page")
    ap.add_argument("--version", action="version", version=__version__)
    a = ap.parse_args()
    missing = [x for x in ("ffmpeg", "ffprobe") if not shutil.which(x)]
    if missing:
        sys.exit(f"{' and '.join(missing)} not found. Install ffmpeg first:\n"
                 "  macOS    brew install ffmpeg\n  Windows  winget install ffmpeg\n  Linux    sudo apt install ffmpeg")
    packs.use_data_dir(a.data.expanduser().resolve())
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", a.port), Handler)
    except OSError as e:
        sys.exit(f"Could not use port {a.port} ({e.strerror}). Is the app already running? Otherwise try --port {a.port + 1}")
    srv.daemon_threads = True
    url = f"http://127.0.0.1:{a.port}/"
    print(f"TG Sticker Creator {__version__}  {url}\nPacks: {packs.BASE}\nPress Ctrl+C to stop", flush=True)
    if not a.no_browser:
        threading.Timer(0.3, webbrowser.open, [url]).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print()
