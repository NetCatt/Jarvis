import json
import os
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

_HTML_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "chat.html")
_TURN_LOCK = threading.Lock()
_SERVER = None


def _converse_stream(*args, **kwargs):
    from brain import converse_stream
    return converse_stream(*args, **kwargs)


class ChatHandler(BaseHTTPRequestHandler):
    server_version = "Mike/1.0"
    token = ""
    port = 0
    session_id = "voice"

    def log_message(self, fmt, *args):
        return

    def _allowed_host(self) -> bool:
        host = (self.headers.get("Host") or "").strip().lower()
        return host in (f"127.0.0.1:{self.port}", f"localhost:{self.port}")

    def _allowed_origin(self) -> bool:
        origin = (self.headers.get("Origin") or "").strip().lower()
        return not origin or origin in (f"http://127.0.0.1:{self.port}", f"http://localhost:{self.port}")

    def _deny(self, code: int = 403, msg: str = "forbidden") -> None:
        body = json.dumps({"error": msg}).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _query_token(self) -> str:
        if "?" not in self.path:
            return ""
        from urllib.parse import parse_qs
        return (parse_qs(self.path.split("?", 1)[1]).get("t") or [""])[0]

    def do_GET(self):
        if not self._allowed_host():
            return self._deny()
        route = self.path.split("?", 1)[0]
        if route == "/":
            if not secrets.compare_digest(self._query_token(), self.token):
                return self._deny(403, "open the link Mike printed (it carries the access token)")
            with open(_HTML_PATH, encoding="utf-8") as f:
                page = f.read().replace("{{TOKEN}}", self.token)
            body = page.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)
            return
        if route == "/api/status":
            if not secrets.compare_digest(self.headers.get("X-Mike-Token", ""), self.token):
                return self._deny()
            return self._json(200, _status())
        return self._deny(404, "not found")

    def do_POST(self):
        try:
            sent = self.rfile.read(max(0, min(int(self.headers.get("Content-Length", "0")), 200_000)))
        except ValueError:
            return self._deny(400, "bad length")
        if not self._allowed_host() or not self._allowed_origin():
            return self._deny()
        if not secrets.compare_digest(self.headers.get("X-Mike-Token", ""), self.token):
            return self._deny()
        if self.path.split("?", 1)[0] != "/api/chat":
            return self._deny(404, "not found")
        try:
            req = json.loads(sent.decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            return self._deny(400, "bad json")
        text = str(req.get("text", "")).strip()
        if not text:
            return self._deny(400, "empty message")
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self._run_turn(text, bool(req.get("speak")), req.get("deep"))

    def _send(self, obj: dict) -> bool:
        try:
            self.wfile.write(("data: " + json.dumps(obj) + "\n\n").encode("utf-8"))
            self.wfile.flush()
            return True
        except OSError:
            return False

    def _run_turn(self, text: str, speak: bool, deep) -> None:
        stream = None
        if speak:
            from audio.tts import SpeechStream
            stream = SpeechStream()

        def on_event(kind, data):
            if kind == "thinking":
                self._send({"type": "thinking", "text": data})
            elif kind == "tool":
                self._send({"type": "tool", "name": data.get("name"), "args": data.get("args")})
            elif kind == "provider":
                self._send({"type": "provider", "name": data})

        if not _TURN_LOCK.acquire(timeout=120):
            self._send({"type": "error", "text": "Mike is busy with another turn. Try again in a moment."})
            return
        try:
            deep_flag = None if deep is None else bool(deep)
            for sentence in _converse_stream(self.session_id, text, typed=True, deep=deep_flag, on_event=on_event):
                if stream:
                    stream.put(sentence)
                if not self._send({"type": "sentence", "text": sentence}):
                    break
            self._send({"type": "done"})
        except Exception as exc:
            self._send({"type": "error", "text": f"Something broke: {type(exc).__name__}: {exc}"[:300]})
        finally:
            _TURN_LOCK.release()
            if stream:
                stream.close()

    def _json(self, code: int, obj: dict) -> None:
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _status() -> dict:
    out = {"local": False, "providers": {}}
    try:
        from local_brain import is_server_running
        out["local"] = is_server_running()
    except Exception:
        pass
    try:
        import datetime
        from memory.store import _connect, init_db
        init_db()
        rows = _connect().execute("SELECT provider, requests FROM provider_usage WHERE day = ?", (datetime.date.today().isoformat(),)).fetchall()
        out["providers"] = {r[0]: r[1] for r in rows}
    except Exception:
        pass
    return out


def make_server(port: int = None, token: str = None, session_id: str = None) -> ThreadingHTTPServer:
    port = int(port if port is not None else os.getenv("CHAT_PORT", "8765"))
    handler = type("BoundChatHandler", (ChatHandler,), {})
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    handler.port = server.server_address[1]
    handler.token = token or secrets.token_urlsafe(18)
    handler.session_id = session_id or os.getenv("VOICE_SESSION_ID", "voice")
    server.daemon_threads = True
    return server


def start_chat_server() -> str | None:
    global _SERVER
    if _SERVER is not None:
        h = _SERVER.RequestHandlerClass
        return f"http://127.0.0.1:{h.port}/?t={h.token}"
    try:
        _SERVER = make_server()
    except OSError:
        return None
    threading.Thread(target=_SERVER.serve_forever, daemon=True).start()
    h = _SERVER.RequestHandlerClass
    url = f"http://127.0.0.1:{h.port}/?t={h.token}"
    try:
        os.makedirs(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data"), exist_ok=True)
        with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "chat_url.txt"), "w", encoding="utf-8") as f:
            f.write(url)
    except OSError:
        pass
    return url
