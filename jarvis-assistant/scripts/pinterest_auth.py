import base64
import json
import os
import secrets
import sys
import time
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from dotenv import load_dotenv

load_dotenv(os.path.join(ROOT, ".env"))

TOKEN_FILE = os.path.join(ROOT, "data", "pinterest_token.json")
PORT = int(os.getenv("PINTEREST_REDIRECT_PORT", "8890"))
REDIRECT = f"http://127.0.0.1:{PORT}/callback"


def scopes() -> str:
    base = ["user_accounts:read", "boards:read", "pins:read"]
    if os.getenv("PINTEREST_INCLUDE_SECRET", "0") == "1":
        base += ["boards:read_secret", "pins:read_secret"]
    return ",".join(base)


def exchange(code: str, app_id: str, secret: str) -> dict:
    basic = base64.b64encode(f"{app_id}:{secret}".encode()).decode()
    body = urllib.parse.urlencode({"grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT}).encode()
    req = urllib.request.Request(
        "https://api.pinterest.com/v5/oauth/token", data=body,
        headers={"Authorization": f"Basic {basic}", "Content-Type": "application/x-www-form-urlencoded"},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def save(tok: dict) -> None:
    os.makedirs(os.path.dirname(TOKEN_FILE), exist_ok=True)
    tok["expires_at"] = time.time() + float(tok.get("expires_in", 0))
    if tok.get("refresh_token_expires_in"):
        tok["refresh_expires_at"] = time.time() + float(tok["refresh_token_expires_in"])
    with open(TOKEN_FILE, "w", encoding="utf-8") as f:
        json.dump(tok, f)


def main() -> None:
    app_id = os.getenv("PINTEREST_APP_ID", "").strip()
    secret = os.getenv("PINTEREST_APP_SECRET", "").strip()
    if not app_id or not secret:
        print("Set PINTEREST_APP_ID and PINTEREST_APP_SECRET in .env first (from developers.pinterest.com > My apps).")
        sys.exit(1)
    state = secrets.token_urlsafe(16)
    got = {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            return

        def do_GET(self):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            ok = (q.get("state") or [""])[0] == state and (q.get("code") or [""])[0]
            if ok:
                got["code"] = q["code"][0]
            msg = "Pinterest linked. You can close this tab." if ok else "Pinterest did not send a valid code. Try again."
            body = msg.encode("utf-8")
            self.send_response(200 if ok else 400)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    url = "https://www.pinterest.com/oauth/?" + urllib.parse.urlencode({
        "client_id": app_id, "redirect_uri": REDIRECT, "response_type": "code", "scope": scopes(), "state": state,
    })
    server = HTTPServer(("127.0.0.1", PORT), Handler)
    server.timeout = 300
    print("Opening Pinterest in your browser. Log in there and click Allow.")
    print(f"If it does not open, visit:\n{url}")
    webbrowser.open(url)
    deadline = time.time() + 300
    while "code" not in got and time.time() < deadline:
        server.handle_request()
    server.server_close()
    if "code" not in got:
        print("No authorization received within 5 minutes.")
        sys.exit(1)
    save(exchange(got["code"], app_id, secret))
    print("SUCCESS: data/pinterest_token.json created. Say 'check my Pinterest' to Mike.")


if __name__ == "__main__":
    main()
