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
import time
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
    "disk_scan": False,    # the demo writes its disk history itself (disk_history)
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


GB = 1e9
CLEANED, HELD = set(), {}


def disk_scan(name, days_ago=0.0):
    """A made-up `disk scan` answer: folders grow a little each day, so the Changes view has something to show."""
    if name in ("gpu-box", "laptop"):
        raise ConnectionError("switched off")
    home, grow = f"/home/{name}", 1 + (30 - min(days_ago, 30)) / 30
    data = {"atlas": "/srv", "vault": "/srv/photos", "media": "/srv/films"}.get(name)
    folders = {f"{home}/projects": 38 * GB, f"{home}/projects/site": 11 * GB * grow,
               f"{home}/projects/site/node_modules": 2.4 * GB * grow, f"{home}/projects/engine": 21 * GB,
               f"{home}/projects/engine/target": 13.8 * GB * grow, f"{home}/projects/notes": 0.4 * GB,
               f"{home}/.cache": 9.1 * GB * grow, f"{home}/.cache/pip": 3.9 * GB, f"{home}/.cache/huggingface": 4.2 * GB,
               f"{home}/.cache/thumbnails": 0.6 * GB * grow, f"{home}/.cache/mozilla": 0.3 * GB,
               f"{home}/.local": 4.4 * GB, f"{home}/.local/share/Trash": 1.3 * GB * grow, f"{home}/Downloads": 7.7 * GB,
               f"{home}/apps": 5.2 * GB * grow, f"{home}/apps/data": 4.8 * GB * grow, f"{home}/.ssh": 0.01 * GB}
    folders[home] = sum(v for k, v in folders.items() if k.count("/") == 3) + 1.2 * GB
    if data:
        folders.update({data: 1400 * GB * grow, f"{data}/library": 1100 * GB * grow, f"{data}/incoming": 300 * GB})
    tree = [[p, int(n)] for p, n in folders.items()]
    finds = [("safe", "thumbnails", f"{home}/.cache/thumbnails", "Picture thumbnails", "delete", ""),
             ("rebuildable", "rust-target", f"{home}/projects/engine/target", "Rust build folder (target)", "hold", ""),
             ("rebuildable", "node-modules", f"{home}/projects/site/node_modules", "node_modules", "hold",
              "its project changed 3 days ago; suggested after 30 quiet days" if name == "atlas" else ""),
             ("rebuildable", "tool-cache", f"{home}/.cache/pip", "Download caches of coding tools", "hold", ""),
             ("rebuildable", "docker-image", "example/old-photos:1.2", "Unused Docker image", "delete", ""),
             ("review", "ai-models", f"{home}/.cache/huggingface", "Downloaded AI models", "hold", ""),
             ("review", "trash", f"{home}/.local/share/Trash", "The desktop Trash", "hold", ""),
             ("review", "downloads", f"{home}/Downloads/debian-13.iso", "Installer or archive in Downloads", "hold", ""),
             ("review", "docker-volume", "spare-old_data", "Unused Docker volume", "show", ""),
             ("safe", "system-logs", "/var/log/journal", "System logs", "show", "")]
    why = {"thumbnails": "File managers make them again when they show a folder",
           "rust-target": "cargo build makes it again, after a full compile",
           "node-modules": "npm, pnpm or yarn install puts it back",
           "tool-cache": "npm, Cargo, pip, uv, Go, Gradle... download the packages again when they need them",
           "docker-image": "No container uses it; Docker downloads it again when one needs it",
           "ai-models": "Slow to download again; only remove models nothing uses",
           "trash": "Files that were already deleted once", "downloads": "Usually not needed after installing or unpacking",
           "docker-volume": "May hold an app's data. Look first, then `docker volume rm NAME`",
           "system-logs": "Needs root: `sudo journalctl --vacuum-size=500M`"}
    sizes = dict(folders) | {f"{home}/Downloads/debian-13.iso": 0.7 * GB, "example/old-photos:1.2": 1.9 * GB,
                              "spare-old_data": 0.8 * GB, "/var/log/journal": 2.1 * GB}
    findings = []
    for group, kind, path, title, how, note in finds:
        i = f"{abs(hash((name, path))) % 16 ** 12:012x}"
        if i in CLEANED:
            continue
        findings.append({"id": i, "path": path, "type": "dir", "size": int(sizes[path]), "kind": kind, "note": note,
                         "in_use": False, "title": title, "group": group, "why": why[kind], "how": how,
                         "ok": how != "show" and not note})
    disks_ = [("/", 480 * GB)] + ([(data, 3700 * GB)] if data else [])
    drives = [{"root": home if m == "/" else m, "mount": m, "total": int(t),
               "used": int(folders[home] + 30 * GB if m == "/" else folders[m] + 50 * GB)} for m, t in disks_]
    for dr in drives:
        dr["free"] = dr["total"] - dr["used"]
    return {"scanned_at": agent.now_iso(), "took_s": 11.4, "home": home, "roots": [home] + ([data] if data else []),
            "drives": drives, "tree": tree, "findings": findings,
            "protected": [[f"{home}/.cache/mozilla", int(0.3 * GB)], [f"{home}/.ssh", int(0.01 * GB)]],
            "held": [dict(h, id=i) for i, h in HELD.items() if h["machine"] == name], "emptied": 0, "hold_days": 7,
            "errors": []}


DISK_SETTINGS = {}   # machine -> {"clean", "protect"}: what `disk set` changed in the demo


def fake_disk(name, words):
    if words[0] == "scan":
        return disk_scan(name)
    if words[0] in ("settings", "set"):
        d = DISK_SETTINGS.setdefault(name, {"clean": name != "media", "protect": ["~/Pictures"] if name == "media" else []})
        if words[0] == "set":   # the real rules (facts.disk_set) on a throwaway facts.json
            sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "facts"))
            import facts
            f = Path(tempfile.gettempdir()) / f"agent-dashboard-demo-disk-{name}.json"
            f.write_text(json.dumps({"disk": d}))
            out = facts.disk({}, ["set", words[1]] if len(words) == 2 else words, f)
            if "error" not in out:
                d.update({"clean": out["clean"], "protect": out["protect"]})
            return out
        return {**d, "roots": [], "tree_depth": None, "always": "browsers' profiles, SSH keys, backup destinations"}
    current = {f["id"]: f for f in disk_scan(name)["findings"]}
    results = []
    for i in words[1:]:
        if words[0] == "clean" and i in current:
            f = current[i]
            CLEANED.add(i)
            did = "deleted" if f["how"] == "delete" else "held"
            if did == "held":
                HELD[i] = {"machine": name, "path": f["path"], "kind": f["kind"], "size": f["size"],
                           "held_at": time.time(), "until": time.time() + 7 * 86400}
            results.append({"id": i, "ok": True, "path": f["path"], "did": did, "size": f["size"]})
        elif words[0] in ("restore", "empty") and (i in HELD or i == "all"):
            for j in [j for j in HELD if HELD[j]["machine"] == name] if i == "all" else [i]:
                h = HELD.pop(j)
                if words[0] == "restore":
                    CLEANED.discard(j)
                results.append({"id": j, "ok": True, "path": h["path"], "size": h["size"],
                                "did": "restored" if words[0] == "restore" else "deleted"})
        else:
            results.append({"id": i, "ok": False, "error": "not in the last scan's suggestions"})
    return {"results": results, "held": disk_scan(name)["held"]}


def fake_collect(machine, cfg, live=False, word=None, timeout=None):
    if word and word.startswith("disk "):
        return {"disk": fake_disk(machine["name"], word.split()[1:])}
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
    sys.path.insert(0, str(HERE))
    import disks
    import room
    con = disks.connect()
    for days in (30, 21, 14, 7, 3, 2, 1, 0.05):
        for m in CONFIG["machines"]:
            try:
                disks.save_scan(con, m["name"], disk_scan(m["name"], days), now=time.time() - days * 86400)
            except ConnectionError:
                pass
    usage = {"at": time.time(),
             "claude": {"limits": [{"name": "Session", "used_pct": 42.0, "resets": time.time() + 2.4 * 3600},
                                   {"name": "Week (all models)", "used_pct": 91.0, "resets": time.time() + 1.6 * 86400}]},
             "codex": {"plan": "Plus", "limits": [{"name": "5 hours", "used_pct": 12.0, "resets": time.time() + 3 * 3600},
                                                  {"name": "Week", "used_pct": 37.0, "resets": time.time() + 4 * 86400}],
                       "days": [{"date": (dt.date.today() - dt.timedelta(days=13 - i)).isoformat(),
                                 "tokens": random.Random(i).randint(8000, 400000)} for i in range(14)]}}
    rc = room.connect(agent.DATA / "room.db")
    with rc:
        rc.execute("INSERT OR REPLACE INTO usage VALUES ('laptop', ?, ?)", (time.time(), json.dumps(usage)))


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
