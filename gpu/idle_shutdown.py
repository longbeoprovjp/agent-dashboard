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
