#!/usr/bin/env python3
"""Dashboard: shows what the agents did, from the step record in data/agent.db.

    python3 dashboard.py                      # listens where config.json's "dashboard" says (default 127.0.0.1:8790)
    python3 dashboard.py --listen 100.x.y.z   # e.g. the machine's Tailscale address, so only the tailnet can reach it

It opens the database in read-only mode. The only buttons are each machine's "Update now", "Restart" and
"Cancel restart" (machines with "updates" in config.json, see install-updates.sh): POST /api/updates, accepted only
from this page itself (same Origin and Host, JSON body), run through agent.py's control() with the agent_update
key and recorded as "updates" runs. GET /api/updates?m=<machine>: that machine's update status.
/api/updates-summary: one update line per machine for the home dashboard, cached 5 minutes.
"Power on" (machines with "power_via", POST /api/power, same page-only rules): IPMI power on through backupbox;
their "Power off" (POST /api/updates, action poweroff) is IPMI "soft", a clean shutdown, refused while updating;
an on-demand machine that is switched off shows "off", not "down".
Settings tab (/settings/<page>, POST /api/settings, same page-only rules; settings.py): a menu of pages (shortcuts,
machines, look, limits, alerts, backups, room) with Add/Edit in a side panel (GET /api/settings/data), adding a
machine (agent.py invite in the background, GET /api/settings/invite), and edit mode on the Shortcuts and Summary tabs.
"Check again" (POST /api/check) starts agent-server-check.service now; GET /api/check says whether it's running.
"Hide" / "Unhide" on a problem (POST /api/hide) keeps it out of the banner, /api/status and the open problems for
7 days or until its detail changes (data/hidden-problems.json). Same checks as the update buttons.
/api/machines: live numbers for each machine (CPU use, memory, fullest disk, temperature, containers) and each
backup's state (running now, ok, failed, late), collected with the same restricted keys as the server check and
cached for a few seconds; the home dashboard reads it.
/api/calendar: Home Calendar's summary (next events, food closest to expiring), passed through with its key.
/api/security: SSH attempts, unknown logins and firewall counts from machines with "security" (the relay).
POST /api/wake: for programs, not the page (Open WebUI's Wake button on backupbox). Bearer token from config "wake_api"
token_file, only the machines in its "machines" list, {"machine": name, "action": "on" | "status"}; "on" goes through
the same power_action as the Power on button, at most once per machine every 2 minutes.
/api/status: the overview's verdict (all good / how many critical and warnings, up to 3 problems), from stored results.
Standard library only.
"""

import argparse
import hmac
import json
import sqlite3
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

# The service runs `python3 -I` (isolated: this folder is not on the import path), and the pages live next to this
# file in dash_*.py.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from dash_assets import APP_JS  # noqa: E402
from dash_base import DATA, esc, page, read_choices, read_look, ROOT, set_viewer  # noqa: E402
from dash_backups import backups_page  # noqa: E402
from dash_board import board_feed, board_page, pulse_strip  # noqa: E402
from dash_live import (  # noqa: E402
    ai_numbers, calendar_summary, check_running, machine_tile, machines_summary, power_action, power_state, room_con,
    room_mod, room_workers, security_history, security_summary, start_check, updates_action, updates_status,
    updates_summary,
)
from dash_pages import (  # noqa: E402
    ai_link, details_page, history_page, model_card, models_page, run_page, running_now, set_hidden,
    shortcuts_page, status_summary, summary_page, unload_text, update_block, worker_stats,
    worker_tasks,
)
from dash_room import room_feed, room_item, room_page  # noqa: E402,F401
from dash_settings import SETTINGS_JS, settings_page  # noqa: E402
from dash_tour import DRIVER_JS, TOUR_JS  # noqa: E402
import settings as settings_mod  # noqa: E402


# ---------- server ----------

WAKE_EVERY = 120      # seconds between two "on" requests for the same machine through /api/wake
_woken, _woken_lock = {}, threading.Lock()


def wake_request(config_path, auth, req, now=None):
    """(status code, reply) for POST /api/wake; see the module docstring."""
    cfg = json.loads(Path(config_path).read_text())
    w = cfg.get("wake_api") or {}
    try:
        token = Path(w["token_file"]).read_text().strip()
    except (KeyError, OSError):
        return 404, {"error": "not found"}
    if len(token) < 32 or not hmac.compare_digest(auth.encode(), f"Bearer {token}".encode()):
        return 401, {"error": "bad token"}
    name, action = str(req.get("machine", "")), str(req.get("action", "status"))
    m = next((m for m in cfg.get("machines", []) if m.get("name") == name), None)
    if name not in (w.get("machines") or []) or not m or not (m.get("power_via") or m.get("wake_via")):
        return 400, {"error": f"{name or 'that machine'} can't be woken from here"}
    if action == "status":
        return 200, {"machine": name, "power": power_state(cfg, name, fresh=True) if m.get("power_via") else None}
    if action != "on":
        return 400, {"error": "action must be on or status"}
    now = time.time() if now is None else now
    with _woken_lock:
        last = _woken.get(name, 0)
        if now - last < WAKE_EVERY:
            return 200, {"machine": name, "sent": False,
                         "detail": f"already asked {now - last:.0f} s ago, still starting"}
        _woken[name] = now
    out = power_action(config_path, name)
    if "error" in out:
        with _woken_lock:
            _woken.pop(name, None)
    return 200, {"machine": name, **out}


class Handler(BaseHTTPRequestHandler):
    server_version = "agent-dashboard"
    sys_version = ""

    def ts_user(self):
        """The Tailscale user behind this request, or None. `tailscale serve` (the https address) adds
        Tailscale-User-Login/-Name; those headers are believed only when the connection comes from this machine itself
        (where serve runs), never from another device, which could write them by hand."""
        if self.client_address[0] not in self.server.proxy_addrs:
            return None
        login = self.headers.get("Tailscale-User-Login", "").strip()
        if not login:
            return None
        return {"login": login[:120], "name": self.headers.get("Tailscale-User-Name", "").strip()[:60]}

    def query(self, key, default=""):
        return (parse_qs(urlsplit(self.path).query).get(key) or [default])[0]

    def do_GET(self):
        path = urlsplit(self.path).path.rstrip("/") or "/"
        read_choices(self.headers.get("Cookie"))
        read_look(self.server.config_path)
        set_viewer(self.ts_user())
        try:
            if path == "/":
                self.send(200, summary_page(self.server.config_path))
            elif path == "/board":
                self.send(200, board_page(self.server.config_path))
            elif path == "/board/feed":
                self.send(200, board_feed(self.server.config_path))
            elif path == "/board/pulse":
                self.send(200, pulse_strip(self.server.config_path, wait=True))
            elif path == "/details":
                self.send(200, details_page(self.server.config_path))
            elif path == "/models":
                self.send(200, models_page(self.server.config_path))
            elif path == "/room":
                self.send(200, room_page(self.server.config_path, self.query("t", "all")))
            elif path == "/room/feed":
                self.send(200, room_feed(self.server.config_path, self.query("t", "all")))
            elif path == "/shortcuts":
                self.send(200, shortcuts_page(self.server.config_path))
            elif path == "/backups":
                self.send(200, backups_page(self.server.config_path, self.query("b")))
            elif path == "/settings" or path.startswith("/settings/"):
                self.send(200, settings_page(self.server.config_path, path[len("/settings/"):]))
            elif path == "/static/settings.js":
                self.send(200, SETTINGS_JS, "text/javascript; charset=utf-8")
            elif path == "/static/tour.js":
                self.send(200, TOUR_JS, "text/javascript; charset=utf-8")
            elif path == "/static/vendor/driver.js":
                self.send(200, DRIVER_JS, "text/javascript; charset=utf-8")
            elif path == "/api/settings/data":
                cfg, v = settings_mod.load(self.server.config_path)
                self.send(200, json.dumps({**settings_mod.panel_data(cfg), "version": v}), "application/json")
            elif path == "/api/settings/invite":
                self.send(200, json.dumps(settings_mod.INVITE.status()), "application/json")
            elif path == "/history":
                self.send(200, history_page(parse_qs(urlsplit(self.path).query)))
            elif path == "/static/app.js":
                self.send(200, APP_JS, "text/javascript; charset=utf-8")
            elif path in ("/api/machines", "/api/calendar", "/api/security", "/api/security-history", "/api/status"):
                fn = {"/api/machines": machines_summary, "/api/calendar": calendar_summary,
                      "/api/security": security_summary, "/api/security-history": security_history,
                      "/api/status": status_summary}[path]
                body = json.dumps(fn(self.server.config_path)).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                origin = self.headers.get("Origin")
                if path == "/api/machines" and origin and origin in self.server.allow_origins:
                    # the home dashboard's page polls this from the browser (read-only numbers, listed origins only)
                    self.send_header("Access-Control-Allow-Origin", origin)
                    self.send_header("Vary", "Origin")
                self.end_headers()
                self.wfile.write(body)
            elif path == "/api/updates-summary":
                self.send(200, json.dumps(updates_summary(self.server.config_path)), "application/json")
            elif path == "/api/check":
                self.send(200, json.dumps({"running": check_running()}), "application/json")
            elif path == "/api/updates":
                q = parse_qs(urlsplit(self.path).query)
                name, fresh = (q.get("m") or [""])[0], (q.get("fresh") or [""])[0] == "1"
                self.send(200, json.dumps(updates_status(self.server.config_path, name, fresh)), "application/json")
            elif path.startswith("/run/") and path[5:].isdigit():
                html_ = run_page(int(path[5:]))
                self.send(200, html_) if html_ else self.send(404, page("Not found", "<h1>No such run</h1>"))
            else:
                self.send(404, page("Not found", "<h1>Not found</h1><p><a href='/'>Overview</a></p>"))
        except sqlite3.OperationalError as e:
            self.send(500, page("No data", f"<h1>Can't read the step record</h1><pre>{esc(e)}</pre>"
                                f"<p class='muted'>Looked in {esc(DATA / 'agent.db')}</p>"))

    def do_POST(self):
        """Only POST /api/updates, only from this dashboard's own page: the Host must be one of the dashboard's own
        addresses (stops DNS rebinding), the Origin the same (stops other sites, which can't set it), and the body
        JSON (a cross-site form can't send that without a preflight this server never answers)."""
        path = urlsplit(self.path).path.rstrip("/")
        host, origin = self.headers.get("Host", ""), self.headers.get("Origin", "")
        if path == "/api/wake":    # from a program with a token, so no page Origin
            try:
                n = int(self.headers.get("Content-Length") or 0)
                req = json.loads(self.rfile.read(min(n, 4096)) or b"{}")
                if not isinstance(req, dict):
                    raise ValueError
            except ValueError:
                return self.send(400, json.dumps({"error": "bad request"}), "application/json")
            code, out = wake_request(self.server.config_path, self.headers.get("Authorization", ""), req)
            sys.stderr.write(f"{self.address_string()} wake {req.get('machine')!r} "
                             f"{req.get('action', 'status')}: {code}\n")
            return self.send(code, json.dumps(out), "application/json")
        if path not in ("/api/updates", "/api/check", "/api/hide", "/api/power", "/api/room", "/api/settings"):
            return self.send(404, json.dumps({"error": "not found"}), "application/json")
        if host not in self.server.hosts or origin not in (f"http://{host}", f"https://{host}") or \
                self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
            sys.stderr.write(f"{self.address_string()} refused POST: host={host!r} origin={origin!r}\n")
            return self.send(403, json.dumps({"error": "only from the dashboard page itself"}), "application/json")
        if self.server.owners:    # config "dashboard": {"owners": [Tailscale logins]}: only they may press buttons
            who = self.ts_user()
            if not who or who["login"].lower() not in self.server.owners:
                sys.stderr.write(f"{self.address_string()} refused POST {path}: not an owner ({who and who['login']!r})\n")
                return self.send(403, json.dumps({"error": "buttons work only for the owner, from the dashboard's "
                                                  "Tailscale (https) address"}), "application/json")
        try:
            n = int(self.headers.get("Content-Length") or 0)
            req = json.loads(self.rfile.read(min(n, 16384)) or b"{}")   # a room message is up to 4,000 chars
            if not isinstance(req, dict):
                raise ValueError
        except ValueError:
            return self.send(400, json.dumps({"error": "bad request"}), "application/json")
        if path == "/api/check":
            return self.send(200, json.dumps(start_check()), "application/json")
        if path == "/api/settings":
            code, out = settings_mod.handle(self.server.config_path, req)
            sys.stderr.write(f"{self.address_string()} settings {str(req.get('what'))[:20]} "
                             f"{str(req.get('machine') or req.get('name') or '')[:31]!r}: {code}\n")
            return self.send(code, json.dumps(out), "application/json")
        if path == "/api/room":
            text = req.get("text")
            if not isinstance(text, str) or not text.strip():
                return self.send(400, json.dumps({"error": "empty message"}), "application/json")
            out = room_mod().handle_post(room_con(), text, room_workers(self.server.config_path))
            sys.stderr.write(f"{self.address_string()} room message ({len(text)} chars, asked {out.get('asked')})\n")
            return self.send(200, json.dumps(out), "application/json")
        if path == "/api/power":
            name = str(req.get("machine", ""))
            out = power_action(self.server.config_path, name)
            sys.stderr.write(f"{self.address_string()} power on {name}: {'error' if 'error' in out else 'ok'}\n")
            return self.send(200, json.dumps(out), "application/json")
        if path == "/api/hide":
            key, detail = str(req.get("key", ""))[:300], req.get("detail")
            if not key or not (detail is None or isinstance(detail, str)):
                return self.send(400, json.dumps({"error": "bad request"}), "application/json")
            set_hidden(key, detail, bool(req.get("hide")))
            sys.stderr.write(f"{self.address_string()} {'hid' if req.get('hide') else 'unhid'} {key}\n")
            return self.send(200, json.dumps({"ok": True}), "application/json")
        name, action = str(req.get("machine", "")), str(req.get("action", ""))
        out = updates_action(self.server.config_path, name, action)
        sys.stderr.write(f"{self.address_string()} updates {action} {name}: {'error' if 'error' in out else 'ok'}\n")
        self.send(200, json.dumps(out), "application/json")

    def send(self, code, body, ctype="text/html; charset=utf-8"):
        data = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; img-src 'self'; "
                         "script-src 'self'; connect-src 'self'")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt, *args):
        if self.path.startswith("/api/") and len(args) > 1 and str(args[1]) == "200":
            return   # polled every few seconds: don't fill the journal with successful API reads
        sys.stderr.write(f"{self.address_string()} {fmt % args}\n")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default=str(ROOT / "config.json"))
    ap.add_argument("--listen", help="address to listen on (overrides config)")
    ap.add_argument("--port", type=int, help="port (overrides config)")
    a = ap.parse_args()
    cfg, full = {}, {}
    if Path(a.config).is_file():
        full = json.loads(Path(a.config).read_text())
        cfg = full.get("dashboard", {})
    host = a.listen or cfg.get("listen", "127.0.0.1")
    port = a.port or cfg.get("port", 8790)
    srv = ThreadingHTTPServer((host, port), Handler)
    srv.config_path = a.config
    srv.allow_origins = set(cfg.get("allow_origins", []))   # pages that may read /api/machines from the browser
    # addresses this page is opened at: the only Hosts/Origins the update buttons accept (add names in "hostnames")
    srv.hosts = {f"{host}:{port}", *cfg.get("hostnames", [])}
    # tailscale serve connects from this machine: its listen address, or loopback
    srv.proxy_addrs = {host, "127.0.0.1", "::1"}
    srv.owners = {o.strip().lower() for o in cfg.get("owners", []) if isinstance(o, str) and o.strip()}
    if (full.get("alerts") or {}).get("dashboard_url"):
        srv.hosts.add(urlsplit(full["alerts"]["dashboard_url"]).netloc)
    print(f"dashboard on http://{host}:{port}/ (data: {DATA / 'agent.db'})", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
