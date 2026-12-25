"""Shared by every dashboard page: paths, the read-only database, time and badge helpers, the page frame."""

import datetime as dt
import html
import json
import os
import sqlite3
import threading
from urllib.parse import quote
from pathlib import Path

from dash_assets import CSS, ICONS


HERE = Path(__file__).resolve().parent


ROOT = HERE.parent


DATA = Path(os.environ.get("AGENT_DATA", ROOT / "data"))


STUCK_MINUTES = 30          # a run still "running" after this long is shown as stuck


LATE_HOURS = {"server-check": 26, "security-check": 1}   # no run of this job for this long: the timer probably isn't running


MAX_SHOWN = 40_000          # characters of one step's input/output shown on the page


esc = lambda x: html.escape("" if x is None else str(x))


def db():
    return sqlite3.connect(f"file:{DATA / 'agent.db'}?mode=ro", uri=True)


def parse(ts):
    return dt.datetime.fromisoformat(ts) if ts else None


def when(ts):
    t = parse(ts)
    return t.astimezone().strftime("%a %m-%d %H:%M") if t else ""


def ago(ts):
    t = parse(ts)
    if not t:
        return ""
    s = (dt.datetime.now().astimezone() - t).total_seconds()
    if s < 90:
        return "just now"
    if s < 5400:
        return f"{s / 60:.0f} min ago"
    if s < 172800:
        return f"{s / 3600:.0f} h ago"
    return f"{s / 86400:.0f} days ago"


def duration(a, b):
    a, b = parse(a), parse(b)
    if not a or not b:
        return ""
    s = (b - a).total_seconds()
    return f"{s:.0f} s" if s < 120 else f"{s / 60:.1f} min"


def ms_text(ms):
    if ms is None:
        return ""
    return f"{ms} ms" if ms < 1000 else f"{ms / 1000:.1f} s"


def run_state(status, started):
    if status == "running" and parse(started) < dt.datetime.now().astimezone() - dt.timedelta(minutes=STUCK_MINUTES):
        return "stuck"
    return status


def badge(text, kind=None):
    return f'<span class="badge {esc(kind or text)}">{esc(text)}</span>'


def summary_badge(summary):
    s = summary or ""
    if "critical" in s and not s.startswith("0 critical"):
        return badge(s, "critical")
    if "warning" in s and not s.startswith("0 critical, 0 warning"):
        return badge(s, "warning")
    return badge(s or "—", "ok")


def pretty(text):
    """Pretty-print JSON when it is JSON; cut very long text."""
    if text is None:
        return ""
    try:
        text = json.dumps(json.loads(text), indent=2, ensure_ascii=False)
    except (ValueError, TypeError):
        pass
    if len(text) > MAX_SHOWN:
        text = text[:MAX_SHOWN] + f"\n… ({len(text) - MAX_SHOWN:,} more characters)"
    return text


def icon(name, cls=""):
    return (f'<svg class="i {cls}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" '
            f'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{ICONS[name]}</svg>')


# Layout choices, kept per browser in cookies: where the tabs are, and how the Summary shows the machines. The first
# value is the default; anything else a cookie says is ignored.
CHOICES = {"dash_nav": ("left", "top", "right"), "dash_machines": ("cards", "list")}


_request = threading.local()   # each request has its own thread


def read_choices(cookie_header):
    sent = dict(p.strip().split("=", 1) for p in (cookie_header or "").split(";") if "=" in p)
    _request.choices = {k: sent[k] if sent.get(k) in allowed else allowed[0] for k, allowed in CHOICES.items()}


def set_viewer(user, owner=True, sign_in=""):
    """Who opened this page (dashboard.py): {"login", "name", "via"?} or None; whether they may press buttons (and
    see sign-in-only shortcuts); and, to offer the password sign-in, this page's path (to come back to)."""
    _request.viewer, _request.owner, _request.sign_in = user, owner, sign_in


def viewer():
    return getattr(_request, "viewer", None)


def is_owner():
    return getattr(_request, "owner", True)


def who_html():
    """The header's corner: who is signed in, a Sign out button after the password, or a Sign in link."""
    v = viewer()
    if v and v.get("via") == "password":
        return ("<form class='who' method='post' action='/logout'><span class='muted'>"
                f"{icon('lock')}Signed in</span>"
                "<button class='linkbtn' type='submit'>Sign out</button></form>")
    if v:
        return (f"<span class='who muted' title='Signed in through Tailscale as {esc(v['login'])}'>"
                f"{icon('user')}{esc(v['name'] or v['login'])}</span>")
    back = getattr(_request, "sign_in", "")
    if back:
        nxt = "" if back in ("/", "/login") else "?next=" + quote(back)
        return f"<a class='who' href='/login{esc(nxt)}'>{icon('lock')}Sign in</a>"
    return ""


def read_look(config_path):
    """config.json "dashboard": its name and the tabs it hides (the Settings tab, Look page, sets them)."""
    try:
        d = json.loads(Path(config_path).read_text()).get("dashboard") or {}
    except (OSError, ValueError, AttributeError):
        d = {}
    name = d.get("name") if isinstance(d.get("name"), str) and d.get("name").strip() else "Agent dashboard"
    hide = d.get("hide_tabs") if isinstance(d.get("hide_tabs"), list) else []
    _request.look = {"name": name.strip()[:40], "hide": {t for t in hide if t not in ("summary", "settings")}}


def look():
    return getattr(_request, "look", {"name": "Agent dashboard", "hide": set()})


def choice(name):
    return getattr(_request, "choices", {}).get(name, CHOICES[name][0])


def switch(name, attr, label, options, cls=""):
    """A row of icon buttons for one choice; app.js applies it and saves the cookie. options: (value, icon, hint)."""
    now = choice(name)
    return (f'<div class="seg {cls}" role="group" aria-label="{esc(label)}">' + "".join(
        f'<button type="button" {attr}="{v}" title="{esc(hint)}" aria-label="{esc(hint)}" '
        f'aria-pressed="{"true" if v == now else "false"}">{icon(i)}</button>' for v, i, hint in options) + "</div>")


def page(title, body, active=None):
    links = [("summary", "/", "circle-check", "Summary"),
             ("board", "/board", "square-kanban", "Board"), ("details", "/details", "layout-dashboard", "Details"),
             ("backups", "/backups", "archive", "Backups"), ("disks", "/disks", "hard-drive", "Disks"),
             ("models", "/models", "cpu", "Models"), ("room", "/room", "bot", "Room"),
             ("history", "/history", "history", "History"), ("shortcuts", "/shortcuts", "link", "Shortcuts"),
             ("settings", "/settings", "sliders-horizontal", "Settings")]
    lk = look()
    nav = "".join(f'<a href="{u}" class="{"on" if k == active else ""}">{icon(i)}{t}</a>' for k, u, i, t in links
                  if k not in lk["hide"] or k == active)
    return ("<!doctype html><html lang='en' data-nav='" + choice("dash_nav") + "'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width, initial-scale=1'>"
            f"<title>{esc(title)}</title><style>{CSS}</style></head><body>"
            f"<header><div class='bar'><span class='brand'>{icon('activity')}{esc(lk['name'])}</span><nav>{nav}</nav>"
            f"<span id='live' class='muted'>{esc(dt.datetime.now().strftime('%a %-I:%M %p'))}</span>"
            + who_html()
            + switch("dash_nav", "data-nav-to", "Where the tabs are",
                     [("left", "panel-left", "Tabs on the left"), ("top", "panel-top", "Tabs on top"),
                      ("right", "panel-right", "Tabs on the right")], "navpos") +
            f"</div></header><main>{body}</main><script src='/static/app.js'></script></body></html>")


def page_head(title, lead, actions="", attrs=""):
    """The same title and one-line description at the top of every tab."""
    return (f'<div class="ph"{attrs}><div><h1>{esc(title)}</h1><p>{lead}</p></div><span class="grow"></span>{actions}</div>')


def clock_text(ts):
    t = parse(ts)
    return t.astimezone().strftime("%a %b %-d, %-I:%M %p") if t else ""
