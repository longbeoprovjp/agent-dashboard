#!/usr/bin/env python3
"""App security: for every app container, is a newer version out, and does its image have known holes?

    python3 coordinator/app_security.py versions     # asks for each app's newest release -> data/app-versions.json

The containers come from the last server check (docker facts). The holes come from each machine's weekly scan
(appscan/app_scan.py, app-scan.timer there), which `agent.py run app-security` collects into data/app-scans.json
({machine: {image: result}}) on Saturday, then posts one Room message. It only reports. An app not in SOURCES can be added in config.json: "app_sources": {"image/name": "owner/repo"}.
"""

import concurrent.futures as cf
import datetime as dt
import json
import os
import re
import sys
import urllib.request
from pathlib import Path

DATA = Path(os.environ.get("AGENT_DATA", Path(__file__).resolve().parent.parent / "data"))
IMMICH = "immich-app/immich"
# image (without registry and tag) -> where its releases are: a GitHub "owner/repo", or an address answering the same way
SOURCES = {
    "vaultwarden/server": "dani-garcia/vaultwarden", "paperless-ngx/paperless-ngx": "paperless-ngx/paperless-ngx",
    "gotenberg/gotenberg": "gotenberg/gotenberg", "immich-app/immich-server": IMMICH,
    "immich-app/immich-machine-learning": IMMICH, "caddy": "caddyserver/caddy", "spear-caddy": "caddyserver/caddy",
    "jvmilazz0/kavita": "Kareadita/Kavita", "matrixdotorg/sygnal": "matrix-org/sygnal",
    "element-hq/lk-jwt-service": "element-hq/lk-jwt-service", "livekit/livekit-server": "livekit/livekit",
    "glanceapp/glance": "glanceapp/glance", "jellyfin/jellyfin": "jellyfin/jellyfin",
    "filebrowser/filebrowser": "filebrowser/filebrowser", "valkey/valkey": "valkey-io/valkey",
    "continuwuity/continuwuity": "https://forgejo.ellis.link/api/v1/repos/continuwuation/continuwuity/releases/latest",
}


def split_image(image):
    """'ghcr.io/a/b:v1.2@sha256:..' -> ('a/b', 'v1.2')"""
    name = image.split("@", 1)[0]
    head, _, rest = name.partition("/")
    if rest and ("." in head or ":" in head or head == "localhost"):
        name = rest
    name, _, tag = name.partition(":")
    return name.removeprefix("library/"), tag


def numbers(tag):
    """(2, 11, 9) for 'v2.11.9-alpine'; None when the tag isn't a version with at least a minor number."""
    m = re.match(r"v?(\d+(?:\.\d+)+)", tag or "")
    return tuple(int(x) for x in m[1].split(".")) if m else None


def newest(source):
    url = source if source.startswith("https://") else f"https://api.github.com/repos/{source}/releases/latest"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "home-agent/0.1", "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=15) as r:
            d = json.load(r)
        return {"tag": d["tag_name"], "date": d["published_at"][:10]}
    except (OSError, ValueError, KeyError, TypeError) as e:
        return {"error": f"{type(e).__name__}: {e}"[:200]}


def fetch_versions(extra=None, before=None):
    """before: the releases known so far; one that doesn't answer now (GitHub allows 60 questions an hour) is kept."""
    sources = sorted({*SOURCES.values(), *(extra or {}).values()})
    with cf.ThreadPoolExecutor(max_workers=8) as pool:
        found = dict(zip(sources, pool.map(newest, sources)))
    for source, rel in found.items():
        old = (before or {}).get(source) or {}
        if "error" in rel and old.get("tag"):
            found[source] = {**old, "error": rel["error"]}
    return {"at": dt.datetime.now().astimezone().isoformat(timespec="seconds"), "releases": found}


def version_state(image, releases, extra=None):
    """(state, newest tag, its date); state: latest, behind, major (a new main version), floating, unknown."""
    name, tag = split_image(image)
    rel = releases.get({**SOURCES, **(extra or {})}.get(name)) or {}
    new, have = numbers(rel.get("tag")), numbers(tag)
    if not new:
        return "unknown", None, None
    if not have:
        return "floating", rel["tag"], rel["date"]
    size = max(len(new), len(have))
    pad = lambda v: v + (0,) * (size - len(v))
    if pad(have) >= pad(new):   # some projects tag versions without making a GitHub release of them
        return "latest", rel["tag"], rel["date"]
    return ("major" if new[0] > have[0] else "behind"), rel["tag"], rel["date"]


def running_containers(con, runs=30):
    """[(machine, container name, image)] from the newest answer of each machine in the last server checks."""
    seen, out = set(), []
    for machine, output in con.execute(
            "SELECT target, output FROM steps WHERE kind = 'collect' AND ok = 1 AND run_id IN (SELECT id FROM runs "
            "WHERE job = 'server-check' AND status = 'done' ORDER BY id DESC LIMIT ?) ORDER BY run_id DESC", (runs,)):
        if machine in seen:
            continue
        seen.add(machine)
        try:
            docker = json.loads(output).get("docker")
        except (TypeError, ValueError, AttributeError):
            continue
        out += [(machine, c.get("name"), c["image"]) for c in (docker if isinstance(docker, list) else [])
                if isinstance(c, dict) and c.get("state") == "running" and c.get("image")]
    return out


def app_rows(containers, releases, scans, extra=None):
    """containers: [(machine, container name, image)]; scans: {machine: {image: result}}. One row per image and
    machine, the most urgent first."""
    grouped = {}
    for machine, name, image in containers:
        grouped.setdefault((machine, image), []).append(name)
    rows = []
    for (machine, image), names in grouped.items():
        state, new, date = version_state(image, releases, extra)
        rows.append({"machine": machine, "image": image, "names": sorted(names), "tag": split_image(image)[1] or "latest",
                     "version": state, "newest": new, "newest_date": date,
                     "scan": ((scans.get(machine) or {}).get(image) if isinstance(scans.get(machine), dict) else None)})

    def order(r):
        s = r["scan"] or {}
        return (-s.get("exploited", 0), -s.get("likely", 0), ["major", "behind"].index(r["version"])
                if r["version"] in ("major", "behind") else 2, not r["scan"], -s.get("serious_fixable", 0), r["names"])
    return sorted(rows, key=order)


def report(rows, scans):
    """(headline, the Room message)."""
    urgent = [r for r in rows if r["scan"] and (r["scan"].get("exploited") or r["scan"].get("likely"))]
    newer = [r for r in rows if r["version"] in ("behind", "major")]
    lines = []
    for r in urgent:
        s, what = r["scan"], []
        if s.get("exploited"):
            what.append(f'{s["exploited"]} used in attacks')
        if s.get("likely"):
            what.append(f'{s["likely"]} likely to be attacked')
        top = s["top"][0] if s.get("top") else None
        fix = (f' (worst: {top["id"]} in {top["package"]}' + (f', fixed in {top["fixed_in"]})' if top["fixed_in"]
                                                                  else ', no fix yet)')) if top else ""
        new = {"behind": f'; newer version {r["newest"]}', "major": f'; newer version {r["newest"]} (big update)',
               "latest": "; already the newest version"}.get(r["version"], "")
        lines.append(f'{", ".join(r["names"])} on {r["machine"]}: {" and ".join(what)}{fix}{new}')
    head = (f'{len(urgent)} app{"s" if len(urgent) != 1 else ""} need{"" if len(urgent) != 1 else "s"} a look'
            if urgent else "No app has an urgent security hole")
    text = f"App security: {head} (weekly scan; nothing was changed)."
    if lines:
        text += "\n" + "\n".join(lines)
    others = [r for r in newer if r not in urgent]
    if others:
        text += f"\nNewer versions out for: " + ", ".join(
            f'{r["names"][0]} on {r["machine"]} ({r["tag"]} → {r["newest"]})' for r in others)
    failed = sorted(m for m, v in scans.items() if isinstance(v, dict) and "error" in v)
    unscanned = len([r for r in rows if not r["scan"]])
    if failed or unscanned:
        text += f"\nNot scanned: {unscanned} images" + (f" (no scan from {', '.join(failed)})" if failed else "")
    return head, text + "\nDetails page → App security."


def load(name):
    try:
        return json.loads((DATA / name).read_text())
    except (OSError, ValueError):
        return {}


if __name__ == "__main__":
    if sys.argv[1:] != ["versions"]:
        sys.exit(__doc__)
    cfg = DATA.parent / "config.json"
    out = fetch_versions(json.loads(cfg.read_text()).get("app_sources") if cfg.is_file() else None,
                         load("app-versions.json").get("releases"))
    tmp = DATA / "app-versions.json.new"
    tmp.write_text(json.dumps(out, indent=1))
    tmp.replace(DATA / "app-versions.json")
    print(f"{len(out['releases'])} apps asked, {sum('error' in r for r in out['releases'].values())} didn't answer")
