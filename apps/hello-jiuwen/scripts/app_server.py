"""Hello Jiuwen — minimal App Market server.

Two jobs only:

1. Lifecycle: serve the static page, answer ``GET /_workswarm/status`` and
   ``POST /_workswarm/shutdown`` with the injected status token.
2. One AI path: ``POST /api/ask`` turns a question into a JiuwenSwarm
   ``app_role`` session turn and returns the final answer.

The browser never sees the Gateway address or the status token; it only talks
to this same-origin server. The Gateway connection lives in one background
asyncio loop so the session survives across HTTP requests.
"""

from __future__ import annotations

import asyncio
import hmac
import json
import os
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

APP_ROOT = Path(__file__).resolve().parent.parent
APP_ID = os.environ.get("WORKSWARM_APP_ID", "hello-jiuwen")
GATEWAY_URL = os.environ.get("WORKSWARM_GATEWAY_API_URL", "")
PROJECT_ID = os.environ.get("WORKSWARM_APP_PROJECT_ID", "")
WORK_MODE = os.environ.get("WORKSWARM_APP_WORK_MODE", "") or "code"
STATUS_TOKEN = os.environ.get("WORKSWARM_STATUS_TOKEN", "")
MAX_QUERY_CHARS = 8000

ROLE_INSTRUCTIONS = (
    "You are the assistant inside a small local app. Answer the developer's "
    "question directly and concisely. When code is involved, name the concrete "
    "problem and give a corrected snippet. Reply in the user's language."
)


def _instance_context() -> dict:
    """Read the instance identity the market wrote for this run."""
    path = os.environ.get("WORKSWARM_INSTANCE_CONTEXT", "")
    if not path:
        return {}
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


class GatewaySession:
    """One lazily created ``app_role`` session, one turn at a time."""

    def __init__(self, url: str, project_id: str, work_mode: str) -> None:
        self._url = url
        self._project_id = project_id
        self._work_mode = work_mode
        self._ws = None
        self._session_id = ""
        self._mode = ""
        self._lock = asyncio.Lock()
        self._create_token = "hello-jiuwen-" + str(uuid.uuid4())

    async def _connect(self):
        import websockets

        ws = await websockets.connect(
            self._url, max_size=8 * 2**20, open_timeout=15, ping_interval=20, ping_timeout=60
        )
        ack = json.loads(await asyncio.wait_for(ws.recv(), 15))
        if ack.get("event") != "connection.ack":
            await ws.close()
            raise RuntimeError("Gateway did not send connection.ack")
        return ws

    async def _request(self, method: str, params: dict, *, stream: bool = False, timeout: float = 180):
        if self._ws is None:
            self._ws = await self._connect()
        request_id = method + "-" + uuid.uuid4().hex[:10]
        frame = {"type": "req", "id": request_id, "method": method, "params": params}
        if stream:
            frame["is_stream"] = True
        await self._ws.send(json.dumps(frame, ensure_ascii=False))

        answer = ""
        while True:
            data = json.loads(await asyncio.wait_for(self._ws.recv(), timeout))
            kind = data.get("type")
            if kind == "res" and data.get("id") == request_id:
                if not data.get("ok"):
                    raise RuntimeError(str(data.get("error") or "request failed"))
                if not stream:
                    return data.get("payload") or {}
                # stream=True: keep reading until the turn finishes
            elif kind == "event":
                event = data.get("event")
                payload = data.get("payload") or {}
                if payload.get("session_id") not in (None, self._session_id):
                    continue
                if event == "chat.final":
                    return payload.get("content", "") or answer
                if event == "chat.error":
                    raise RuntimeError(str(payload.get("error") or "chat failed"))

    async def _ensure_session(self):
        if self._session_id:
            return
        payload = await self._request("session.create", {
            "create_token": self._create_token,
            "execution_profile": "app_role",
            "mode": "agent",
            "work_mode": self._work_mode,
            "project_id": self._project_id,
            "persist_session": False,
            "title": "Hello Jiuwen",
            "role_instructions": ROLE_INSTRUCTIONS,
        }, timeout=60)
        self._session_id = str(payload.get("session_id") or "")
        self._mode = str(payload.get("mode") or "agent")
        if not self._session_id:
            raise RuntimeError("session.create returned no session_id")

    async def ask(self, query: str) -> dict:
        async with self._lock:
            try:
                await self._ensure_session()
                answer = await self._request("chat.send", {
                    "session_id": self._session_id,
                    "mode": self._mode,
                    "work_mode": self._work_mode,
                    "query": query,
                }, stream=True)
                return {"answer": answer, "mode": self._mode, "work_mode": self._work_mode}
            except Exception:
                # Drop the socket so the next call reconnects; the session is kept.
                if self._ws is not None:
                    try:
                        await self._ws.close()
                    finally:
                        self._ws = None
                raise

    async def close(self):
        if self._ws is None:
            return
        try:
            if self._session_id:
                await self._request("session.delete", {"session_ids": [self._session_id]}, timeout=10)
        except Exception:
            pass
        try:
            await self._ws.close()
        except Exception:
            pass
        self._ws = None


class Bridge:
    """Owns a background event loop; HTTP threads submit coroutines into it."""

    def __init__(self) -> None:
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run, name="jiuwen-bridge", daemon=True)
        self._thread.start()
        self._session = GatewaySession(GATEWAY_URL, PROJECT_ID, WORK_MODE)

    def _run(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.run_forever()

    def ask(self, query: str, timeout: float = 240) -> dict:
        future = asyncio.run_coroutine_threadsafe(self._session.ask(query), self._loop)
        return future.result(timeout)

    def close(self) -> None:
        try:
            asyncio.run_coroutine_threadsafe(self._session.close(), self._loop).result(12)
        except Exception:
            pass
        self._loop.call_soon_threadsafe(self._loop.stop)


BRIDGE: Bridge | None = None
CONTEXT = _instance_context()
SERVER: ThreadingHTTPServer | None = None


def _host_allowed(host: str, port: int) -> bool:
    if host in {f"127.0.0.1:{port}", f"localhost:{port}"}:
        return True
    hostname, _, host_port = host.rpartition(":")
    return bool(hostname) and host_port == str(port) and hostname.endswith(".localhost")


class Handler(BaseHTTPRequestHandler):
    server_version = "HelloJiuwen/1.0"
    sys_version = ""
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # keep stdout quiet; the market owns app.log
        return

    # ── helpers ───────────────────────────────────────────────
    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _json(self, status: int, payload: dict) -> None:
        self._send(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def _authorized(self) -> bool:
        expected = "Bearer " + STATUS_TOKEN
        return bool(STATUS_TOKEN) and hmac.compare_digest(self.headers.get("Authorization", ""), expected)

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > 1_000_000:
            return {}
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return {}

    # ── routes ────────────────────────────────────────────────
    def do_GET(self):
        if not _host_allowed(self.headers.get("Host", ""), self.server.server_port):
            self._json(403, {"error": "forbidden host"})
            return
        path = urlsplit(self.path).path

        if path == "/_workswarm/status":
            if not self._authorized():
                self._json(401, {"error": "unauthorized"})
                return
            self._json(200, {
                "app_id": CONTEXT.get("app_id", APP_ID),
                "instance_id": CONTEXT.get("instance_id", ""),
                "seq": 1,
                "state": "running",
                "detail": "",
            })
            return

        if path == "/api/info":
            self._json(200, {
                "app_id": CONTEXT.get("app_id", APP_ID),
                "instance_id": CONTEXT.get("instance_id", ""),
                "project_id": PROJECT_ID,
                "work_mode": WORK_MODE,
                "gateway_configured": bool(GATEWAY_URL),
            })
            return

        self._static(path)

    def do_POST(self):
        if not _host_allowed(self.headers.get("Host", ""), self.server.server_port):
            self._json(403, {"error": "forbidden host"})
            return
        path = urlsplit(self.path).path

        if path == "/_workswarm/shutdown":
            if not self._authorized():
                self._json(401, {"error": "unauthorized"})
                return
            self._json(200, {"state": "stopping"})
            threading.Thread(target=self._exit, daemon=True).start()
            return

        if path == "/api/ask":
            query = str(self._body().get("query") or "").strip()
            if not query:
                self._json(400, {"error": "query is required"})
                return
            if len(query) > MAX_QUERY_CHARS:
                self._json(413, {"error": f"query exceeds {MAX_QUERY_CHARS} characters"})
                return
            if not GATEWAY_URL:
                self._json(503, {"error": "WorkSwarm Gateway address is not configured"})
                return
            try:
                payload = BRIDGE.ask(query)
            except TimeoutError:
                self._json(504, {"error": "the agent did not answer in time"})
                return
            except Exception as exc:  # noqa: BLE001 - surfaced to the page
                self._json(502, {"error": f"{type(exc).__name__}: {exc}"})
                return
            self._json(200, payload)
            return

        self._json(404, {"error": "not found"})

    def _static(self, path: str) -> None:
        relative = path.lstrip("/") or "index.html"
        candidate = (APP_ROOT / relative).resolve()
        try:
            inside = candidate.is_relative_to(APP_ROOT)
        except ValueError:
            inside = False
        if not inside or not candidate.is_file() or any(
            part.startswith(".") for part in candidate.relative_to(APP_ROOT).parts
        ):
            self._json(404, {"error": "not found"})
            return
        types = {
            ".html": "text/html; charset=utf-8",
            ".js": "text/javascript; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".png": "image/png",
            ".json": "application/json; charset=utf-8",
            ".svg": "image/svg+xml",
        }
        self._send(200, candidate.read_bytes(), types.get(candidate.suffix.lower(), "application/octet-stream"))

    def _exit(self) -> None:
        time.sleep(0.2)
        if BRIDGE is not None:
            BRIDGE.close()
        if SERVER is not None:
            SERVER.shutdown()


def main() -> None:
    global BRIDGE, SERVER
    host = os.environ.get("WORKSWARM_APP_HOST", "127.0.0.1")
    port = int(os.environ.get("WORKSWARM_APP_PORT") or os.environ.get("PORT") or "8080")
    if GATEWAY_URL:
        BRIDGE = Bridge()
    SERVER = ThreadingHTTPServer((host, port), Handler)
    print(f"hello-jiuwen listening on http://{host}:{port} (gateway={'set' if GATEWAY_URL else 'missing'})", flush=True)
    try:
        SERVER.serve_forever()
    finally:
        SERVER.server_close()


if __name__ == "__main__":
    main()
