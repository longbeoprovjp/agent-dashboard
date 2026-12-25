"""The Disks tab's data: each machine's disk scans (facts.py `disk scan`), kept in data/disk.db so the tab can show
what grew, and the clean-up buttons (`disk clean / restore / empty`), recorded as "disk-clean" runs.

The machines decide what may go (their own rules, checked again before anything is touched); this side only stores,
compares and passes on the ids a person ticked. A scan runs at the end of each daily check and from "Scan now"; it
wakes nothing (a machine that is off is skipped). Standard library only.
"""

import base64
import concurrent.futures as cf
import json
import re
import sqlite3
import threading
import time
import zlib

import agent

DB = agent.DATA / "disk.db"
KEEP_DAILY_DAYS = 35      # every scan for this long, then one a week
KEEP_WEEKLY_DAYS = 400
SCAN_TIMEOUT = 300
MIN_CHANGE = 10 * 1000 ** 2
SCHEMA = """
CREATE TABLE IF NOT EXISTS scans (id INTEGER PRIMARY KEY, machine TEXT, at REAL, used INTEGER, total INTEGER,
                                  tree BLOB);
CREATE INDEX IF NOT EXISTS scans_machine ON scans (machine, at);
CREATE TABLE IF NOT EXISTS latest (machine TEXT PRIMARY KEY, at REAL, data BLOB, error TEXT, error_at REAL);
"""
_running = {}               # machine: time a scan started in this process (the dashboard's Scan now)
_lock = threading.Lock()


def connect(path=None):
    con = sqlite3.connect(path or DB, timeout=10)
    con.executescript(SCHEMA)
    return con


def pack(x):
    return zlib.compress(json.dumps(x, separators=(",", ":")).encode())


def unpack(b):
    return json.loads(zlib.decompress(b)) if b else None


def save_scan(con, machine, d, now=None):
    """Store one machine's scan: the whole answer as its latest, and its tree and drive totals for the history."""
    now = now or time.time()
    used = sum(x.get("used") or 0 for x in d.get("drives") or [])
    total = sum(x.get("total") or 0 for x in d.get("drives") or [])
    with con:
        con.execute("INSERT OR REPLACE INTO latest (machine, at, data, error, error_at) VALUES (?, ?, ?, NULL, NULL)",
                    (machine, now, pack(d)))
        con.execute("INSERT INTO scans (machine, at, used, total, tree) VALUES (?, ?, ?, ?, ?)",
                    (machine, now, used, total, pack(d.get("tree") or [])))
    prune(con, machine, now)


def save_error(con, machine, error, now=None):
    with con:
        if con.execute("UPDATE latest SET error = ?, error_at = ? WHERE machine = ?",
                       (error, now or time.time(), machine)).rowcount == 0:
            con.execute("INSERT INTO latest (machine, at, data, error, error_at) VALUES (?, NULL, NULL, ?, ?)",
                        (machine, error, now or time.time()))


def prune(con, machine, now):
    """Every scan for KEEP_DAILY_DAYS, then the first of each week until KEEP_WEEKLY_DAYS."""
    rows = con.execute("SELECT id, at FROM scans WHERE machine = ? AND at < ? ORDER BY at",
                       (machine, now - KEEP_DAILY_DAYS * 86400)).fetchall()
    drop, weeks = [], set()
    for rid, at in rows:
        week = int(at // (7 * 86400))
        if at < now - KEEP_WEEKLY_DAYS * 86400 or week in weeks:
            drop.append((rid,))
        weeks.add(week)
    with con:
        con.executemany("DELETE FROM scans WHERE id = ?", drop)


def latest(con, machine):
    """(scan answer or None, its time, the last error and its time)."""
    r = con.execute("SELECT data, at, error, error_at FROM latest WHERE machine = ?", (machine,)).fetchone()
    return (unpack(r[0]), r[1], r[2], r[3]) if r else (None, None, None, None)


def totals(con, machine, since=None):
    """[(time, used, total)] oldest first, for the chart."""
    return con.execute("SELECT at, used, total FROM scans WHERE machine = ? AND at >= ? ORDER BY at",
                       (machine, since or 0)).fetchall()


BASES = {"prev": None, "24h": 86400, "7d": 7 * 86400, "30d": 30 * 86400}


def baseline(con, machine, since):
    """The scan to compare the latest with: the one before it ("prev"), or the newest at least that long ago."""
    rows = con.execute("SELECT at, tree FROM scans WHERE machine = ? ORDER BY at DESC LIMIT 2", (machine,)).fetchall()
    if not rows:
        return None, None, None
    now_at, now_tree = rows[0][0], unpack(rows[0][1])
    if BASES.get(since) is None:
        old = rows[1] if len(rows) > 1 else None
    else:
        old = con.execute("SELECT at, tree FROM scans WHERE machine = ? AND at <= ? ORDER BY at DESC LIMIT 1",
                          (machine, now_at - BASES[since] + 6 * 3600)).fetchone() or \
            con.execute("SELECT at, tree FROM scans WHERE machine = ? AND at < ? ORDER BY at LIMIT 1",
                        (machine, now_at)).fetchone()   # none that old yet: the oldest there is (the page says its date)
    return (now_at, now_tree), (old[0], unpack(old[1])) if old else None, rows[0][0]


def changes(new_tree, old_tree, roots, top=12):
    """Folders that grew and shrank most, deepest culprit only: a folder is left out when one of its own folders
    accounts for at least 90% of its change. Folders below the first two levels are only in a scan when big, so a
    deep folder missing from one side isn't counted (it was small there, not gone)."""
    new, old = dict(map(tuple, new_tree)), dict(map(tuple, old_tree))
    shallow = lambda p: any(p == r or (p.startswith(r + "/") and p[len(r):].count("/") <= 2) for r in roots)
    delta = {}
    for p in set(new) | set(old):
        if p in new and p in old:
            delta[p] = new[p] - old[p]
        elif shallow(p):
            delta[p] = new.get(p, 0) - old.get(p, 0)
    delta = {p: d for p, d in delta.items() if abs(d) >= MIN_CHANGE and p not in roots}
    kids = {}
    for p, d in delta.items():
        parent = p.rsplit("/", 1)[0]
        kids.setdefault(parent, []).append(d)
    culprit = {p: d for p, d in delta.items()
               if not any((k > 0) == (d > 0) and abs(k) >= 0.9 * abs(d) for k in kids.get(p, []))}
    grew = sorted(((p, d, new.get(p), old.get(p)) for p, d in culprit.items() if d > 0), key=lambda r: -r[1])
    shrank = sorted(((p, d, new.get(p), old.get(p)) for p, d in culprit.items() if d < 0), key=lambda r: r[1])
    return grew[:top], shrank[:top]


def children(tree, path):
    """The folders right inside path in a scan's tree, biggest first, and what the rest (not in the tree) adds up to."""
    sizes = dict(map(tuple, tree))
    kids = sorted(((p, n) for p, n in sizes.items() if p.rsplit("/", 1)[0] == path and p != path), key=lambda r: -r[1])
    rest = (sizes.get(path) or 0) - sum(n for _, n in kids)
    return kids, max(rest, 0)


def machine_by_name(cfg, name):
    return next((m for m in cfg.get("machines") or [] if m.get("name") == name), None)


TAILCAT_WORDS = re.compile(r"disk (scan|settings)|disk (clean|restore|empty)( [A-Za-z0-9-]{1,20}){1,100}|disk set [A-Za-z0-9_-]{1,8000}")


def word_for(m, words):
    """A tailcat machine's wrapper (gpu/facts-tc.sh) reads one line and takes only these shapes."""
    if m.get("tailcat") and not TAILCAT_WORDS.fullmatch(words):
        raise RuntimeError("this machine's tailcat wrapper doesn't take that request")
    return words


def scan_one(cfg, m, rec=None, con=None):
    """Scan one machine now and store it. Returns (ok, short text)."""
    st = agent.start()
    try:
        f = agent.collect(m, cfg, word=word_for(m, "disk scan"), timeout=SCAN_TIMEOUT)
        d = f.get("disk")
        if not isinstance(d, dict):
            raise RuntimeError("its facts program doesn't know `disk` yet (install-facts.sh)")
        if "error" in d and "findings" not in d:
            raise RuntimeError(d["error"])
    except Exception as e:
        msg = f"{type(e).__name__}: {e}"[:300] if not isinstance(e, RuntimeError) else str(e)[:300]
        save_error(con or connect(), m["name"], msg)
        if rec:
            rec.step("collect", m["name"], False, st, input="disk scan", output=msg)
        return False, msg
    save_scan(con or connect(), m["name"], d)
    cleanable = sum(x["size"] for x in d["findings"] if x.get("ok"))
    text = f"{len(d['findings'])} suggestions, {cleanable / 1e9:.1f} GB can be cleaned ({d.get('took_s')} s)"
    if rec:
        rec.step("collect", m["name"], True, st, input="disk scan",
                 output={"summary": text, "errors": d.get("errors"), "held": len(d.get("held") or [])})
    return True, text


def disk_scan(cfg, names=None):
    """The "disk-scan" job: every machine (or these), in parallel. Machines that are off just fail their step."""
    rec = agent.Recorder("disk-scan")
    machines = [m for m in cfg.get("machines") or [] if names is None or m["name"] in names]
    with cf.ThreadPoolExecutor(max_workers=8) as pool:
        done = list(pool.map(lambda m: scan_one(cfg, m, rec), machines))
    n = sum(ok for ok, _ in done)
    summary = f"scanned {n} of {len(machines)} machines"
    rec.finish("done", summary, None)
    return rec.run_id, summary, None


def scan_in_background(config_path, name):
    """The Scan now button: one machine, in a thread of the dashboard; at most one per machine at a time."""
    cfg = json.loads(open(config_path).read())
    m = machine_by_name(cfg, name)
    if not m:
        return {"error": f"no machine called {name!r}"}
    with _lock:
        if name in _running:
            return {"ok": True, "running": True}
        _running[name] = time.time()

    def go():
        try:
            disk_scan(cfg, [name])
        finally:
            with _lock:
                _running.pop(name, None)

    threading.Thread(target=go, daemon=True).start()
    return {"ok": True, "running": True}


def scanning(name):
    with _lock:
        return name in _running


VERBS = ("clean", "restore", "empty")


def action(config_path, name, verb, ids, source="dashboard"):
    """Clean (or put back, or empty) the ticked things on one machine, recorded as a "disk-clean" run. The machine
    checks each id against its own last scan and rules; the latest scan here is updated from its answer."""
    if verb not in VERBS:
        return {"error": f"unknown action {verb!r}"}
    ids = [str(i) for i in ids if isinstance(i, str) and i.replace("-", "").isalnum() and len(i) <= 20][:100]
    if not ids:
        return {"error": "nothing ticked"}
    cfg = json.loads(open(config_path).read())
    m = machine_by_name(cfg, name)
    if not m:
        return {"error": f"no machine called {name!r}"}
    rec, st = agent.Recorder("disk-clean"), agent.start()
    try:
        out = agent.collect(m, cfg, word=word_for(m, f"disk {verb} {' '.join(ids)}"), timeout=SCAN_TIMEOUT)
        out = out.get("disk") if isinstance(out.get("disk"), dict) else {"error": "no answer about the disk"}
    except Exception as e:
        out = {"error": f"{type(e).__name__}: {e}"[:300]}
    results = out.get("results") or []
    ok = [r for r in results if r.get("ok")]
    rec.step(verb, name, "error" not in out, st, input={"ids": ids, "from": source}, output=out)
    freed = sum(r.get("size") or 0 for r in ok if r.get("did") == "deleted")
    held = sum(r.get("size") or 0 for r in ok if r.get("did") == "held")
    word = {"clean": "cleaned", "restore": "put back", "empty": "emptied"}[verb]
    summary = (f"{word} {len(ok)} of {len(ids)} on {name}" + (f", freed {freed / 1e9:.1f} GB" if freed else "")
               + (f", {held / 1e9:.1f} GB to the holding folder" if held else "")) if "error" not in out \
        else f"could not {verb} on {name}: {out['error']}"
    rec.finish("ok" if "error" not in out else "failed", summary, None)
    if "error" not in out:
        con = connect()
        d, at, _, _ = latest(con, name)
        if d:
            gone = {r["id"] for r in ok}
            d["findings"] = [f for f in d["findings"] if not (verb == "clean" and f["id"] in gone)]
            d["held"] = out.get("held", d.get("held"))
            with con:
                con.execute("UPDATE latest SET data = ? WHERE machine = ?", (pack(d), name))
    return {**out, "summary": summary, "run": rec.run_id}


def settings(config_path, name):
    """The machine's own disk settings (facts.json "disk": clean, protect), for its panel in Settings."""
    cfg = json.loads(open(config_path).read())
    m = machine_by_name(cfg, name)
    if not m:
        return {"error": f"no machine called {name!r}"}
    try:
        out = agent.collect(m, cfg, word=word_for(m, "disk settings"), timeout=30)
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}"[:300]}
    d = out.get("disk")
    if not isinstance(d, dict):
        return {"error": "no answer about the disk (is the new facts.py there?)"}
    if "error" in d and "unknown disk word" in str(d["error"]):
        return {"error": "this machine has an older facts.py: install the new one first"}
    return d


def set_settings(config_path, name, want, source="dashboard"):
    """Change the machine's clean-up switch and protected folders (the machine checks them again and keeps the
    file before), recorded as a "disk-settings" run (the folder names stay out of the record), then scan it again."""
    if not isinstance(want, dict):
        return {"error": "nothing to change"}
    change = {}
    if "clean" in want:
        if not isinstance(want["clean"], bool):
            return {"error": "clean must be true or false"}
        change["clean"] = want["clean"]
    if "protect" in want:
        p = want["protect"]
        if not isinstance(p, list) or len(p) > 50 or not all(isinstance(x, str) and 0 < len(x) <= 300 for x in p):
            return {"error": "protected folders: at most 50, one path each"}
        change["protect"] = p
    if not change:
        return {"error": "nothing to change"}
    cfg = json.loads(open(config_path).read())
    m = machine_by_name(cfg, name)
    if not m:
        return {"error": f"no machine called {name!r}"}
    word = "disk set " + base64.urlsafe_b64encode(json.dumps(change, separators=(",", ":")).encode()).decode().rstrip("=")
    rec, st = agent.Recorder("disk-settings"), agent.start()
    try:
        out = agent.collect(m, cfg, word=word_for(m, word), timeout=30)
        out = out.get("disk") if isinstance(out.get("disk"), dict) else {"error": "no answer about the disk"}
    except Exception as e:
        out = {"error": f"{type(e).__name__}: {e}"[:300]}
    if "unknown disk word" in str(out.get("error", "")):
        out = {"error": "this machine has an older facts.py: install the new one first"}
    note = {"clean": change.get("clean"), "protected folders": len(change["protect"]) if "protect" in change else None,
            "from": source}
    rec.step("set", name, "error" not in out, st, input=note, output={"error": out["error"]} if "error" in out else
             {"clean": out.get("clean"), "protected folders": len(out.get("protect") or [])})
    if "error" in out:
        rec.finish("failed", f"could not change disk settings on {name}: {out['error']}", None)
        return out
    rec.finish("ok", f"disk settings on {name}: clean-up {'on' if out.get('clean') else 'off'}, "
                     f"{len(out.get('protect') or [])} protected folders", None)
    scan_in_background(config_path, name)   # so the Disks tab shows the new switch and protections
    return {**out, "run": rec.run_id}

