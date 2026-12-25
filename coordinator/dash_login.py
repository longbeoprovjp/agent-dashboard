"""Password sign-in for the dashboard's buttons, for a screen that Tailscale doesn't know as an owner (a shared home
screen, say). Config "dashboard": {"password_hash": "..."}; set it with:

    python3 coordinator/dash_login.py set-password [--config config.json]

Only through the https address (tailscale serve on this machine), so the password never crosses the tailnet as plain
http. A sign-in lasts 12 hours, or until the dashboard restarts; 5 wrong passwords in 5 minutes pause sign-ins."""
import argparse
import getpass
import hashlib
import hmac
import json
import os
import secrets
import sys
import threading
import time
from pathlib import Path

ITERATIONS = 600_000
SESSION_SECONDS = 12 * 3600
COOKIE = "dash_session"
MAX_FAILS, FAIL_WINDOW = 5, 300
MAX_SESSIONS = 50
MIN_LENGTH = 8

_lock = threading.Lock()
_sessions = {}   # token -> when it ends
_fails = []      # times of recent wrong passwords


def make_hash(password, salt=None, iterations=ITERATIONS):
    salt = salt or secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations)
    return f"pbkdf2_sha256${iterations}${salt.hex()}${dk.hex()}"


def check_hash(password, stored):
    try:
        algo, iterations, salt, want = str(stored).split("$")
        if algo != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(iterations))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(dk.hex(), want)


def stored_hash(config_path):
    """The password hash from config.json, read each time so set-password works without a restart; "" when none."""
    try:
        cfg = json.loads(Path(config_path).read_text())
    except (OSError, ValueError):
        return ""
    h = (cfg.get("dashboard") or {}).get("password_hash")
    return h if isinstance(h, str) else ""


def sign_in(password, stored, now=None):
    """(token, "") on success, else (None, why): "wrong" or "paused"."""
    now = time.time() if now is None else now
    with _lock:
        _fails[:] = [t for t in _fails if now - t < FAIL_WINDOW]
        if len(_fails) >= MAX_FAILS:
            return None, "paused"
    if not stored or not check_hash(password, stored):
        with _lock:
            _fails.append(now)
        return None, "wrong"
    token = secrets.token_urlsafe(32)
    with _lock:
        for t in [t for t, end in _sessions.items() if end <= now]:
            del _sessions[t]
        while len(_sessions) >= MAX_SESSIONS:
            del _sessions[min(_sessions, key=_sessions.get)]
        _sessions[token] = now + SESSION_SECONDS
    return token, ""


def token_from(cookie_header):
    for part in (cookie_header or "").split(";"):
        k, _, v = part.strip().partition("=")
        if k == COOKIE and v:
            return v
    return ""


def session_ok(cookie_header, now=None):
    token = token_from(cookie_header)
    if not token:
        return False
    now = time.time() if now is None else now
    with _lock:
        end = _sessions.get(token)
        if end is not None and end <= now:
            del _sessions[token]
            end = None
    return end is not None


def sign_out(cookie_header):
    with _lock:
        _sessions.pop(token_from(cookie_header), None)


def cookie(token):
    return f"{COOKIE}={token}; Path=/; Max-Age={SESSION_SECONDS}; HttpOnly; Secure; SameSite=Lax"


def cleared_cookie():
    return f"{COOKIE}=; Path=/; Max-Age=0; HttpOnly; Secure; SameSite=Lax"


def safe_next(value):
    """Where to go after signing in: a path on this dashboard only."""
    v = str(value or "/")
    return v if v.startswith("/") and not v.startswith("//") and "\\" not in v and len(v) < 300 else "/"


def set_password(config_path):
    path = Path(config_path)
    cfg = json.loads(path.read_text()) if path.is_file() else {}
    pw = getpass.getpass("New dashboard password: ")
    if len(pw) < MIN_LENGTH:
        sys.exit(f"Use at least {MIN_LENGTH} characters.")
    if getpass.getpass("Type it again: ") != pw:
        sys.exit("The two didn't match; nothing changed.")
    cfg.setdefault("dashboard", {})["password_hash"] = make_hash(pw)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, indent=2) + "\n")
    if path.exists():
        os.chmod(tmp, path.stat().st_mode & 0o777)
    os.replace(tmp, path)
    print(f"Saved in {path}. Sign in at the dashboard's https address; no restart needed.")


def main():
    ap = argparse.ArgumentParser(description="The dashboard's sign-in password")
    ap.add_argument("command", choices=["set-password"])
    ap.add_argument("--config", default=str(Path(__file__).resolve().parents[1] / "config.json"))
    set_password(ap.parse_args().config)


if __name__ == "__main__":
    main()
