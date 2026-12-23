"""The Backups tab: every backup the machines report, in the style of Backrest (https://github.com/garethgeorge/backrest)
without running it: a list of backups with their recent runs on the left, the chosen one on the right (overview,
data added per run, and its activity). Everything comes from the backup logs the daily check already collects
(facts.py backup_logs: each log's last runs); nothing here reads a backup store. Picking a backup is a plain link."""
import datetime as dt
import re
from urllib.parse import quote

from dash_base import badge, esc, icon, page, page_head
from dash_live import backup_rows
from dash_pages import next_weekly, recent_checks, start_page, steps_of, until_text

SIZE = re.compile(r"([\d.]+)\s?([KMGT]?B) new")
TOOK = re.compile(r"\((\d+(?:\.\d+)?)\s?(s|min|h)\)")
UNIT = {"B": 1, "KB": 1e3, "MB": 1e6, "GB": 1e9, "TB": 1e12}


def size_bytes(text):
    m = SIZE.search(text or "")
    return float(m.group(1)) * UNIT[m.group(2)] if m else None


def human(n):
    if n is None:
        return "—"
    for unit, size in (("TB", 1e12), ("GB", 1e9), ("MB", 1e6), ("KB", 1e3)):
        if n >= size:
            return f"{n / size:.1f} {unit}"
    return f"{n:.0f} B"


def took(text):
    m = TOOK.search(text or "")
    if not m:
        return None
    v, u = float(m.group(1)), m.group(2)
    return "under a minute" if u == "min" and v == 0 else f"{v:g} {u}"


def collect(con, cfg):
    """[{machine, name, state, text, ago, schedule, dest, runs: [{date, time, failed, text, size}]}] from the last check."""
    runs = recent_checks(con)
    collected = steps_of(con, runs[-1:], "collect")
    schedules = cfg.get("backup_schedules", {})
    out = []
    for m in cfg.get("machines", []):
        ok, f, _ = next(iter(collected.get(m["name"], {}).values()), (0, None, None))
        f = f if ok and isinstance(f, dict) else None
        raw = {b.get("name"): b for b in (f or {}).get("backups") or [] if isinstance(b, dict)}
        for row in backup_rows(m["name"], f):
            b = raw.get(row["name"], {})
            hist = [r for r in b.get("history") or [] if isinstance(r, dict) and not r.get("setup")]
            out.append({**row, "schedule": schedules.get(row["name"]), "dest": b.get("dest"),
                        "runs": [{**r, "size": size_bytes(r.get("text"))} for r in hist]})
    return out


def key(b):
    return f'{b["machine"]}|{b["name"]}'


def dots(b, n=6):
    runs = b["runs"][-n:]
    return "".join(f'<i class="bk-bd {"failed" if r.get("failed") else "ok"}" title="{esc(r.get("date", ""))}"></i>'
                   for r in runs) + "".join('<i class="bk-bd none"></i>' for _ in range(n - len(runs)))


def side_list(backups, chosen):
    groups = {}
    for b in backups:
        groups.setdefault(b["machine"], []).append(b)
    html = []
    for machine, items in groups.items():
        html.append(f'<div class="bk-bl-group">{icon("server")}{esc(machine)}</div>')
        for b in items:
            on = " on" if key(b) == chosen else ""
            html.append(f'<a class="bk-bl-item{on}" href="/backups?b={quote(key(b))}"><span class="bk-sdot {esc(b["state"])}"></span>'
                        f'<span class="bk-bl-name">{esc(b["name"])}<span class="muted small">{esc(b["ago"] or b["text"])}</span></span>'
                        f'<span class="bk-bl-dots">{dots(b)}</span></a>')
    return '<nav class="bk-bl">' + "".join(html) + "</nav>"


def bars(runs):
    """Data added per run: one bar per run (failed runs in red), the size over it."""
    pts = [(r, r["size"]) for r in runs[-8:]]
    if not any(s for _, s in pts):
        return '<p class="muted small">The log doesn\'t say how much each run added.</p>'
    hi = max(s or 0 for _, s in pts) or 1
    cols = []
    for r, s in pts:
        h = max(3, (s or 0) / hi * 100)
        day = dt.date.fromisoformat(r["date"]).strftime("%b %-d") if r.get("date") else ""
        cols.append(f'<div class="bk-bcol" title="{esc(day)}: {esc(human(s))} new"><span class="bk-bval">{esc(human(s))}</span>'
                    f'<span class="bk-bbar{" failed" if r.get("failed") else ""}" style="height:{h:.0f}%"></span>'
                    f'<span class="bk-bday">{esc(day)}</span></div>')
    return '<div class="bk-bchart">' + "".join(cols) + "</div>"


def activity(runs):
    """Newest first, grouped by day, like Backrest's operation list."""
    if not runs:
        return '<p class="muted">No runs yet: the first one is still ahead.</p>'
    rows = []
    for r in reversed(runs):
        day = dt.date.fromisoformat(r["date"]).strftime("%A %b %-d") if r.get("date") else "?"
        bad = r.get("failed")
        extra = " · ".join(x for x in (f'{human(r["size"])} new' if r.get("size") else "", took(r.get("text"))) if x)
        rows.append(f'<div class="bk-op{" failed" if bad else ""}">{icon("circle-x" if bad else "circle-check")}'
                    f'<div class="bk-op-main"><div><b>{"Failed" if bad else "Backup"}</b> <span class="muted small">{esc(day)}, '
                    f'{esc(r.get("time", ""))}</span>{f" <span class=small>{esc(extra)}</span>" if extra else ""}</div>'
                    f'<div class="muted small bk-op-text">{esc(r.get("text", ""))}</div></div></div>')
    return '<div class="bk-ops">' + "".join(rows) + "</div>"


def detail(b, now):
    runs = b["runs"]
    last = runs[-1] if runs else {}
    nxt = next_weekly(b["schedule"], now) if b.get("schedule") else None
    sub = " · ".join(x for x in (f'from {b["machine"]}', b.get("schedule") and f'{b["schedule"]}',
                                 b.get("dest") and f'→ {b["dest"]}') if x)
    total = sum(r["size"] or 0 for r in runs)
    tiles = [("Last run", esc(b["ago"] or "—"), esc(last.get("date", "")) and f'{esc(last.get("date"))}, {esc(last.get("time", ""))}'),
             ("Added last run", esc(human(last.get("size"))), esc(took(last.get("text")) or "")),
             ("Next run", esc(until_text(nxt, now)) if nxt else "—", esc(nxt.strftime("%a %b %-d, %H:%M")) if nxt else "no schedule set"),
             ("Recent runs", f'{sum(1 for r in runs if not r.get("failed"))} of {len(runs)} ok',
              f"{esc(human(total))} added in all" if total else "")]
    tiles_html = "".join(f'<div class="card bk-bt"><div class="muted small">{t}</div><div class="bk-bt-v">{v}</div>'
                         f'<div class="muted small">{s}</div></div>' for t, v, s in tiles)
    return (f'<div class="bk-bd-head"><div><div class="bk-title">{esc(b["name"])} {badge(b["text"], b["state"])}</div>'
            f'<div class="muted small">{esc(sub)}</div></div></div>'
            f'<div class="bk-bts">{tiles_html}</div>'
            f'<div class="card"><div class="sub">Data added per run</div>{bars(runs)}</div>'
            f'<div class="card"><div class="sub">Activity</div>{activity(runs)}</div>')


def overview(backups, now):
    bad = [b for b in backups if b.get("bad")]
    nxts = [(next_weekly(b["schedule"], now), b["name"]) for b in backups if b.get("schedule")]
    nxts = [x for x in nxts if x[0]]
    nxt = min(nxts) if nxts else None
    restore = next((b for b in backups if b["name"].lower().startswith("restore test")), None)
    cells = [("Backups", f'{len(backups) - len(bad)} of {len(backups)} ok', "failed or late: " + ", ".join(b["name"] for b in bad) if bad else "nothing failed or late", "bad" if bad else "ok"),
             ("Next backup", until_text(nxt[0], now) if nxt else "—", f'{nxt[1]}, {nxt[0]:%a %H:%M}' if nxt else "", ""),
             ("Restore test", restore["text"] if restore else "—", restore["ago"] if restore else "not set up", restore and restore["state"] or "")]
    return '<div class="bk-bts top">' + "".join(
        f'<div class="card bk-bt {cls}"><div class="muted small">{esc(t)}</div><div class="bk-bt-v">{esc(v)}</div>'
        f'<div class="muted small">{esc(s)}</div></div>' for t, v, s, cls in cells) + "</div>"


def backups_page(config_path, chosen=""):
    con, cfg, _status, empty = start_page(config_path, "backups")
    if empty:
        return empty
    backups = collect(con, cfg)
    now = dt.datetime.now()
    head = page_head("Backups", "Every backup, its recent runs, and when the next one is due. From the daily check.")
    if not backups:
        return page("Backups", head + '<p class="muted">No machine reports a backup log yet.</p>', "backups")
    pick = next((b for b in backups if key(b) == chosen), None) or next((b for b in backups if b.get("bad")), backups[0])
    body = (head + overview(backups, now)
            + f'<div class="bk-bwrap">{side_list(backups, key(pick))}<div class="bk-bdetail">{detail(pick, now)}</div></div>')
    return page("Backups", body, "backups")
