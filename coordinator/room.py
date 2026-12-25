"""The Room: one timeline of how the lab's work is coordinated, and a place to talk to it.

What it shows, newest last:
- worker tasks from agent.db: the captain's instruction (word for word), the worker's code change, the sandboxed
  check, the captain's verdict and note;
- long jobs starting and ending (from the Running now files, noted as the dashboard sees them change);
- messages: the user's, the captain's (agent.py room say / worker.py room say), and local models' answers.

"@gpuserver ..." asks that machine's model and posts the answer. Claude and the other workers answer through the
laptop (workers/room_agent.py keeps "agent.py room serve" open while it is on); a message to one of them while the
laptop is off is answered when it is back. Messages live in data/room.db, the only file the dashboard writes besides
hidden-problems.json; agent.db stays read-only here.
"""
import datetime as dt
import json
import os
import re
import select
import sqlite3
import sys
import threading
import time
import urllib.request
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (id INTEGER PRIMARY KEY, at TEXT NOT NULL, author TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'message', text TEXT NOT NULL, ref TEXT);
CREATE TABLE IF NOT EXISTS lab_seen (key TEXT PRIMARY KEY, state TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS here (name TEXT PRIMARY KEY, model TEXT, seen REAL);
CREATE TABLE IF NOT EXISTS usage (source TEXT PRIMARY KEY, at REAL, data TEXT);
"""
MAX_TEXT = 4000
MENTION = re.compile(r"@([A-Za-z][\w-]*)")
def _room_names():
    """The Claudes in the room, from room_names.json next to this file: {"claudes": [captain, others...],
    "about": {name: one line for the "In the room" list}}. Without it: one Claude, called "claude"."""
    try:
        n = json.loads(Path(__file__).with_name("room_names.json").read_text())
    except (OSError, ValueError):
        n = {}
    claudes = tuple(c for c in (n.get("claudes") or []) if isinstance(c, str) and c) or ("claude",)
    about = n.get("about") if isinstance(n.get("about"), dict) else {}
    return claudes, about


CLAUDES, ABOUT = _room_names()
CAPTAIN = CLAUDES[0]   # captain of the workers; answers through workers/room_agent.py on its machine
ALIASES = {"claude": CAPTAIN}   # "@claude" still means the laptop's Claude


def is_claude(name):
    """One of the Claudes (also "claude", the name before there were two)."""
    return name == "claude" or str(name).startswith("claude-")
HERE_SECONDS = 40    # the laptop says who is there every 10 s
NAME = re.compile(r"[a-z][\w-]{0,39}", re.I)


def now():
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def connect(path):
    con = sqlite3.connect(path, timeout=10, check_same_thread=False)
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    return con


_lock = threading.Lock()   # one connection, shared with the threads that post models' answers


def post(con, author, text, kind="message", ref=None, at=None):
    text = (text or "").strip()[:MAX_TEXT]
    if not text:
        return None
    with _lock:
        rid = con.execute("INSERT INTO messages (at, author, kind, text, ref) VALUES (?, ?, ?, ?, ?)",
                          (at or now(), str(author)[:40], kind, text, ref)).lastrowid
        con.commit()
    return rid


def messages(con, since=None, limit=300):
    rows = con.execute("SELECT id, at, author, kind, text, ref FROM messages WHERE at >= ? ORDER BY id DESC LIMIT ?",
                       (since or "", limit)).fetchall()
    return [dict(zip(("id", "at", "author", "kind", "text", "ref"), r)) for r in reversed(rows)]


def here(con):
    """Who answers through the laptop: {name: (model, or None when its machine is off; True while the laptop is there)}."""
    return {n: (m, time.time() - seen < HERE_SECONDS) for n, m, seen in con.execute("SELECT name, model, seen FROM here")}


def serve(con, direct, after, stdin=None, stdout=None, tick=1.0, clock=time.time):
    """The laptop's end of the room, over SSH: JSON lines both ways until it hangs up. Out: {"direct": names the
    dashboard asks itself, "last": id}, then every message the user writes. In: {"here": {name: model}} (model null: its machine is off), {"usage": plan use} or an answer
    {"name", "text", "ref", "error"}. after: the last message id it has handled (-1: start with new ones)."""
    fd, stdout = (stdin or sys.stdin).fileno(), stdout or sys.stdout
    send = lambda d: print(json.dumps(d), file=stdout, flush=True)
    last = con.execute("SELECT COALESCE(MAX(id), 0) FROM messages").fetchone()[0]
    after = last if after < 0 else min(after, last)
    send({"direct": direct, "last": after})
    names, seen, rest = {}, 0.0, b""
    try:
        while True:
            got = b""
            if select.select([fd], [], [], tick)[0]:
                got = os.read(fd, 65536)
                if not got:
                    return
            *whole, rest = (rest + got).split(b"\n")
            for line in whole:
                d = json.loads(line)
                if isinstance(d.get("usage"), dict):    # the laptop's Claude and Codex plan use (workers/ai_usage.py)
                    with con:
                        con.execute("INSERT OR REPLACE INTO usage VALUES ('laptop', ?, ?)",
                                    (clock(), json.dumps(d["usage"])[:20000]))
                elif isinstance(d.get("here"), dict):
                    names, seen = {str(n): m and str(m) for n, m in d["here"].items() if NAME.fullmatch(str(n)) and n != "you"}, 0.0
                    with con:
                        con.execute("DELETE FROM here")
                elif NAME.fullmatch(str(d.get("name"))) and d["name"] != "you":
                    post(con, d["name"], d.get("text"), kind="error" if d.get("error") else "message", ref=d.get("ref"))
            if names and clock() - seen >= 10:
                seen = clock()
                with con:
                    con.executemany("INSERT OR REPLACE INTO here VALUES (?, ?, ?)", [(n, m, seen) for n, m in names.items()])
            for rid, at, text in con.execute("SELECT id, at, text FROM messages WHERE id > ? AND author = 'you' ORDER BY id",
                                             (after,)).fetchall():
                after = rid
                history = [{k: m[k] for k in ("author", "text")} for m in messages(con, limit=41) if m["id"] < rid]
                send({"id": rid, "at": at, "text": text, "history": history})
    finally:
        with con:
            con.execute("UPDATE here SET seen = 0")


def usage(con):
    """The latest plan use the laptop sent: ({"claude": ..., "codex": ...}, when it arrived) or (None, None)."""
    r = con.execute("SELECT data, at FROM usage WHERE source = 'laptop'").fetchone()
    try:
        return (json.loads(r[0]), r[1]) if r else (None, None)
    except ValueError:
        return None, None


def note_lab_jobs(con, tiles):
    """A system line when a long job starts or ends (seen as the dashboard collects each machine's facts)."""
    for machine, t in tiles.items():
        for j in t.get("lab_jobs") or []:
            key = f"{machine}/{j.get('id')}/{j.get('started')}"
            state = j.get("state")
            seen = con.execute("SELECT state FROM lab_seen WHERE key = ?", (key,)).fetchone()
            if seen and seen[0] == state:
                continue
            con.execute("INSERT OR REPLACE INTO lab_seen (key, state, at) VALUES (?, ?, ?)", (key, state, now()))
            name, done, total, unit = j.get("name") or j.get("id"), j.get("done"), j.get("total"), j.get("unit") or ""
            count = f" ({done:,} of {total:,} {unit})" if isinstance(done, (int, float)) and total else ""
            first_sight_midway = state == "running" and not seen and isinstance(done, (int, float)) and done > 0
            what = "running" if first_sight_midway else \
                {"running": "started", "done": "finished", "failed": "failed", "stopped": "stopped"}.get(state, state)
            detail = f": {j['detail']}" if j.get("detail") and state != "running" else ""
            post(con, machine, f"{name} {what}{count}{detail}", kind="lab")
    con.commit()


def stat_text(stat):
    """{'files': 1, 'added': 30, 'removed': 0} -> '1 file, +30 −0'."""
    if not isinstance(stat, dict):
        return str(stat)
    n = stat.get("files") or 0
    return f"{n} file{'s' if n != 1 else ''}, +{stat.get('added') or 0} −{stat.get('removed') or 0}"


def worker_events(agent_con, since):
    """Worker tasks as room events: (time, author, kind, text, extra) tuples, from what agent.py log-task stored."""
    out = []
    rows = agent_con.execute(
        "SELECT r.id, r.started, r.finished, s.kind, s.target, s.ok, s.input, s.output FROM runs r "
        "JOIN steps s ON s.run_id = r.id WHERE r.job = 'worker-task' AND r.started >= ? ORDER BY r.id, s.seq",
        (since,)).fetchall()
    tasks = {}
    for rid, started, finished, kind, target, ok, inp, outp in rows:
        t = tasks.setdefault(rid, {"started": started, "finished": finished or started})
        if kind == "note" and target == "task":
            try:
                t["rec"] = json.loads(outp or "{}")
            except ValueError:
                t["rec"] = {}
        elif kind == "check":
            t["check"] = (bool(ok), outp or "")
        elif kind == "note" and target == "verdict":
            t["verdict"] = (bool(ok), outp or "")
    for rid, t in tasks.items():
        rec = t.get("rec") or {}
        w, n = rec.get("worker") or "worker", rec.get("id")
        title = rec.get("title") or "task"
        files = ", ".join((rec.get("files") or []) + (rec.get("new") or []))
        out.append((t["started"], CAPTAIN, "task", rec.get("task_text") or title,
                    {"to": w, "n": n, "title": title, "files": files, "run": rid, "model": rec.get("model")}))
        if rec.get("result") == "running":
            continue   # asked, not answered yet
        reply = f"{rec.get('result') or 'answered'}" + (f" · {stat_text(rec['diff_stat'])}" if rec.get("diff_stat") else "")
        speed = f"{rec.get('seconds') or 0:.0f} s · {rec.get('tokens_out') or 0} tokens" + \
            (f" · {rec['tokens_per_s']} tok/s" if rec.get("tokens_per_s") else "")   # hosted CLI workers give no speed
        out.append((t["finished"], w, "reply", reply, {"n": n, "diff": rec.get("diff") or "", "speed": speed, "run": rid, "model": rec.get("model"),
                                                        "question": rec.get("question"), "answered": rec.get("verdict") == "answered",
                                                        "check": t.get("check")}))
        if t.get("verdict"):
            ok, note = t["verdict"]
            if rec.get("verdict") == "answered":
                continue   # the owner's answer is in the room already, and the task went out again
            out.append((rec.get("verdict_at") or t["finished"], CAPTAIN, "verdict",
                        ("Accepted" if ok else "Sent back") + (f": {note}" if note and note not in ("accepted", "rejected")
                                                                else ""), {"n": n, "ok": ok, "run": rid}))
    return out


def timeline(agent_con, room_con, days=7):
    since = (dt.datetime.now().astimezone() - dt.timedelta(days=days)).isoformat(timespec="seconds")
    items = [(e[0], e[1], e[2], e[3], e[4]) for e in worker_events(agent_con, since)]
    items += [(m["at"], m["author"], m["kind"], m["text"], {"id": m["id"], "ref": m["ref"]})
              for m in messages(room_con, since)]
    items.sort(key=lambda x: x[0])
    return items


# ---------- asking a model from the room ----------

ROOM_PROMPT = """You are "{name}", a local model on a GPU machine in a home lab, answering in the lab's chat room.
Claude (the captain) hands you coding tasks; the user (the lab's owner) reads the room and may ask you things.
Answer the last message briefly and plainly (a few sentences). If you don't know, say so; never invent facts
about the lab.

Recent room messages:
{history}"""


def ask_model(con, name, worker, history, opener=urllib.request.urlopen, timeout=300):
    """Ask a worker's model (Ollama /api/chat) and post its answer to the room; errors are posted too."""
    hist = "\n".join(f"{m['author']}: {m['text'][:500]}" for m in history[-15:])
    body = json.dumps({"model": worker["model"], "stream": False, "think": False,
                       "messages": [{"role": "user", "content": ROOM_PROMPT.format(name=name, history=hist)}],
                       "options": {"num_ctx": 4096}}).encode()
    req = urllib.request.Request(worker["url"].rstrip("/") + "/api/chat", data=body,
                                 headers={"Content-Type": "application/json"})
    try:
        with opener(req, timeout=timeout) as r:
            answer = (json.load(r).get("message") or {}).get("content", "").strip()
        post(con, name, answer or "(no answer)", kind="message", ref=worker["model"])
    except Exception as e:
        post(con, name, f"couldn't answer: {type(e).__name__}: {e}"[:300], kind="error")


def handle_post(con, text, workers, author="you", background=True):
    """Store the user's message; a mention of a known worker asks its model (in the background)."""
    rid = post(con, author, text)
    if not rid:
        return {"error": "empty message"}
    asked = []
    for name in dict.fromkeys(ALIASES.get(m.lower(), m.lower()) for m in MENTION.findall(text)):
        w = workers.get(name)
        if not w:
            remote = here(con)
            if name in remote and remote[name][1]:
                asked.append(name)   # the laptop picks it up
            elif name in remote:
                post(con, "room", f"The laptop is off or asleep: @{name} answers when it is back.")
            elif name not in CLAUDES:   # both Claudes read the room at the start of their next session anyway
                known = list(dict.fromkeys([*CLAUDES, *workers, *remote]))
                post(con, "room", f"@{name} isn't in the room (there is: {', '.join('@' + n for n in known)})", kind="error")
            continue
        history = messages(con)
        if background:
            threading.Thread(target=ask_model, args=(con, name, w, history), daemon=True).start()
        else:
            ask_model(con, name, w, history)
        asked.append(name)
    return {"ok": True, "id": rid, "asked": asked}
