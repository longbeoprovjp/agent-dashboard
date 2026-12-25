"""Live data behind the dashboard's APIs and tiles: each machine's numbers and backups (collected through
agent.py with the restricted keys, cached a few seconds), power, updates, security, the calendar, the Room
database, and starting a server check. Every cache is a dict changed in place under its lock."""

import concurrent.futures as cf
import datetime as dt
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from dash_base import ago, DATA, db, HERE


def short_os(os_name):
    return (os_name or "").replace("GNU/Linux ", "")


# ---------- live machine summary (for the home dashboard) ----------

MACHINES_CACHE_SECONDS = 4   # the home dashboard asks every 5 s while it is open


_machines = {"at": 0.0, "data": None}


_machines_lock = threading.Lock()


def machine_tile(name, f):
    """The few numbers a dashboard tile shows, from one machine's facts."""
    if not f or "error" in f:
        return {"name": name, "up": False, "off": (f or {}).get("power") in ("off", "changing"),
                "error": (f or {}).get("error", "no data")[:160]}
    s = f.get("system", {})
    disks = [d for d in f.get("disks") or [] if isinstance(d, dict) and "used_pct" in d]
    fullest = max(disks, key=lambda d: d["used_pct"], default=None)
    temps = f.get("temperatures") if isinstance(f.get("temperatures"), list) else []
    dk = f.get("docker") if isinstance(f.get("docker"), list) else []
    cpus, load = s.get("cpus") or 1, (s.get("load") or [0, 0, 0])
    mem_t, mem_a = s.get("mem_total_gb"), s.get("mem_available_gb")
    return {
        "name": name, "up": True, "os": s.get("os"), "uptime_hours": s.get("uptime_hours"),
        "cpus": cpus, "load_1m": load[0], "cpu_load_pct": min(100, round(load[0] / cpus * 100)),
        "cpu_pct": round(s["cpu_pct"]) if isinstance(s.get("cpu_pct"), (int, float)) else None,
        "mem_total_gb": mem_t, "mem_used_gb": round(mem_t - mem_a, 1) if mem_t and mem_a is not None else None,
        "mem_used_pct": round((mem_t - mem_a) / mem_t * 100) if mem_t and mem_a is not None else None,
        "disk_mount": fullest["mount"] if fullest else None, "disk_used_pct": round(fullest["used_pct"]) if fullest else None,
        "disk_free_gb": fullest["free_gb"] if fullest else None,
        "disk_label": (fullest["mount"] if fullest["mount"] == "/" else fullest["mount"].rstrip("/").rsplit("/", 1)[-1])
        if fullest else None,
        "temp_max_c": round(max((t["max_c"] for t in temps), default=0)) or None,
        "temp_max_f": round(max((t["max_c"] for t in temps), default=0) * 9 / 5 + 32) if temps else None,
        "disks": [{"mount": d["mount"], "label": disk_label(d["mount"]), "used_pct": round(d["used_pct"]),
                   "free_gb": d.get("free_gb"), "size_gb": d.get("size_gb"),
                   "used_gb": round(d["size_gb"] - d["free_gb"], 1) if d.get("size_gb") and d.get("free_gb") is not None else None}
                  for d in disks if not d["mount"].startswith("/boot") and d.get("fs") != "vfat"],
        "containers_running": sum(1 for c in dk if c.get("state") == "running"), "containers_total": len(dk),
        "reboot_required": bool(s.get("reboot_required")),
        "sub": " · ".join(x for x in (short_os(s.get("os")), uptime_text(s.get("uptime_hours"))) if x),
        "drives": drives_text(f.get("smart")),
        **ai_numbers(f.get("ollama")),
        "lab_jobs": f["lab_jobs"] if isinstance(f.get("lab_jobs"), list) else [],
    }


def disk_label(mount):
    return "system" if mount == "/" else mount.rstrip("/").rsplit("/", 1)[-1]


def dash(v):
    return "—" if v is None else v


def uptime_text(hours):
    if not isinstance(hours, (int, float)):
        return ""
    if hours < 1:
        return f"up {hours * 60:.0f} min"
    return f"up {hours:.0f} h" if hours < 48 else f"up {hours / 24:.0f} days"


def drives_text(smart):
    """'2 healthy', '1 healthy, 1 off', '1 needs a look' from facts.py's SMART list."""
    if not isinstance(smart, list) or not smart:
        return None
    bad_keys = ("reallocated", "pending", "uncorrectable", "reported_uncorrect", "media_errors")
    ok = off = bad = 0
    for d in smart:
        if d.get("state") == "not connected":
            off += 1
        elif d.get("state") == "ok" and d.get("passed") and not any(d.get(k) for k in bad_keys):
            ok += 1
        else:
            bad += 1
    parts = [f"{bad} need{'s' if bad == 1 else ''} a look" if bad else "", f"{ok} healthy" if ok else "",
             f"{off} off" if off else ""]
    return ", ".join(x for x in parts if x)


def ai_numbers(o):
    """The GPU machine's Ollama section as flat numbers for the card (ai_*), or nothing for other machines."""
    if not isinstance(o, dict):
        return {}
    g, t = o.get("gpu") or {}, o.get("tokens") or {}
    today = t.get("today") or {}
    gb = lambda mb: round(mb / 1024, 1) if isinstance(mb, (int, float)) else None
    hours = {h["hour"]: h["out"] for h in t.get("hours") or []}
    now = dt.datetime.now().replace(minute=0, second=0, microsecond=0)
    per_hour = [hours.get((now - dt.timedelta(hours=23 - i)).strftime("%Y-%m-%dT%H:00"), 0) for i in range(24)]
    return {
        "ai": True, "ai_up": bool(o.get("up")),
        "ai_models": ", ".join(f'{m["name"]} ({m["vram_gb"]} GB)' for m in o.get("models") or []) or "none loaded",
        "ai_gpu": g.get("name", "").replace("NVIDIA GeForce ", ""),
        "ai_gpu_use": round(g["use_pct"]) if isinstance(g.get("use_pct"), (int, float)) else None,
        "ai_gpu_temp_f": round(g["temp_c"] * 9 / 5 + 32) if isinstance(g.get("temp_c"), (int, float)) else None,
        "ai_gpu_w": round(g["power_w"]) if isinstance(g.get("power_w"), (int, float)) else None,
        "ai_vram_used": gb(g.get("mem_used_mb")), "ai_vram_total": gb(g.get("mem_total_mb")),
        "ai_requests": today.get("requests", 0), "ai_in": f'{today.get("in", 0):,}', "ai_out": f'{today.get("out", 0):,}',
        "ai_tok_s": today.get("tokens_per_s") or "—", "ai_per_hour": per_hour,
        "ai_by_model": [f'{m["model"]}: {m["in"]:,} in / {m["out"]:,} out' for m in t.get("models_today") or []],
        "ai_last": t.get("last_request"),
        "ai_vram_pct": round(100 * g["mem_used_mb"] / g["mem_total_mb"])
        if isinstance(g.get("mem_used_mb"), (int, float)) and g.get("mem_total_mb") else None,
        "ai_loaded": [{"name": m.get("name"), "vram_gb": m.get("vram_gb"), "until": m.get("until")}
                      for m in o.get("models") or []],
        "ai_installed": o.get("installed") or [],
        "ai_models_today": t.get("models_today") or [],
    }


def backup_rows(machine, f):
    """One row per backup log a machine reports: running now, failed, late (older than its limit) or ok."""
    rows = []
    for b in (f or {}).get("backups") if isinstance((f or {}).get("backups"), list) else []:
        if not isinstance(b, dict):
            continue
        age = b.get("age_hours")
        if b.get("running"):
            state, text = "running", "running now"
        elif "error" in b:
            state, text = "failed", "no log yet"
        elif b.get("failed"):
            state, text = "failed", "failed"
        elif " installed" in (b.get("last_line") or ""):   # only the setup line so far: the first run is still ahead
            state, text = "info", "not run yet"
        elif age is not None and age > b.get("max_age_hours", 192):
            state, text = "late", "late"
        else:
            state, text = "ok", "ok"
        if age is None:
            ago_ = ""
        elif age < 1:
            ago_ = f"{round(age * 60)} min ago"
        elif age < 48:
            ago_ = f"{round(age)} h ago"
        else:
            ago_ = f"{round(age / 24)} days ago"
        rows.append({"machine": machine, "name": b.get("name", "?"), "state": state, "text": text,
                     "ago": "" if text == "not run yet" else ago_,
                     "bad": state in ("failed", "late"), "runs": backup_runs(b)})
    return rows


def backup_runs(b, keep=6):
    """The last runs of one backup for the dots under it, oldest first: ok, failed, or missed (a gap between two runs
    longer than the backup's limit, so a skipped week shows up as a gap and not only as an older date)."""
    limit = (b.get("max_age_hours") or 192) / 24
    out, prev = [], None
    for r in b.get("history") or []:
        if not isinstance(r, dict) or r.get("setup"):
            continue
        try:
            day = dt.date.fromisoformat(r["date"])
        except (KeyError, TypeError, ValueError):
            continue
        if prev and (day - prev).days > limit:
            n = round((day - prev).days / max(limit - 1, 1)) - 1 or 1   # weekly: limit 8 days, so 14 days = 1 missed
            out.append({"state": "missed", "title": f"no run between {prev:%b %-d} and {day:%b %-d}"
                        + (f" (about {n} missed)" if n > 1 else "")})
        label = f"{day:%a %b %-d}, {r.get('time', '')}"
        text = r.get("text", "")
        if b.get("dest") and "uploaded to" not in text:   # where it went, from facts.json, unless the log says it
            text += f"\n→ {b['dest']}"
        out.append({"state": "failed" if r.get("failed") else "ok", "title": f"{label}: {text}"})
        prev = day
    return out[-keep:]


_room = {"con": None}


_room_lock = threading.Lock()


def room_mod():
    sys.path.insert(0, str(HERE))
    import room
    return room


def room_con():
    with _room_lock:
        if _room["con"] is None:
            _room["con"] = room_mod().connect(DATA / "room.db")
        return _room["con"]


def room_workers(config_path):
    """Models the room can ask, from config.json: "room": {"gpuserver": {"url": "http://...:11434", "model": "..."}}."""
    cfg = json.loads(Path(config_path).read_text())
    return {k.lower(): v for k, v in (cfg.get("room") or {}).items() if v.get("url") and v.get("model")}


def machines_summary(config_path):
    """Live facts from every machine in config.json (same restricted keys as the server check), cached briefly."""
    with _machines_lock:
        if _machines["data"] is not None and time.monotonic() - _machines["at"] < MACHINES_CACHE_SECONDS:
            return _machines["data"]
        sys.path.insert(0, str(HERE))
        import agent  # the coordinator's collector
        cfg = json.loads(Path(config_path).read_text())

        def one(m):
            try:
                f = agent.collect(m, cfg, live=True)
            except Exception as e:
                f = {"error": f"{type(e).__name__}: {e}"}
                if m.get("power_via"):
                    f["power"] = power_state(cfg, m["name"])
                elif m.get("on_demand") and ("switched off" in str(e) or not agent.lan_answers(m)):
                    f["power"] = "off"   # only on when someone uses it (the gaming PC); on but silent = down
            return machine_tile(m["name"], f), backup_rows(m["name"], f)

        import beszel   # network speed from the Beszel hub, if config.json has "beszel" (cached; {} on any error)
        with cf.ThreadPoolExecutor(max_workers=9) as pool:
            bz = pool.submit(beszel.machines, cfg)
            results = list(pool.map(one, cfg["machines"]))
            try:
                bz = bz.result(timeout=beszel.TIMEOUT * 3)
            except Exception:
                bz = {}
        for t, _ in results:
            b = bz.get(t["name"]) if t.get("up") else None
            if b and b.get("up"):
                t.update(net_down=b.get("net_down"), net_up=b.get("net_up"))
        data = {"collected_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
                "machines": [t for t, _ in results], "backups": [b for _, rows in results for b in rows]}
        _machines.update(at=time.monotonic(), data=data)
        try:
            room_mod().note_lab_jobs(room_con(), {t["name"]: t for t in data["machines"]})
        except Exception as e:   # the room is extra: never let it break the machine numbers
            sys.stderr.write(f"room: {type(e).__name__}: {e}\n")
        return data


POWER_CACHE_SECONDS = 30


_power = {}


_power_lock = threading.Lock()


def power_state(cfg, name, fresh=False):
    """"on", "off" or None (BMC not answering), from IPMI through power_via; cached so polling stays cheap."""
    with _power_lock:
        hit = _power.get(name)
        if hit and not fresh and time.monotonic() - hit[0] < POWER_CACHE_SECONDS:
            return hit[1]
    state = _agent().power(cfg, name, "status").get("power")
    with _power_lock:
        _power[name] = (time.monotonic(), state)
    return state


def power_action(config_path, name):
    cfg = json.loads(Path(config_path).read_text())
    m = next((m for m in cfg["machines"] if m["name"] == name), {})
    if m.get("wake_via") and not m.get("power_via"):   # Wake-on-LAN (the GPU box): no way to read its power state
        ok, msg = _agent().wake(cfg, name)
        out = {"sent": True, "detail": msg} if ok else {"error": msg}
    else:
        out = _agent().power(cfg, name, "on", source="dashboard")
    with _power_lock:
        _power.pop(name, None)
    with _machines_lock:
        _machines["at"] = 0.0
    with _updates_lock:
        _updates.pop(name, None)
    return out


SECURITY_CACHE_SECONDS = 60


_security = {"at": 0.0, "data": None}


_security_lock = threading.Lock()


def ago_ts(ts):
    s = time.time() - ts
    return "just now" if s < 90 else f"{s / 60:.0f} min ago" if s < 5400 else f"{s / 3600:.0f} h ago"


def security_tile(m, f, agent):
    if not f or "error" in f:
        return {"name": m["name"], "ok": False, "error": (f or {}).get("error", "no data")[:160]}
    sec = f.get("security") or {}
    ssh, fw = sec.get("ssh") or {}, sec.get("firewall") or {}
    if "error" in sec or "error" in ssh:
        return {"name": m["name"], "ok": False, "error": (sec.get("error") or ssh.get("error"))[:160]}
    accepted = ssh.get("accepted", [])
    unknown = [a for a in accepted if not agent.ssh_allowed(a["ip"], m)]
    day = fw.get("last_24h") or {}
    return {
        "name": m["name"], "ok": True,
        "failed_24h": ssh.get("failed_24h", 0), "failed_last_hour": ssh.get("failed_last_hour", 0),
        "addresses": ssh.get("addresses", 0),
        "top_addresses": [{"ip": a["ip"], "count": a["count"], "ago": ago_ts(a["last"])}
                          for a in ssh.get("top_addresses", [])[:5]],
        "top_usernames": ", ".join(u["username"] for u in ssh.get("top_usernames", [])[:6]),
        "unknown_logins": [{"user": a["user"], "ip": a["ip"], "method": a["method"], "ago": ago_ts(a["ts"])}
                           for a in unknown[-5:]],
        "known_logins": len(accepted) - len(unknown),
        "firewall": "error" not in fw and bool(fw),
        "firewall_error": fw.get("error"),
        "scans_24h": day.get("closed_ports", 0), "scans_last_hour": (fw.get("last_hour") or {}).get("closed_ports", 0),
        "ssh_new_24h": day.get("ssh_new", 0), "ssh_new_last_hour": (fw.get("last_hour") or {}).get("ssh_new", 0),
        "counted_hours": fw.get("last_24h_covers_h", 0),
    }


SECURITY_HISTORY_CACHE_SECONDS = 300


_security_history = {"at": 0.0, "data": None}


_security_history_lock = threading.Lock()


def security_history(config_path, now=None):
    """Blocked SSH attempts and port scans per hour (last 24 h) and per day (last 7 days), from the firewall counters
    the security check stores every 15 minutes. The counters only grow, so the difference between two readings is
    what arrived in between, spread evenly over the hours between them (a smaller reading means the relay started
    its counters again: then the new reading is all of it). An hour no reading covers has no number (null), so a
    chart shows "no data" rather than a false zero. Summed over machines with "security". Cached 5 minutes."""
    live = now is None
    with _security_history_lock:
        if live and _security_history["data"] is not None and \
                time.monotonic() - _security_history["at"] < SECURITY_HISTORY_CACHE_SECONDS:
            return _security_history["data"]
        now = now or dt.datetime.now().astimezone()
        hour0 = now.replace(minute=0, second=0, microsecond=0)
        days = [hour0.date() - dt.timedelta(days=i) for i in range(6, -1, -1)]
        start = dt.datetime.combine(days[0], dt.time(0), now.tzinfo)
        n_hours = int((hour0 + dt.timedelta(hours=1) - start).total_seconds() // 3600)
        buckets = [{"ssh": 0.0, "scans": 0.0, "covered": 0.0} for _ in range(n_hours)]
        keys = {"ssh_new": "ssh", "closed_ports": "scans"}

        con = db()
        try:
            rows = con.execute(
                "SELECT s.target, s.output FROM steps s JOIN runs r ON r.id = s.run_id WHERE r.job = 'security-check' "
                "AND s.kind = 'collect' AND s.ok = 1 AND r.started >= ? ORDER BY r.started",
                ((start - dt.timedelta(hours=3)).isoformat(timespec="seconds"),)).fetchall()
        finally:
            con.close()
        readings = {}
        for target, out in rows:
            try:
                f = json.loads(out)
                ts = dt.datetime.fromisoformat(f["collected_at"]).timestamp()
                totals = f["security"]["firewall"]["totals"]
            except (ValueError, KeyError, TypeError):
                continue
            readings.setdefault(target, []).append((ts, totals))

        t0 = start.timestamp()
        for series in readings.values():
            for (ta, a), (tb, b) in zip(series, series[1:]):
                span = tb - ta
                if span <= 0 or span > 48 * 3600:
                    continue   # out of order, or a gap too long to say when things arrived
                deltas = {name: (b.get(k, 0) - a.get(k, 0)) if b.get(k, 0) >= a.get(k, 0) else b.get(k, 0)
                          for k, name in keys.items()}
                i = max(0, int((ta - t0) // 3600))
                while i < n_hours and t0 + i * 3600 < tb:
                    lo, hi = max(ta, t0 + i * 3600), min(tb, t0 + (i + 1) * 3600)
                    if hi > lo:
                        share = (hi - lo) / span
                        for name, d in deltas.items():
                            buckets[i][name] += d * share
                        buckets[i]["covered"] += hi - lo
                    i += 1

        def bars(items):
            for name in ("ssh", "scans"):
                top = max((it[name] for it in items if it[name] is not None), default=0) or 1
                for it in items:
                    it[name + "_pct"] = 0 if it[name] is None else max(2, round(100 * it[name] / top)) if it[name] else 0
            return items

        hours = []
        for i in range(n_hours - 24, n_hours):
            b, t = buckets[i], start + dt.timedelta(hours=i)
            seen = b["covered"] > 0
            hours.append({"start": t.isoformat(timespec="minutes"), "label": t.strftime("%I %p").lstrip("0"),
                          "day": t.strftime("%a"), "ssh": round(b["ssh"]) if seen else None,
                          "scans": round(b["scans"]) if seen else None, "now": i == n_hours - 1})
        per_day = []
        for k, d in enumerate(days):
            part = buckets[k * 24:(k + 1) * 24]
            covered = sum(b["covered"] for b in part)
            per_day.append({"date": d.isoformat(), "label": d.strftime("%a"), "num": d.day,
                            "ssh": round(sum(b["ssh"] for b in part)) if covered else None,
                            "scans": round(sum(b["scans"] for b in part)) if covered else None,
                            "partial": 0 < covered < 24 * 3600 * 0.95 and d != hour0.date(),
                            "today": d == hour0.date()})
        first = min((s[0][0] for s in readings.values() if s), default=None)
        data = {"generated_at": now.isoformat(timespec="seconds"), "last_24h": bars(hours), "last_7d": bars(per_day),
                "since": dt.datetime.fromtimestamp(first).astimezone().isoformat(timespec="minutes") if first else None}
        if live:
            _security_history.update(at=time.monotonic(), data=data)
        return data


def security_summary(config_path):
    """Attack numbers from machines with "security" in config.json (collected live, cached a minute)."""
    with _security_lock:
        if _security["data"] is not None and time.monotonic() - _security["at"] < SECURITY_CACHE_SECONDS:
            return _security["data"]
        sys.path.insert(0, str(HERE))
        import agent
        cfg = json.loads(Path(config_path).read_text())

        def one(m):
            try:
                f = agent.collect(m, cfg, live=True, word="security")
            except Exception as e:
                f = {"error": f"{type(e).__name__}: {e}"}
            return security_tile(m, f, agent)

        machines = [m for m in cfg["machines"] if "security" in m]
        with cf.ThreadPoolExecutor(max_workers=4) as pool:
            tiles = list(pool.map(one, machines))
        data = {"collected_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"), "machines": tiles,
                "alert": any(t.get("unknown_logins") for t in tiles),
                "failed_24h": sum(t.get("failed_24h", 0) for t in tiles),
                "scans_24h": sum(t.get("scans_24h", 0) for t in tiles),
                "ssh_blocked_24h": sum(t.get("ssh_new_24h", 0) for t in tiles)}
        _security.update(at=time.monotonic(), data=data)
        return data


def calendar_summary(config_path):
    """Next events and food from Home Calendar's /api/dashboard. The key stays on this machine (read from
    config.json's calendar.key_file, a KEY=value line), so the home dashboard never holds it."""
    import urllib.request
    cal = json.loads(Path(config_path).read_text()).get("calendar") or {}
    if not cal.get("url"):
        return {"error": "no calendar in config.json"}
    key = ""
    if cal.get("key_file"):
        for line in Path(os.path.expanduser(cal["key_file"])).read_text().splitlines():
            if line.startswith("DASHBOARD_KEY="):
                key = line.split("=", 1)[1].strip()
    req = urllib.request.Request(cal["url"].rstrip("/") + "/api/dashboard", headers={"X-Dashboard-Key": key})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            data = json.load(r)
    except Exception as e:
        return {"error": f"{type(e).__name__}: {getattr(e, 'reason', e)}"[:160]}
    today = dt.date.today()

    def days_text(n):
        return {0: "today", 1: "tomorrow", -1: "yesterday"}.get(n) or (f"in {n} days" if n > 0 else f"{-n} days ago")

    for e in data.get("events", []):
        try:
            t = dt.datetime.fromisoformat(e["start"])
        except (KeyError, ValueError):
            continue
        n = (t.date() - today).days
        clock = "" if e.get("allDay") else " · " + t.strftime("%I:%M %p").lstrip("0")
        e["when"] = f"{t:%a, %b} {t.day}{clock}"
        e["in"] = days_text(n)
        e["soon"] = n <= 1
    for f in data.get("food", []):
        n = f.get("days_left", 0)
        f["when"] = "expired " + days_text(n) if n < 0 else ("expires " + days_text(n))
    return data


UPDATES_CACHE_SECONDS = 15


LISTS_STALE_DAYS = 3   # Debian re-signs its lists at least weekly; older than this, the daily refresh isn't running


_updates = {}


_updates_lock = threading.Lock()


def _agent():
    sys.path.insert(0, str(HERE))
    import agent  # the coordinator's collector
    return agent


def update_view(d):
    """One machine's update status as a badge (text + state), a detail line and whether to keep polling."""
    if "error" in d:
        return {"text": "can't check", "state": "down", "detail": d["error"][:160], "busy": False}
    when = lambda ts: dt.datetime.fromtimestamp(ts).astimezone().strftime("%-I:%M %p")
    detail, short = [], []
    last = d.get("last") or {}
    if last.get("finished"):
        detail.append(f"last update {'ok' if last.get('ok') else 'FAILED (exit %s)' % last.get('exit')}"
                      f", {last.get('changed', 0)} package(s), {ago(last['finished'])}")
        short.append(f"updated {ago(last['finished'])}" if last.get("ok") else
                     f"update FAILED {ago(last['finished'])}")
    auto = d.get("auto") or {}
    if auto.get("manual"):   # Arch/CachyOS (the GPU box): nothing installs by itself
        detail.append("no automatic updates here: they install when you press Update now")
    else:
        detail.append(f"auto security updates {'on' if auto.get('on') else 'OFF'}"
                      + (f", last ran {ago_ts(auto['last_run'])}" if auto.get("on") and auto.get("last_run") else ""))
    if not auto.get("manual"):
        short.append(("auto " + ago_ts(auto["last_run"]) if auto.get("last_run") else "auto on") if auto.get("on")
                     else "auto updates OFF")
    # short: the line on the page; detail: the whole sentence, shown when hovering it
    out = {"detail": " · ".join(detail), "short": " · ".join(short), "restart_at": d.get("restart_at"),
           "shutdown_mode": d.get("shutdown_mode"), "busy": False}
    if d.get("running"):
        return {**out, "text": "updating now…", "state": "running", "busy": True}
    if d.get("restart_at"):
        what = "switching off" if d.get("shutdown_mode") == "poweroff" else "restarting"
        return {**out, "text": f"{what} at {when(d['restart_at'])}", "state": "warning", "busy": True}
    n, sec = d.get("upgradable", 0), d.get("security", 0)
    age = d.get("lists_age_days")
    stale = age is not None and age > LISTS_STALE_DAYS
    text = ("up to date" if not stale else "none known") if not n else \
        f"{n} update{'s' if n > 1 else ''} waiting" + (f" ({sec} security)" if sec else "")
    if stale:
        text += f" · package lists {age:.0f} days old"
    if d.get("reboot_required"):
        text += " · restart needed"
    state = "warning" if sec or stale or d.get("reboot_required") or last.get("ok") is False else "info" if n else "ok"
    return {**out, "text": text, "state": state, "examples": d.get("examples", []), "upgradable": n,
            "reboot_required": bool(d.get("reboot_required"))}


def updates_status(config_path, name, fresh=False):
    with _updates_lock:
        hit = _updates.get(name)
        if hit and not fresh and time.monotonic() - hit[0] < UPDATES_CACHE_SECONDS:
            return hit[1]
    cfg = json.loads(Path(config_path).read_text())
    view = update_view(_agent().control(cfg, name, "status"))
    m = next((m for m in cfg["machines"] if m["name"] == name), {})
    if view["state"] == "down" and m.get("on_demand") and not m.get("power_via"):
        view = {"text": "switched off", "state": "info", "detail": "updates run when it's on", "busy": False, "off": True}
    elif view["state"] == "down" and m.get("power_via") and power_state(cfg, name) == "off":
        view = {"text": "switched off", "state": "info", "detail": "updates run when it's on", "busy": False, "off": True}
    if not view["busy"]:   # keep polling fresh while something is happening
        with _updates_lock:
            _updates[name] = (time.monotonic(), view, time.time())   # wall time: compared with the daily check's
    return view


def live_update_clear(name, since):
    """True when a live update status read after `since` (epoch seconds) found nothing waiting on `name`: the daily
    check's "updates waiting" finding for it is out of date (the person updated it since)."""
    with _updates_lock:
        hit = _updates.get(name)
    if not hit or len(hit) < 3 or hit[2] <= since:
        return False
    return hit[1].get("upgradable") == 0 and not hit[1].get("busy")


SUMMARY_SECONDS = 300


_summary = {"at": 0.0, "data": None, "refreshing": False}


_summary_lock = threading.Lock()


def _refresh_summary(config_path):
    cfg = json.loads(Path(config_path).read_text())
    names = [m["name"] for m in cfg["machines"] if m.get("updates")]
    with cf.ThreadPoolExecutor(max_workers=8) as pool:
        views = list(pool.map(lambda n: updates_status(config_path, n), names))
    data = {"collected_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
            "machines": [{"name": n, "text": v["text"], "state": v["state"]} for n, v in zip(names, views)]}
    with _summary_lock:
        _summary.update(at=time.monotonic(), data=data, refreshing=False)
    return data


def recent_machines(config_path, wait, max_age=60):
    """machines_summary for the Board: anything under a minute old will do, so an open Board doesn't make every
    machine answer each few seconds. wait=False never reads machines, it returns what is known (maybe None)."""
    data = _machines["data"]
    if not wait or data is not None and time.monotonic() - _machines["at"] < max_age:
        return data
    return machines_summary(config_path)


def recent_updates(config_path, wait):
    return updates_summary(config_path) if wait else _summary["data"]


def updates_summary(config_path):
    """Every machine's update line for the home dashboard (read-only). Answers from a cache at once and refreshes it
    in the background when older than 5 minutes, so the home page never waits on SSH."""
    with _summary_lock:
        data, fresh = _summary["data"], time.monotonic() - _summary["at"] < SUMMARY_SECONDS
        if data and (fresh or _summary["refreshing"]):
            return data
        _summary["refreshing"] = bool(data)
    if data:
        def bg():
            try:
                _refresh_summary(config_path)
            except Exception:
                with _summary_lock:
                    _summary["refreshing"] = False
        threading.Thread(target=bg, daemon=True).start()
        return data
    return _refresh_summary(config_path)


def updates_action(config_path, name, action):
    agent = _agent()
    if action not in agent.UPDATE_WORDS or action == "status":
        return {"error": "unknown action"}
    out = agent.control(json.loads(Path(config_path).read_text()), name, action, source="dashboard")
    with _updates_lock:
        _updates.pop(name, None)
    with _summary_lock:
        _summary["at"] = 0.0   # the home dashboard's next read starts a fresh summary
    return out


CHECK_UNIT = "agent-server-check.service"


def check_running():
    p = subprocess.run(["systemctl", "--user", "is-active", CHECK_UNIT], capture_output=True, text=True, timeout=10)
    return p.stdout.strip() in ("activating", "active", "reloading")


SECURITY_UNIT = "agent-security-check.service"


def approve_changes(machine):
    """"That was me" on a break-in check finding: what the machine reports now becomes the approved list
    (changes.py), then the security check runs again so the finding clears (about half a minute)."""
    import changes
    out = changes.approve(DATA / "changes.json", machine)
    if "error" not in out:
        subprocess.run(["systemctl", "--user", "start", "--no-block", SECURITY_UNIT], capture_output=True, timeout=10)
    return out


def start_check():
    """Runs the daily server check now, through its own systemd unit (so only one runs at a time)."""
    if check_running():
        return {"running": True}
    p = subprocess.run(["systemctl", "--user", "start", "--no-block", CHECK_UNIT], capture_output=True, text=True,
                       timeout=10)
    sys.stderr.write(f"started {CHECK_UNIT}: exit {p.returncode}\n")
    return {"running": True} if p.returncode == 0 else {"error": (p.stderr.strip() or "can't start the check")[:200]}
