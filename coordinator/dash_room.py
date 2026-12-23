"""The Room page: a list of conversations, the chosen one, and who is around. What happened comes from room.py's
timeline; this file only arranges it. One conversation per worker task (the instruction, the answer, the verdict, and
messages that name the task), plus all of it together, the messages alone, and the long jobs. The layout follows
kube-coder's chat (MIT, github.com/imran31415/kube-coder)."""

import datetime as dt
import re

from dash_assets import ROOM_CSS
from dash_base import ago, badge, db, esc, icon, page, parse
from dash_board import current_cards, LOST_MINUTES, minutes_since, pulse
from dash_live import recent_machines, room_con, room_mod, room_workers
from dash_pages import RESULT_STATE


DAYS = 7


ANSWER_MINUTES = 5    # room.ask_model gives a model this long


VIEWS = {"all": "Everything", "messages": "Messages", "jobs": "Long jobs"}


# ---------- text ----------

FENCE = re.compile(r"```[\w+-]*\n?(.*?)(?:```|\Z)", re.S)


INLINE = re.compile(r"`(?P<code>[^`\n]+)`|\*\*(?P<bold>[^*\n]+)\*\*|(?P<url>https?://[^\s<>\"'`)\]]+[^\s<>\"'`)\].,;:!?])"
                    r"|(?<![\w@.])(?P<at>@[A-Za-z][\w-]*)")


def inline(text):
    out, at = [], 0
    for m in INLINE.finditer(text):
        out.append(esc(text[at:m.start()]))
        kind, value = m.lastgroup, esc(m[m.lastgroup])
        out.append({"code": f"<code>{value}</code>", "bold": f"<b>{value}</b>", "at": f'<span class="at">{value}</span>',
                    "url": f'<a href="{value}" target="_blank" rel="noopener noreferrer">{value}</a>'}[kind])
        at = m.end()
    return "".join(out) + esc(text[at:])


def rich(text):
    """A little Markdown (code, bold, lists, plain links). Every piece is escaped: models write here too."""
    html, at = [], 0
    for m in [*FENCE.finditer(text), None]:
        items = []
        for line in text[at:m.start() if m else len(text)].strip("\n").split("\n"):
            if re.match(r"\s*[-*] ", line):
                items.append(f"<li>{inline(re.sub(r'^\s*[-*] ', '', line))}</li>")
                continue
            if items:
                html.append(f"<ul>{''.join(items)}</ul>")
                items = []
            if line.strip():
                html.append(f"<p>{inline(line)}</p>")
        if items:
            html.append(f"<ul>{''.join(items)}</ul>")
        if m:
            html.append(f"<pre>{esc(m[1].rstrip())}</pre>")
            at = m.end()
    return "".join(html)


# ---------- conversations ----------

def task_threads(items):
    """{run id: the task's events and its state}, in the order they were last touched."""
    tasks = {}
    for item in items:
        at, author, kind, text, x = item
        if kind not in ("task", "reply", "verdict"):
            continue
        t = tasks.setdefault(x["run"], {"run": x["run"], "events": [], "reply": None, "verdict": None})
        t["events"].append(item)
        t["at"] = at
        if kind == "task":
            t.update(n=x.get("n"), title=x.get("title"), worker=x.get("to"), model=x.get("model"), started=at)
        else:
            t[kind] = item
    for t in tasks.values():
        t.setdefault("started", t["at"])
        if t["verdict"]:
            t["state"] = "accepted" if t["verdict"][4].get("ok") else "sent back"
        elif t["reply"] and t["reply"][4].get("question"):
            t["state"] = "answered" if t["reply"][4].get("answered") else "asks you"
        elif t["reply"]:
            t["state"] = "to review" if t["reply"][4].get("diff") else "no change"
        else:
            lost = (minutes_since(t["started"], dt.datetime.now().astimezone()) or 0) >= LOST_MINUTES
            t["state"] = "stopped" if lost else "running"
    return dict(sorted(tasks.items(), key=lambda kv: parse(kv[1]["at"])))


def names_task(text, n):
    return n is not None and re.search(rf"\btask {n}\b", text, re.I) is not None


def pick(view, items, tasks):
    """The chosen conversation's items; in "Everything" a task is one ("block") item at its last event."""
    if view == "messages":
        return [i for i in items if i[2] in ("message", "error")]
    if view == "jobs":
        return [i for i in items if i[2] == "lab"]
    if view in VIEWS:
        out = [i for i in items if i[2] not in ("task", "reply", "verdict")]
        out += [(t["at"], t["worker"], "block", "", t) for t in tasks.values()]
        return sorted(out, key=lambda i: parse(i[0]))
    t = tasks[int(view)]
    about = [i for i in items if i[2] in ("message", "error") and names_task(i[3], t.get("n"))]
    return sorted(t["events"] + about, key=lambda i: parse(i[0]))


def waiting_for(items, workers):
    """Who still owes an answer: someone who was just asked, or Claude, who also reads the room in the next session.
    workers: the names that can answer."""
    owed, now = {}, dt.datetime.now().astimezone()
    for at, author, kind, text, _ in items:
        if kind not in ("message", "error"):
            continue
        owed.pop(room_mod().ALIASES.get(author, author), None)
        if author == "you":
            for name in (m.lower() for m in re.findall(r"@([A-Za-z][\w-]*)", text)):
                name = room_mod().ALIASES.get(name, name)
                if room_mod().is_claude(name) or name in workers and minutes_since(at, now) < ANSWER_MINUTES:
                    owed[name] = at
    return owed


# ---------- pieces ----------

STATE_KIND = {"accepted": "ok", "sent back": "warning", "to review": "info", "no change": "info", "running": "running",
              "asks you": "warning", "answered": "ok", "stopped": "warning"}


def role_of(author, kind=""):
    return "error" if kind == "error" else "claude" if room_mod().is_claude(author) else "you" if author == "you" else "machine"


def avatar(author, kind=""):
    a = author or "?"
    short = "C" + a[7:8] if a.startswith("claude-") else a[:2]   # CJ, CI: the two Claudes
    return f'<span class="av {role_of(author, kind)}">{esc(short.upper())}</span>'


def clock(at):
    return parse(at).astimezone().strftime("%-I:%M %p")


def fold(key, title, body, state=None):
    """A folding card, like a tool call in an agent's chat. key: so a refresh can keep it open."""
    mark = {"ok": icon("circle-check", "okc"), "failed": icon("circle-x", "hot")}.get(state, "")
    return (f'<details class="fold" data-key="{esc(key)}"><summary>{mark}{esc(title)}</summary>'
            f"<pre>{esc(body)}</pre></details>")


def reply_folds(reply):
    x = reply[4]
    out = fold(f'd{x["run"]}', "The code it wrote", x["diff"][:12000]) if x.get("diff") else ""
    if x.get("check"):
        ok, tail = x["check"]
        out += fold(f'c{x["run"]}', "Check passed" if ok else "Check failed", tail[-3000:], "ok" if ok else "failed")
    return out


def message(author, at, body, via="", kind=""):
    role = role_of(author, kind)
    if role == "you":
        return f'<div class="msg you"><div class="bubble">{body}</div><span class="muted when">{esc(clock(at))}</span></div>'
    return (f'<div class="msg {role}">{avatar(author, kind)}<div class="in"><div class="who"><b>{esc(author)}</b>'
            f'<span class="muted">{esc(via)}</span><span class="muted when">{esc(clock(at))}</span></div>{body}</div></div>')


def room_item(item):
    at, author, kind, text, x = item
    if kind == "lab":
        return f'<div class="lab">{esc(author)} · {esc(text)} · {esc(clock(at))}</div>'
    if kind == "task":
        files = f'<p class="muted small">files: {esc(x["files"])}</p>' if x.get("files") else ""
        return message(author, at, rich(text) + files, f'→ @{x.get("to")} · task {x.get("n")}')
    if kind == "reply":
        said = rich(x["question"]) if x.get("question") else f"<p>{esc(text)}</p>"
        return message(author, at, f"{said}{reply_folds(item)}",
                       " · ".join(str(v) for v in (f'via {x["model"]}' if x.get("model") else "", x.get("speed")) if v))
    if kind == "verdict":
        return message(author, at, f'<p>{badge("accepted" if x.get("ok") else "sent back", "ok" if x.get("ok") else "warning")} '
                                   f'{inline(re.sub(r"^(Accepted|Sent back):? ?", "", text))}</p>', f'task {x.get("n")}')
    if kind == "block":
        return task_block(x)
    return message(author, at, rich(text), f'via {x["ref"]}' if x.get("ref") else "", kind)


def task_block(t):
    """A whole task as one message from its worker."""
    ask = next((e[3] for e in t["events"] if e[2] == "task"), "")
    reply, verdict = t["reply"], t["verdict"]
    result = reply[3].split(" · ", 1) if reply else []
    body = (f'<p><a class="tlink" href="/room?t={t["run"]}">{esc(t.get("title") or "task")}</a></p><div class="bchips">'
            + badge(t["state"], STATE_KIND[t["state"]])
            + (badge(result[0], RESULT_STATE.get(result[0], "info")) if result else "")
            + (f'<span class="muted small">{esc(result[1])}</span>' if len(result) > 1 else "") + "</div>"
            + (rich(reply[4]["question"]) if reply and reply[4].get("question") else "")
            + fold(f'i{t["run"]}', "What it was asked", ask) + (reply_folds(reply) if reply else ""))
    note = re.sub(r"^(Accepted|Sent back):? ?", "", verdict[3]) if verdict else ""
    if note:
        body += f'<p class="note">{avatar(room_mod().CAPTAIN)}<span>{inline(note)}</span></p>'
    return message(t["worker"], t["at"], body, f'task {t.get("n")}' + (f' · via {t["model"]}' if t.get("model") else ""))


def feed_html(view, items, tasks, owed, there=()):
    out, day = [], None
    for i in pick(view, items, tasks):
        d = parse(i[0]).astimezone().date()
        if d != day:
            day = d
            out.append(f'<div class="day"><span>{d.strftime("%A, %b %-d")}</span></div>')
        out.append(room_item(i))
    if view in ("all", "messages"):
        for name in owed:
            soon = not room_mod().is_claude(name) or name in there and minutes_since(owed[name], dt.datetime.now().astimezone()) < ANSWER_MINUTES
            text = "is answering…" if soon else "reads this in the next session" if name in there or name in room_mod().CLAUDES[1:] \
                else "answers when the laptop is back"
            out.append(f'<div class="owed muted small">{avatar(name)}{esc(name)} {text}</div>')
    return "".join(out) or '<p class="muted empty">Nothing here in the last 7 days.</p>'


def threads_html(view, items, tasks):
    def row(key, title, sub, dot=""):
        on = ' class="on" aria-current="page"' if str(key) == view else ""
        return (f'<a href="/room?t={key}"{on}><i class="tdot {dot}"></i><span class="tt">{esc(title)}</span>'
                f'<span class="muted ts">{esc(sub)}</span></a>')
    count = lambda *kinds: sum(i[2] in kinds for i in items)
    out = [row("all", VIEWS["all"], f"last {DAYS} days"), row("messages", VIEWS["messages"], f'{count("message", "error")}'),
           row("jobs", VIEWS["jobs"], f'{count("lab")} starts and ends')]
    newest = list(tasks.values())[::-1]
    is_open = lambda t: t["state"] in ("asks you", "running", "to review")
    for label, mine in (("Open", sorted(filter(is_open, newest), key=lambda t: t["state"] != "asks you")),
                        ("Finished", [t for t in newest if not is_open(t)])):
        if mine:
            out.append(f'<h3>{label} tasks <span class="muted">{len(mine)}</span></h3>')
            out += [row(t["run"], t.get("title") or "task", f'{t["worker"]} · {t["state"]} · {ago(t["at"])}',
                        STATE_KIND[t["state"]]) for t in mine]
    return "".join(out)


def info_html(config_path, workers, remote, tasks, view):
    out = []
    if view not in VIEWS:
        t = tasks[int(view)]
        out.append(f'<h3>This task</h3><dl><dt>Worker</dt><dd>{esc(t["worker"])}</dd><dt>Model</dt><dd>{esc(t.get("model") or "—")}</dd>'
                   f'<dt>State</dt><dd>{badge(t["state"], STATE_KIND[t["state"]])}</dd></dl>'
                   f'<p><a class="tlink small" href="/run/{t["run"]}">Every step it took →</a></p>')
    out.append(f'<h3>Now</h3><a class="now" href="/board">{pulse(current_cards(config_path, False))}</a>')
    up = {m["name"].lower(): "on" if m.get("up") else "off" if m.get("off") else "down"
          for m in (recent_machines(config_path, False) or {}).get("machines") or []}
    people = [(n, w["model"], up.get(n, "")) for n, w in workers.items()]
    people += [(n, model or "its machine is off", "away" if not on else "here" if model else "off") for n, (model, on) in remote.items() if n not in workers]
    if room_mod().CAPTAIN not in remote:
        people.append((room_mod().CAPTAIN, room_mod().ABOUT.get(room_mod().CAPTAIN, "reads the room each session"), ""))
    for other in room_mod().CLAUDES[1:]:
        people.append((other, room_mod().ABOUT.get(other, "reads the room each session"), ""))
    people.sort(key=lambda x: (not room_mod().is_claude(x[0]), x[0]))
    out.append("<h3>In the room</h3>" + "".join(
        f'<div class="person">{avatar(n)}<div><b>{esc(n)}</b><div class="muted small">{esc(sub)}</div></div>'
        + (badge(s, {"on": "up", "here": "up", "off": "info", "away": "info", "down": "down"}[s]) if s else "") + "</div>" for n, sub, s in people))
    if any(s == "away" for _, _, s in people):
        out.append('<p class="muted small">Away: the laptop is off or asleep. They answer when it is back.</p>')
    return "".join(out)


def room_parts(config_path, view):
    """(view, title, {part: html}); a conversation that isn't there any more falls back to everything."""
    con = db()
    try:
        items = room_mod().timeline(con, room_con(), DAYS)
    finally:
        con.close()
    tasks, workers = task_threads(items), room_workers(config_path)
    if view not in VIEWS and not (view.isdigit() and int(view) in tasks):
        view = "all"
    remote = room_mod().here(room_con())
    there = [n for n, (_, on) in remote.items() if on]
    owed = waiting_for(items, [*workers, *there])
    t = None if view in VIEWS else tasks[int(view)]
    parts = {"threads": threads_html(view, items, tasks), "feed": feed_html(view, items, tasks, owed, there),
             "info": info_html(config_path, workers, remote, tasks, view)}
    return view, t, list(dict.fromkeys([*room_mod().CLAUDES, *workers, *remote])), parts


def room_feed(config_path, view="all"):
    return "".join(f'<div data-part="{k}">{v}</div>' for k, v in room_parts(config_path, view)[3].items())


def room_page(config_path, view="all"):
    view, t, names, parts = room_parts(config_path, view)
    title = VIEWS[view] if t is None else t.get("title") or "task"
    about = f'Task {t["n"]}: ' if t and t.get("n") is not None else ""
    asks = "".join(f'<button type="button" data-at="@{esc(n)} ">@{esc(n)}</button>' for n in names)
    hint = "Message the room…" if not t else f"Answer {t['worker']}…" if t["state"] == "asks you" else "Message about this task…"
    form = "" if view == "jobs" else (
        f'<form id="room-form" data-about="{esc(about)}"><textarea id="room-text" rows="1" maxlength="3900" '
        f'placeholder="{esc(hint)}" aria-label="Message"></textarea>'
        f'<div class="tools"><div class="names">{asks}</div><span class="muted small hint"><kbd>Enter</kbd> send · <kbd>Shift</kbd>+<kbd>Enter</kbd> '
        'new line</span><button type="submit">Send</button></div></form>')
    body = (f'<style>{ROOM_CSS}</style><div class="room" data-view="{view}">'
            '<aside class="threads" aria-label="Conversations"><input type="search" id="thread-find" '
            f'placeholder="Find a conversation…" aria-label="Find a conversation"><div data-part="threads">{parts["threads"]}</div></aside>'
            '<section class="chat"><div class="chead"><button type="button" id="threads-open" '
            f'aria-label="Show conversations" aria-expanded="false">{icon("list")}</button><b>{esc(title)}</b></div>'
            f'<div id="room-scroll" tabindex="0"><div data-part="feed" id="room-feed">{parts["feed"]}</div></div>'
            f'<button type="button" id="room-latest" hidden>↓ Latest</button>{form}</section>'
            f'<aside class="about" data-part="info" aria-label="About">{parts["info"]}</aside></div>')
    return page("Room · agent dashboard", body, "room")
