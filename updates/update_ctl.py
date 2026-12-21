#!/usr/bin/env python3
"""Package updates for this machine, started from the agent dashboard.

The coordinator's agent_update key may run only this script (command= in authorized_keys), and the script knows
five words and nothing else:

    status          updates waiting, whether an update is running, how the last one went, planned restart
    update          starts home-update.service, which installs every waiting update as root
    restart         restarts the machine in one minute
    restart-cancel  cancels that restart (or a planned power-off)
    poweroff        switches the machine off in one minute (Arch/CachyOS only: the Precision; Wake-on-LAN starts it)

Root work goes through sudo rules for these exact command lines (install-updates.sh), so no password is stored
anywhere. Standard library only; prints one JSON object.

Arch/CachyOS (the Precision, install-updates-arch.sh): the script runs under tailcat's service, which has
NoNewPrivileges, so sudo can't work there. Instead it drops an empty file named after the word into REQUESTS, and a
root path unit (agent-update-req) does the action; the file's name is the only thing it reads. Updates there are
manual: nothing installs by itself.
"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

STATE = Path("/var/lib/home-update")
UNIT = "home-update.service"
REQUESTS = Path("/var/lib/agent-update/requests")
ARCH = Path("/usr/bin/pacman").exists() and not Path("/usr/bin/apt").exists()
SUDO = {
    "update": ["/usr/bin/systemctl", "start", "--no-block", UNIT],
    "restart": ["/usr/sbin/shutdown", "-r", "+1"],
    "restart-cancel": ["/usr/sbin/shutdown", "-c"],
}


def run(cmd, timeout=60):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout, p.stderr
    except (OSError, subprocess.TimeoutExpired) as e:
        return -1, "", str(e)


def unit_prop(unit, prop):
    return run(["systemctl", "show", unit, "-p", prop, "--value"])[1].strip()


def unix(value):
    """systemd's "Wed 2026-12-09 06:24:31 UTC" (this machine's time zone) as seconds, or None for never."""
    try:
        return int(time.mktime(time.strptime(" ".join(value.split()[1:3]), "%Y-%m-%d %H:%M:%S")))
    except ValueError:
        return None


def lists_age_days():
    """Days since the newest package list (InRelease) changed. Debian re-signs its lists at least weekly, so old
    lists mean "nothing waiting" can't be trusted: the daily refresh isn't working."""
    times = [f.stat().st_mtime for f in Path("/var/lib/apt/lists").glob("*_InRelease")]
    return round((time.time() - max(times)) / 86400, 1) if times else None


def shutdown_mode():
    """"poweroff" or "reboot" for a planned shutdown, else None."""
    try:
        for line in Path("/run/systemd/shutdown/scheduled").read_text().splitlines():
            if line.startswith("MODE="):
                return line[5:].strip()
    except OSError:
        pass
    return None


def restart_at():
    try:
        for line in Path("/run/systemd/shutdown/scheduled").read_text().splitlines():
            if line.startswith("USEC="):
                return int(line[5:]) // 1_000_000
    except (OSError, ValueError):
        pass
    return None


def status():
    _, out, _ = run(["apt", "list", "--upgradable"])
    lines = [l for l in out.splitlines() if "/" in l and "upgradable" in l]
    try:
        last = json.loads((STATE / "last.json").read_text())
    except (OSError, ValueError):
        last = None
    auto = run(["apt-config", "dump", "APT::Periodic::Unattended-Upgrade"])[1]
    return {
        "running": unit_prop(UNIT, "ActiveState") in ("activating", "active"),
        "upgradable": len(lines),
        "security": sum("-security" in l for l in lines),
        "examples": [l.split("/")[0] for l in lines[:8]],
        "lists_age_days": lists_age_days(),
        "last": last,
        "auto": {
            "on": '"1"' in auto,
            "last_run": unix(unit_prop("apt-daily-upgrade.timer", "LastTriggerUSec")),
            "result": unit_prop("apt-daily-upgrade.service", "Result") or None,
        },
        "reboot_required": Path("/run/reboot-required").exists(),
        "restart_at": restart_at(), "shutdown_mode": shutdown_mode(),
        "now": int(time.time()),
    }


def status_arch():
    code, out, _ = run(["pacman", "-Qu"])
    pkgs = [l.split()[0] for l in out.splitlines() if l.strip()] if code in (0, 1) else []
    try:
        last = json.loads((STATE / "last.json").read_text())
    except (OSError, ValueError):
        last = None
    dbs = list(Path("/var/lib/pacman/sync").glob("*.db"))
    return {
        "running": unit_prop(UNIT, "ActiveState") in ("activating", "active"),
        "upgradable": len(pkgs), "security": 0, "examples": pkgs[:8],
        "lists_age_days": round((time.time() - max(f.stat().st_mtime for f in dbs)) / 86400, 1) if dbs else None,
        "last": last,
        "auto": {"manual": True},
        # the running kernel's modules are gone once pacman has installed a newer kernel
        "reboot_required": not Path("/usr/lib/modules", os.uname().release).exists(),
        "restart_at": restart_at(), "shutdown_mode": shutdown_mode(),
        "now": int(time.time()),
    }


def request(word):
    """Hand the word to the root path unit and wait (up to 15 s) for it to be picked up."""
    try:
        (REQUESTS / word).touch()
    except OSError as e:
        return f"can't reach the update helper: {e.strerror}"
    for _ in range(30):
        time.sleep(0.5)
        if not (REQUESTS / word).exists():
            return None
    return "the update helper didn't pick the request up (is agent-update-req.path running?)"


def act(word):
    busy = unit_prop(UNIT, "ActiveState") in ("activating", "active")
    if word == "poweroff" and not ARCH:
        return {"error": "power off isn't set up on this machine"}
    if busy and word in ("update", "restart", "poweroff"):
        return {"error": "an update is running; wait for it to finish"}
    if word == "restart-cancel" and not restart_at():
        return {"error": "no restart or power-off is planned"}
    if ARCH:
        err = request(word)
        if err:
            return {"error": err}
        if word in ("restart", "poweroff"):
            for _ in range(10):
                if restart_at():
                    break
                time.sleep(0.5)
        return {"done": word, "restart_at": restart_at() if word in ("restart", "poweroff") else None}
    code, out, err = run(["sudo", "-n"] + SUDO[word], timeout=30)
    if code != 0:
        return {"error": (err.strip() or out.strip() or f"exit {code}")[-300:]}
    return {"done": word, "restart_at": restart_at() if word == "restart" else None}


def main():
    words = (os.environ.get("SSH_ORIGINAL_COMMAND") or " ".join(sys.argv[1:]) or "status").split()
    if len(words) != 1 or (words[0] not in ("status", "poweroff") and words[0] not in SUDO):
        out = {"error": "unknown command; use status, update, restart, restart-cancel or poweroff"}
    else:
        out = (status_arch() if ARCH else status()) if words[0] == "status" else act(words[0])
    json.dump(out, sys.stdout, separators=(",", ":"))
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
