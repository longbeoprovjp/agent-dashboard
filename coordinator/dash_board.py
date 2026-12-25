"""The Board: everything the lab is doing as cards in four columns (waiting on you, running, waiting for review,
done), plus the one-line count the Summary shows. Read-only: it only arranges what agent.db, room.db and the live
caches already hold. The layout follows kube-coder's Mission Control (MIT, github.com/imran31415/kube-coder)."""

import datetime as dt
import json
import re
from pathlib import Path

import dash_usage
from dash_base import badge, db, esc, icon, page, page_head, parse
try:
    import lab_cards   # a lab's own extra Board cards, if it has any (coordinator/lab_cards.py)
except ImportError:
    lab_cards = None
from dash_live import recent_machines, recent_updates, room_con, room_mod
from dash_pages import meter, overall_status, RESULT_STATE, worker_tasks


COLUMNS = [("waiting", "Waiting on you"), ("running", "Running"), ("review", "Waiting for review"), ("done", "Done")]


KINDS = [("all", "Everything"), ("problem", "Problems"), ("update", "Updates"), ("task", "Worker tasks"),
         ("job", "Long jobs")]


DONE_HOURS = 48      # how long finished work stays on the board


DONE_SHOWN = 10      # the rest is on the Models and History pages


LOST_MINUTES = 60    # a worker task still "running" after this: worker.py was stopped (a reply may take 15 minutes)


JOB_END = re.compile(r"^(?P<name>.+?) (?P<end>finished|failed|stopped)\b(?P<rest>.*)$", re.S)


def minutes_since(ts, now):
    t = parse(ts)
    return max(0, (now - t).total_seconds() / 60) if t else None


def short_age(minutes):
    if minutes is None:
        return ""
    if minutes < 1:
        return "now"
    if minutes < 60:
        return f"{minutes:.0f}m"
    return f"{minutes / 60:.0f}h" if minutes < 2880 else f"{minutes / 1440:.0f}d"


def card(col, kind, who, title, text="", at=None, chips=(), href="", pct=None):
    """chips: (text, badge state) pairs; at: since when it waits or runs, or when it ended."""
    return {"col": col, "kind": kind, "who": who or "lab", "title": title, "text": text or "", "at": at,
            "chips": list(chips), "href": href, "pct": pct}


def task_card(rid, started, rec, now):
    worker, result, verdict = rec.get("worker"), rec.get("result") or "?", rec.get("verdict")
    title, href, files = rec.get("title") or "task", f"/run/{rid}", ", ".join(rec.get("files") or [])
    if result == "running":
        if (minutes_since(started, now) or 0) < LOST_MINUTES:
            return card("running", "task", worker, title, files, started, href=href)
        return card("done", "task", worker, title, "worker.py stopped before the answer came", started,
                    [("stopped", "warning")], href)
    if result == "question" and not verdict:
        return card("waiting", "task", worker, f"{worker} asks: {title}", rec.get("question"), started, [("question", "warning")],
                    f"/room?t={rid}")
    chips = [(result, RESULT_STATE.get(result, "info"))]
    ds = rec.get("diff_stat") or {}
    if ds:
        chips.append((f'+{ds.get("added", 0)} −{ds.get("removed", 0)}', "info"))
    if not verdict and ds and result != "no change":
        return card("review", "task", worker, title, "Claude reads the diff, then applies it or sends it back", started,
                    chips, href)
    if verdict:
        chips.insert(0, ("accepted", "ok") if verdict == "accepted" else ("answered", "ok") if verdict == "answered"
                     else ("sent back", "warning"))
    return card("done", "task", worker, title, rec.get("verdict_note"), rec.get("verdict_at") or started, chips, href)


def job_card(machine, j):
    done, total = j.get("done"), j.get("total")
    counted = isinstance(done, (int, float)) and isinstance(total, (int, float)) and total
    text = " · ".join(x for x in (f"{done:,} of {total:,} {j.get('unit') or ''}".strip() if counted else "",
                                  j.get("detail") or "") if x)
    return card("running", "job", machine, j.get("name") or j.get("id") or "job", text, j.get("started"),
                href="/models", pct=round(done / total * 100) if counted else None)


def board_prefs(config_path):
    """config.json "board": which columns show and how long finished work stays (Settings, Board page)."""
    try:
        b = json.loads(Path(config_path).read_text()).get("board") or {}
    except (OSError, ValueError, AttributeError):
        b = {}
    keys = [k for k, _ in COLUMNS]
    cols = [c for c in b.get("columns") or keys if c in keys] or keys
    hours = b.get("done_hours")
    hours = hours if isinstance(hours, int) and not isinstance(hours, bool) and 1 <= hours <= 720 else DONE_HOURS
    return cols, hours


def board_cards(con, machines, updates, lab_messages, now=None, done_hours=DONE_HOURS):
    """Every card, in column order of urgency. machines/updates: the live caches (None while still being read)."""
    now = now or dt.datetime.now().astimezone()
    cards = []
    for sev, machine, what, detail, _, first in overall_status(con)["problems"]:
        if sev in ("critical", "warning"):
            cards.append(card("waiting", "problem", machine, what, detail, first, [(sev, sev)], "/"))
    for m in (updates or {}).get("machines") or []:
        if m["state"] == "running":
            cards.append(card("running", "update", m["name"], "Installing updates", m["text"], href="/"))
        elif "waiting" in m["text"] or "restart needed" in m["text"]:
            cards.append(card("waiting", "update", m["name"], m["text"], "Update now and Restart are on the Summary",
                              chips=[("update", m["state"])], href="/"))
    for t in (machines or {}).get("machines") or []:
        cards += [job_card(t["name"], j) for j in t.get("lab_jobs") or [] if j.get("state") == "running"]
    cards += [task_card(rid, started, rec, now) for rid, started, _, rec in worker_tasks(con)]
    cards += dash_usage.board_cards(card)
    if lab_cards:
        cards += lab_cards.cards(lab_messages, card)
    for m in lab_messages:   # the Room keeps a job's end after its machine is switched off again
        end = JOB_END.match(m["text"]) if m["kind"] == "lab" else None
        if end:
            state = {"finished": "ok", "failed": "failed", "stopped": "warning"}[end["end"]]
            cards.append(card("done", "job", m["author"], end["name"], end["rest"].strip(" :"), m["at"],
                              [(end["end"], state)], "/room"))
    keep = [c for c in cards if c["col"] != "done" or (minutes_since(c["at"], now) or 0) <= done_hours * 60]
    live = [c for c in keep if c["col"] != "done"]
    return live + sorted((c for c in keep if c["col"] == "done"), key=lambda c: parse(c["at"]), reverse=True)


def pulse(cards, now=None):
    now = now or dt.datetime.now().astimezone()
    n = lambda col: sum(c["col"] == col for c in cards)
    waits = [minutes_since(c["at"], now) for c in cards if c["col"] == "waiting" and c["at"]]
    today = sum(c["col"] == "done" and parse(c["at"]).astimezone().date() == now.date() for c in cards)
    bits = [f"<span><b>{n('running')}</b> running</span>",
            f'<span class="{"warmish" if n("waiting") else ""}"><b>{n("waiting")}</b> waiting on you</span>',
            f"<span><b>{n('review')}</b> to review</span>", f"<span><b>{today}</b> done today</span>"]
    if waits:
        bits.append(f'<span>oldest wait <b class="warmish">{short_age(max(waits))}</b></span>')
    return "".join(bits)


def card_html(c, now):
    age = short_age(minutes_since(c["at"], now))
    age = age and {"waiting": f"{age} waiting", "running": f"▶ {age}", "review": age,
                   "done": age if age == "now" else f"{age} ago"}[c["col"]]
    chips = "".join(badge(t, k) for t, k in c["chips"])
    bar = f'<div class="bpct">{meter("board", c["pct"])}</div>' if c["pct"] is not None else ""
    kind = {"problem": "problem", "update": "update", "task": "worker", "job": "job", "usage": "plan"}[c["kind"]]
    return (f'<a class="bcard {c["col"]}" href="{esc(c["href"])}" data-kind="{c["kind"]}"><div class="btop">'
            f'<span class="bkind">{kind}</span><span class="muted">{esc(c["who"])}</span>'
            f'<span class="bage">{esc(age)}</span></div><b>{esc(c["title"])}</b>'
            + (f'<div class="btext">{esc(c["text"][:220])}</div>' if c["text"] else "")
            + bar + (f'<div class="bchips">{chips}</div>' if chips else "") + "</a>")


def current_cards(config_path, wait):
    con = db()
    try:
        hours = board_prefs(config_path)[1]
        since = (dt.datetime.now().astimezone() - dt.timedelta(hours=hours)).isoformat(timespec="seconds")
        return board_cards(con, recent_machines(config_path, wait), recent_updates(config_path, wait),
                           room_mod().messages(room_con(), since), done_hours=hours)
    finally:
        con.close()


def board_feed(config_path, wait=True):
    """The counts and the columns. wait=False uses only what is already known (the page itself, so it opens at once);
    the page then asks for the feed, which may read the machines first."""
    now = dt.datetime.now().astimezone()
    cards = current_cards(config_path, wait)
    cols, shown_cols = [], board_prefs(config_path)[0]
    for key, label in COLUMNS:
        if key not in shown_cols:
            continue
        mine = [c for c in cards if c["col"] == key]
        shown = mine[:DONE_SHOWN] if key == "done" else mine
        more = (f'<a class="small bmore" href="/history">{len(mine) - len(shown)} more in History</a>'
                if len(mine) > len(shown) else "")
        cols.append(f'<section class="bcol" aria-label="{label}"><h3><i class="bdot {key}"></i>{label} '
                    f'<span class="muted">{len(mine)}</span></h3>' + "".join(card_html(c, now) for c in shown)
                    + f'<p class="muted small bempty"{" hidden" if shown else ""}>Nothing here</p>{more}</section>')
    return (f'<div class="pulse">{pulse(cards, now)}{dash_usage.pulse_bit()}</div><div class="board" style="--bcols:{len(cols)}">'
            f'{"".join(cols)}</div>')


def pulse_strip(config_path, wait=False):
    """The Summary's one-line version; links to the Board."""
    return (f'{icon("square-kanban")}{pulse(current_cards(config_path, wait))}'
            '<span class="pulse-go">Open the board →</span>')


def board_page(config_path):
    chips = "".join(f'<button type="button" data-kind-to="{k}" aria-pressed="{"true" if k == "all" else "false"}">'
                    f"{label}</button>" for k, label in KINDS)
    body = (page_head("Board", f"What the lab is doing, and what needs you · finished work stays "
                               f"{board_prefs(config_path)[1]} hours.")
            + f'<div class="btools"><div class="seg" role="group" aria-label="Show">{chips}</div>'
            '<input id="board-filter" type="search" placeholder="Filter by machine, worker or title…" '
            'aria-label="Filter cards"></div>'
            f'<div id="board-feed">{board_feed(config_path, wait=False)}</div>')
    return page("Board · agent dashboard", body, "board")
