#!/usr/bin/env python3
"""Coordinator: runs agent jobs and records every step.

    python3 agent.py run server-check     # collect facts from every machine, check them, write a report
    python3 agent.py run disk-scan        # each machine's disk scan for the Disks tab (also after server-check)
    python3 agent.py run security-check   # SSH logins and firewall counts from machines with "security" (relay)
    python3 agent.py runs                 # recent runs
    python3 agent.py show RUN_ID          # every step of one run
    python3 agent.py test-alert           # one test notification to the phone (config: alerts)
    python3 agent.py wake gpubox       # Wake-on-LAN, sent by the machine in its "wake_via" (backupbox)
    python3 agent.py power gpuserver on  # status | on: IPMI through the machine in its "power_via" (backupbox)
    python3 agent.py updates backupbox update # status | update | restart | restart-cancel (install-updates.sh)

Design: plain code collects facts and applies rules (reliable, no model needed); the model, when configured,
only reads facts + findings and writes the summary. Every step (what went in, what came out, how long, tokens)
goes into SQLite: that record is what the dashboard will show. Standard library only.
"""

import argparse
import concurrent.futures as cf
import datetime as dt
import fcntl
import fnmatch
import ipaddress
import json
import os
import re
import shlex
import socket
import sqlite3
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
DATA = Path(os.environ.get("AGENT_DATA", ROOT / "data"))
FACTS = ROOT / "facts" / "facts.py"

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY, job TEXT NOT NULL, started TEXT NOT NULL, finished TEXT,
    status TEXT NOT NULL DEFAULT 'running', summary TEXT, report_path TEXT);
CREATE TABLE IF NOT EXISTS steps (
    id INTEGER PRIMARY KEY, run_id INTEGER NOT NULL REFERENCES runs(id), seq INTEGER NOT NULL,
    kind TEXT NOT NULL,            -- collect | check | rules | model | report | alert | note
    target TEXT,                   -- machine, URL or model
    started TEXT NOT NULL, ms INTEGER, ok INTEGER NOT NULL,
    input TEXT, output TEXT, tokens_in INTEGER, tokens_out INTEGER);
CREATE TABLE IF NOT EXISTS findings (
    id INTEGER PRIMARY KEY, run_id INTEGER NOT NULL REFERENCES runs(id),
    severity TEXT NOT NULL,        -- critical | warning | info
    machine TEXT, what TEXT NOT NULL, detail TEXT);
"""

SEVERITY_ORDER = {"critical": 0, "warning": 1, "info": 2}


def now_iso():
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


class Recorder:
    """Writes the run and each of its steps as they happen (a crash still leaves the steps so far)."""

    def __init__(self, job):
        DATA.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(DATA / "agent.db", check_same_thread=False)
        self.db.executescript(SCHEMA)
        self.seq = 0
        cur = self.db.execute("INSERT INTO runs (job, started) VALUES (?, ?)", (job, now_iso()))
        self.run_id = cur.lastrowid
        self.db.commit()

    def step(self, kind, target, ok, started, input=None, output=None, tokens_in=None, tokens_out=None, ms=None):
        """started = start() when the step began; ms = how long it took, if measured where it ran."""
        self.seq += 1
        if ms is None:
            ms = int((time.monotonic() - started[1]) * 1000)
        as_text = lambda x: x if x is None or isinstance(x, str) else json.dumps(x, ensure_ascii=False)
        self.db.execute(
            "INSERT INTO steps (run_id, seq, kind, target, started, ms, ok, input, output, tokens_in, tokens_out)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (self.run_id, self.seq, kind, target, started[0], ms, int(ok), as_text(input), as_text(output),
             tokens_in, tokens_out),
        )
        self.db.commit()

    def finding(self, f):
        self.db.execute(
            "INSERT INTO findings (run_id, severity, machine, what, detail) VALUES (?,?,?,?,?)",
            (self.run_id, f["severity"], f.get("machine"), f["what"], f.get("detail")),
        )

    def finish(self, status, summary, report_path):
        self.db.execute(
            "UPDATE runs SET finished = ?, status = ?, summary = ?, report_path = ? WHERE id = ?",
            (now_iso(), status, summary, str(report_path) if report_path else None, self.run_id),
        )
        self.db.commit()


def start():
    return (now_iso(), time.monotonic())


# ---------- collecting ----------

def ssh_command(machine, cfg, key):
    """ssh with one of the agent's restricted keys, strict host keys and, for "jump" machines, the tunnel-only key."""
    ssh = cfg.get("ssh", {})
    known = os.path.expanduser(ssh.get("known_hosts", "~/.ssh/agent_known_hosts"))
    timeout = ssh.get("connect_timeout", 10)
    common = ["-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes", "-o", f"ConnectTimeout={timeout}",
              "-o", f"UserKnownHostsFile={known}", "-o", "StrictHostKeyChecking=yes"]
    cmd = ["ssh", "-i", os.path.expanduser(key)] + common
    if machine.get("jump"):
        # Through another machine with a key that may only open this one connection (permitopen).
        jump = ["ssh", "-i", os.path.expanduser(ssh.get("jump_key", "~/.ssh/agent_jump"))] + common + \
               ["-W", "%h:%p", machine["jump"]]
        cmd += ["-o", "ProxyCommand=" + " ".join(shlex.quote(x) for x in jump)]
    return cmd


def collect(machine, cfg, live=False, word=None, timeout=None):
    """Facts from one machine: locally for the coordinator's own machine, else over the restricted SSH key.
    live=True asks for the quick numbers only (home dashboard tiles) and keeps the SSH connection open for two
    minutes, so polling every few seconds doesn't log in again each time. word picks another section ("security")."""
    word = word or ("live" if live else "facts")
    stdin = None
    if machine.get("local"):
        cmd = [sys.executable, "-I", str(FACTS)] + ([word] if word != "facts" else [])
    elif machine.get("tailcat"):
        # A machine kept out of the lab (the gaming PC): no SSH; its tailcat server runs facts-tc.sh for each
        # connection (exec service), which reads one word and prints facts.py's JSON. Only this client's key
        # (and the laptop's) is allowed; the machine itself reaches nothing.
        if live and not lan_answers(machine):
            raise RuntimeError("switched off (no answer on the LAN)")
        cmd = tailcat_command(machine, cfg)
        stdin = word + "\n"
    else:
        cmd = ssh_command(machine, cfg, cfg.get("ssh", {}).get("key", "~/.ssh/agent_facts"))
        if live:
            sockets = Path.home() / ".ssh" / "agent-live"
            sockets.mkdir(mode=0o700, exist_ok=True)
            cmd += ["-o", "ControlMaster=auto", "-o", f"ControlPath={sockets}/%C", "-o", "ControlPersist=120"]
        cmd += [machine["ssh"], word]
    p = run(cmd, machine, capture_output=True, text=True, timeout=timeout or (30 if live else 120), input=stdin)
    if p.returncode != 0:
        raise RuntimeError((p.stderr.strip() or f"exit {p.returncode}")[-300:])
    if not p.stdout.strip():
        raise RuntimeError((p.stderr.strip() or "no answer")[-300:])
    return json.loads(p.stdout)


def wake(cfg, name):
    """Asks the always-on machine in config.json's "wake_via" (backupbox, on the same LAN) to send the magic packet;
    its facts.py only wakes machines listed in its own facts.json. Recorded as a run with one step."""
    by_name = {m["name"]: m for m in cfg["machines"]}
    m = by_name.get(name)
    if not m or not m.get("wake_via"):
        return False, f"{name}: not a machine with wake_via in config.json"
    via = by_name.get(m["wake_via"])
    if not via:
        return False, f"{name}: wake_via {m['wake_via']!r} is not in config.json"
    rec, st = Recorder("wake"), start()
    try:
        out = collect(via, cfg, word=f"wake {name}")
    except Exception as e:
        out = {"error": f"{type(e).__name__}: {e}"[:300]}
    ok = "sent" in out
    rec.step("wake", name, ok, st, input={"via": via["name"]}, output=out)
    msg = f"sent the wake packet to {name} from {via['name']}" if ok else f"could not wake {name}: {out.get('error')}"
    rec.finish("ok" if ok else "failed", msg, None)
    return ok, msg


POWER_WORDS = ("status", "on", "soft", "soft-force")


def power(cfg, name, action="status", source="command line", checked=False):
    """IPMI power through the always-on machine in config.json's "power_via" (backupbox): its facts.py asks the BMC with
    an operator-only account, and only for machines in its own facts.json. "on" and "soft" (a clean shutdown: a press
    of the power button) are recorded as "power" runs. "soft" first asks the machine what is running (work_on) and
    refuses while something is; "soft-force" switches it off anyway, after a person saw that list."""
    by_name = {m["name"]: m for m in cfg["machines"]}
    m = by_name.get(name)
    if action not in POWER_WORDS:
        return {"error": f"unknown power action {action!r}"}
    if action == "soft" and not checked and m:
        busy = work_on(cfg, m)
        if busy:
            return busy
    action = "soft" if action == "soft-force" else action
    if not m or not m.get("power_via"):
        return {"error": f"{name}: not a machine with power_via in config.json"}
    via = by_name.get(m["power_via"])
    if not via:
        return {"error": f"{name}: power_via {m['power_via']!r} is not in config.json"}
    rec, st = (Recorder("power"), start()) if action != "status" else (None, None)
    try:
        out = collect(via, cfg, word=f"power {name} {action}")
    except Exception as e:
        out = {"error": f"{type(e).__name__}: {e}"[:300]}
    if rec:
        ok = "error" not in out
        rec.step("power", name, ok, st, input={"via": via["name"], "action": action, "from": source}, output=out)
        word = "on" if action == "on" else "off"
        msg = (f"switched {name} {word} through {via['name']}" if out.get("sent") else f"{name} was already {word}") \
            if ok else f"could not switch {name} {word}: {out.get('error')}"
        rec.finish("ok" if ok else "failed", msg, None)
    return out


BOOT_MINUTES = 8


def just_switched(name, minutes=BOOT_MINUTES):
    """Was this machine switched on or off from here in the last few minutes (so it may still be starting or stopping)?"""
    since = (dt.datetime.now().astimezone() - dt.timedelta(minutes=minutes)).isoformat(timespec="seconds")
    try:
        db = sqlite3.connect(f"file:{DATA / 'agent.db'}?mode=ro", uri=True, timeout=5)
        try:
            return db.execute("SELECT 1 FROM runs WHERE job='power' AND status='ok' AND started >= ? AND summary LIKE ?",
                              (since, f"switched {name} %")).fetchone() is not None
        finally:
            db.close()
    except sqlite3.Error:
        return False


def collect_or_power(m, cfg):
    """Facts from a machine; when it can't be reached and it has power_via, whether it's simply switched off
    (an on-demand machine that shut itself down when idle) instead of broken."""
    try:
        return collect(m, cfg), None
    except Exception as e:
        err = f"{type(e).__name__}: {e}"
    f = {"error": err}
    if m.get("on_demand") and not m.get("power_via"):
        f["power"] = "off"   # switched on only when wanted (the gaming PC): unreachable is normal, not an alert
    elif m.get("power_via"):
        p = power(cfg, m["name"], "status")
        if p.get("power") == "off":
            f["power"] = "off"
        elif p.get("power") == "on":
            # a scheduled job may have switched it on a minute before the daily check
            f["power"] = "changing" if just_switched(m["name"]) else "on"
    return f, err


UPDATE_WORDS = ("status", "update", "restart", "restart-cancel", "poweroff", "restart-force", "poweroff-force",
                "sleep", "sleep-force")


def _work_lines(raw):
    """A machine's running_work list, made safe to show: strings only, printable, short, at most 7."""
    return ["".join(c if c.isprintable() else "?" for c in str(x))[:120] for x in (raw if isinstance(raw, list) else [])][:7]


def work_on(cfg, m):
    """None when nothing is running on this machine that a restart or power-off would cut short; else the error to show,
    with the list under "work". Asked through update_ctl.py's "work" word, so only machines with "updates" can say;
    when it can't be asked (an older update_ctl.py, no answer), that is said, so a person decides instead of a guess."""
    if not m.get("updates"):
        return None
    r = control(cfg, m["name"], "work")
    if "error" in r:
        why = "".join(c if c.isprintable() else "?" for c in str(r["error"]))[:120]
        return {"error": f"couldn't check what is running on {m['name']}", "work": [f"couldn't check: {why}"]}
    work = _work_lines(r.get("work"))
    if not work:
        return None
    return {"error": f"still working: {len(work)} thing{'s' * (len(work) != 1)} running", "work": work}


def lan_answers(machine):
    """Quick on/off check for a machine with "lan": {"ip", "mac"} in config.json, so a switched-off one costs a
    second instead of tailcat's ~10 s dial timeout. Pings the configured address and any address this machine's
    neighbour table holds for the MAC (DHCP may have moved it)."""
    lan = machine.get("lan")
    if not lan:
        return True
    ips = [lan.get("ip")]
    try:
        neigh = subprocess.run(["ip", "neigh"], capture_output=True, text=True, timeout=3).stdout
        ips += [line.split()[0] for line in neigh.splitlines()
                if lan.get("mac", "").lower() in line.lower() and "FAILED" not in line]
    except Exception:
        pass
    for ip in dict.fromkeys(x for x in ips if x):
        try:
            if subprocess.run(["ping", "-c", "1", "-W", "1", ip], capture_output=True, timeout=3).returncode == 0:
                return True
        except Exception:
            pass
    return False


def run(cmd, machine, **kw):
    """subprocess.run, but one tailcat connection at a time: each tailcat run is a new node with the same key,
    and two at once both fail after a ~10 s dial timeout (tested 2026-12-11). The lock file is shared by the
    dashboard, the timers and the command line."""
    if not machine.get("tailcat"):
        return subprocess.run(cmd, **kw)
    port = machine["tailcat"].get("forward")
    if port:   # the long-running forward (tailcat-<machine>-facts.service): one node, any number of connections
        if not lan_answers(machine):
            return subprocess.CompletedProcess([], 1, "", "switched off (no answer on the LAN)")
        p = forward_ask(port, kw.get("input") or "", kw.get("timeout", 60))
        if p.returncode and machine["tailcat"].get("unit"):
            # tailcat forward doesn't reconnect after the machine restarts: restart it once and ask again
            subprocess.run(["systemctl", "--user", "restart", machine["tailcat"]["unit"]], capture_output=True, timeout=30)
            time.sleep(3)
            p = forward_ask(port, kw.get("input") or "", kw.get("timeout", 60))
        return p
    lock = Path.home() / ".cache" / "agent-tailcat.lock"
    lock.parent.mkdir(exist_ok=True)
    with open(lock, "w") as fh:
        deadline = time.monotonic() + kw.get("timeout", 60)
        while True:
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > deadline:
                    raise TimeoutError("another tailcat connection is still running")
                time.sleep(0.1)
        return subprocess.run(cmd, **kw)


def forward_ask(port, text, timeout):
    """One word to the machine's facts-tc.sh through the local tailcat forward, as a subprocess-like result."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout) as c:
            c.settimeout(timeout)
            c.sendall(text.encode())
            c.shutdown(socket.SHUT_WR)
            out = b""
            while chunk := c.recv(65536):
                out += chunk
        return subprocess.CompletedProcess([], 0 if out else 1, out.decode(), "" if out else "no answer through the forward")
    except OSError as e:
        return subprocess.CompletedProcess([], 1, "", f"forward 127.0.0.1:{port}: {e}")


def tailcat_command(machine, cfg):
    """tailcat <address> for a machine reached through tailcat; the address (a secret) lives in a file."""
    addr = Path(os.path.expanduser(machine["tailcat"]["addr_file"])).read_text().strip()
    return [os.path.expanduser(cfg.get("tailcat_bin", "~/.local/bin/tailcat")), addr]


def control(cfg, name, word, source="command line"):
    """Updates and restarts through updates/update_ctl.py on the machine, with the agent_update key (which may run
    only that script). The machine needs "updates" in config.json: true, or {"ssh": "user@host"} for another
    address, e.g. 127.0.0.1 for the coordinator itself (the dashboard runs without the right to use sudo, so its
    own machine is reached over SSH too). Everything but status is recorded as an "updates" run."""
    m = next((m for m in cfg["machines"] if m["name"] == name), None)
    if word not in UPDATE_WORDS and word != "work":
        return {"error": f"unknown action {word!r}"}
    if word in ("poweroff", "poweroff-force") and m and m.get("power_via"):
        # A machine with a BMC (the GPU server): IPMI "soft" through backupbox, a press of the power button, so Debian
        # shuts down cleanly. Not while it's installing updates, and not while work runs unless the person said so.
        if m.get("updates") and control(cfg, name, "status").get("running"):
            return {"error": f"{name} is installing updates; switch it off once they're done"}
        if word == "poweroff":
            busy = work_on(cfg, m)
            if busy:
                return busy
        out = power(cfg, name, "soft", source=source, checked=True)
        if "error" in out:
            return out
        return {"done": "poweroff", "restart_at": None} if out.get("sent") else {"error": f"{name} is already off"}
    if not m or not m.get("updates"):
        return {"error": f"{name}: updates aren't set up for it (\"updates\" in config.json)"}
    u = m["updates"] if isinstance(m["updates"], dict) else {}
    target = {"ssh": u["ssh"], "jump": u.get("jump")} if u.get("ssh") else m
    stdin = None
    if m.get("tailcat"):   # no SSH there: the same words through tailcat (gpu/facts-tc.sh), status as update-status
        if word in ("status", "work") and not lan_answers(m):
            return {"error": "switched off (no answer on the LAN)"}
        cmd = tailcat_command(m, cfg)
        stdin = {"status": "update-status", "work": "update-work"}.get(word, word) + "\n"
    elif not target.get("ssh"):
        return {"error": f"{name}: give \"updates\": {{\"ssh\": \"user@127.0.0.1\"}} for the coordinator itself"}
    else:
        cmd = ssh_command(target, cfg, cfg.get("ssh", {}).get("update_key", "~/.ssh/agent_update")) + [target["ssh"], word]
    rec, st = (Recorder("updates"), start()) if word not in ("status", "work") else (None, None)
    try:
        p = run(cmd, m, capture_output=True, text=True, timeout=60, input=stdin)
        if p.returncode == 0:
            out = json.loads(p.stdout)
            if isinstance(out, dict) and "work" in out:   # shown on the page: from the machine, so cleaned first
                out["work"] = _work_lines(out["work"])
        elif "System is going down" in p.stderr:   # pam_nologin: a restart is planned on it or on the hop
            via = (target.get("jump") or "").rpartition("@")[2]
            out = {"error": f"can't log in: {'the hop through ' + via if via else name} is restarting; try again once it's back"}
        else:
            out = {"error": (p.stderr.strip() or f"exit {p.returncode}")[-300:]}
    except Exception as e:
        out = {"error": f"{type(e).__name__}: {e}"[:300]}
    if rec:
        ok = "error" not in out
        rec.step("action", name, ok, st, input={"action": word, "from": source}, output=out)
        what = {"update": "started updating", "restart": "planned a restart of", "restart-cancel": "cancelled the restart of",
                "poweroff": "planned a power-off of", "restart-force": "planned a restart (work still running) of",
                "poweroff-force": "planned a power-off (work still running) of", "sleep": "put to sleep:",
                "sleep-force": "put to sleep (work still running):"}[word]
        rec.finish("done" if ok else "failed", f"{what} {name}" if ok else f"{word} {name} failed: {out['error']}", None)
    return out


def check_url(u):
    """Status code and certificate expiry of one address."""
    out = {"name": u["name"], "url": u["url"]}
    req = urllib.request.Request(u["url"], method="GET", headers={"User-Agent": "home-agent/0.1"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            out["status"] = r.status
    except urllib.error.HTTPError as e:
        out["status"] = e.code
    except Exception as e:
        out["error"] = f"{type(e).__name__}: {e}"[:200]
    host, _, port = urllib.parse.urlsplit(u["url"]).netloc.partition(":")
    if u["url"].startswith("https://"):
        try:
            ctx = ssl.create_default_context()
            with socket.create_connection((host, int(port or 443)), timeout=10) as s:
                with ctx.wrap_socket(s, server_hostname=host) as t:
                    exp = dt.datetime.strptime(t.getpeercert()["notAfter"], "%b %d %H:%M:%S %Y %Z")
            out["cert_days_left"] = (exp.replace(tzinfo=dt.timezone.utc) - dt.datetime.now(dt.timezone.utc)).days
        except Exception as e:
            out["cert_error"] = f"{type(e).__name__}: {e}"[:200]
    v = u.get("version")   # {"url": address answering the running version, "github": "owner/repo"}
    if v and "error" not in out:
        try:
            out["version"] = str(get_json(v["url"])).strip().lstrip("v")
            rel = get_json(f"https://api.github.com/repos/{v['github']}/releases/latest")
            out["latest"], out["latest_date"] = rel["tag_name"].lstrip("v"), rel["published_at"][:10]
            out["update_hint"] = v.get("update_hint")
        except Exception as e:
            out["version_error"] = f"{type(e).__name__}: {e}"[:200]
    return out


def get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "home-agent/0.1", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.load(r)


def version_tuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", v)[:4])


# ---------- rules ----------

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def in_weekly_window(spec, now):
    """spec like "Sat 12:00 - Sun 19:00" (local time); True while now is inside it."""
    def minute(part):
        day, hm = part.split()
        h, m = hm.split(":")
        return DAYS.index(day[:3].lower()) * 1440 + int(h) * 60 + int(m)
    a, b = (minute(x.strip()) for x in spec.split("-"))
    cur = now.weekday() * 1440 + now.hour * 60 + now.minute
    return a <= cur < b if a <= b else cur >= a or cur < b


# The daily check's limits; config.json "limits" overrides any of them (the Settings tab edits them, settings.py).
DEFAULT_LIMITS = {"disk_warn": 85, "disk_crit": 95, "temp_warn": 75, "temp_crit": 85, "mem_free_warn_pct": 10,
                  "cert_warn_days": 21, "cert_crit_days": 7, "update_crit_days": 30, "ssh_fail_hour_warn": 300}

DOCKER_MISSING = re.compile(r"No such file or directory|FileNotFoundError|: not installed|executable file not found|command not found")


def docker_not_installed(dk) -> bool:
    """facts couldn't start the docker program at all: a machine without Docker, the same as no_docker: true.
    A Docker that is installed but broken (daemon down, no permission) still warns."""
    return isinstance(dk, dict) and bool(DOCKER_MISSING.search(str(dk.get("error", ""))))


def rules(machines_facts, url_results, cfg):
    """Plain checks with fixed limits. Each finding: severity, machine, what, detail."""
    t = {**DEFAULT_LIMITS, **cfg.get("limits", {})}
    out = []

    def add(sev, machine, what, detail=None):
        out.append({"severity": sev, "machine": machine, "what": what, "detail": detail})

    for m in cfg["machines"]:
        name = m["name"]
        f = machines_facts.get(name)
        if f is None or "error" in f:
            if (f or {}).get("power") in ("off", "changing"):   # on-demand machine: off, starting or shutting down on purpose
                add("info", name, "on demand")
            else:
                add("critical", name, "unreachable", (f or {}).get("error"))
            continue
        # backup drives: must be attached in "backup_drive_hours" (else critical); attached is fine in the wider
        # "backup_drive_attach_ok" (plugged in early, the eject's retry), and outside it gets a "still attached" warning
        window = m.get("backup_drive_hours")
        now = dt.datetime.now()
        drive_due = in_weekly_window(window, now) if window else True
        attach_ok = m.get("backup_drive_attach_ok") or window
        drive_may = in_weekly_window(attach_ok, now) if attach_ok else True
        s = f.get("system", {})
        if s.get("reboot_required"):
            add("warning", name, "restart needed for updates")
        if s.get("mem_total_gb") and s.get("mem_available_gb", 0) / s["mem_total_gb"] * 100 < t["mem_free_warn_pct"]:
            add("warning", name, "low free memory", f"{s['mem_available_gb']} of {s['mem_total_gb']} GB free")
        if s.get("cpus") and s.get("load") and s["load"][1] > s["cpus"] * 1.5:
            add("warning", name, "high load", f"5-min load {s['load'][1]} on {s['cpus']} CPUs")
        for d in f.get("disks") if isinstance(f.get("disks"), list) else []:
            pct = d.get("used_pct")
            if pct is None:
                continue
            if pct >= t["disk_crit"]:
                add("critical", name, f"disk {d['mount']} almost full", f"{pct}% used, {d['free_gb']} GB free")
            elif pct >= t["disk_warn"]:
                add("warning", name, f"disk {d['mount']} filling up", f"{pct}% used, {d['free_gb']} GB free")
        for tmp in f.get("temperatures") if isinstance(f.get("temperatures"), list) else []:
            if tmp["max_c"] >= t["temp_crit"]:
                add("critical", name, f"{tmp['sensor']} very hot", f"{tmp['max_c']} °C")
            elif tmp["max_c"] >= t["temp_warn"]:
                add("warning", name, f"{tmp['sensor']} hot", f"{tmp['max_c']} °C")
        dk = f.get("docker")
        if isinstance(dk, dict) and "error" in dk and not m.get("no_docker") and not docker_not_installed(dk):
            add("warning", name, "can't read Docker", dk["error"])
        for c in dk if isinstance(dk, list) else []:
            expected_stopped = any(fnmatch.fnmatch(c["name"], p) for p in m.get("expect_stopped", []))
            if c.get("restart_loop"):
                add("critical", name, f"container {c['name']} keeps restarting", c["status"])
            elif c["state"] != "running" and not expected_stopped:
                add("critical", name, f"container {c['name']} is not running", c["status"])
            elif c.get("health") == "unhealthy":
                add("warning", name, f"container {c['name']} unhealthy", c["status"])
            # "no_internet" in config.json: containers on an internal network, cut off on purpose
            if c.get("dns") in ("none", "failed") and c.get("name") not in m.get("no_internet", []):
                add("critical", name, f"container {c['name']} can't look up addresses",
                    ("no DNS server" if c["dns"] == "none" else "lookups fail")
                    + f"; it probably started before the DNS settings existed at boot. Fix: docker restart {c['name']}"
                    + " (for good: setup-boot-order.sh in the Spear repo)")
        for u in f.get("failed_units") if isinstance(f.get("failed_units"), list) else []:
            add("critical", name, f"service {u} failed")
        up = f.get("updates")
        if isinstance(up, dict) and "error" not in up:
            if up.get("security"):
                add("warning", name, f"{up['security']} security update(s) waiting", ", ".join(up.get("examples", [])))
            elif up.get("upgradable", 0) >= 20:
                add("info", name, f"{up['upgradable']} updates waiting")
            if up.get("auto") is False and m.get("updates"):
                add("warning", name, "automatic security updates are off", "run install-updates.sh on it again")
            last = up.get("last")
            if isinstance(last, dict) and last.get("ok") is False:
                add("warning", name, "the last update failed",
                    f"exit {last.get('exit')} at {last.get('finished')}; log: /var/lib/home-update/last.log")
        for b in f.get("backups") if isinstance(f.get("backups"), list) else []:
            if "error" in b:
                add("warning", name, f"backup log {b['name']} unreadable", b["error"])
            elif b.get("failed"):
                add("critical", name, f"backup {b['name']} failed", b.get("last_line"))
            elif b["age_hours"] > b["max_age_hours"]:
                add("warning", name, f"backup {b['name']} is late",
                    f"last ran {b['age_hours'] / 24:.1f} days ago: {b.get('last_line', '')}")
        for d in f.get("smart") if isinstance(f.get("smart"), list) else []:
            label = f"drive {d.get('name')}"
            if d.get("state") == "error":
                add("warning", name, f"can't read {label} health", d.get("error"))
            elif d.get("state") == "not connected":
                if d.get("name") in m.get("backup_drives", []) and drive_due:
                    add("critical", name, f"{label} not connected", "backups are kept on it: they will fail until it's back"
                        + (f" (it should be attached {window})" if window else ""))
                elif d.get("name") in m.get("backup_drives", []):
                    add("info", name, "backup drive disconnected")   # as planned: it's attached for the weekly backups
                else:
                    add("info", name, f"{label} not connected")
            elif d.get("state") == "ok":
                if window and not drive_may and d.get("name") in m.get("backup_drives", []):
                    add("warning", name, f"{label} is still attached",
                        f"it should be off outside {attach_ok}, so a problem on {name} can't reach the backups;"
                        " check `sudo backup-drive status` (the Sunday eject refuses while the drive is in use)")
                bad = {k: d.get(k) or 0 for k in ("reallocated", "pending", "uncorrectable", "reported_uncorrect", "media_errors")}
                if not d.get("passed"):
                    add("critical", name, f"{label} says it is failing (SMART)", "copy what matters off it now")
                if any(bad.values()):
                    add("critical", name, f"{label} has bad sectors",
                        ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in bad.items() if v)
                        + ": an early sign of failure; make sure its data has another copy")
                tc = d.get("temp_c")
                nvme = "wear_pct" in d   # NVMe drives run hotter than hard drives; their own limits
                hot, very_hot = (70, 80) if nvme else (55, 60)
                if isinstance(tc, (int, float)) and tc >= very_hot:
                    add("critical", name, f"{label} very hot", f"{tc} °C")
                elif isinstance(tc, (int, float)) and tc >= hot:
                    add("warning", name, f"{label} hot", f"{tc} °C")
                if isinstance(d.get("wear_pct"), (int, float)) and d["wear_pct"] >= 80:
                    add("warning", name, f"{label} is {d['wear_pct']}% worn", "plan a replacement before it reaches 100%")
        for b in f.get("backup_dirs") if isinstance(f.get("backup_dirs"), list) else []:
            if not b.get("ok") and drive_due:
                add("critical", name, f"backup destination {b['name']} missing or empty",
                    f"{b['path']}: is its drive connected and mounted?" + (f" ({b['error']})" if b.get("error") else ""))
    down = {m["name"] for m in cfg["machines"]
            if machines_facts.get(m["name"]) is None or "error" in machines_facts[m["name"]]}
    for u in url_results:
        if u.get("machine") in down:
            # Same outage as "<machine> unreachable": don't report it twice.
            for f in out:
                if f["machine"] == u["machine"] and f["what"] == "unreachable":
                    f["detail"] = (f["detail"] or "") + f"; {u['name']} is down with it"
            continue
        if "error" in u:
            add("critical", None, f"{u['name']} not answering", u["error"])
        elif u.get("status", 0) >= 400:
            add("critical", None, f"{u['name']} answers {u['status']}", u["url"])
        if "version_error" in u:
            add("warning", u.get("machine"), f"{u['name']} version check failed", u["version_error"])
        elif "latest" in u and version_tuple(u["version"]) < version_tuple(u["latest"]):
            days = (dt.date.today() - dt.date.fromisoformat(u["latest_date"])).days
            add("critical" if days >= t["update_crit_days"] else "warning", u.get("machine"),
                f"{u['name']} out of date",
                f"running {u['version']}, {u['latest']} came out {u['latest_date']} ({days} days ago)"
                + (f": {u['update_hint']}" if u.get("update_hint") else ""))
        if "cert_days_left" in u:
            if u["cert_days_left"] <= t["cert_crit_days"]:
                add("critical", None, f"{u['name']} certificate expires in {u['cert_days_left']} days")
            elif u["cert_days_left"] <= t["cert_warn_days"]:
                add("warning", None, f"{u['name']} certificate expires in {u['cert_days_left']} days")
    out.sort(key=lambda x: (SEVERITY_ORDER[x["severity"]], x["machine"] or "", x["what"]))
    return out


def drive_rules(drives):
    """Drive health from Beszel (beszel.drives): failed self-check, bad sectors, NVMe wear and errors, heat."""
    out = []
    for d in drives or []:
        def add(sev, what, detail):
            out.append({"severity": sev, "machine": d["machine"], "what": f"{d['model']} {what}", "detail": detail})
        a = d["attrs"]
        num = lambda k: a.get(k) if isinstance(a.get(k), (int, float)) else 0   # noqa: E731
        if d.get("state") and str(d["state"]).upper() not in ("PASSED", "OK"):
            add("critical", "says it is failing", f"its own health check reports {d['state']}: copy what's on it now")
        bad = {k: num(k) for k in ("Reallocated_Sector_Ct", "Current_Pending_Sector", "Offline_Uncorrectable")}
        if any(bad.values()):
            add("critical" if bad["Current_Pending_Sector"] or bad["Offline_Uncorrectable"] or
                bad["Reallocated_Sector_Ct"] >= 100 else "warning", "has bad sectors",
                ", ".join(f"{k.replace('_', ' ').lower()} {v}" for k, v in bad.items() if v))
        if num("MediaErrors"):
            add("warning", "has media errors", f"{num('MediaErrors')} so far")
        used = num("PercentageUsed")
        if used >= 80:
            add("critical" if used >= 95 else "warning", "is wearing out", f"{used}% of its rated writes used")
        if "AvailableSpare" in a and num("AvailableSpare") <= num("AvailableSpareThreshold"):
            add("critical", "is out of spare blocks", f"spare {num('AvailableSpare')}%")
        hot = 70 if d.get("type") == "nvme" else 55
        if isinstance(d.get("temp"), (int, float)) and d["temp"] >= hot:
            add("warning", "is running hot", f"{d['temp']} °C")
    return out


# ---------- security (machines with "security" in config.json, e.g. the public relay) ----------

TAILNET = ["100.64.0.0/10", "fd7a:115c:a1e0::/48"]


def ssh_allowed(ip, machine):
    """Logins from the tailnet, plus the machine's security.allowed_ssh_from list, are expected."""
    nets = TAILNET + (machine.get("security") or {}).get("allowed_ssh_from", [])
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return any(a in ipaddress.ip_network(n, strict=False) for n in nets)


def security_rules(machines_facts, cfg):
    t = {**DEFAULT_LIMITS, **cfg.get("limits", {})}
    out = []

    def add(sev, machine, what, detail=None):
        out.append({"severity": sev, "machine": machine, "what": what, "detail": detail})

    for m in [m for m in cfg["machines"] if "security" in m]:
        name = m["name"]
        f = machines_facts.get(name)
        if f is None or "error" in f:
            add("critical", name, "unreachable", (f or {}).get("error"))
            continue
        sec = f.get("security") or {"error": "no security section"}
        if "error" in sec:
            add("warning", name, "can't read security facts", sec["error"])
            continue
        ssh = sec.get("ssh") or {}
        if "error" in ssh:
            add("warning", name, "can't read SSH logins", ssh["error"])
        else:
            unknown = [a for a in ssh.get("accepted", []) if not ssh_allowed(a["ip"], m)]
            if unknown:
                add("critical", name, "SSH login from an unknown address",
                    "; ".join(f"{a['user']} from {a['ip']} ({a['method']}) at "
                              f"{dt.datetime.fromtimestamp(a['ts']).astimezone():%a %H:%M}" for a in unknown[-5:])
                    + ". If it wasn't you, cut the relay off now (OVH panel) and check it.")
            if ssh.get("failed_last_hour", 0) >= t["ssh_fail_hour_warn"]:
                add("warning", name, "many SSH login attempts",
                    f"{ssh['failed_last_hour']} in the last hour from {ssh.get('addresses')} addresses (24 h)")
        fw = sec.get("firewall")
        if isinstance(fw, dict) and "error" in fw:
            add("warning", name, "can't read firewall counters", fw["error"])
    out.sort(key=lambda x: (SEVERITY_ORDER[x["severity"]], x["machine"] or "", x["what"]))
    return out


# ---------- model (optional) ----------

PROMPT = """You check a small home lab for its owner. Below are FINDINGS (already detected by fixed rules) and
FACTS (raw data). Write a short morning report in plain English:
1. One line: everything fine, or how many things need attention.
2. Each finding that matters, most serious first: what is wrong, on which machine, and the next step to take.
3. Anything odd in the FACTS that the rules missed (only if clearly worth it).
Use only what is in the data; if you are unsure, say so. No more than 15 lines."""


def ask_model(model, findings, facts, rec):
    """Ollama's chat API (local model on the GPU machine). Returns the text, or None if it fails."""
    body = {
        "model": model["name"], "stream": False, "options": {"temperature": 0.2},
        "messages": [
            {"role": "system", "content": PROMPT},
            {"role": "user", "content": "FINDINGS:\n" + json.dumps(findings, ensure_ascii=False)
             + "\n\nFACTS:\n" + json.dumps(facts, ensure_ascii=False)},
        ],
    }
    st = start()
    try:
        req = urllib.request.Request(model["url"].rstrip("/") + "/api/chat", data=json.dumps(body).encode(),
                                     headers={"content-type": "application/json"})
        with urllib.request.urlopen(req, timeout=model.get("timeout", 300)) as r:
            resp = json.load(r)
        text = resp["message"]["content"].strip()
        rec.step("model", model["name"], True, st, input=body, output=text,
                 tokens_in=resp.get("prompt_eval_count"), tokens_out=resp.get("eval_count"))
        return text
    except Exception as e:
        rec.step("model", model["name"], False, st, input=body, output=f"{type(e).__name__}: {e}")
        return None


# ---------- jobs ----------

def report_text(findings, url_results, machines_facts, cfg, model_text):
    when = dt.datetime.now().strftime("%a %Y-%m-%d %H:%M")
    crit = [f for f in findings if f["severity"] == "critical"]
    warn = [f for f in findings if f["severity"] == "warning"]
    head = "All good." if not crit and not warn else f"{len(crit)} critical, {len(warn)} warning(s)."
    lines = [f"# Server check, {when}", "", f"**{head}**", ""]
    if model_text:
        lines += ["## Summary (model)", "", model_text, ""]
    if findings:
        lines += ["## Findings", ""]
        for f in findings:
            where = f" ({f['machine']})" if f.get("machine") else ""
            lines.append(f"- **{f['severity']}**{where}: {f['what']}" + (f" — {f['detail']}" if f.get("detail") else ""))
        lines.append("")
    lines += ["## Machines", "", "| Machine | Up | Load | Free memory | Fullest disk | Hottest | Containers |",
              "|---|---|---|---|---|---|---|"]
    for m in cfg["machines"]:
        f = machines_facts.get(m["name"])
        if not f or "error" in f:
            lines.append(f"| {m['name']} | " + ({"off": "off (on demand)", "changing": "starting or shutting down"}.get((f or {}).get("power"))
                                                    or "**unreachable**")
                         + " | | | | | |")
            continue
        s = f.get("system", {})
        disks = [d for d in f.get("disks", []) if isinstance(d, dict) and "used_pct" in d]
        fullest = max(disks, key=lambda d: d["used_pct"], default=None)
        temps = f.get("temperatures") if isinstance(f.get("temperatures"), list) else []
        hottest = max(temps, key=lambda x: x["max_c"], default=None)
        dk = f.get("docker") if isinstance(f.get("docker"), list) else []
        running = sum(1 for c in dk if c["state"] == "running")
        lines.append(
            f"| {m['name']} | {s.get('uptime_hours', '?')} h | {s.get('load', ['?'] * 3)[1]} | "
            f"{s.get('mem_available_gb', '?')}/{s.get('mem_total_gb', '?')} GB | "
            + (f"{fullest['mount']} {fullest['used_pct']}%" if fullest else "?") + " | "
            + (f"{hottest['max_c']} °C" if hottest else "?") + f" | {running}/{len(dk)} running |"
        )
    if url_results:
        lines += ["", "## Addresses", "", "| Service | Status | Certificate |", "|---|---|---|"]
        for u in url_results:
            status = u.get("status", u.get("error", "?"))
            cert = f"{u['cert_days_left']} days left" if "cert_days_left" in u else u.get("cert_error", "")
            lines.append(f"| {u['name']} | {status} | {cert} |")
    return "\n".join(lines) + "\n"


def server_check(cfg):
    rec = Recorder("server-check")
    try:
        out = _server_check(cfg, rec)
    except Exception as e:
        rec.step("note", None, False, start(), output=f"crashed: {type(e).__name__}: {e}")
        rec.finish("failed", f"crashed: {type(e).__name__}", None)
        raise
    if cfg.get("disk_scan", True):
        try:
            disk_scan(cfg)   # its own run; the Disks tab shows what grew since the day before
        except Exception as e:
            print(f"disk scan: {type(e).__name__}: {e}", file=sys.stderr)
    return out


def disk_scan(cfg, names=None):
    """Each machine's disk scan into data/disk.db (coordinator/disks.py), as a "disk-scan" run."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import disks
    return disks.disk_scan(cfg, names)


LAST_FACTS = {}   # the machines' facts from the latest server check in this process (backup_report reads them)


def _server_check(cfg, rec):
    machines_facts = LAST_FACTS
    machines_facts.clear()

    def one(m):
        st = start()
        f, err = collect_or_power(m, cfg)
        if f.get("power") in ("off", "changing"):
            err = None   # off on purpose: not a failed step
        return st, int((time.monotonic() - st[1]) * 1000), f, err

    def url(u):
        st = start()
        r = check_url(u)
        return st, int((time.monotonic() - st[1]) * 1000), r

    with cf.ThreadPoolExecutor(max_workers=8) as pool:
        machine_jobs = [(m, pool.submit(one, m)) for m in cfg["machines"]]
        url_jobs = [(u, pool.submit(url, u)) for u in cfg.get("urls", [])]
        for m, j in machine_jobs:
            st, ms, f, err = j.result()
            machines_facts[m["name"]] = f
            rec.step("collect", m["name"], err is None, st, output=err or f, ms=ms)
        url_results = []
        for u, j in url_jobs:
            st, ms, r = j.result()
            r["machine"] = u.get("machine")
            url_results.append(r)
            rec.step("check", u["name"], "error" not in r, st, input=u["url"], output=r, ms=ms)

    st = start()
    findings = rules(machines_facts, url_results, cfg)
    try:
        import beszel   # drive health from the Beszel agents (None when Beszel isn't set up or can't be reached)
        findings += drive_rules(beszel.drives(cfg))
    except Exception as e:   # never let it stop the check
        rec.step("note", None, False, start(), output=f"drive health not read: {e}")
    for f in findings:
        rec.finding(f)
    rec.step("rules", None, True, st, output=findings)

    model_text = None
    if cfg.get("model"):
        model_text = ask_model(cfg["model"], findings, machines_facts, rec)
    else:
        rec.step("note", None, True, start(), output="no model configured: report written from the rules only")

    st = start()
    text = report_text(findings, url_results, machines_facts, cfg, model_text)
    path = DATA / "reports" / f"{dt.datetime.now():%Y-%m-%d_%H%M}-server-check.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    rec.step("report", str(path), True, st, output=text)

    alert_changes(cfg, rec, "server-check", findings)

    crit = sum(1 for f in findings if f["severity"] == "critical")
    warn = sum(1 for f in findings if f["severity"] == "warning")
    summary = "all good" if not crit and not warn else f"{crit} critical, {warn} warning"
    rec.finish("done", summary, path)
    return rec.run_id, summary, path


def _ago(hours):
    if hours is None:
        return "age unknown"
    return f"{round(hours * 60)} min ago" if hours < 1 else f"{round(hours)} h ago" if hours < 48 else \
        f"{round(hours / 24)} days ago"


def backup_lines(machines_facts):
    """One short status per backup log in the facts, and whether any needs a look."""
    parts, bad = [], False
    for machine, f in machines_facts.items():
        logs = (f or {}).get("backups") if isinstance(f, dict) else None   # facts.py's backup_logs(), as "backups"
        for b in logs if isinstance(logs, list) else []:
            if not isinstance(b, dict):
                continue
            last, age = b.get("last_line") or "", b.get("age_hours")
            if b.get("error"):
                state, bad = f"log unreadable ({b['error'][:60]})", True
            elif b.get("failed"):
                state, bad = "FAILED", True
            elif " installed" in last:
                state = "not run yet"
            elif age is not None and age > b.get("max_age_hours", 192):
                state, bad = "OVERDUE", True
            else:
                state = "ok"
            parts.append(f"{b.get('name', '?')} on {machine}: {state}, {_ago(age)}")
    return parts, bad


def backup_report(cfg):
    """The server check (fresh facts for the dashboard, phone alerts on new problems), then one Room message
    about the backups. Run by agent-backup-report.timer on Sunday after backupbox's 10:00 restore test."""
    run_id, summary, path = server_check(cfg)
    parts, bad = backup_lines(LAST_FACTS)
    head = "Backups need a look" if bad else "Backups all ok"
    text = f"{head} (weekly report, server check: {summary}). " + ("; ".join(parts) if parts else "no backup logs found.")
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import room
    if report_on(cfg, "backup-report"):
        room.post(room.connect(DATA / "room.db"), "backup-report", text)
    try:
        weekly_digest(cfg, summary)
    except Exception as e:   # the digest must never break the backup report
        sys.stderr.write(f"weekly digest not sent: {e}\n")
    return run_id, head, path


def digest_text(cfg, facts, check_summary, drives):
    """The Sunday digest for the phone: backups, drives, problems, machines, space, updates; one line each."""
    _, bad = backup_lines(facts)
    lines = []
    logs = [(m, b) for m, f in facts.items() if isinstance(f, dict)
            for b in (f.get("backups") if isinstance(f.get("backups"), list) else []) if isinstance(b, dict)]
    def b_bad(b):
        return b.get("error") or b.get("failed") or (" installed" not in (b.get("last_line") or "")
                                                      and (b.get("age_hours") or 0) > b.get("max_age_hours", 192))
    worse = [f"{b.get('name', '?')} ({m})" for m, b in logs if b_bad(b)]
    lines.append(f"⚠️ Backups: {len(worse)} of {len(logs)} need a look: " + ", ".join(worse) if worse
                 else f"✅ Backups: all {len(logs)} ok")
    if drives is None:
        lines.append("❔ Drives: health not read this week")
    else:
        sick = drive_rules(drives)
        lines.append("⚠️ Drives: " + "; ".join(f"{d['what']} ({d['machine']})" for d in sick) if sick
                     else f"✅ Drives: all {len(drives)} healthy")
    lines.append("✅ No open problems" if check_summary == "all good" else f"⚠️ Problems: {check_summary} (dashboard)")
    up = [n for n, f in facts.items() if isinstance(f, dict) and "error" not in f and f.get("power") not in ("off", "changing")]
    rest = [n for n in facts if n not in up]
    lines.append(f"🖥 Up: {', '.join(up) or 'none'}" + (f"; off or asleep: {', '.join(rest)}" if rest else ""))
    disks = [(d.get("used_pct") or 0, n, d.get("mount")) for n, f in facts.items() if isinstance(f, dict)
             for d in (f.get("disks") or []) if isinstance(d, dict)]
    if disks:
        full = sorted(disks, reverse=True)
        tight = [f"{n} {m} {p:.0f}%" for p, n, m in full if p >= 80]
        lines.append("⚠️ Space getting tight: " + ", ".join(tight) if tight
                     else f"💾 Space: fine (fullest is {full[0][1]} {full[0][2]} at {full[0][0]:.0f}%)")
    waiting = {n: (f.get("updates") or {}).get("upgradable") or 0 for n, f in facts.items()
               if isinstance(f, dict) and isinstance(f.get("updates"), dict)}
    waiting = {n: c for n, c in waiting.items() if c}
    lines.append("🔄 Updates waiting: " + ", ".join(f"{n} {c}" for n, c in waiting.items()) if waiting
                 else "🔄 System updates: all up to date")
    title = "Home lab this week: " + ("something needs a look" if bad or worse or check_summary != "all good"
                                       else "all good")
    return title, "\n".join(lines)


def weekly_digest(cfg, check_summary):
    """After the Sunday backup report: one friendly phone message (Telegram), unless "reports" turns "digest" off."""
    if not report_on(cfg, "digest") or not channels(cfg.get("alerts") or {}):
        return None
    try:
        import beszel
        drives = beszel.drives(cfg)
    except Exception:
        drives = None
    title, body = digest_text(cfg, LAST_FACTS, check_summary, drives)
    deliver(cfg.get("alerts") or {}, [(title, body, False, "🏠")], click=(cfg.get("alerts") or {}).get("dashboard_url"))
    return title


def leftover_report(cfg):
    """What could be deleted on each machine, as one Room message (leftovers.py). Only looks, and wakes nothing.
    Run by agent-leftover-report.timer once a quarter."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import leftovers
    import room
    rec = Recorder("leftover-report")
    try:
        def one(m):
            st = start()
            try:
                f = collect(m, cfg, word="leftovers")
                return m, st, f.get("leftovers") or "its facts program doesn't know this yet", None
            except Exception as e:
                return m, st, "off or not answering", f"{type(e).__name__}: {e}"

        found = {}
        with cf.ThreadPoolExecutor(max_workers=8) as pool:
            for m, st, left, err in pool.map(one, cfg["machines"]):
                found[m["name"]] = left
                rec.step("collect", m["name"], isinstance(left, dict), st, output=err or left)
        head, text = leftovers.report(found, cfg.get("keep_images") or leftovers.KEEP_IMAGES)
        rec.step("report", "Room", True, start(), output=text)
        if report_on(cfg, "leftover-report"):
            room.post(room.connect(DATA / "room.db"), "leftover-report", text)
        rec.finish("done", head, None)
        return rec.run_id, head, None
    except Exception as e:
        rec.step("note", None, False, start(), output=f"crashed: {type(e).__name__}: {e}")
        rec.finish("failed", f"crashed: {type(e).__name__}", None)
        raise


def app_security_report(cfg):
    """Collects each Docker machine's weekly image scan (facts word app-scans), asks for each app's newest release, and
    posts one Room message (app_security.py). Changes nothing and wakes nothing; a machine that's off keeps its last
    results. Run by agent-app-security.timer on Saturday, after the machines' own scans at 03:30."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import app_security
    import room
    rec = Recorder("app-security")
    try:
        def one(m):
            st = start()
            try:
                return m, st, collect(m, cfg, word="app-scans").get("app_scans") or {"error": "facts too old"}, None
            except Exception as e:
                return m, st, None, f"{type(e).__name__}: {e}"

        scans = app_security.load("app-scans.json")
        with cf.ThreadPoolExecutor(max_workers=8) as pool:
            for m, st, got, err in pool.map(one, [m for m in cfg["machines"] if not m.get("no_docker")]):
                ok = isinstance(got, dict) and "error" not in got
                rec.step("collect", m["name"], ok, st, output=err or got)
                if isinstance(got, dict) and (ok or not isinstance(scans.get(m["name"]), dict)
                                              or "error" in scans[m["name"]]):
                    scans[m["name"]] = got   # a failed answer doesn't hide last week's results
        st = start()
        versions = app_security.fetch_versions(cfg.get("app_sources"), app_security.load("app-versions.json").get("releases"))
        rec.step("check", "newest releases", True, st, output=versions)
        for name, data in (("app-scans.json", scans), ("app-versions.json", versions)):
            tmp = DATA / (name + ".new")
            tmp.write_text(json.dumps(data, indent=1))
            tmp.replace(DATA / name)
        with sqlite3.connect(f"file:{DATA / 'agent.db'}?mode=ro", uri=True) as con:
            rows = app_security.app_rows(app_security.running_containers(con), versions["releases"], scans,
                                         cfg.get("app_sources"))
        head, text = app_security.report(rows, scans)
        rec.step("report", "Room", True, start(), output=text)
        if report_on(cfg, "app-security"):
            room.post(room.connect(DATA / "room.db"), "app-security", text)
        rec.finish("done", head, None)
        return rec.run_id, head, None
    except Exception as e:
        rec.step("note", None, False, start(), output=f"crashed: {type(e).__name__}: {e}")
        rec.finish("failed", f"crashed: {type(e).__name__}", None)
        raise


CHANGES = DATA / "changes.json"
TAILSCALE_OAUTH = Path.home() / ".config" / "agent-dashboard" / "tailscale-oauth.json"   # optional, read-only client


def change_findings(cfg, rec):
    """The break-in check (changes.py): every machine that answers reports its accounts, keys, logins, services...
    (facts.py "changes"), the tailnet its devices; anything new since the owner approved is a finding. Machines that
    are switched off or kept out of the lab (tailcat) are skipped: the daily check reports machines that are down."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))   # python3 -I leaves the script's folder out
    import changes
    out = []

    def one(m):
        st = start()
        try:
            return m, st, collect(m, cfg, word="changes", timeout=90).get("changes") or {}, None
        except Exception as e:
            return m, st, None, f"{type(e).__name__}: {e}"

    machines = [m for m in cfg["machines"] if not m.get("tailcat")]
    with cf.ThreadPoolExecutor(max_workers=4) as pool:
        for m, st, rep, err in pool.map(one, machines):
            if err is None and "error" in rep:
                err = rep["error"]
            rec.step("collect", m["name"], err is None, st, input="changes",
                     output=err or {k: len(v) for k, v in (rep.get("items") or {}).items()})
            if err is None:
                out += changes.compare(CHANGES, m["name"], rep)
    st = start()
    tn = changes.read_tailnet(TAILSCALE_OAUTH)
    rec.step("collect", "tailnet", not tn.get("errors"), st, input=f"devices ({tn.get('source')})",
             output=tn.get("errors") or {"devices": len((tn.get("items") or {}).get("devices", []))})
    if tn.get("errors"):
        out.append({"severity": "warning", "machine": "tailnet", "what": "can't read the tailnet's devices",
                    "detail": tn["errors"].get("devices")})
    out += changes.compare(CHANGES, "tailnet", tn)
    return out


def post_new_changes(rec, findings):
    """One Room message when a change finding is new or lists something new (not again every 15 minutes)."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))   # python3 -I leaves the script's folder out
    import changes
    import room
    mine = [f for f in findings if f["what"] in changes.WHAT_PREFIX_LIST or f["what"] == "tailnet device key or name changed"]
    if not mine:
        return
    prev = rec.db.execute("SELECT MAX(id) FROM runs WHERE job = 'security-check' AND status = 'done' AND id < ?",
                          (rec.run_id,)).fetchone()[0]
    before = set(rec.db.execute("SELECT machine, what, detail FROM findings WHERE run_id = ?", (prev,))) if prev else set()
    new = [f for f in mine if (f["machine"], f["what"], f["detail"]) not in before]
    if not new:
        return
    text = "Break-in check: something changed since you approved it.\n" + "\n".join(
        f"• {f['machine']}: {f['what']} ({f['detail']})" for f in new) + \
        "\nIf it was you, press \"That was me\" on the dashboard. If not, leave the machine as it is and look into it (or ask in the Room) first."
    try:
        room.post(room.connect(DATA / "room.db"), "security-check", text[:3900])
    except Exception as e:
        rec.step("note", None, False, start(), output=f"room post failed: {type(e).__name__}: {e}")


def security_check(cfg):
    rec = Recorder("security-check")
    try:
        machines = [m for m in cfg["machines"] if "security" in m]
        facts = {}

        def one(m):
            st = start()
            try:
                return m, st, collect(m, cfg, word="security"), None
            except Exception as e:
                return m, st, {"error": f"{type(e).__name__}: {e}"}, f"{type(e).__name__}: {e}"

        with cf.ThreadPoolExecutor(max_workers=4) as pool:
            for m, st, f, err in pool.map(one, machines):
                facts[m["name"]] = f
                rec.step("collect", m["name"], err is None, st, input="security", output=err or f)
        st = start()
        findings = security_rules(facts, cfg)
        rec.step("rules", None, True, st, output=findings)
        findings += change_findings(cfg, rec)
        findings.sort(key=lambda x: (SEVERITY_ORDER[x["severity"]], x["machine"] or "", x["what"]))
        for f in findings:
            rec.finding(f)
        alert_changes(cfg, rec, "security-check", findings)
        post_new_changes(rec, findings)
        crit = sum(1 for f in findings if f["severity"] == "critical")
        warn = sum(1 for f in findings if f["severity"] == "warning")
        summary = "all good" if not crit and not warn else f"{crit} critical, {warn} warning"
        rec.finish("done", summary, None)
        return rec.run_id, summary, None
    except Exception as e:
        rec.step("note", None, False, start(), output=f"crashed: {type(e).__name__}: {e}")
        rec.finish("failed", f"crashed: {type(e).__name__}", None)
        raise


# ---------- phone alerts (Telegram, ntfy) ----------

def finding_key(machine, what):
    """Same problem across runs, even when a number in it changes ("certificate expires in 6 days" -> 5)."""
    return (machine or "", "".join("#" if ch.isdigit() else ch for ch in what))


def _post(url, data, headers):
    try:
        req = urllib.request.Request(url, data=data, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=15):
            return None
    except urllib.error.HTTPError as e:
        return f"HTTP {e.code}: {e.read()[:200].decode(errors='replace')}"
    except Exception as e:
        # The URL may hold a secret (bot token, topic): keep only the error type and reason.
        return f"{type(e).__name__}: {getattr(e, 'reason', '')}"[:200]


def channels(alerts):
    out = []
    if (alerts.get("telegram") or {}).get("bot_token") and alerts["telegram"].get("chat_id"):
        out.append("telegram")
    if alerts.get("ntfy_url"):
        out.append("ntfy")
    return out


def notify(alerts, channel, title, message, urgent=False, icon="", click=None):
    """Send one notification on one channel. Returns None if sent, else the error text (never the secret)."""
    if channel == "telegram":
        tg = alerts["telegram"]
        text = f"{icon} {title}".strip() + "\n" + message + (f"\n\n{click}" if click else "")
        body = {"chat_id": tg["chat_id"], "text": text[:4000], "disable_web_page_preview": True,
                "disable_notification": False}
        return _post(f"https://api.telegram.org/bot{tg['bot_token']}/sendMessage", json.dumps(body).encode(),
                     {"content-type": "application/json"})
    headers = {"Title": title.encode("utf-8").decode("latin-1", "replace"),
               "Priority": "high" if urgent else "default",
               "Tags": {"🚨": "rotating_light", "✅": "white_check_mark", "⚠️": "warning"}.get(icon, "")}
    if click:
        headers["Click"] = click
    return _post(alerts["ntfy_url"], message.encode(), headers)


def alert_changes(cfg, rec, job, findings):
    """Phone alert for critical findings that are new since the job's previous run, and for ones that cleared.
    Ongoing ones stay quiet (the dashboard shows them). Warnings alert too only with alerts.warnings; during
    alerts.quiet hours the messages are held and sent together by the first run after them."""
    alerts = cfg.get("alerts") or {}
    if not channels(alerts):
        return
    sev = ("critical", "warning") if alerts.get("warnings") else ("critical",)
    marks = ",".join("?" * len(sev))
    prev = rec.db.execute("SELECT MAX(id) FROM runs WHERE job = ? AND status = 'done' AND id < ?",
                          (job, rec.run_id)).fetchone()[0]
    before = {}
    if prev:
        for m, w in rec.db.execute(f"SELECT machine, what FROM findings WHERE run_id = ? AND severity IN ({marks})",
                                   (prev, *sev)):
            before[finding_key(m, w)] = (m, w)
    now = {finding_key(f.get("machine"), f["what"]): f for f in findings if f["severity"] in sev}
    new = [f for k, f in now.items() if k not in before]
    cleared = [v for k, v in before.items() if k not in now]
    link = (alerts.get("dashboard_url") or "").rstrip("/")
    click = f"{link}/run/{rec.run_id}" if link else None
    line = lambda m, w, d=None: f"• {m + ': ' if m else ''}{w}" + (f" ({d[:120]})" if d else "")
    sends = []
    if new:
        body = "\n".join(line(f.get("machine"), f["what"], f.get("detail")) for f in new)
        if len(now) > len(new):
            body += f"\n(+{len(now) - len(new)} still open from before)"
        crit = any(f["severity"] == "critical" for f in new)
        word = "problem" if crit else "warning"
        sends.append((f"Home: {len(new)} new {word}{'s' if len(new) > 1 else ''}", body, crit, "🚨" if crit else "⚠️"))
    if cleared:
        body = "\n".join(line(m, w) for m, w in cleared)
        sends.append(("Home: fixed", body, False, "✅"))
    deliver(alerts, sends, click, rec)


def report_on(cfg, key):
    """A weekly report posts in the Room unless config.json "reports" turns it off (Settings, Room page)."""
    return (cfg.get("reports") or {}).get(key) is not False


def in_quiet_hours(alerts, now=None):
    q = alerts.get("quiet") or {}
    f, t = q.get("from"), q.get("to")
    if not (isinstance(f, str) and isinstance(t, str)) or f == t:
        return False
    hm = (now or dt.datetime.now()).strftime("%H:%M")
    return f <= hm < t if f < t else (hm >= f or hm < t)


def deliver(alerts, sends, click=None, rec=None, now=None):
    """Send (title, body, urgent, icon) messages, or hold them during quiet hours. Outside quiet hours, whatever was
    held goes first as one message. Every run that alerts calls this, so held ones go out with the first run after."""
    held_file = DATA / "held-alerts.json"
    with open(DATA / "held-alerts.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            held = json.loads(held_file.read_text())
        except (OSError, ValueError):
            held = []
        if in_quiet_hours(alerts, now):
            if sends:
                stamp = (now or dt.datetime.now()).strftime("%-I:%M %p")
                held += [{"title": t, "body": b, "urgent": u, "icon": i, "at": stamp} for t, b, u, i in sends]
                held_file.write_text(json.dumps(held[-50:]))
                if rec:
                    for t, b, _, _ in sends:
                        rec.step("alert", "held", True, start(), input={"title": t, "message": b},
                                 output="held until quiet hours end")
            return
        if held:
            body = "\n\n".join(f"{h['at']} {h['icon']} {h['title']}\n{h['body']}" for h in held)
            sends = [(f"Home: {len(held)} held during quiet hours", body[:3800], any(h["urgent"] for h in held), "🌙")] + sends
            held_file.unlink(missing_ok=True)
    for title, body, urgent, icon in sends:
        for ch in channels(alerts):
            st = start()
            err = notify(alerts, ch, title, body, urgent, icon, click)
            if rec:
                rec.step("alert", ch, err is None, st, input={"title": title, "message": body}, output=err or "sent")


def alert_crash(cfg, job, err):
    alerts = cfg.get("alerts") or {}
    if channels(alerts):
        deliver(alerts, [(f"Home: {job} crashed", err[:500], True, "⚠️")],
                (alerts.get("dashboard_url") or "").rstrip("/") or None)


def setup_telegram(config_path):
    """Interactive: the bot token is typed here (not shown, not logged) and saved only in config.json."""
    import getpass
    token = getpass.getpass("Bot token from @BotFather (not shown): ").strip()
    api = lambda method, **q: json.load(urllib.request.urlopen(
        f"https://api.telegram.org/bot{token}/{method}?" + urllib.parse.urlencode(q), timeout=40))
    try:
        me = api("getMe")["result"]
    except Exception:
        sys.exit("Telegram didn't accept that token. Copy it again from @BotFather.")
    print(f"Bot: @{me['username']}. Now open it in Telegram and send it any message (e.g. hi). Waiting...")
    offset, chat = None, None
    deadline = time.monotonic() + 300
    while chat is None and time.monotonic() < deadline:
        q = {"timeout": 30, **({"offset": offset} if offset else {})}
        for u in api("getUpdates", **q)["result"]:
            offset = u["update_id"] + 1
            msg = u.get("message") or {}
            if msg.get("chat", {}).get("type") == "private":
                chat = msg["chat"]
    if chat is None:
        sys.exit("No message arrived in 5 minutes. Run this again.")
    if offset:
        api("getUpdates", offset=offset, timeout=0)  # mark it read
    print(f"Found you: {chat.get('first_name', '')} (chat {chat['id']}).")
    cfg = json.loads(config_path.read_text())
    cfg.setdefault("alerts", {})["telegram"] = {"bot_token": token, "chat_id": chat["id"]}
    config_path.write_text(json.dumps(cfg, indent=2))
    os.chmod(config_path, 0o600)
    err = notify(cfg["alerts"], "telegram", "Home: connected", "Server check alerts will arrive here.", False, "✅",
                 cfg["alerts"].get("dashboard_url"))
    print("Saved to config.json. Test message: " + (err or "sent"))


JOBS = {"server-check": server_check, "security-check": security_check, "backup-report": backup_report,
        "leftover-report": leftover_report, "app-security": app_security_report, "disk-scan": disk_scan}


WORKER_FAILED = ("bad reply", "check failed", "no answer")


def log_task(db, t):
    """Record one worker task (workers/worker.py, sent as JSON on stdin) as a "worker-task" run: a note with the
    task record (what the Models tab reads), the model call with its tokens, the sandboxed check. Sending it again
    (e.g. with the captain's verdict) replaces the run's steps, so a retry can't duplicate it. Returns the run id."""
    text = lambda v, n: str(v or "")[:n]
    result, verdict = text(t.get("result"), 40), t.get("verdict")
    running = result == "running"   # sent when the task is asked, and replaced by the whole record afterwards
    status = "running" if running else "failed" if result in WORKER_FAILED or verdict == "rejected" else "done"
    summary = f"{text(t.get('worker'), 40)}: {result}" + (f", {verdict}" if verdict else "") + f" · {text(t.get('title'), 120)}"
    rid = t.get("run_id")
    if rid and db.execute("SELECT 1 FROM runs WHERE id = ? AND job = 'worker-task'", (rid,)).fetchone():
        db.execute("UPDATE runs SET finished = ?, status = ?, summary = ? WHERE id = ?",
                   (None if running else text(t.get("finished"), 40) or now_iso(), status, summary, rid))
        db.execute("DELETE FROM steps WHERE run_id = ?", (rid,))
    else:
        rid = db.execute("INSERT INTO runs (job, started, finished, status, summary) VALUES ('worker-task', ?, ?, ?, ?)",
                         (text(t.get("started"), 40) or now_iso(),
                          None if running else text(t.get("finished"), 40) or now_iso(), status,
                          summary)).lastrowid
    keep = {k: t.get(k) for k in ("id", "worker", "model", "title", "result", "verdict", "verdict_note", "seconds",
                                  "tokens_in", "tokens_out", "tokens_per_s", "diff_stat", "written", "refused",
                                  "files", "context", "new", "check_cmd", "question", "task_text", "diff", "verdict_at")}
    started = text(t.get("started"), 40) or now_iso()
    steps = [("note", "task", 1, json.dumps(keep)[:60000], None, None, None, None),
             ("model", text(t.get("model"), 80), int(result not in ("bad reply", "no answer")), text(t.get("error"), 300),
              None, t.get("tokens_in"), t.get("tokens_out"), int((t.get("seconds") or 0) * 1000))]
    if t.get("check"):
        steps.append(("check", text(t.get("check_cmd"), 200), int(bool(t["check"].get("ok"))), None,
                      text(t["check"].get("tail"), 4000), None, None, None))
    if verdict:
        steps.append(("note", "verdict", int(verdict == "accepted"), None, text(t.get("verdict_note"), 1000) or verdict,
                      None, None, None))
    for seq, (kind, target, ok, inp, out, tin, tout, ms) in enumerate(steps, 1):
        if kind == "note" and target == "task":
            inp, out = None, inp
        db.execute("INSERT INTO steps (run_id, seq, kind, target, started, ms, ok, input, output, tokens_in, tokens_out)"
                   " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (rid, seq, kind, target, started, ms, ok, inp, out, tin, tout))
    db.commit()
    return rid


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default=str(ROOT / "config.json"))
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("job", choices=sorted(JOBS))
    sub.add_parser("runs")
    sub.add_parser("test-alert", help="send one test notification to the phone")
    sub.add_parser("setup-telegram", help="connect a Telegram bot for alerts (asks for the token, finds your chat)")
    n = sub.add_parser("notify", help="send one alert from another script (e.g. a backup job) on the configured channels")
    n.add_argument("title")
    n.add_argument("message")
    n.add_argument("--icon", default="🚨")
    w = sub.add_parser("wake", help="wake a sleeping GPU machine (Wake-on-LAN from the machine in its wake_via)")
    w.add_argument("machine")
    pw = sub.add_parser("power", help="IPMI power of an on-demand machine, through the machine in its power_via")
    pw.add_argument("machine")
    pw.add_argument("action", choices=POWER_WORDS, nargs="?", default="status")
    u = sub.add_parser("updates", help="package updates and restarts on one machine (install-updates.sh)")
    u.add_argument("machine")
    u.add_argument("action", choices=UPDATE_WORDS, nargs="?", default="status")
    sub.add_parser("log-task", help="record a worker task from workers/worker.py (JSON on stdin)")
    rm = sub.add_parser("room", help="the dashboard's Room: show [-n N], say [--as NAME] (text on stdin), serve (the laptop's end)")
    rm.add_argument("action", choices=("show", "say", "serve"))
    rm.add_argument("-n", type=int, default=30)
    rm.add_argument("--as", dest="name", default=None, help="who is speaking (default: the room's captain Claude)")
    rm.add_argument("--after", type=int, default=-1)
    rm.add_argument("--json", action="store_true", help="show: one JSON object per line (id, at, author, kind, text)")
    iv = sub.add_parser("invite", help="one-command join: print a line to run on a new machine (join.py)")
    iv.add_argument("name", help="the machine's name on the dashboard, e.g. office-pc")
    iv.add_argument("--updates", action="store_true", help="also install the Update now / Restart buttons (Debian)")
    iv.add_argument("--minutes", type=int, default=15)
    iv.add_argument("--port", type=int, default=8791)
    iv.add_argument("--address", help="the coordinator's tailnet address (default: dashboard.listen)")
    iv.add_argument("--on-demand", action="store_true", help="switched on only when needed: off is normal")
    iv.add_argument("--wake-via", metavar="MACHINE", help="Power on by Wake-on-LAN, sent by this always-on machine")
    iv.add_argument("--sleep", action="store_true", help="a Sleep button (needs --updates)")
    s = sub.add_parser("show")
    s.add_argument("run_id", type=int)
    a = ap.parse_args()

    if a.cmd == "run":
        cfg = json.loads(Path(a.config).read_text())
        try:
            run_id, summary, path = JOBS[a.job](cfg)
        except Exception as e:
            alert_crash(cfg, a.job, f"{type(e).__name__}: {e}")
            raise
        print(f"run {run_id}: {summary} -> {path}")
        return
    if a.cmd == "wake":
        ok, msg = wake(json.loads(Path(a.config).read_text()), a.machine)
        print(msg)
        sys.exit(0 if ok else 1)
    if a.cmd == "power":
        out = power(json.loads(Path(a.config).read_text()), a.machine, a.action)
        print(json.dumps(out, indent=2))
        sys.exit(1 if "error" in out else 0)
    if a.cmd == "updates":
        out = control(json.loads(Path(a.config).read_text()), a.machine, a.action)
        print(json.dumps(out, indent=2))
        sys.exit(1 if "error" in out else 0)
    if a.cmd == "invite":
        sys.path.insert(0, str(Path(__file__).resolve().parent))   # python3 -I (the dashboard's Add a machine) leaves it out
        import join

        def first_read(entry, cfg):
            try:
                facts = collect(entry, cfg)
                return None if isinstance(facts, dict) else "no facts"
            except Exception as e:
                return f"{type(e).__name__}: {e}"

        def add_wake(via, name, mac, broadcast):
            cfg = json.loads(Path(a.config).read_text())
            m = next((m for m in cfg["machines"] if m.get("name") == via), None)
            try:
                out = collect(m, cfg, word=f"wake-add {name} {mac} {broadcast}")
            except Exception as e:
                return f"{type(e).__name__}: {e}"[:200]
            return None if "added" in out else str(out.get("error") or out)[:200]

        ok = join.invite(Path(a.config), a.name, updates=a.updates, minutes=a.minutes, port=a.port,
                         address=a.address, check=first_read, add_wake=add_wake,
                         power={"on_demand": a.on_demand, "wake_via": a.wake_via, "sleep": a.sleep})
        sys.exit(0 if ok else 1)
    if a.cmd == "setup-telegram":
        setup_telegram(Path(a.config))
        return
    if a.cmd == "notify":
        alerts = json.loads(Path(a.config).read_text()).get("alerts") or {}
        if not channels(alerts):
            sys.exit("no alert channel in config.json (alerts.telegram or alerts.ntfy_url)")
        errs = [f"{ch}: {e}" for ch in channels(alerts)
                if (e := notify(alerts, ch, a.title, a.message, True, a.icon, alerts.get("dashboard_url")))]
        if errs:
            sys.exit("; ".join(errs))
        return
    if a.cmd == "test-alert":
        cfg = json.loads(Path(a.config).read_text())
        alerts = cfg.get("alerts") or {}
        if not channels(alerts):
            sys.exit("no alert channel in config.json (alerts.telegram or alerts.ntfy_url)")
        for ch in channels(alerts):
            err = notify(alerts, ch, "Home: test", "Alerts from the server check reach this phone.", False, "✅",
                         alerts.get("dashboard_url"))
            print(f"{ch}: {err or 'sent'}")
        return
    if a.cmd == "room":
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import room
        con = room.connect(DATA / "room.db")
        a.name = a.name or room.CAPTAIN
        if a.action == "say":
            if not room.NAME.fullmatch(a.name) or a.name == "you":
                sys.exit("that name can't post here")
            print(json.dumps({"id": room.post(con, a.name, sys.stdin.read())}))
        elif a.action == "serve":   # the laptop's workers/room_agent.py holds this open
            cfg = json.loads(Path(a.config).read_text()) if Path(a.config).is_file() else {}
            room.serve(con, [k.lower() for k in cfg.get("room") or {}], a.after)
        elif a.json:
            for m in room.messages(con)[-a.n:]:
                print(json.dumps({k: m[k] for k in ("id", "at", "author", "kind", "text")}, ensure_ascii=False))
        else:
            for m in room.messages(con)[-a.n:]:
                print(f"{m['at'][5:16].replace('T', ' ')}  {m['author']}: {m['text']}")
        return
    db = sqlite3.connect(DATA / "agent.db")
    db.executescript(SCHEMA)
    if a.cmd == "log-task":
        print(json.dumps({"run_id": log_task(db, json.load(sys.stdin))}))
        return
    if a.cmd == "runs":
        for row in db.execute("SELECT id, job, started, status, summary FROM runs ORDER BY id DESC LIMIT 20"):
            print(*row, sep="  ")
    else:
        for row in db.execute("SELECT seq, kind, target, ok, ms, tokens_in, tokens_out, substr(output, 1, 160) "
                              "FROM steps WHERE run_id = ? ORDER BY seq", (a.run_id,)):
            print(*row, sep="  ")


if __name__ == "__main__":
    main()
