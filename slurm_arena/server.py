"""The dashboard without any cloud: a web server on this machine's loopback.

A login node is shared, and so is its loopback, so the page still needs the
view key. Reach it from your computer through an SSH tunnel.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

WEB = Path(__file__).parent / "web"
TYPES = {".html": "text/html", ".css": "text/css", ".js": "text/javascript"}
FILES = {"/" + p.name: p for p in WEB.iterdir() if p.suffix in TYPES}
# Keep in step with worker/worker.js.
HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                               "connect-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}


def digest(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def make(folder: Path, key: str, port: int) -> ThreadingHTTPServer:
    """Serve status.json and leaderboard.json from `folder` to whoever has `key`."""
    cookie_name = f"arena_{port}"

    class Handler(BaseHTTPRequestHandler):
        server_version, sys_version = "slurm-arena", ""

        def log_message(self, *args) -> None:  # requests carry the key once
            pass

        def reply(self, status: int, body: bytes = b"", kind: str = "text/html", **extra: str) -> None:
            self.send_response(status)
            for name, value in {**HEADERS, **{k.replace("_", "-"): v for k, v in extra.items()}}.items():
                self.send_header(name, value)
            self.send_header("Content-Type", f"{kind}; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def allowed(self) -> bool:
            cookie = SimpleCookie(self.headers.get("Cookie", "")).get(cookie_name)
            return bool(cookie) and hmac.compare_digest(cookie.value.encode(), digest(key).encode())

        def unlock(self, given: str) -> None:
            if not hmac.compare_digest(digest(given), digest(key)):
                time.sleep(1)
                return self.reply(401, FILES["/login.html"].read_bytes())
            self.reply(303, Location="/", Set_Cookie=f"{cookie_name}={digest(key)}; Path=/; Max-Age=31536000; "
                                                     "HttpOnly; SameSite=Lax")

        def local(self) -> bool:
            """Refuse other host names, so a website cannot rebind its DNS to us."""
            if urlsplit("//" + self.headers.get("Host", "")).hostname in ("127.0.0.1", "localhost"):
                return True
            self.reply(421)
            return False

        def do_GET(self) -> None:
            if not self.local():
                return
            url = urlsplit(self.path)
            if url.path == "/" and "key" in parse_qs(url.query):
                return self.unlock(parse_qs(url.query)["key"][0])
            if url.path == "/logout":
                return self.reply(303, Location="/", Set_Cookie=f"{cookie_name}=; Path=/; Max-Age=0")
            if not self.allowed():
                return self.reply(401, b"" if url.path != "/" else FILES["/login.html"].read_bytes())
            if url.path in ("/api/status", "/api/leaderboard"):
                file = folder / (url.path.rsplit("/", 1)[1] + ".json")
                body = file.read_text(encoding="utf-8") if file.exists() else "null"
                if url.path == "/api/status":
                    body = '{"now":%d,"doc":%s}' % (time.time() * 1000, body)
                return self.reply(200, body.encode(), "application/json")
            file = FILES.get("/index.html" if url.path == "/" else url.path)
            if file is None:
                return self.reply(404)
            self.reply(200, file.read_bytes(), TYPES[file.suffix])

        def do_POST(self) -> None:
            if not self.local():
                return
            if self.path != "/login":
                return self.reply(404)
            length = min(int(self.headers.get("Content-Length") or 0), 4096)
            form = parse_qs(self.rfile.read(length).decode(errors="replace"))
            self.unlock(form.get("key", [""])[0])

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)
