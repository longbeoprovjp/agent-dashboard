#!/usr/bin/env python3
"""A demo of the dashboard with made-up machines: nothing is reached over the network and nothing of yours is read.

    python3 coordinator/demo.py            # then open http://127.0.0.1:8799/

It writes a throwaway config.json and database in a temporary folder, runs the real daily check a few times against
six pretend machines (their facts are made up here instead of collected over SSH), and starts the real dashboard on
them. Used for the README's screenshots; also a quick way to look around before installing.
"""
import argparse
import datetime as dt
import json
import os
import random
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
TMP = Path(tempfile.mkdtemp(prefix="agent-dashboard-demo-"))
os.environ["AGENT_DATA"] = str(TMP / "data")   # before agent and dash_base read it
sys.path.insert(0, str(HERE))

import agent  # noqa: E402

CONFIG = {
    "machines": [
        {"name": "atlas", "local": True},
        {"name": "vault", "ssh": "agent@192.0.2.11", "expect_stopped": ["spare-*"]},
        {"name": "media", "ssh": "agent@192.0.2.12"},
        {"name": "relay", "ssh": "agent@198.51.100.7", "security": {"allowed_ssh_from": ["192.0.2.0/24"]}},
        {"name": "gpu-box", "ssh": "agent@192.0.2.20", "power_via": "vault", "on_demand": True},
        {"name": "laptop", "ssh": "agent@192.0.2.30", "on_demand": True},
    ],
    "urls": [{"name": n, "url": f"https://{h}.example/", "machine": h} for n, h in
             [("Photos", "vault"), ("Files", "vault"), ("Movies", "media"), ("Recipes", "atlas"),
              ("Passwords", "atlas"), ("Git", "media")]],
    "shortcuts": [
        {"name": "Photos", "url": "https://vault.example/", "machines": ["vault"], "about": "Phone backups and albums."},
        {"name": "Movies", "url": "https://media.example/", "machines": ["media"], "about": "The family film shelf."},
        {"name": "Chat with local models", "url": "https://atlas.example:8180/", "machines": ["atlas", "gpu-box"],
         "about": "Answers from the GPU box once it is switched on."},
        {"name": "Recipes", "url": "https://atlas.example:9000/", "machines": ["atlas"]},
        {"name": "Git", "url": "https://media.example:3000/", "machines": ["media"], "about": "Private copy of every repo."},
        {"name": "Cockpit", "url": "https://atlas.example:9090/", "machines": ["atlas"], "about": "Logs, services and VMs."},
        {"name": "GPU box BMC", "url": "https://192.0.2.21/", "machines": ["gpu-box"], "about": "Remote console and power."},
    ],
    "backup_schedules": {"Photos (weekly)": "Sun 02:15", "Files (weekly)": "Sun 02:45", "Restore test": "Sun 10:00"},
    "model": None,
}

SPECS = {   # cpus, memory GB, [(mount, size GB, used %)], hottest °C, containers
    "atlas": (8, 16, [("/", 240, 41), ("/srv", 930, 58)], 52, ["recipes", "passwords", "chat"]),
    "vault": (4, 8, [("/", 120, 33), ("/srv/photos", 3700, 87)], 44, ["photos", "photos-db", "files", "spare-old"]),
    "media": (6, 32, [("/", 480, 22), ("/srv/films", 7400, 64)], 61, ["movies", "git", "requests"]),
    "relay": (2, 4, [("/", 40, 18)], None, []),
}


def facts(name, live=False, word=None):
    if name in ("gpu-box", "laptop"):
        raise ConnectionError("switched off")
    rnd = random.Random(f"{name}{dt.datetime.now():%H%M}" if live else name)
    if word == "security":
        now = dt.datetime.now().timestamp()
        return {"security": {
            "ssh": {"failed_24h": 1312, "failed_last_hour": 61, "addresses": 214, "accepted": [],
                    "top_addresses": [{"ip": f"203.0.113.{i * 17}", "count": 140 - i * 23, "last": now - i * 400}
                                      for i in range(1, 5)],
                    "top_usernames": [{"username": u} for u in ("root", "admin", "ubuntu", "test", "git")]},
            "firewall": {"last_24h": {"closed_ports": 15820, "ssh_new": 1436},
                         "last_hour": {"closed_ports": 690, "ssh_new": 58}, "last_24h_covers_h": 24}}}
    cpus, mem, disks, hot, containers = SPECS[name]
    return {
        "collected_at": agent.now_iso(),
        "system": {"hostname": name, "os": "Debian GNU/Linux 13 (trixie)", "kernel": "6.12.0", "uptime_hours": 77.0,
                   "cpus": cpus, "load": [round(rnd.uniform(0.05, cpus * 0.3), 2)] * 3,
                   "cpu_pct": round(rnd.uniform(2, 30), 1), "mem_total_gb": mem,
                   "mem_available_gb": round(mem * rnd.uniform(0.45, 0.8), 1), "swap_used_gb": 0.0,
                   "reboot_required": False},
        "disks": [{"mount": m, "device": f"/dev/sd{chr(97 + i)}1", "fs": "ext4", "size_gb": s,
                   "free_gb": round(s * (100 - u) / 100, 1), "used_pct": u} for i, (m, s, u) in enumerate(disks)],
        "temperatures": [{"sensor": "cpu", "max_c": hot}] if hot else [],
        "docker": [{"name": c, "image": f"example/{c}:latest", "state": "exited" if c.startswith("spare") else "running",
                    "status": "Up 3 days", "health": None, "restart_loop": False, "dns": "ok"} for c in containers],
        "failed_units": [],
        "updates": {"upgradable": 0, "security": 0, "examples": [], "auto": True,
                    "last": {"finished": agent.now_iso(), "ok": True, "exit": 0, "changed": 4}},
        "backups": [], "smart": [{"name": "data disk", "device": "/dev/sda", "state": "ok", "passed": True,
                                  "temp_c": 36, "reallocated": 0, "power_on_hours": 21000, "pending": 0,
                                  "uncorrectable": 0}] if name != "relay" else [],
        "backup_dirs": [], "lab_jobs": [],
    }


def fake_collect(machine, cfg, live=False, word=None):
    return facts(machine["name"], live, word)


def fake_check_url(u):
    return {"name": u["name"], "url": u["url"], "status": 200, "cert_days_left": 64}


def fake_power(cfg, name, action="status", source=""):
    return {"power": "off"} if action == "status" else {"error": "this is a demo: nothing to switch on"}


agent.collect = fake_collect
agent.check_url = fake_check_url
agent.power = fake_power
agent.lan_answers = lambda m: False


def history():
    """Daily checks over the last four days, written as if they ran then."""
    real = agent.now_iso
    for hours in (78, 54, 30, 6, 0.2):
        at = dt.datetime.now().astimezone() - dt.timedelta(hours=hours)
        agent.now_iso = lambda at=at: at.isoformat(timespec="seconds")
        agent.server_check(CONFIG)
    agent.now_iso = real


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--listen", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8799)
    a = ap.parse_args()
    (TMP / "data").mkdir(parents=True, exist_ok=True)
    cfg_path = TMP / "config.json"
    cfg_path.write_text(json.dumps(CONFIG | {"dashboard": {"listen": a.listen, "port": a.port}}, indent=2))
    history()
    import dashboard
    sys.argv = [sys.argv[0], "--config", str(cfg_path), "--listen", a.listen, "--port", str(a.port)]
    print(f"demo data in {TMP}", flush=True)
    dashboard.main()


if __name__ == "__main__":
    main()
