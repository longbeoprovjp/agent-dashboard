#!/usr/bin/env python3
"""Idle shutdown for an on-demand GPU machine (Supermicro): powers off after IDLE_MINUTES with nothing going on.
It is started again with IPMI power on (dashboard "Power on", agent.py power <machine> on, through backupbox).

Busy (any one keeps it on, and restarts the idle clock):
- booted less than IDLE_MINUTES ago
- an Ollama request in the last REQUEST_MINUTES (the token counter's last_request) or a model still loaded
  (Ollama unloads a model 5 minutes after its last request, so a short window is enough: about 40 minutes
  after the last use it switches off, instead of an hour)
- a terminal in use (SSH shell, console, tmux); the agent's restricted keys never get a terminal, so the dashboards
  polling it don't count
- a running VM (virsh), or package updates installing (dpkg lock, home-update, unattended-upgrades)
- running work: a program on the GPU (not Ollama), the GPU busy, a high CPU load, or a long job started from a login
  without a terminal (setsid, nohup, cron): running_work, the same check as the dashboard's Restart and Power off
- the file /etc/idle-shutdown.disable exists: `sudo touch /etc/idle-shutdown.disable` keeps it on until removed

Runs as root from idle-shutdown.timer every 5 minutes; the idle clock lives in /run (reset at every boot).
`idle_shutdown.py --check` only prints what it sees. Standard library only.
"""
import json
import os
import sqlite3
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

IDLE_MINUTES = 30
REQUEST_MINUTES = 10   # an Ollama request keeps it busy this long
DB = "/home/long/ollama-tokens.db"
OLLAMA = "http://127.0.0.1:11435"
STATE = Path("/run/idle-shutdown/last-busy")
DISABLE = Path("/etc/idle-shutdown.disable")


def sh(cmd):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
        return p.returncode, p.stdout
    except (OSError, subprocess.TimeoutExpired):
        return 127, ""



def run(cmd, timeout=20):   # running_work's runner, as in update_ctl.py
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout, p.stderr
    except (OSError, subprocess.TimeoutExpired) as e:
        return -1, "", str(e)


# ---------- running work (copied from updates/update_ctl.py: keep the two alike) ----------
GPU_IGNORE = ("ollama",)   # a loaded model isn't work: Ollama unloads it by itself, and a request in flight shows as GPU use
WORK_CPU_SECONDS = 60      # a program started from a login counts once it has used this much CPU time
# Services that run what a person sends them (the Precision's remote shell): what runs under them is a person's work
SHELL_UNITS = ("tailcat-cmd.service", "sshd.service", "ssh.service")
WORK_MAX = 6


def _clean(s, n=90):
    return "".join(c if c.isprintable() else "?" for c in s)[:n]


def _cpu_text(sec):
    return f"{sec / 3600:.1f} h" if sec >= 3600 else f"{sec / 60:.0f} min"


def _unit(proc, pid):
    try:
        return (proc / str(pid) / "cgroup").read_text().strip().rsplit("/", 1)[-1]
    except OSError:
        return ""


def _by_person(unit):
    """Started by a person: a login (session-*.scope, tmux), a desktop app (*.scope) or a remote shell service."""
    return unit.endswith(".scope") or unit in SHELL_UNITS


def _service(proc, pid):
    """Part of a systemd service (system or user) that starts by itself, rather than started by a person?"""
    return not _by_person(_unit(proc, pid)) and _unit(proc, pid).endswith(".service")


def running_work(proc=Path("/proc"), runner=None, own=None, load=None, cores=None):
    """What a restart or power-off would cut short, one short line each (empty = nothing found): programs on the GPU
    (not Ollama), a busy GPU, a high CPU load, and long-running programs started from a login (SSH, setsid, nohup,
    tmux, cron: they live in a session-*.scope, which no service manager starts again)."""
    runner = runner or run
    out, seen = [], set()
    code, so, _ = runner(["nvidia-smi", "--query-compute-apps=pid,process_name,used_memory",
                          "--format=csv,noheader,nounits"], 15)
    for line in so.splitlines() if code == 0 else []:
        f = [x.strip() for x in line.split(",")]
        if len(f) < 3 or not f[0].isdigit():
            continue
        name = f[1].rsplit("/", 1)[-1]
        if any(w in name.lower() for w in GPU_IGNORE) or _service(proc, f[0]):
            continue   # a service (the desktop, ComfyUI, Ollama) starts again by itself; while computing it shows as GPU use
        seen.add(int(f[0]))
        out.append(f"on the GPU: {_clean(name)} (pid {f[0]}, {f[2]} MB)")
    code, so, _ = runner(["nvidia-smi", "--query-gpu=utilization.gpu", "--format=csv,noheader,nounits"], 15)
    use = max((int(x) for x in so.split() if x.isdigit()), default=0) if code == 0 else 0
    if use >= 20:
        out.append(f"GPU {use}% busy")
    load = os.getloadavg()[0] if load is None else load
    cores = cores or os.cpu_count() or 1
    if load >= max(2.0, cores * 0.75):
        out.append(f"high CPU load ({load:.1f} on {cores} cores)")
    hz = os.sysconf("SC_CLK_TCK")
    skip, p = set(), own or os.getpid()
    while p > 1 and p not in skip:   # this script and the login that started it
        skip.add(p)
        try:
            p = int((proc / str(p) / "stat").read_text().rpartition(")")[2].split()[1])
        except (OSError, ValueError, IndexError):
            break
    graphical = {}

    def desktop(unit):   # a local desktop login (gdm, sddm): its shell and helpers aren't work
        sid = unit[len("session-"):-len(".scope")] if unit.startswith("session-") else ""
        if sid and sid not in graphical:
            code, so, _ = runner(["loginctl", "show-session", sid, "-p", "Type", "--value"], 10)
            graphical[sid] = code == 0 and so.strip() in ("x11", "wayland", "mir")
        return graphical.get(sid, False)

    found = []
    for d in proc.iterdir():
        if not d.name.isdigit() or int(d.name) in skip or int(d.name) in seen:
            continue
        try:
            unit = _unit(proc, d.name)
            if not (unit.startswith(("session-", "tmux-spawn-")) or unit in SHELL_UNITS) or desktop(unit):
                continue
            f = (d / "stat").read_text().rpartition(")")[2].split()
            cpu = (int(f[11]) + int(f[12])) / hz
            if cpu < WORK_CPU_SECONDS:
                continue
            args = [a.decode(errors="replace") for a in (d / "cmdline").read_bytes().split(b"\0") if a]
            if args:
                args[0] = args[0].rsplit("/", 1)[-1]
                found.append((cpu, f"{_clean(' '.join(args))} (pid {d.name}, {_cpu_text(cpu)} of CPU)"))
        except (OSError, ValueError, IndexError):
            continue
    out += [t for _, t in sorted(found, reverse=True)]
    return out[:WORK_MAX] + ([f"and {len(out) - WORK_MAX} more"] if len(out) > WORK_MAX else [])

def last_request_age():
    """Seconds since the last Ollama request through the counter, or None if there was none."""
    try:
        con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True, timeout=5)
        row = con.execute("select value from meta where key = 'last_request'").fetchone()
        con.close()
    except sqlite3.Error:
        return None
    if not row:
        return None
    try:
        return time.time() - time.mktime(time.strptime(row[0], "%Y-%m-%dT%H:%M:%S%z"))
    except ValueError:
        return None


def reasons():
    """Why the machine is busy right now (empty list = idle)."""
    out = []
    if DISABLE.exists():
        out.append(f"{DISABLE} exists")
    uptime = float(Path("/proc/uptime").read_text().split()[0])
    if uptime < IDLE_MINUTES * 60:
        out.append(f"booted {uptime / 60:.0f} min ago")
    age = last_request_age()
    if age is not None and age < REQUEST_MINUTES * 60:
        out.append(f"Ollama used {age / 60:.0f} min ago")
    try:
        with urllib.request.urlopen(OLLAMA + "/api/ps", timeout=3) as r:
            models = [m.get("name") for m in json.load(r).get("models") or []]
        if models:
            out.append("model loaded: " + ", ".join(models))
    except (OSError, ValueError):
        pass
    # A terminal in use (SSH with a shell, the console, tmux): any process on a tty that isn't the login prompt.
    # `who` can't tell: on Debian 13 it also lists SSH sessions without a terminal (the dashboards' restricted keys).
    _, ps = sh(["ps", "-eo", "tty=,user=,comm="])
    users = sorted({f[1] for f in (line.split(None, 2) for line in ps.splitlines())
                    if len(f) == 3 and f[0] != "?" and f[2] not in ("agetty", "getty", "login")})
    if users:
        out.append("terminal open: " + ", ".join(users))
    code, vms = sh(["virsh", "-c", "qemu:///system", "list", "--name"])
    if code == 0 and vms.strip():
        out.append("VM running: " + ", ".join(vms.split()))
    for unit in ("home-update.service", "unattended-upgrades-run.service", "apt-daily-upgrade.service"):
        if sh(["systemctl", "is-active", "--quiet", unit])[0] == 0:
            out.append(f"{unit} running")
    if sh(["fuser", "-s", "/var/lib/dpkg/lock-frontend"])[0] == 0:
        out.append("packages installing")
    out += running_work()   # GPU programs, a high load, long jobs started over SSH without a terminal (setsid, nohup)
    return out


def main():
    busy = reasons()
    now = time.time()
    if "--check" in sys.argv:
        print("busy: " + "; ".join(busy) if busy else "idle")
        return
    STATE.parent.mkdir(parents=True, exist_ok=True)
    if busy or not STATE.exists():
        STATE.write_text(str(now))
        return
    idle_for = now - float(STATE.read_text() or now)
    if idle_for >= IDLE_MINUTES * 60:
        print(f"idle for {idle_for / 60:.0f} min: powering off", flush=True)
        os.execvp("systemctl", ["systemctl", "poweroff"])


if __name__ == "__main__":
    main()
