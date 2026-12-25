#!/usr/bin/env python3
"""Read-only facts about this machine, printed as one JSON object.

Runs on every watched machine. The coordinator reaches it over SSH with a key that may run only this script
(`restrict,command=...` in authorized_keys), so the agent can look but not touch. Standard library only; every
outside command has a timeout; a section that fails reports its error instead of stopping the rest.

`facts live` (the SSH command, or the argument when run locally) prints only the quick numbers (system, disks,
temperatures, containers without the DNS check, backup logs) for the home dashboard's live tiles; plain `facts` prints everything.
`facts security` prints only the security section (SSH logins from the journal, firewall counters), when facts.json
turns it on: {"security": {"firewall": true}} (firewall needs install-relay-watch.sh).
`facts changes` prints accounts, admin groups, SSH keys and logins, sshd settings, services, cron, ports and
containers as short sorted strings, for the coordinator to compare with what the owner approved.
`facts leftovers` prints sizes of things that pile up (Docker leftovers, old copies, logs) for the quarterly report.
`facts disk scan` (the dashboard's Disks tab) prints what fills the drives and what its rules suggest cleaning;
`facts disk clean ID...` cleans only suggestions from this machine's own last scan, after checking every rule again:
safe ones are deleted, the rest moved to a holding folder for 7 days (`disk restore ID`, `disk empty ID|all`).
These are the only words that delete anything; see the "disk" section below for the rules.
`facts disk settings` shows facts.json's clean-up switch and protected folders; `facts disk set B64` changes only
those two (the machine panel in Settings), keeping the file before as facts.json.before-disk-set.
`facts wake NAME` sends a Wake-on-LAN packet to a machine in facts.json's "wake" list; `facts wake-add NAME MAC
BROADCAST` adds one there (a machine joining with Wake-on-LAN through this one; backup kept).

Optional settings: facts.json next to this file, e.g. {"backup_logs": [{"name": "apps", "path":
"~/apps-weekly.log", "max_age_hours": 192, "lock": "~/backup/.lock"}], "smart": [{"name": "USB drive", "device":
"/dev/disk/by-id/ata-MODEL_SERIAL", "type": "sat"}]}.

SMART (drive health) needs root to read, so it runs `sudo -n` with one exact command line, which a sudoers rule
must allow (see install-smart-sudo.sh). Where sudo is blocked (the GPU box's tailcat service has
NoNewPrivileges), a drive entry has "cache": a file a root timer fills with the same smartctl output. It never wakes a sleeping drive (-n standby) and reports a drive that is
unplugged or switched off as "not connected" instead of an error.
"""

import base64
import fcntl
import grp
import hashlib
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
SSH_OK = re.compile(r"Accepted (?P<method>\S+) for (?P<user>\S+) from (?P<ip>[0-9a-fA-F.:]+)"
                    r"(?: port \d+)?(?: ssh2: (?P<key_type>\S+) (?P<fingerprint>SHA256:\S+))?")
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
            a = {"ts": round(ts), "user": m["user"], "ip": m["ip"], "method": m["method"]}
            if m["fingerprint"]:
                a["key"] = f"{m['key_type']} {m['fingerprint']}"
            accepted.append(a)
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


# ---------- changes: what the owner approved vs. now (break-in signs) ----------

def changes(passwd="/etc/passwd", group="/etc/group", now=None):
    """The things whose change can mean a break-in (accounts, admin groups, SSH keys and logins, sshd settings,
    services, cron, listening ports, containers), as sorted short strings: the coordinator compares them with what
    the owner approved (coordinator/changes.py). Read-only; each category fails on its own, into "errors"."""
    items, errors = {}, {}
    now = time.time() if now is None else now

    def collect(name, fn):
        try:
            values = fn()
            items[name] = sorted(set(str(x)[:200] for x in values))[:300]
        except Exception as e:
            errors[name] = f"{type(e).__name__}: {e}"[:200]

    accounts = []

    def users():
        rows = []
        for line in Path(passwd).read_text(errors="replace").splitlines():
            fields = line.split(":")
            if len(fields) < 7:
                continue
            name, uid, home, shell = fields[0], int(fields[2]), fields[5], fields[6]
            if uid == 0 or 1000 <= uid < 65534 or not shell.endswith(("nologin", "false")):
                rows.append(f"{name} uid={uid} shell={shell}")
                accounts.append((name, home))
        return rows

    collect("users", users)

    def admin_groups():
        wanted = {"sudo", "wheel", "adm", "docker", "systemd-journal", "lxd", "libvirt", "incus-admin"}
        rows = []
        for line in Path(group).read_text(errors="replace").splitlines():
            fields = line.split(":")
            if len(fields) >= 4 and fields[0] in wanted:
                rows.extend(f"{fields[0]}: {member}" for member in fields[3].split(",") if member)
        return rows

    collect("admin_groups", admin_groups)

    def ssh_keys():
        rows = []
        for name, home in accounts:
            if not os.access(home, os.R_OK):
                continue
            for filename in ("authorized_keys", "authorized_keys2"):
                path = Path(home) / ".ssh" / filename
                try:
                    lines = path.read_text(errors="replace").splitlines()
                except OSError:
                    continue
                for number, line in enumerate(lines, 1):
                    line = line.strip()
                    if not line or line.startswith("#"):
                        continue
                    parts = line.split()
                    index = next((i for i, part in enumerate(parts) if re.fullmatch(r"(?:ssh-ed25519|ssh-rsa|ecdsa-sha2-\S+|sk-\S+)", part)), None)
                    try:
                        if index is None or index + 1 >= len(parts):
                            raise ValueError
                        key_type, blob = parts[index], parts[index + 1]
                        fingerprint = "SHA256:" + base64.b64encode(hashlib.sha256(base64.b64decode(blob, validate=True)).digest()).decode().rstrip("=")
                        comment = " ".join(parts[index + 2:])[:40] or "-"
                        forced = " (forced command)" if any("command=" in p for p in parts[:index]) else ""
                        rows.append(f"{name}: {key_type} {fingerprint} {comment}{forced}")
                    except Exception:
                        rows.append(f"{name}: unreadable key line #{number}")
        return rows

    collect("ssh_keys", ssh_keys)

    def file_hash(path):
        try:
            return f"{path} sha256={hashlib.sha256(Path(path).read_bytes()).hexdigest()[:12]}"
        except OSError:
            return f"{path} unreadable"

    def ssh_config():
        paths = ["/etc/ssh/sshd_config"] + sorted(str(p) for p in Path("/etc/ssh/sshd_config.d").glob("*"))
        return [file_hash(path) for path in paths if Path(path).is_file() or path == "/etc/ssh/sshd_config"]

    collect("ssh_config", ssh_config)

    def services():
        rows = []
        code, so, _ = run(["systemctl", "list-unit-files", "--state=enabled", "--no-legend", "--no-pager", "--plain"])
        if code == 0:
            rows.extend(f"system: {line.split()[0]}" for line in so.splitlines() if line.split())
        code, so, _ = run(["systemctl", "--user", "list-unit-files", "--state=enabled", "--no-legend", "--no-pager", "--plain"])
        if code == 0:
            rows.extend(f"user: {line.split()[0]}" for line in so.splitlines() if line.split())
        return rows

    collect("services", services)

    def cron():
        rows = [file_hash("/etc/crontab")]
        for folder in ("/etc/cron.d", "/etc/cron.hourly", "/etc/cron.daily", "/etc/cron.weekly", "/etc/cron.monthly"):
            for path in sorted(Path(folder).iterdir()) if Path(folder).is_dir() else []:
                if path.is_file():
                    rows.append(file_hash(str(path)))
        code, so, se = run(["crontab", "-l"])
        if code != 127 and (code == 0 or "no crontab for" not in se.lower()):   # 127: no cron installed
            if code != 0:
                raise RuntimeError(se.strip()[:160] or f"crontab exited {code}")
            for line in so.splitlines():
                text = line.strip()
                if not text or text.startswith("#"):
                    continue
                parts = text.split()
                schedule = parts[0] if parts[0].startswith("@") else " ".join(parts[:5])
                command = parts[1] if parts[0].startswith("@") else parts[5] if len(parts) > 5 else ""
                rows.append(f"crontab: {schedule} {os.path.basename(command)} #{hashlib.sha256(text.encode()).hexdigest()[:8]}")
        return rows

    collect("cron", cron)

    def ports():
        code, so, se = run(["ss", "-Hltnu"])
        if code != 0:
            raise RuntimeError(se.strip()[:160] or f"ss exited {code}")
        rows = []
        for line in so.splitlines():
            fields = line.split()
            if len(fields) < 5 or fields[0] not in ("tcp", "udp"):
                continue
            addr = fields[4]
            match = re.search(r":(\d+)$", addr)
            if fields[0] == "udp" and match and int(match[1]) > 32767 and addr.rsplit(":", 1)[0] in ("0.0.0.0", "[::]", "*"):
                continue
            rows.append(f"{fields[0]} {addr}")
        return rows

    collect("ports", ports)

    def containers():
        code, so, se = run(["docker", "ps", "-a", "--format", "{{.Names}}\t{{.Image}}"])
        if code == 127:
            return []   # no Docker on this machine
        if code != 0:
            raise RuntimeError(se.strip()[:160] or f"docker exited {code}")
        rows = []
        for line in so.splitlines():
            name, _, image = line.partition("\t")
            repo = image.split("@", 1)[0]
            if "/" in repo and ":" in repo.rsplit("/", 1)[-1]:
                repo = repo.rsplit(":", 1)[0]
            elif "/" not in repo and ":" in repo:
                repo = repo.rsplit(":", 1)[0]
            rows.append(f"{name} ({repo})")
        return rows

    collect("containers", containers)

    def logins():
        allowed = os.geteuid() == 0
        if not allowed:
            for gid in os.getgroups():
                for name in ("systemd-journal", "adm", "wheel"):
                    try:
                        if grp.getgrnam(name).gr_gid == gid:
                            allowed = True
                    except KeyError:
                        pass
        if not allowed:
            import pwd
            user = pwd.getpwuid(os.getuid()).pw_name
            raise PermissionError("can't read the SSH log: add this account to systemd-journal (sudo usermod -aG systemd-journal " + user + ")")
        data = ssh_logins(now)
        return [f"{entry['user']} from {entry['ip']} with {entry.get('key', entry['method'])}" for entry in data["accepted"]]

    collect("logins", logins)
    return {"items": items, "errors": errors}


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
    {"wake": {"gpubox": {"mac": "aa:bb:cc:dd:ee:ff", "broadcast": "192.168.1.255"}}}"""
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
    {"ipmi": {"gpuserver": {"host": "192.168.1.120", "user": "poweron",
                             "password_file": "~/.config/gpuserver-ipmi/password", "cipher": 3}}}"""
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


# ---------- disk: what fills the drives, and cleaning up (the dashboard's Disks tab) ----------
#
# The rules follow Disk Usage (MIT, github.com/hudy9x/disk-usage): suggestions in three groups by how safe they are,
# project build folders only next to their project file, browser data never. Made for these Linux machines:
#   safe         made again with nothing lost: deleted at once
#   rebuildable  downloaded or built again, at the cost of time: moved to a holding folder for DISK_HOLD_DAYS first
#   review       may hold something still wanted: holding folder too
# Some things are only shown, with the command that removes them properly (Ollama models, Docker volumes, system
# logs). `disk clean` acts only on what this machine's own last scan suggested, checks every rule again first, and
# never follows a symlink. Put back (`disk restore`) works until the holding folder is emptied.

DISK_MIN = 10 * 1000 ** 2        # smaller things aren't worth a line
DISK_DEEP = 50 * 1000 ** 2       # below the first two levels, the tree keeps only folders at least this big
DISK_TREE_MAX = 1500
DISK_HOLD_DAYS = 7
DISK_IDLE_DAYS = 30              # a project's build folders only once the project hasn't changed for this long
DISK_SCAN_MAX_AGE = 8 * 86400    # `disk clean` refuses suggestions older than this: scan again
DISK_STATE = Path.home() / ".local" / "share" / "agent-facts" / "disk-state.json"
HOLDING = ".agent-holding"       # in each scanned root, so moving there is a rename on the same drive

# id: (title, group, why it can go, how: "delete" now | "hold" first | "show" only)
DISK_KINDS = {
    "thumbnails": ("Picture thumbnails", "safe", "File managers make them again when they show a folder", "delete"),
    "shader-cache": ("Graphics shader caches", "safe", "The graphics driver builds them again; the next start of a "
                     "game or app is a little slower", "delete"),
    "docker-build-cache": ("Docker build cache", "safe", "Docker makes it again on the next build", "delete"),
    "tool-cache": ("Download caches of coding tools", "rebuildable", "npm, Cargo, pip, uv, Go, Gradle... download "
                   "the packages again when they need them", "hold"),
    "other-cache": ("Other app caches (~/.cache)", "rebuildable", "Programs make their caches again; the first start "
                    "may be slower", "hold"),
    "rust-target": ("Rust build folder (target)", "rebuildable", "cargo build makes it again, after a full compile",
                    "hold"),
    "node-modules": ("node_modules", "rebuildable", "npm, pnpm or yarn install puts it back", "hold"),
    "web-build-cache": ("Web build cache (.next, .turbo...)", "rebuildable", "The next build makes it again", "hold"),
    "tagged-cache": ("Folder marked as a cache (CACHEDIR.TAG)", "rebuildable", "Its program marked it as a cache it "
                     "can make again", "hold"),
    "gradle-build": ("Gradle build output", "rebuildable", "The next Gradle build makes it again", "hold"),
    "py-venv": ("Python virtual environment", "rebuildable", "Made again from the project's requirements", "hold"),
    "docker-image": ("Unused Docker image", "rebuildable", "No container uses it; Docker downloads it again when one "
                     "needs it. Removed at once (no holding folder for images)", "delete"),
    "docker-undo-image": ("Undo copy of a Docker image", "review", "Kept to go back after an update; it can't be "
                          "downloaded again. Once the update is fine: `docker image rm NAME`", "show"),
    "ai-models": ("Downloaded AI models", "review", "Slow to download again; only remove models nothing uses", "hold"),
    "downloads": ("Installer or archive in Downloads", "review", "Usually not needed after installing or unpacking",
                  "hold"),
    "trash": ("The desktop Trash", "review", "Files that were already deleted once", "hold"),
    "old-copies": ("Old copy (.before-*, .bak), over 90 days", "review", "An undo copy from a change long ago",
                   "hold"),
    "ollama-models": ("Ollama models", "review", "Remove them with `ollama rm NAME`, so Ollama's own list stays "
                      "right", "show"),
    "docker-volume": ("Unused Docker volume", "review", "May hold an app's data. Look first, then `docker volume rm "
                      "NAME`", "show"),
    "system-logs": ("System logs", "safe", "Needs root: `sudo journalctl --vacuum-size=500M`", "show"),
    "update-packages": ("Downloaded update packages", "safe", "Needs root: `sudo apt clean` (Arch: `sudo paccache "
                        "-rk1`)", "show"),
}

# Home-relative folders, first match wins: specific ones before the catch-all ~/.cache/*.
DISK_AT = [
    ((".cache", "thumbnails"), "thumbnails"),
    ((".cache", "mesa_shader_cache"), "shader-cache"), ((".cache", "mesa_shader_cache_db"), "shader-cache"),
    ((".cache", "nvidia"), "shader-cache"), ((".nv", "ComputeCache"), "shader-cache"),
    ((".cache", "huggingface"), "ai-models"), ((".cache", "torch"), "ai-models"), ((".cache", "whisper"), "ai-models"),
    ((".cache", "lm-studio"), "ai-models"), ((".lmstudio", "models"), "ai-models"),
    ((".ollama", "models"), "ollama-models"),
    ((".npm", "_cacache"), "tool-cache"), ((".npm", "_npx"), "tool-cache"),
    ((".cargo", "registry"), "tool-cache"), ((".cargo", "git"), "tool-cache"),
    ((".gradle", "caches"), "tool-cache"), ((".gradle", "wrapper", "dists"), "tool-cache"),
    (("go", "pkg", "mod"), "tool-cache"), ((".m2", "repository"), "tool-cache"), ((".nuget", "packages"), "tool-cache"),
    ((".bun", "install", "cache"), "tool-cache"), ((".local", "share", "pnpm", "store"), "tool-cache"),
    ((".cache", "go-build"), "tool-cache"), ((".cache", "pip"), "tool-cache"), ((".cache", "uv"), "tool-cache"),
    ((".cache", "yarn"), "tool-cache"), ((".cache", "pnpm"), "tool-cache"), ((".cache", "ms-playwright"), "tool-cache"),
    ((".cache", "puppeteer"), "tool-cache"), ((".cache", "electron"), "tool-cache"),
    ((".cache", "electron-builder"), "tool-cache"), ((".cache", "node-gyp"), "tool-cache"),
    ((".cache", "sccache"), "tool-cache"), ((".cache", "paru"), "tool-cache"), ((".cache", "yay"), "tool-cache"),
    ((".local", "share", "Trash"), "trash"),
]

# A folder with one of these names, next to one of the marker files, outside hidden folders of home (those belong to
# installed tools: ~/.nvm's node_modules is part of the tool).
DISK_PROJECT = [
    (("target",), ("Cargo.toml",), "rust-target"),
    (("node_modules",), ("package.json",), "node-modules"),
    ((".next", ".nuxt", ".turbo", ".parcel-cache", ".svelte-kit", ".angular"), ("package.json",), "web-build-cache"),
    (("build",), ("build.gradle", "build.gradle.kts"), "gradle-build"),
    ((".venv", "venv"), ("pyproject.toml", "requirements.txt", "setup.py", "Pipfile"), "py-venv"),
]

DISK_DOWNLOAD_EXTS = (".iso", ".img", ".zip", ".tar", ".gz", ".tgz", ".xz", ".zst", ".bz2", ".7z", ".rar", ".deb",
                      ".rpm", ".appimage", ".run", ".dmg", ".exe", ".msi")

# Never suggested, and `disk clean` refuses them, anything inside them and anything holding them.
DISK_PROTECT = [
    # browsers: profiles, sign-ins and their caches
    (".mozilla",), (".librewolf",), (".zen",), (".waterfox",), (".var",),
    (".config", "google-chrome"), (".config", "google-chrome-beta"), (".config", "chromium"),
    (".config", "BraveSoftware"), (".config", "microsoft-edge"), (".config", "vivaldi"), (".config", "opera"),
    (".cache", "mozilla"), (".cache", "google-chrome"), (".cache", "chromium"), (".cache", "BraveSoftware"),
    (".cache", "microsoft-edge"), (".cache", "vivaldi"), (".cache", "zen"), (".cache", "librewolf"),
    (".cache", "epiphany"), (".local", "share", "epiphany"), (".thunderbird",), (".cache", "thunderbird"),
    # keys, passwords and sign-ins
    (".ssh",), (".gnupg",), (".password-store",), (".pki",), (".aws",), (".kube",), (".docker",),
    (".local", "share", "keyrings"), (".config", "agent-workers"), (".config", "rclone"), (".claude",), (".codex",),
    (".local", "share", "agent-facts"), (HOLDING,),
]
# The browser built into Electron apps (sign-ins, site data), wherever it sits under ~/.config/<app>/.
DISK_EMBEDDED = {"Cookies", "Cookies-journal", "Local Storage", "Session Storage", "IndexedDB", "Partitions",
                 "WebStorage", "Service Worker", "databases"}


def disk_settings(cfg):
    """facts.json "disk": {"clean": true, "roots": ["/srv/data"], "protect": ["/srv/data/family"], "tree_depth": 1}.
    tree_depth: how deep folder names go into the Browse view (default two levels plus big folders). Without "clean"
    the machine is only scanned (clean, restore and empty refuse). Home is always scanned; backup
    destinations (backup_dirs) and backup logs' folders are always protected."""
    d = cfg.get("disk") if isinstance(cfg.get("disk"), dict) else {}
    home = os.path.realpath(Path.home())
    roots = [home]
    for r in d.get("roots") or []:
        r = os.path.realpath(os.path.expanduser(str(r)))
        if os.path.isdir(r) and not any(r == x or r.startswith(x + "/") or x.startswith(r + "/") for x in roots):
            roots.append(r)
    protect = [os.path.realpath(os.path.expanduser(str(p))) for p in d.get("protect") or []]
    protect += [os.path.realpath(os.path.expanduser(b["path"])) for b in cfg.get("backup_dirs") or [] if b.get("path")]
    return home, roots, [p for p in protect if p not in ("/", home)]


def disk_parts(path, base):
    """path's parts below base, or None when it isn't inside."""
    if path == base:
        return ()
    return tuple(path[len(base) + 1:].split("/")) if path.startswith(base + "/") else None


def disk_protected(path, home, protect, holds=True):
    """Is path protected, inside something protected, or (holds) holding something protected?"""
    rel = disk_parts(path, home)
    if rel is not None:
        for p in DISK_PROTECT:
            if rel[:len(p)] == p or (holds and p[:len(rel)] == rel):
                return True
        if len(rel) >= 3 and rel[0] == ".config" and DISK_EMBEDDED.intersection(rel[2:]):
            return True
    for p in protect:
        if path == p or path.startswith(p + "/") or (holds and p.startswith(path + "/")):
            return True
    return holds and (path in ("/", home) or home.startswith(path + "/"))


def disk_kind(path, is_dir, home, now=None):
    """(kind id, note) for a folder or file the rules suggest, or None. note: why it waits (a recent project)."""
    rel = disk_parts(path, home)
    if is_dir:
        if rel is not None:
            for at, kind in DISK_AT:
                if rel == at:
                    return kind, ""
            if len(rel) == 2 and rel[0] == ".cache":
                return "other-cache", ""
        name, parent = os.path.basename(path), os.path.dirname(path)
        for names, markers, kind in DISK_PROJECT:
            if name not in names or (rel is not None and rel[0].startswith(".")):
                continue
            if any(p in ("node_modules", ".venv", "venv", "site-packages") for p in path.split("/")[:-1]):
                continue   # part of another build folder: that one is the suggestion
            if not any(os.path.isfile(os.path.join(parent, m)) for m in markers):
                continue
            if os.path.exists(os.path.join(path, ".git")):
                continue   # a real repository that happens to be called "build"
            idle = ((now or time.time()) - disk_project_changed(parent, name)) / 86400
            return kind, ("" if idle >= DISK_IDLE_DAYS else f"its project changed {idle:.0f} days ago; suggested "
                          f"after {DISK_IDLE_DAYS} quiet days")
        if (rel is None or not rel[0].startswith(".")) and disk_cachedir(path):
            return "tagged-cache", ""   # not in hidden folders of home: those belong to installed tools
        return None
    if rel is not None and len(rel) == 2 and rel[0] == "Downloads" and path.lower().endswith(DISK_DOWNLOAD_EXTS):
        return "downloads", ""
    return None


def disk_cachedir(path):
    """Does the folder carry a CACHEDIR.TAG (bford.info/cachedir: Cargo, restic, borg... mark their caches so)?"""
    try:
        with open(os.path.join(path, "CACHEDIR.TAG"), "rb") as f:
            return f.read(43) == b"Signature: 8a477f597d28d172789f06886806bc55"
    except OSError:
        return False


def disk_project_changed(project, skip):
    """When anything directly in the project folder last changed (the build folder itself left out)."""
    newest = 0.0
    try:
        with os.scandir(project) as it:
            for e in it:
                if e.name != skip:
                    try:
                        newest = max(newest, e.stat(follow_symlinks=False).st_mtime)
                    except OSError:
                        pass
    except OSError:
        pass
    return newest


def disk_in_use():
    """Paths running programs use (their folder and program file), the text of service files and the crontab (so a
    virtual environment a timer starts is never suggested), and every Docker container's mounted folders."""
    paths = set()
    for pid in os.listdir("/proc"):
        if pid.isdigit():
            for link in ("cwd", "exe"):
                try:
                    paths.add(os.readlink(f"/proc/{pid}/{link}").removesuffix(" (deleted)"))
                except OSError:
                    pass
    text = []
    for d in ("/etc/systemd/system", str(Path.home() / ".config" / "systemd" / "user")):
        for root, _, files in os.walk(d):
            for f in files:
                if f.endswith((".service", ".timer", ".conf")):
                    try:
                        text.append(Path(root, f).read_text(errors="replace")[:20000])
                    except OSError:
                        pass
    text.append(run(["crontab", "-l"], timeout=10)[1])
    mounts = set()
    if any(Path(d, "docker").exists() for d in ("/usr/bin", "/usr/local/bin")):
        ids = run(["docker", "ps", "-aq"], timeout=20)[1].split()   # stopped ones too: they start again
        if ids:
            so = run(["docker", "inspect", "--format", "{{range .Mounts}}{{.Source}}\n{{end}}"] + ids, timeout=30)[1]
            mounts = {m.strip() for m in so.splitlines() if m.strip().startswith("/")}
    return paths, "\n".join(text), mounts


def disk_using(path, in_use):
    paths, text, mounts = (tuple(in_use) + (set(),))[:3]
    if any(p == path or p.startswith(path + "/") for p in paths):
        return "a running program uses it"
    if any(m == path or m.startswith(path + "/") or path.startswith(m + "/") for m in mounts):
        return "a Docker container's folder (mounted into it)"
    if path + "/" in text or re.search(re.escape(path) + r"(?![\w.-])", text):
        return "a service or the crontab names it"
    return ""


def disk_du(root, timeout=240):
    """{folder: bytes on disk} for every folder under root, on root's drive only (du -x: hard links once, sparse
    files at their real size, no symlinks followed). Folders it may not read count as what it could read."""
    code, so, se = disk_run(["du", "-x", "-0", "-B1", "--", root], timeout)
    sizes = {}
    for rec in so.split("\0"):
        n, _, p = rec.partition("\t")
        if p and n.isdigit():
            sizes[p] = int(n)
    if root not in sizes:
        raise RuntimeError(se.strip()[-200:] or f"du exited {code}")
    return sizes


def disk_run(cmd, timeout):
    """run() for file names: any bytes a name holds survive the round trip (surrogateescape)."""
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=timeout)
    except FileNotFoundError:
        return 127, "", f"{cmd[0]}: not installed"
    dec = lambda b: b.decode("utf-8", "surrogateescape")
    return p.returncode, dec(p.stdout), dec(p.stderr)


def disk_id(text):
    import hashlib
    return hashlib.sha1(text.encode("utf-8", "surrogateescape")).hexdigest()[:12]


def disk_size(path):
    try:
        st = os.lstat(path)
        return st.st_blocks * 512
    except OSError:
        return 0


def disk_docker(cfg):
    """Docker's leftovers as findings: the build cache, unused images (not the ones kept on purpose) and unused
    volumes (shown only)."""
    if not any(Path(d, "docker").exists() for d in ("/usr/bin", "/usr/local/bin")):
        return []
    code, so, se = run(["docker", "system", "df", "-v", "--format", "{{json .}}"], timeout=60)
    if code != 0:
        raise RuntimeError(se.strip()[:200] or f"docker exited {code}")
    d = json.loads(so)
    keep = set(cfg.get("keep_images") or ["restic/restic"])
    out = []
    cache = sum(gb(b.get("Size")) for b in d.get("BuildCache") or [] if b.get("Shared") != "true")
    if cache * 1e9 >= DISK_MIN:
        out.append({"id": "docker-cache", "path": "Docker build cache", "type": "docker", "size": int(cache * 1e9),
                    "kind": "docker-build-cache"})
    for i in d.get("Images") or []:
        name = f"{i.get('Repository')}:{i.get('Tag')}"
        if name == "<none>:<none>":
            name = "untagged image " + str(i.get("ID", "")).removeprefix("sha256:")[:12]
        size = int(gb(i.get("UniqueSize")) * 1e9)
        if i.get("Containers") == "0" and size >= DISK_MIN and i.get("Repository") not in keep:
            undo = re.search(r"before|backup|rollback|undo|pre-update|\bold\b", name, re.I)
            out.append({"id": "img-" + str(i.get("ID", "")).removeprefix("sha256:")[:12], "path": name,
                        "type": "docker", "size": size, "kind": "docker-undo-image" if undo else "docker-image"})
    for v in d.get("Volumes") or []:
        size = int(gb(v.get("Size")) * 1e9)
        if v.get("Links") == "0" and size >= DISK_MIN:
            out.append({"id": "vol-" + disk_id(v["Name"]), "path": v["Name"][:80], "type": "docker", "size": size,
                        "kind": "docker-volume"})
    return out


def disk_old_copies(home, protect):
    """Old undo copies (.before-*, .bak...) over 90 days old and at least DISK_MIN, files or folders."""
    names = lambda xs: [w for x in xs for w in ("-o", "-name", x)][1:]
    so = disk_run(["find", home, "-xdev", "("] + names(SKIP_DIRS) + ["-o", "-name", HOLDING, ")", "-prune", "-o", "("]
             + names(OLD_COPIES) + [")", "-mtime", "+90", "-prune", "-printf", "%y\\t%p\\0"], 60)[1]
    out = []
    for rec in so.split("\0"):
        t, _, p = rec.partition("\t")
        if p and t in ("f", "d") and not disk_protected(p, home, protect):
            out.append((p, t == "d"))
    return out


def disk_scan(cfg, now=None):
    """What fills each scanned drive: the folder tree (two levels, then only big folders), suggestions, protected
    things found, and the holding folder. Saves the suggestions for `disk clean`; empties held things whose time is up."""
    now = now or time.time()
    started = time.monotonic()
    home, roots, protect = disk_settings(cfg)
    tree_depth = (cfg.get("disk") or {}).get("tree_depth")   # e.g. 1: only the top folders' names leave the machine
    tree_depth = tree_depth if isinstance(tree_depth, int) and not isinstance(tree_depth, bool) and tree_depth > 0 else None
    in_use = disk_in_use()
    emptied = disk_expire(now)
    tree, findings, shielded, drives, errors, seen_dev = [], [], [], [], [], set()

    def add(path, is_dir, size, kind, note=""):
        how = DISK_KINDS[kind][3]
        use = disk_using(path, in_use) if how != "show" else ""
        findings.append({"id": disk_id(path), "path": path, "type": "dir" if is_dir else "file", "size": size,
                         "kind": kind, "note": use or note, "in_use": bool(use)})

    for root in roots:
        try:
            st = os.statvfs(root)
            dev = os.stat(root).st_dev
            if dev not in seen_dev:
                seen_dev.add(dev)
                drives.append({"root": root, "mount": disk_mount(root), "total": st.f_blocks * st.f_frsize,
                               "free": st.f_bavail * st.f_frsize, "used": (st.f_blocks - st.f_bfree) * st.f_frsize})
            sizes = disk_du(root)
        except Exception as e:
            errors.append(f"{root}: {type(e).__name__}: {e}"[:300])
            continue
        depth = lambda p: 0 if p == root else p[len(root):].count("/")
        keep = (lambda p, n: depth(p) <= tree_depth) if tree_depth else (lambda p, n: depth(p) <= 2 or n >= DISK_DEEP)
        tree += [[p, n] for p, n in sizes.items() if keep(p, n)
                 and (p == root or not disk_protected(os.path.dirname(p), home, protect, holds=False))]   # names inside protected folders stay private
        skip = None
        for p in sorted(sizes, key=lambda x: x.split("/")):
            if skip and (p == skip or p.startswith(skip + "/")):
                continue
            skip = None
            if p == root:
                continue
            n = sizes[p]
            if disk_protected(p, home, protect, holds=False):
                skip = p
                if n >= DISK_MIN:
                    shielded.append([p, n])   # its insides are skipped, so each protected folder shows once
                continue
            if n < DISK_MIN:
                skip = p       # nothing below a small folder is big
                continue
            k = disk_kind(p, True, home, now)
            if k:
                skip = p
                add(p, True, n, *k)
        if root == home:
            dl = os.path.join(home, "Downloads")
            try:
                with os.scandir(dl) as it:
                    for e in it:
                        if e.is_file(follow_symlinks=False) and disk_kind(e.path, False, home):
                            st = e.stat(follow_symlinks=False)
                            if st.st_blocks * 512 >= DISK_MIN and now - st.st_mtime > 7 * 86400:
                                add(e.path, False, st.st_blocks * 512, "downloads")
            except OSError:
                pass
            try:
                for p, is_dir in disk_old_copies(home, protect):
                    n = sizes.get(p) if is_dir else disk_size(p)
                    if n and n >= DISK_MIN and not any(f["path"] == p or p.startswith(f["path"] + "/") for f in findings):
                        add(p, is_dir, n, "old-copies")
            except Exception as e:
                errors.append(f"old copies: {type(e).__name__}: {e}"[:300])
    try:
        for f in disk_docker(cfg):
            f.update({"note": "", "in_use": False})
            findings.append(f)
    except Exception as e:
        errors.append(f"docker: {type(e).__name__}: {e}"[:300])
    for kind, path in (("system-logs", "/var/log/journal"), ("update-packages", "/var/cache/apt"),
                       ("update-packages", "/var/cache/pacman/pkg")):
        n = (du_gb([path]) or 0) * 1e9
        if n >= 500 * 1000 ** 2:
            findings.append({"id": disk_id(path), "path": path, "type": "dir", "size": int(n), "kind": kind,
                             "note": "", "in_use": False})
    for f in findings:
        title, group, why, how = DISK_KINDS[f["kind"]]
        f.update({"title": title, "group": group, "why": why, "how": how,
                  "ok": how != "show" and not f["in_use"] and not f["note"]})
    findings.sort(key=lambda f: -f["size"])
    tree.sort(key=lambda r: -r[1])
    state = disk_state()
    state.update({"scanned_at": now, "findings": {f["id"]: {k: f[k] for k in ("path", "type", "kind", "size")}
                                                  for f in findings if f["ok"]}})
    disk_save(state)
    return {"scanned_at": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(now)),
            "took_s": round(time.monotonic() - started, 1), "home": home, "roots": roots, "drives": drives,
            "tree": tree[:DISK_TREE_MAX], "findings": findings, "protected": sorted(shielded, key=lambda r: -r[1])[:50],
            "held": disk_held(state), "emptied": emptied, "hold_days": DISK_HOLD_DAYS, "errors": errors,
            "can_clean": bool((cfg.get("disk") or {}).get("clean"))}


def disk_mount(path):
    best = "/"
    try:
        for line in Path("/proc/mounts").read_text().splitlines():
            m = line.split()[1].replace("\\040", " ")
            if (path == m or path.startswith(m.rstrip("/") + "/")) and len(m) > len(best):
                best = m
    except OSError:
        pass
    return best


def disk_state():
    try:
        s = json.loads(DISK_STATE.read_text())
        return s if isinstance(s, dict) else {}
    except (OSError, ValueError):
        return {}


def disk_save(state):
    DISK_STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = DISK_STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state))
    os.chmod(tmp, 0o600)
    os.replace(tmp, DISK_STATE)


def disk_held(state):
    return [{"id": i, **{k: h.get(k) for k in ("path", "kind", "size", "held_at", "until")}}
            for i, h in (state.get("held") or {}).items()]


def disk_rmtree(path):
    """Delete a folder or file, also where a tool made its files read-only (Go's module cache)."""
    import shutil

    def again(fn, p, _):
        try:
            os.chmod(os.path.dirname(p), 0o700)
            os.chmod(p, 0o700) if os.path.isdir(p) and not os.path.islink(p) else None
            fn(p)
        except FileNotFoundError:
            pass

    if os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path, onexc=again) if sys.version_info >= (3, 12) else shutil.rmtree(path, onerror=again)
    elif os.path.lexists(path):
        os.unlink(path)


def disk_expire(now):
    """Empty held things whose days are up. Returns how many."""
    state = disk_state()
    held = state.get("held") or {}
    gone = [i for i, h in held.items() if h.get("until", 0) <= now]
    for i in gone:
        try:
            disk_rmtree(os.path.dirname(held[i]["holding"]))
            del held[i]
        except (OSError, KeyError):
            pass
    if gone:
        disk_save(state)
    return len(gone)


def disk_check(f, home, roots, protect, in_use):
    """Why this saved suggestion may not be cleaned now, or "" when every rule still holds."""
    p = f.get("path") or ""
    if f["type"] == "docker":
        return "only shown, never removed from here" if DISK_KINDS[f["kind"]][3] == "show" else ""
    if not p.startswith("/") or os.path.realpath(p) != p:
        return "the path changed (a link?)"
    try:
        st = os.lstat(p)
    except OSError:
        return "it's gone already"
    import stat as st_mod
    if st_mod.S_ISLNK(st.st_mode) or st_mod.S_ISDIR(st.st_mode) != (f["type"] == "dir"):
        return "it's not the same kind of thing any more"
    if not any(p.startswith(r + "/") for r in roots):
        return "it's outside the scanned folders"
    if disk_protected(p, home, protect):
        return "it's protected"
    if f["kind"] == "old-copies":
        ok = time.time() - st.st_mtime > 90 * 86400
    else:
        k = disk_kind(p, f["type"] == "dir", home)
        ok = bool(k) and k[0] == f["kind"] and not k[1]
    if not ok:
        return "the rules don't suggest it any more"
    if DISK_KINDS[f["kind"]][3] == "show":
        return "only shown, never removed from here"
    return disk_using(p, in_use)


def disk_holding_for(path, roots):
    root = max((r for r in roots if path.startswith(r + "/")), key=len)
    return os.path.join(root, HOLDING)


def disk_clean(cfg, ids, now=None):
    """Clean the suggestions with these ids from the last scan: safe ones are deleted, the rest moved to the holding
    folder. Every rule is checked again on the machine first."""
    now = now or time.time()
    home, roots, protect = disk_settings(cfg)
    state = disk_state()
    saved = state.get("findings") or {}
    if now - state.get("scanned_at", 0) > DISK_SCAN_MAX_AGE:
        return {"error": "the last scan is too old: scan again first"}
    in_use, results = disk_in_use(), []
    held = state.setdefault("held", {})
    for i in ids[:100]:
        f = saved.get(i)
        if not f:
            results.append({"id": i, "ok": False, "error": "not in the last scan's suggestions"})
            continue
        why = disk_check(f, home, roots, protect, in_use)
        if why:
            results.append({"id": i, "ok": False, "path": f["path"], "error": why})
            continue
        try:
            if f["type"] == "docker":
                if f["kind"] == "docker-build-cache":
                    code, so, se = run(["docker", "builder", "prune", "-f"], timeout=300)
                else:
                    img = i.removeprefix("img-")
                    if not re.fullmatch(r"[0-9a-f]{12}", img):
                        raise RuntimeError("not an image id")
                    if run(["docker", "ps", "-aq", "--filter", f"ancestor={img}"], timeout=30)[1].strip():
                        raise RuntimeError("a container uses it now")
                    code, so, se = run(["docker", "image", "rm", img], timeout=120)
                if code != 0:
                    raise RuntimeError(se.strip()[-200:] or f"docker exited {code}")
                did = "deleted"
            elif DISK_KINDS[f["kind"]][3] == "delete":
                disk_rmtree(f["path"])
                did = "deleted"
            else:
                box = os.path.join(disk_holding_for(f["path"], roots), i)
                os.makedirs(box, mode=0o700, exist_ok=True)
                dest = os.path.join(box, os.path.basename(f["path"]))
                os.rename(f["path"], dest)
                held[i] = {"path": f["path"], "holding": dest, "kind": f["kind"], "size": f["size"], "held_at": now,
                           "until": now + DISK_HOLD_DAYS * 86400}
                did = "held"
            del saved[i]
            results.append({"id": i, "ok": True, "path": f["path"], "did": did, "size": f["size"]})
        except Exception as e:
            results.append({"id": i, "ok": False, "path": f["path"], "error": f"{type(e).__name__}: {e}"[:200]})
    disk_save(state)
    return {"results": results, "held": disk_held(state)}


def disk_restore(ids):
    """Put held things back where they were, when nothing new is there now."""
    state, results = disk_state(), []
    held = state.get("held") or {}
    for i in ids[:100]:
        h = held.get(i)
        if not h:
            results.append({"id": i, "ok": False, "error": "not in the holding folder"})
            continue
        if os.path.lexists(h["path"]):
            results.append({"id": i, "ok": False, "path": h["path"], "error": "something new is at that path now"})
            continue
        try:
            os.makedirs(os.path.dirname(h["path"]), exist_ok=True)
            os.rename(h["holding"], h["path"])
            os.rmdir(os.path.dirname(h["holding"]))
            del held[i]
            results.append({"id": i, "ok": True, "path": h["path"], "did": "restored", "size": h.get("size")})
        except OSError as e:
            results.append({"id": i, "ok": False, "path": h["path"], "error": f"{type(e).__name__}: {e}"[:200]})
    disk_save(state)
    return {"results": results, "held": disk_held(state)}


def disk_empty(ids):
    """Delete held things now instead of when their days are up ("all": everything held)."""
    state, results = disk_state(), []
    held = state.get("held") or {}
    for i in (list(held) if ids == ["all"] else ids[:100]):
        h = held.get(i)
        if not h:
            results.append({"id": i, "ok": False, "error": "not in the holding folder"})
            continue
        try:
            disk_rmtree(os.path.dirname(h["holding"]))
            del held[i]
            results.append({"id": i, "ok": True, "path": h["path"], "did": "deleted", "size": h.get("size")})
        except OSError as e:
            results.append({"id": i, "ok": False, "path": h["path"], "error": f"{type(e).__name__}: {e}"[:200]})
    disk_save(state)
    return {"results": results, "held": disk_held(state)}


DISK_PATH_RE = re.compile(r"(/|~/)[^\x00-\x1f\x7f]{0,298}")
DISK_ALWAYS = ("browsers' profiles, SSH and GPG keys, the Claude and Codex folders, agent-workers, the holding folder, "
               "backup destinations")


def disk_config(cfg):
    """What the dashboard's machine panel shows and may change: facts.json "disk" clean and protect."""
    d = cfg.get("disk") if isinstance(cfg.get("disk"), dict) else {}
    return {"clean": bool(d.get("clean")), "protect": [str(p) for p in d.get("protect") or []],
            "roots": [str(r) for r in d.get("roots") or []], "tree_depth": d.get("tree_depth"), "always": DISK_ALWAYS}


def disk_set(path, payload):
    """`disk set B64`: B64 is base64url JSON {"clean": bool, "protect": [paths]}. Changes only those two keys of
    facts.json's "disk" (roots, tree_depth and everything else stay); the file before is kept as
    facts.json.before-disk-set. Paths: absolute or ~/..., no control characters, no "..", at most 50."""
    try:
        raw = base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))
        want = json.loads(raw.decode())
    except (ValueError, UnicodeDecodeError):
        return {"error": "not a settings change"}
    if not isinstance(want, dict) or set(want) - {"clean", "protect"}:
        return {"error": "only clean and protect can be changed from the dashboard"}
    if "clean" in want and not isinstance(want["clean"], bool):
        return {"error": "clean must be true or false"}
    protect = want.get("protect")
    if protect is not None:
        if not isinstance(protect, list) or len(protect) > 50:
            return {"error": "protect must be a list of at most 50 folders"}
        for p in protect:
            if not isinstance(p, str) or not DISK_PATH_RE.fullmatch(p) or ".." in p.split("/"):
                return {"error": f"not a folder path: {str(p)[:80]!r} (start with / or ~/)"}
        protect = list(dict.fromkeys(p.rstrip("/") or "/" for p in protect))
        if "/" in protect or "~" in protect:
            return {"error": "protecting / or the whole home folder would stop every clean-up; switch clean-up off instead"}
    try:
        text = path.read_text() if path.exists() else "{}"
        cfg = json.loads(text)
    except (OSError, ValueError):
        return {"error": "facts.json is not valid JSON; not changed"}
    if not isinstance(cfg, dict) or not isinstance(cfg.get("disk", {}), dict):
        return {"error": "facts.json's disk setting is not an object; not changed"}
    d = cfg.setdefault("disk", {})
    if "clean" in want:
        d["clean"] = want["clean"]
    if protect is not None:
        if protect:
            d["protect"] = protect
        else:
            d.pop("protect", None)
    if path.exists():
        (path.parent / (path.name + ".before-disk-set")).write_text(text)
    tmp = path.parent / (path.name + ".new")
    tmp.write_text(json.dumps(cfg, indent=2) + "\n")
    os.replace(tmp, path)
    return {"ok": True, **disk_config(cfg)}


def disk(cfg, words, cfg_path=None):
    """`disk scan`, `disk clean ID...`, `disk restore ID...`, `disk empty ID...|all`, `disk settings`,
    `disk set B64` (see disk_set). One at a time (a lock)."""
    verb, ids = (words + [""])[0], [w for w in words[1:] if re.fullmatch(r"(img-|vol-)?[0-9a-f]{12}|docker-cache|all", w)]
    if verb == "settings":
        return disk_config(cfg)
    if verb == "set":
        if len(words) != 2 or not re.fullmatch(r"[A-Za-z0-9_-]{1,8000}", words[1]):
            return {"error": "disk set takes one base64url word"}
        return disk_set(cfg_path or HERE / "facts.json", words[1])
    if verb not in ("scan", "clean", "restore", "empty"):
        return {"error": f"unknown disk word {verb!r}"}
    DISK_STATE.parent.mkdir(parents=True, exist_ok=True)
    with open(DISK_STATE.with_suffix(".lock"), "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return {"error": "busy: another scan or clean-up is running here"}
        if verb == "scan":
            return disk_scan(cfg)
        if not (cfg.get("disk") or {}).get("clean"):
            return {"error": "clean-up is off on this machine: facts.json needs \"disk\": {\"clean\": true}"}
        if not ids:
            return {"error": "no ids"}
        return {"clean": lambda: disk_clean(cfg, ids), "restore": lambda: disk_restore(ids),
                "empty": lambda: disk_empty(ids)}[verb]()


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
    if words[:1] == ["changes"]:
        json.dump({"collected_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "changes": section(changes)}, sys.stdout,
                  separators=(",", ":"))
        sys.stdout.write("\n")
        return
    if words[:1] == ["app-scans"]:
        json.dump({"collected_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "app_scans": section(app_scans)}, sys.stdout,
                  separators=(",", ":"))
        sys.stdout.write("\n")
        return
    if words[:1] == ["disk"]:
        json.dump({"collected_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "disk": section(lambda: disk(cfg, words[1:], HERE / "facts.json"))},
                  sys.stdout, separators=(",", ":"))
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
