"""Small, loopback-only local dashboard for the existing job registry."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
import json
import secrets
from urllib.parse import parse_qs, urlsplit
import webbrowser

from . import job_store
from .progress import environment, snapshot


def dashboard_server(cfg, port: int = 0) -> ThreadingHTTPServer:
    token = secrets.token_urlsafe(32)
    resources = files("instsci").joinpath("dashboard_assets")
    assets = {
        "/": ("text/html", resources.joinpath("index.html").read_text(encoding="utf8")
              .replace("__LOCAL_TOKEN__", token).encode()),
        "/app.js": ("text/javascript", resources.joinpath("app.js").read_bytes()),
        "/icons.svg": ("image/svg+xml", resources.joinpath("icons.svg").read_bytes()),
        "/instsci.png": ("image/png", resources.joinpath("instsci.png").read_bytes()),
        "/LICENSE-lucide.txt": ("text/plain", resources.joinpath("LICENSE-lucide.txt").read_bytes()),
        "/app.css": ("text/css", resources.joinpath("app.css").read_bytes()),
    }

    class Handler(BaseHTTPRequestHandler):
        timeout = 5

        def log_message(self, *args):
            pass  # Job identifiers and DOI queries do not need a server access log.

        def send(self, code: int, data: bytes, mime: str = "application/json"):
            self.send_response(code)
            self.send_header("Content-Type", mime + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
            self.end_headers()
            self.wfile.write(data)

        def reply(self, code, payload):
            self.send(code, json.dumps(payload, ensure_ascii=False).encode())

        def allowed(self, *, api=False):
            host = f"127.0.0.1:{self.server.server_port}"
            if self.headers.get("Host") != host:
                return False
            if self.headers.get("Origin", "http://" + host) != "http://" + host:
                return False
            if api:
                return secrets.compare_digest(self.headers.get("X-InstSci", "").encode(), token.encode())
            return True

        def do_GET(self):
            if not self.allowed():
                return self.reply(403, {})
            url = urlsplit(self.path)
            if url.path == "/favicon.ico":
                return self.send(204, b"")
            if url.path in assets:
                mime, body = assets[url.path]
                return self.send(200, body, mime)
            if url.path != "/api/progress":
                return self.reply(404, {})
            if not self.allowed(api=True):
                return self.reply(403, {})
            try:
                job_id = parse_qs(url.query).get("job", [""])[0]
                report = snapshot(cfg, job_id)
                report["environment"] = environment(cfg)
                self.reply(200, report)
            except (ValueError, FileNotFoundError):
                self.reply(404, {"error": "job_not_found"})
            except OSError:
                self.reply(503, {"error": "retry"})

        def do_POST(self):
            if self.path != "/api/control" or not self.allowed(api=True):
                return self.reply(403, {})
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 1024 or self.headers.get_content_type() != "application/json":
                    raise ValueError
                body = json.loads(self.rfile.read(length))
                job_id, action, wait_id = body["job"], body["action"], body.get("wait_id", "")
                if not all(isinstance(v, str) for v in (job_id, action, wait_id)):
                    raise ValueError
                if action not in {"focus", "pause", "continue", "skip", "cancel"}:
                    raise ValueError
                if action in {"focus", "skip"} and not wait_id:
                    raise ValueError
            except (ValueError, KeyError, TypeError, AttributeError):
                return self.reply(400, {"error": "bad_request"})
            try:
                job = job_store.control_job(job_id, action, wait_id=wait_id)
                self.reply(200, {"status": job["status"]})
            except (ValueError, OSError):
                self.reply(409, {"error": "stale_job"})

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def serve(cfg, port=0, open_browser=True):
    with dashboard_server(cfg, port) as server:
        url = f"http://127.0.0.1:{server.server_port}/"
        print(f"InstSci  {url}  Ctrl+C to close the dashboard. Browser jobs keep running.", flush=True)
        if open_browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
