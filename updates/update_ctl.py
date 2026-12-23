#!/usr/bin/env python3
"""Package updates for this machine, started from the agent dashboard.

The coordinator's agent_update key may run only this script (command= in authorized_keys), and the script knows
five words and nothing else:

    status          updates waiting, whether an update is running, how the last one went, planned restart
    update          starts home-update.service, which installs every waiting update as root
    restart         restarts the machine in one minute
    restart-cancel  cancels that restart (or a planned power-off)
    poweroff        switches the machine off in one minute (Arch/CachyOS only: the Precision; Wake-on-LAN starts it)
    sleep           suspends the machine now (Debian/Mint with the sudo rule: Ki, whose USB network adapter wakes it
                    from sleep but not from a full shutdown; the dashboard's Power on sends the wake packet)
    work            what is running that a restart or power-off would cut short (see running_work)
    restart-force, poweroff-force, sleep-force   the same as restart, poweroff and sleep, after the person saw that
                    list and said yes

restart, poweroff and sleep refuse while running_work finds something, and say what ({"error": ..., "work": [...]}).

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
    "sleep": ["/usr/bin/systemctl", "--no-block", "suspend"],   # --no-block: the answer gets out before it sleeps
}


# ---------- running work (the same function is in gpu/idle_shutdown.py: keep the two alike) ----------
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


FORCE = {"restart-force": "restart", "poweroff-force": "poweroff", "sleep-force": "sleep"}


def act(word):
    force, word = word in FORCE, FORCE.get(word, word)
    busy = unit_prop(UNIT, "ActiveState") in ("activating", "active")
    if word == "poweroff" and not ARCH:
        return {"error": "power off isn't set up on this machine"}
    if word == "sleep" and ARCH:
        return {"error": "sleep isn't set up on this machine"}
    if busy and word in ("update", "restart", "poweroff", "sleep"):
        return {"error": "an update is running; wait for it to finish"}
    if word in ("restart", "poweroff", "sleep") and not force:
        work = running_work()
        if work:
            n = len(work)
            return {"error": f"still working: {n} thing{'s' * (n != 1)} running", "work": work}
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
    if len(words) != 1 or (words[0] not in ("status", "work", "poweroff") and words[0] not in SUDO and words[0] not in FORCE):
        out = {"error": "unknown command; use status, work, update, restart, restart-cancel, poweroff or sleep"}
    elif words[0] == "work":
        out = {"work": running_work()}
    else:
        out = (status_arch() if ARCH else status()) if words[0] == "status" else act(words[0])
    json.dump(out, sys.stdout, separators=(",", ":"))
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
