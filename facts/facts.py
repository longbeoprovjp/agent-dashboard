#!/usr/bin/env python3
"""Read-only facts about this machine, printed as one JSON object.

Runs on every watched machine. The coordinator reaches it over SSH with a key that may run only this script
(`restrict,command=...` in authorized_keys), so the agent can look but not touch. Standard library only; every
outside command has a timeout; a section that fails reports its error instead of stopping the rest.

`facts live` (the SSH command, or the argument when run locally) prints only the quick numbers (system, disks,
temperatures, containers without the DNS check, backup logs) for the home dashboard's live tiles; plain `facts` prints everything.
`facts security` prints only the security section (SSH logins from the journal, firewall counters), when facts.json
turns it on: {"security": {"firewall": true}} (firewall needs install-relay-watch.sh).
`facts leftovers` prints sizes of things that pile up (Docker leftovers, old copies, logs) for the quarterly report.
`facts wake NAME` sends a Wake-on-LAN packet to a machine in facts.json's "wake" list; `facts wake-add NAME MAC
BROADCAST` adds one there (the only write: a machine joining with Wake-on-LAN through this one; backup kept).

Optional settings: facts.json next to this file, e.g. {"backup_logs": [{"name": "apps", "path":
"~/apps-weekly.log", "max_age_hours": 192, "lock": "~/backup/.lock"}], "smart": [{"name": "USB drive", "device":
"/dev/disk/by-id/ata-MODEL_SERIAL", "type": "sat"}]}.

SMART (drive health) needs root to read, so it runs `sudo -n` with one exact command line, which a sudoers rule
must allow (see install-smart-sudo.sh). Where sudo is blocked (the Precision's tailcat service has
NoNewPrivileges), a drive entry has "cache": a file a root timer fills with the same smartctl output. It never wakes a sleeping drive (-n standby) and reports a drive that is
unplugged or switched off as "not connected" instead of an error.
"""

import fcntl
import io
import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
import tarfile
import time
import urllib.request
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
PSEUDO_FS = {
    "proc", "sysfs", "tmpfs", "devtmpfs", "devpts", "cgroup", "cgroup2", "pstore", "bpf", "securityfs", "debugfs",
    "tracefs", "configfs", "fusectl", "mqueue", "hugetlbfs", "autofs", "overlay", "nsfs", "efivarfs", "ramfs",
    "squashfs", "binfmt_misc", "rpc_pipefs", "fuse.portal", "fuse.gvfsd-fuse",
}


def run(cmd, timeout=20):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:   # the program isn't installed here (e.g. nvidia-smi on a machine without an NVIDIA card)
        return 127, "", f"{cmd[0]}: not installed"
    return p.returncode, p.stdout, p.stderr


def section(fn):
    try:
        return fn()
    except Exception as e:  # report, don't crash: the other sections still count
        return {"error": f"{type(e).__name__}: {e}"}


def cpu_times():
    with open("/proc/stat") as f:
        v = [int(x) for x in f.readline().split()[1:]]
    idle = v[3] + (v[4] if len(v) > 4 else 0)   # idle + waiting for the disk
    return sum(v[:8]), idle


def cpu_pct(seconds=0.5):
    """Real CPU use over a short sample, like top: the share of time the cores were busy (0-100)."""
    t1, i1 = cpu_times()
    time.sleep(seconds)
    t2, i2 = cpu_times()
    return round(100 * (1 - (i2 - i1) / (t2 - t1)), 1) if t2 > t1 else 0.0


def system():
    with open("/proc/uptime") as f:
        up = float(f.read().split()[0])
    load = os.getloadavg()
    mem = {}
    with open("/proc/meminfo") as f:
        for line in f:
            k, v = line.split(":", 1)
            mem[k] = int(v.split()[0]) * 1024
    os_name = ""
    try:
        for line in open("/etc/os-release"):
            if line.startswith("PRETTY_NAME="):
                os_name = line.split("=", 1)[1].strip().strip('"')
    except OSError:
        pass
    return {
        "hostname": socket.gethostname(),
        "os": os_name,
        "kernel": os.uname().release,
        "uptime_hours": round(up / 3600, 1),
        "cpus": os.cpu_count(),
        "load": [round(x, 2) for x in load],
        "cpu_pct": section(cpu_pct),
        "mem_total_gb": round(mem.get("MemTotal", 0) / 2**30, 1),
        "mem_available_gb": round(mem.get("MemAvailable", 0) / 2**30, 1),
        "swap_used_gb": round((mem.get("SwapTotal", 0) - mem.get("SwapFree", 0)) / 2**30, 1),
        "reboot_required": Path("/var/run/reboot-required").exists(),
    }


def disks():
    out, seen = [], set()
    with open("/proc/mounts") as f:
        for line in f:
            dev, mnt, fs = line.split()[:3]
            mnt = mnt.replace("\\040", " ")
            if fs in PSEUDO_FS or mnt.startswith(("/snap", "/var/lib/docker", "/run", "/boot/efi", "/tmp/.mount_")) \
                    or dev in seen:   # /tmp/.mount_*: a running AppImage (a game launcher, say), not a disk
                continue
            seen.add(dev)
            try:
                st = os.statvfs(mnt)
            except OSError as e:
                out.append({"mount": mnt, "error": str(e)})
                continue
            total = st.f_blocks * st.f_frsize
            if total == 0:
                continue
            free = st.f_bavail * st.f_frsize
            out.append({
                "mount": mnt, "device": dev, "fs": fs,
                "size_gb": round(total / 2**30, 1), "free_gb": round(free / 2**30, 1),
                "used_pct": round(100 * (total - free) / total, 1),
            })
    return out


def temperatures():
    out = []
    for hw in sorted(Path("/sys/class/hwmon").glob("hwmon*")):
        try:
            name = (hw / "name").read_text().strip()
        except OSError:
            continue
        temps = []
        for t in hw.glob("temp*_input"):
            try:
                temps.append(int(t.read_text()) / 1000)
            except (OSError, ValueError):
                pass
        if temps:
            out.append({"sensor": name, "max_c": round(max(temps), 1)})
    return out


def container_dns(name, probe):
    """Can this container look up names? Containers started before the machine's DNS settings existed (early in
    boot) keep an empty or useless copy until restarted. Reads /etc/resolv.conf with `docker cp` (works even with no
    shell in the container); with Docker's own DNS (127.0.0.11) it also tries one lookup with getent, if present."""
    p = subprocess.run(["docker", "cp", f"{name}:/etc/resolv.conf", "-"], capture_output=True, timeout=10)
    if p.returncode != 0:
        return "unknown"
    with tarfile.open(fileobj=io.BytesIO(p.stdout)) as t:
        m = t.next()
        text = t.extractfile(m).read().decode(errors="replace") if m and m.isfile() else ""
    servers = [l.split()[1] for l in text.splitlines() if l.startswith("nameserver") and len(l.split()) > 1]
    if not servers:
        return "none"
    if servers != ["127.0.0.11"]:
        return "ok"
    e = subprocess.run(["docker", "exec", name, "getent", "hosts", probe], capture_output=True, text=True, timeout=10)
    if e.returncode == 0:
        return "ok"
    if e.returncode in (126, 127) or "executable file not found" in e.stderr:
        return "unknown"
    return "failed"


def docker(cfg=None, dns=True):
    probe = (cfg or {}).get("dns_probe", "github.com")
    code, so, se = run(["docker", "ps", "-a", "--format", "{{json .}}"])
    if code != 0:
        return {"error": se.strip()[:200] or f"docker exited {code}"}
    rows = []
    for line in so.splitlines():
        c = json.loads(line)
        status = c.get("Status", "")
        rows.append({
            "name": c.get("Names"), "image": c.get("Image"), "state": c.get("State"), "status": status,
            "health": "unhealthy" if "(unhealthy)" in status else "healthy" if "(healthy)" in status else None,
            "restart_loop": "Restarting" in status,
            "dns": section(lambda: container_dns(c.get("Names"), probe)) if dns and c.get("State") == "running" else None,
        })
    return rows


SMART_CACHE_MAX_H = 3   # the timer runs every 30 minutes
SMART_ATTRS = {5: "reallocated", 197: "pending", 198: "uncorrectable", 187: "reported_uncorrect", 9: "power_on_hours"}


def smart_cmd(d):
    """The exact command the sudoers rule allows (it must match word for word)."""
    return ["/usr/sbin/smartctl", "-n", "standby", "-j", "-H", "-A", "-d", d.get("type", "sat"), d["device"]]


def smart(cfg):
    out = []
    for d in cfg.get("smart", []):
        row = {"name": d.get("name", d["device"]), "device": d["device"]}
        out.append(row)
        if not Path(d["device"]).exists():
            row["state"] = "not connected"
            continue
        if d.get("cache"):   # written by a root timer (agent-smart-dump), for when sudo is blocked (NoNewPrivileges)
            cache = Path(d["cache"])
            try:
                age_h = (time.time() - cache.stat().st_mtime) / 3600
                stdout, stderr, rc = cache.read_text(), "", 0
            except OSError as e:
                row.update(state="error", error=f"no reading yet from the drive-health timer ({e.strerror})")
                continue
            if age_h > SMART_CACHE_MAX_H:
                row.update(state="error", error=f"the drive-health timer last ran {age_h:.0f} hours ago")
                continue
        else:
            p = subprocess.run(["sudo", "-n"] + smart_cmd(d), capture_output=True, text=True, timeout=60)
            stdout, stderr, rc = p.stdout, p.stderr, p.returncode
        try:
            j = json.loads(stdout)
        except ValueError:
            row.update(state="error", error=(stderr.strip() or stdout.strip() or f"exit {rc}")[-200:])
            continue
        msgs = " ".join(m.get("string", "") for m in j.get("smartctl", {}).get("messages", []))
        if "STANDBY" in msgs.upper() or "SLEEP" in msgs.upper():
            row["state"] = "asleep"
            continue
        if "smart_status" not in j:
            row.update(state="error", error=(msgs or stderr.strip() or f"exit {rc}")[-200:])
            continue
        row.update(state="ok", passed=bool(j["smart_status"].get("passed")),
                   temp_c=(j.get("temperature") or {}).get("current"))
        for a in (j.get("ata_smart_attributes") or {}).get("table", []):
            if a.get("id") in SMART_ATTRS:
                row[SMART_ATTRS[a["id"]]] = (a.get("raw") or {}).get("value")
        nv = j.get("nvme_smart_health_information_log")
        if nv:   # NVMe has no attribute table: media errors stand in for bad sectors, plus how worn it is
            row.update(media_errors=nv.get("media_errors"), wear_pct=nv.get("percentage_used"),
                       spare_pct=nv.get("available_spare"))
        if (j.get("power_on_time") or {}).get("hours") is not None:   # Seagate packs more into attribute 9's raw value
            row["power_on_hours"] = j["power_on_time"]["hours"]
    return out


def backup_dirs(cfg):
    """Backup destinations kept on this machine: do they exist (the drive is there and mounted) and hold anything?"""
    out = []
    for b in cfg.get("backup_dirs", []):
        p = Path(os.path.expanduser(b["path"]))
        try:
            out.append({"name": b["name"], "path": str(p), "ok": p.is_dir() and any(p.iterdir())})
        except OSError as e:
            out.append({"name": b["name"], "path": str(p), "ok": False, "error": str(e)[:200]})
    return out


def failed_units():
    code, so, _ = run(["systemctl", "--failed", "--no-legend", "--plain"])
    return [line.split()[0] for line in so.splitlines() if line.strip()]


def updates():
    # Packages waiting to be installed. Reads the existing package lists; never refreshes them.
    if not Path("/usr/bin/apt").exists():
        if Path("/usr/bin/pacman").exists():   # Arch/CachyOS: no separate security channel, no unattended updates
            code, so, se = run(["pacman", "-Qu"], timeout=60)
            if code not in (0, 1):   # 1 = nothing to update
                return {"error": (se.strip() or f"pacman exited {code}")[:200]}
            pkgs = [l.split()[0] for l in so.splitlines() if l.strip()]
            return {"upgradable": len(pkgs), "security": 0, "examples": pkgs[:8], "auto": None, "last": None}
        return None
    code, so, _ = run(["apt", "list", "--upgradable"], timeout=60)
    pkgs = [l.split("/")[0] for l in so.splitlines() if "/" in l and "upgradable" in l]
    security = [l.split("/")[0] for l in so.splitlines() if "-security" in l]
    _, auto, _ = run(["apt-config", "dump", "APT::Periodic::Unattended-Upgrade"])
    try:   # the last update started from the dashboard (updates/home-update)
        last = json.loads(Path("/var/lib/home-update/last.json").read_text())
        last = {k: last.get(k) for k in ("finished", "ok", "exit", "changed")}
    except (OSError, ValueError):
        last = None
    return {"upgradable": len(pkgs), "security": len(security), "examples": pkgs[:8],
            "auto": '"1"' in auto, "last": last}


def backup_logs(cfg):
    out = []
    for b in cfg.get("backup_logs", []):
        p = Path(os.path.expanduser(b["path"]))
        try:
            lines = p.read_text(errors="replace").strip().splitlines()
            age_h = (time.time() - p.stat().st_mtime) / 3600
            last = lines[-1] if lines else ""
            out.append({
                "name": b["name"], "age_hours": round(age_h, 1), "max_age_hours": b.get("max_age_hours", 192),
                "last_line": last[-300:], "failed": "FAIL" in last.upper() or "ERROR" in last.upper(),
                "running": lock_held(b.get("lock")), "history": log_history(lines), "dest": b.get("dest"),
            })
        except OSError as e:
            out.append({"name": b["name"], "error": str(e), "running": lock_held(b.get("lock"))})
    return out


STAMP = re.compile(r"^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})")


def log_history(lines, keep=8):
    """The last runs in a backup log, newest last: the log's timestamped lines grouped by day (a run can write more
    than one line, e.g. "backup done" then "offsite"). Each run: date, time of its last line, failed, that line."""
    runs = []
    for line in lines:
        m = STAMP.match(line)
        if not m:
            continue   # output of the tools the backup runs (docker, restic), not one of its own lines
        if runs and runs[-1]["date"] == m.group(1):
            run = runs[-1]
        else:
            run = {"date": m.group(1), "failed": False}
            runs.append(run)
        run["time"], run["text"] = m.group(2), line.partition(" ")[2][:160].strip()
        run["failed"] = run["failed"] or "FAIL" in line.upper() or "ERROR" in line.upper()
        run["setup"] = run.get("setup", True) and " installed" in line   # only the install line: not a run
    return runs[-keep:]


def lock_held(path):
    """True while the backup holds its flock on this file (it is running now); None if not configured/readable."""
    if not path:
        return None
    try:
        with open(os.path.expanduser(path)) as f:
            try:
                fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
                return False
            except BlockingIOError:
                return True
    except OSError:
        return None


SSH_FAIL = [
    re.compile(r"Invalid user (?P<user>\S*) from (?P<ip>[0-9a-fA-F.:]+)"),
    re.compile(r"Failed \S+ for (?:invalid user )?(?P<user>\S+) from (?P<ip>[0-9a-fA-F.:]+)"),
    re.compile(r"Connection closed by (?:invalid|authenticating) user (?P<user>\S*) (?P<ip>[0-9a-fA-F.:]+)"),
    re.compile(r"Disconnected from (?:invalid|authenticating) user (?P<user>\S*) (?P<ip>[0-9a-fA-F.:]+)"),
    re.compile(r"(?:Connection closed|Disconnected) by (?P<ip>[0-9a-fA-F.:]+) port \d+ \[preauth\]"),
]
SSH_OK = re.compile(r"Accepted (?P<method>\S+) for (?P<user>\S+) from (?P<ip>[0-9a-fA-F.:]+)")
NFT_COUNTERS = ["/usr/sbin/nft", "-j", "list", "counters", "table", "inet", "agent_watch"]
HISTORY = HERE / "security-history.json"


def ssh_logins(now, top=10):
    """Failed SSH connections (one per sshd process) and accepted logins in the last 24 h, from the journal.
    Needs the systemd-journal group."""
    code, so, se = run(["journalctl", "SYSLOG_IDENTIFIER=sshd", "+", "SYSLOG_IDENTIFIER=sshd-session",
                        "--since", "24 hours ago", "-o", "json", "--output-fields=MESSAGE,_PID", "--no-pager", "-q"],
                       timeout=60)
    if code != 0 and not so:
        raise RuntimeError(se.strip()[:200] or f"journalctl exited {code}")
    fails, accepted = {}, []
    for line in so.splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        msg = e.get("MESSAGE")
        if not isinstance(msg, str):
            continue
        ts, pid = int(e.get("__REALTIME_TIMESTAMP", "0")) / 1e6, e.get("_PID", "")
        m = SSH_OK.search(msg)
        if m:
            accepted.append({"ts": round(ts), "user": m["user"], "ip": m["ip"], "method": m["method"]})
            fails.pop(pid, None)
            continue
        for pat in SSH_FAIL:
            m = pat.search(msg)
            if m:
                prev = fails.get(pid)
                fails[pid] = (ts, m["ip"], m.groupdict().get("user") or (prev[2] if prev else ""))
                break
    ips, users, last = Counter(), Counter(), {}
    for ts, ip, user in fails.values():
        ips[ip] += 1
        last[ip] = max(last.get(ip, 0), ts)
        if user:
            users[user] += 1
    return {
        "failed_24h": len(fails),
        "failed_last_hour": sum(1 for ts, _, _ in fails.values() if now - ts < 3600),
        "addresses": len(ips),
        "top_addresses": [{"ip": ip, "count": n, "last": round(last[ip])} for ip, n in ips.most_common(top)],
        "top_usernames": [{"username": u, "count": n} for u, n in users.most_common(top)],
        "accepted": accepted[-50:],
    }


def firewall_counts(now):
    """Packets counted by the agent_watch table (install-relay-watch.sh): totals since it was loaded, plus how many
    arrived in the last hour and day, from samples this script keeps between calls."""
    p = subprocess.run(["sudo", "-n"] + NFT_COUNTERS, capture_output=True, text=True, timeout=20)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.strip()[:200] or f"nft exited {p.returncode}")
    totals = {}
    for item in json.loads(p.stdout).get("nftables", []):
        c = item.get("counter")
        if c:
            totals[c["name"]] = c.get("packets", 0)
    try:
        hist = json.loads(HISTORY.read_text())
    except (OSError, ValueError):
        hist = []
    if hist and any(totals.get(k, 0) < v for k, v in hist[-1]["totals"].items()):
        hist = []   # counters started again (reboot or reload)
    if not hist or now - hist[-1]["ts"] >= 300:
        hist.append({"ts": round(now), "totals": totals})
    hist = [h for h in hist if now - h["ts"] <= 25 * 3600]
    tmp = HISTORY.with_suffix(".tmp")
    tmp.write_text(json.dumps(hist))
    os.replace(tmp, HISTORY)

    def since(seconds):
        base = next((h for h in hist if now - h["ts"] <= seconds), hist[-1])
        return {k: v - base["totals"].get(k, 0) for k, v in totals.items()}, round(max(0.0, now - base["ts"]) / 3600, 1)

    hour, hour_span = since(3600)
    day, day_span = since(24 * 3600)
    return {"totals": totals, "last_hour": hour, "last_hour_covers_h": hour_span, "last_24h": day,
            "last_24h_covers_h": day_span}


def security(cfg):
    now = time.time()
    sec = cfg.get("security") or {}
    out = {"ssh": section(lambda: ssh_logins(now))}
    if sec.get("firewall"):
        out["firewall"] = section(lambda: firewall_counts(now))
    return out


# ---------- Long jobs on this machine (training, ranking...): their own progress files ----------

LAB_JOBS = Path.home() / ".local" / "state" / "lab-jobs"
LAB_KEYS = {"name": str, "state": str, "started": str, "updated": str, "done": (int, float), "total": (int, float),
            "unit": str, "detail": str, "pid": int}


def lab_jobs(folder=LAB_JOBS, now=None):
    """What long jobs say about themselves: each writes <folder>/<id>.json (see the README's "Running now"). A
    "running" job whose process is gone shows as "stopped"; finished ones are listed for a day. Only known keys, as
    short text: the files are written by other programs."""
    now = now or time.time()
    out = []
    for f in sorted(Path(folder).glob("*.json"))[:50] if Path(folder).is_dir() else []:
        try:
            raw = json.loads(f.read_text()[:20000])
            mtime = f.stat().st_mtime
        except (OSError, ValueError):
            continue
        if not isinstance(raw, dict):
            continue
        j = {k: (raw[k][:200] if isinstance(raw[k], str) else raw[k]) for k, t in LAB_KEYS.items()
             if isinstance(raw.get(k), t) and not isinstance(raw.get(k), bool)}
        j["id"] = f.stem[:80]
        j["age_s"] = round(now - mtime)
        if j.get("state") == "running" and j.get("pid"):
            try:
                os.kill(j["pid"], 0)
            except ProcessLookupError:
                j["state"] = "stopped"
            except PermissionError:
                pass
        if j.get("state") != "running" and j["age_s"] > 86400:
            continue
        out.append(j)
    return out


# ---------- App security: what this machine's weekly image scan found (appscan/app_scan.py) ----------

APP_SCANS = Path.home() / ".local" / "state" / "app-scan" / "scans.json"


def app_scans(path=APP_SCANS):
    """The last weekly scan's results, as the scanner wrote them (at most 2 MB)."""
    if not path.is_file():
        return {"error": "no scan yet"}
    raw = json.loads(path.read_text()[:2_000_000])
    if not isinstance(raw, dict):
        return {"error": "not a scan result"}
    return raw


# ---------- GPU machines: Ollama, its token counter, the GPU ----------

def ollama(cfg):
    """Loaded models (Ollama /api/ps), the GPU (nvidia-smi) and token totals from gpu/ollama_counter.py's database.
    facts.json: {"ollama": {"url": "http://127.0.0.1:11435", "db": "~/ollama-tokens.db"}}"""
    o = cfg.get("ollama") or {}
    url = o.get("url", "http://127.0.0.1:11435").rstrip("/")
    out = {}
    try:
        with urllib.request.urlopen(url + "/api/ps", timeout=3) as r:
            ps = json.load(r)
        out["up"] = True
        out["models"] = [{"name": m.get("name"), "vram_gb": round((m.get("size_vram") or 0) / 1e9, 1),
                          "size_gb": round((m.get("size") or 0) / 1e9, 1), "until": m.get("expires_at")}
                         for m in ps.get("models") or []]
        with urllib.request.urlopen(url + "/api/tags", timeout=3) as r:
            tags = json.load(r)
        out["installed"] = [{"name": m.get("name"), "size_gb": round((m.get("size") or 0) / 1e9, 1),
                             "params": (m.get("details") or {}).get("parameter_size"),
                             "quant": (m.get("details") or {}).get("quantization_level"),
                             "family": (m.get("details") or {}).get("family"), "modified": m.get("modified_at")}
                            for m in tags.get("models") or []]
    except (OSError, ValueError) as e:
        out["up"], out["error"] = False, str(e)[:200]
    code, so, _ = run(["nvidia-smi", "--query-gpu=name,utilization.gpu,temperature.gpu,power.draw,memory.used,"
                       "memory.total", "--format=csv,noheader,nounits"], timeout=10)
    if code == 0 and so.strip():
        f = [x.strip() for x in so.splitlines()[0].split(",")]
        num = lambda x: None if not x or x.startswith("[") else float(x)   # "[N/A]" on some cards
        out["gpu"] = {"name": f[0], "use_pct": num(f[1]), "temp_c": num(f[2]), "power_w": num(f[3]),
                      "mem_used_mb": num(f[4]), "mem_total_mb": num(f[5])}
    out["tokens"] = ollama_tokens(os.path.expanduser(o.get("db", "~/ollama-tokens.db")))
    return out


def ollama_tokens(path, now=None):
    """Today's totals, per model today, per hour for the last 24 h, and when Ollama was last used."""
    if not Path(path).exists():
        return {"error": "no counter database yet"}
    now = time.localtime(now)
    today = time.strftime("%Y-%m-%d", now)
    since = time.strftime("%Y-%m-%dT%H:00", time.localtime(time.mktime(now) - 23 * 3600))
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
    try:
        q = lambda sql, *a: con.execute(sql, a).fetchall()
        tot = q("select sum(requests), sum(tokens_in), sum(tokens_out), sum(eval_ns) from tokens where hour like ?",
                today + "%")[0]
        speed = lambda o, ns: round(o / (ns / 1e9), 1) if ns else None
        last = q("select value from meta where key = 'last_request'")
        return {
            "today": {"requests": tot[0] or 0, "in": tot[1] or 0, "out": tot[2] or 0,
                      "tokens_per_s": speed(tot[2] or 0, tot[3] or 0)},
            "models_today": [{"model": m, "requests": r, "in": i, "out": o_, "tokens_per_s": speed(o_, ns)}
                             for m, r, i, o_, ns in q(
                                 "select model, sum(requests), sum(tokens_in), sum(tokens_out), sum(eval_ns) "
                                 "from tokens where hour like ? group by model order by sum(tokens_out) desc",
                                 today + "%")],
            "hours": [{"hour": h, "in": i, "out": o_} for h, i, o_ in q(
                "select hour, sum(tokens_in), sum(tokens_out) from tokens where hour >= ? group by hour order by hour",
                since)],
            "last_request": last[0][0] if last else None,
        }
    finally:
        con.close()


MAC = re.compile(r"^[0-9a-f]{2}(:[0-9a-f]{2}){5}$")


def wake(cfg, name):
    """Wake-on-LAN magic packet for one machine named in facts.json (the only thing this can wake):
    {"wake": {"precision": {"mac": "aa:bb:cc:dd:ee:ff", "broadcast": "192.168.1.255"}}}"""
    w = (cfg.get("wake") or {}).get(name)
    if not w:
        return {"error": f"{name!r} is not in facts.json's wake list"}
    mac = str(w.get("mac", "")).lower().replace("-", ":")
    if not MAC.match(mac):
        return {"error": f"bad MAC address for {name}"}
    packet = b"\xff" * 6 + bytes.fromhex(mac.replace(":", "")) * 16
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        for _ in range(3):   # UDP can drop one; waking twice is harmless
            s.sendto(packet, (w.get("broadcast", "255.255.255.255"), int(w.get("port", 9))))
    return {"sent": name, "mac": mac}


WAKE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,30}$")


def wake_broadcast_ok(addr):
    """A LAN broadcast address (or 255.255.255.255): the only places wake-add may point packets at."""
    import ipaddress
    try:
        ip = ipaddress.IPv4Address(addr)
    except ValueError:
        return False
    return str(ip) == addr and (ip == ipaddress.IPv4Address("255.255.255.255") or ip.is_private) and not ip.is_loopback


def wake_add(path, name, mac, broadcast):
    """Adds (or updates) one machine in facts.json's wake list, so `wake NAME` works for it: how a machine that joins
    with "Power on via Wake-on-LAN" gets listed on the always-on machine that sends the packet. Keeps the old file
    as facts.json.before-wake-NAME; changes nothing else in the file."""
    mac = str(mac).lower().replace("-", ":")
    if not WAKE_NAME.match(name):
        return {"error": "bad machine name"}
    if not MAC.match(mac):
        return {"error": "bad MAC address"}
    if not wake_broadcast_ok(broadcast):
        return {"error": "the broadcast address must be a LAN (private) IPv4 address"}
    try:
        text = path.read_text()
        cfg = json.loads(text)
    except FileNotFoundError:
        text, cfg = None, {}
    except ValueError:
        return {"error": "facts.json is not valid JSON; not changed"}
    if not isinstance(cfg, dict) or not isinstance(cfg.get("wake", {}), dict):
        return {"error": "facts.json's wake list is not an object; not changed"}
    entry = {"mac": mac, "broadcast": broadcast}
    old = cfg.get("wake", {}).get(name)
    if isinstance(old, dict) and {k: old.get(k) for k in entry} == entry:
        return {"added": name, "mac": mac, "broadcast": broadcast, "changed": False}
    cfg.setdefault("wake", {})[name] = {**(old if isinstance(old, dict) else {}), **entry}
    if text is not None:
        backup = path.with_name(f"{path.name}.before-wake-{name}")
        backup.write_text(text)
    tmp = path.with_name(path.name + ".new")
    tmp.write_text(json.dumps(cfg, indent=2) + "\n")
    os.chmod(tmp, 0o600 if text is None else path.stat().st_mode & 0o777)
    os.replace(tmp, path)
    return {"added": name, "mac": mac, "broadcast": broadcast, "changed": True}


def power(cfg, name, action):
    """IPMI power for a machine named in facts.json, through its BMC with an operator-only account (it can switch
    power, nothing else): "status", "on", or "soft" (a press of the power button: the OS shuts down cleanly; the
    dashboard's Power off). Never a hard "off", which cuts power like pulling the plug.
    {"ipmi": {"supermicro": {"host": "192.168.1.120", "user": "poweron",
                             "password_file": "~/.config/supermicro-ipmi/password", "cipher": 3}}}"""
    p = (cfg.get("ipmi") or {}).get(name)
    if not p:
        return {"error": f"{name!r} is not in facts.json's ipmi list"}
    if action not in ("status", "on", "soft"):
        return {"error": f"unknown power action {action!r} (status, on or soft)"}
    cipher = ["-C", str(int(p["cipher"]))] if p.get("cipher") is not None else []   # BMC firmware 1.74: 3 only
    cmd = ["ipmitool", "-I", "lanplus", *cipher, "-H", p["host"], "-U", p["user"],
           "-f", os.path.expanduser(p["password_file"]), "-L", "OPERATOR", "chassis", "power"]
    code, so, se = run(cmd + ["status"], timeout=20)
    m = re.search(r"Chassis Power is (on|off)", so)
    if code or not m:
        return {"error": f"BMC didn't answer: {(se or so).strip()[-200:] or f'exit {code}'}"}
    out = {"machine": name, "power": m.group(1)}
    if action == "on" and out["power"] == "off":
        code, so, se = run(cmd + ["on"], timeout=20)
        if code:
            return {**out, "error": f"power on failed: {(se or so).strip()[-200:]}"}
        out["sent"] = "on"
    elif action == "soft" and out["power"] == "on":
        code, so, se = run(cmd + ["soft"], timeout=20)
        if code:
            return {**out, "error": f"power off failed: {(se or so).strip()[-200:]}"}
        out["sent"] = "soft"
    return out


# ---------- Leftovers: what could be deleted (the quarterly report) ----------

OLD_COPIES = ("*.before-*", "*-backup-before-*", "*-backup-20[0-9][0-9]*", "*.bak", "*.bak-*")
SKIP_DIRS = (".git", "node_modules", ".cache", ".config", ".venv")


def gb(text):
    """Docker's sizes ("30.3GB", "3.904MB", "0B") in GB."""
    m = re.match(r"([0-9.]+)\s*([kMGT]?)B", str(text or ""))
    return float(m[1]) * {"": 1e-9, "k": 1e-6, "M": 1e-3, "G": 1, "T": 1e3}[m[2]] if m else 0.0


def du_gb(paths):
    """Disk use of these paths together; None when they don't exist. Folders it may not read are left out."""
    if not paths:
        return 0.0
    lines = run(["du", "-skc", "--"] + paths, timeout=60)[1].splitlines()
    kb = int(lines[-1].split()[0]) if lines else 0
    return round(kb * 1024 / 1e9, 3) if len(lines) > 1 else None


def docker_leftovers(text):
    """From `docker system df -v`: the build cache no image shares, and images and volumes no container uses.
    An image's size is what deleting it frees (layers shared with other images stay)."""
    d = json.loads(text)
    images = [{"name": f"{i['Repository']}:{i['Tag']}", "gb": round(gb(i.get("UniqueSize")), 3)}
              for i in d.get("Images") or [] if i.get("Containers") == "0"]
    volumes = [{"name": v["Name"][:80], "gb": round(gb(v.get("Size")), 3)}
               for v in d.get("Volumes") or [] if v.get("Links") == "0"]
    images, volumes = (sorted(x, key=lambda i: (-i["gb"], i["name"])) for x in (images, volumes))   # docker's order varies
    cache = sum(gb(b.get("Size")) for b in d.get("BuildCache") or [] if b.get("Shared") != "true")
    return {"build_cache_gb": round(cache, 3), "unused_images": images, "unused_volumes": volumes}


def leftovers():
    """Sizes of things that pile up. Only looks; nothing here deletes."""
    def docker_part():
        if not any(Path(d, "docker").exists() for d in ("/usr/bin", "/usr/local/bin")):
            return None
        code, so, se = run(["docker", "system", "df", "-v", "--format", "{{json .}}"], timeout=60)
        return docker_leftovers(so) if code == 0 else {"error": se.strip()[:200] or f"docker exited {code}"}

    def copies():
        names = lambda xs: [w for x in xs for w in ("-o", "-name", x)][1:]
        so = run(["find", str(Path.home()), "-xdev", "("] + names(SKIP_DIRS) + [")", "-prune", "-o", "("]
                 + names(OLD_COPIES) + [")", "-prune", "-printf", "%T@\t%p\n"], timeout=60)[1]
        rows = [r.split("\t", 1) for r in so.splitlines() if "\t" in r]
        old = time.time() - 90 * 86400
        return {"count": len(rows), "older_than_90_days": sum(float(t) < old for t, _ in rows),
                "gb": du_gb([p for _, p in rows][:2000])}

    return {"docker": section(docker_part), "old_copies": section(copies),
            "logs_gb": section(lambda: du_gb(["/var/log/journal"])),
            "apt_cache_gb": section(lambda: du_gb(["/var/cache/apt"]))}


def main():
    try:
        cfg = json.loads((HERE / "facts.json").read_text())
    except (OSError, ValueError):
        cfg = {}
    words = (os.environ.get("SSH_ORIGINAL_COMMAND") or " ".join(sys.argv[1:])).split()
    if words[:1] == ["wake"]:
        json.dump(wake(cfg, words[1] if len(words) > 1 else ""), sys.stdout)
        sys.stdout.write("\n")
        return
    if words[:1] == ["wake-add"]:
        json.dump(wake_add(HERE / "facts.json", *(words[1:4] + ["", "", ""])[:3]), sys.stdout)
        sys.stdout.write("\n")
        return
    if words[:1] == ["power"]:
        json.dump(power(cfg, *(words[1:3] + ["", ""])[:2]), sys.stdout)
        sys.stdout.write("\n")
        return
    if "security" in words:
        facts = {"collected_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                 "security": security(cfg) if "security" in cfg else {"error": "security is off in facts.json"}}
        json.dump(facts, sys.stdout, separators=(",", ":"))
        sys.stdout.write("\n")
        return
    if words[:1] == ["app-scans"]:
        json.dump({"collected_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "app_scans": section(app_scans)}, sys.stdout,
                  separators=(",", ":"))
        sys.stdout.write("\n")
        return
    if words[:1] == ["leftovers"]:
        json.dump({"collected_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "leftovers": section(leftovers)}, sys.stdout,
                  separators=(",", ":"))
        sys.stdout.write("\n")
        return
    if "live" in words:
        facts = {
            "collected_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "system": section(system),
            "disks": section(disks),
            "temperatures": section(temperatures),
            "docker": section(lambda: docker(cfg, dns=False)),
            "backups": section(lambda: backup_logs(cfg)),
            "lab_jobs": section(lab_jobs),
        }
        if "ollama" in cfg:
            facts["ollama"] = section(lambda: ollama(cfg))
        json.dump(facts, sys.stdout, separators=(",", ":"))
        sys.stdout.write("\n")
        return
    facts = {
        "collected_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "system": section(system),
        "disks": section(disks),
        "temperatures": section(temperatures),
        "docker": section(lambda: docker(cfg)),
        "failed_units": section(failed_units),
        "updates": section(updates),
        "backups": section(lambda: backup_logs(cfg)),
        "smart": section(lambda: smart(cfg)),
        "backup_dirs": section(lambda: backup_dirs(cfg)),
        "lab_jobs": section(lab_jobs),
    }
    if "ollama" in cfg:
        facts["ollama"] = section(lambda: ollama(cfg))
    json.dump(facts, sys.stdout, separators=(",", ":"))
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
