#!/usr/bin/env python3
"""Looks for known security holes in container images, with Grype in a locked-down container.

    python3 app_scan.py IMAGE... > app-scans.json     # images must already be on this machine
    python3 app_scan.py --running --out ~/.local/state/app-scan/scans.json   # what app-scan.timer runs weekly

Only reads: each image is saved to a private temporary folder and scanned there with no network, no privileges, a
read-only filesystem and CPU/memory limits. Nothing is updated or restarted, and only the download of Grype's
list of known holes uses the network. The way of running it and the "urgent" rule follow Coolify's image scanning
(Apache-2.0, github.com/coollabsio/coolify); no code is copied. Standard library only.
"""

import argparse
import concurrent.futures as cf
import datetime as dt
import fcntl
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

GRYPE = "anchore/grype@sha256:621d56d1d68106b787022c81546f7e0a36202a25d1239f0c20195fab8c16f7ea"   # 0.121.0
CACHE = Path(os.environ.get("APP_SCAN_CACHE", Path.home() / ".cache/app-scan"))
LIKELY_EPSS = 0.10     # at least a 10% chance of being attacked in the next 30 days (EPSS) ...
LIKELY_SCORE = 7.0     # ... and at least this serious (CVSS)
SERIOUS = ("critical", "high")
MIN_FREE_GB = 5        # an image is copied to disk for its scan; below this much free space, nothing is scanned
KEEP_TOP = 8           # holes listed by name per image; the rest are only counted


def grype(args, mounts, network=False, timeout=600, memory="2g"):
    cmd = ["docker", "run", "--rm", "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--read-only",
           "--pids-limit", "256", "--user", f"{os.getuid()}:{os.getgid()}", "--cpus", "2", "--memory", memory,
           "--memory-swap", memory, "--log-driver", "none"]
    cmd += [] if network else ["--network", "none"]
    for k, v in {"GRYPE_DB_CACHE_DIR": "/db", "GRYPE_DB_AUTO_UPDATE": "false", "GRYPE_CHECK_FOR_APP_UPDATE": "false",
                 "TMPDIR": "/scratch", "XDG_CACHE_HOME": "/scratch"}.items():
        cmd += ["-e", f"{k}={v}"]
    for src, dst, ro in mounts:
        cmd += ["--mount", f"type=bind,src={src},dst={dst}" + (",readonly" if ro else "")]
    return subprocess.run(["timeout", "-k", "10", str(timeout), *cmd, GRYPE, *args], capture_output=True, text=True)


def last_line(text):
    return (text.strip().splitlines() or ["no message"])[-1][:200]


def update_db():
    (CACHE / "db").mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=CACHE) as tmp:
        p = grype(["db", "update"], [(CACHE / "db", "/db", False), (tmp, "/scratch", False)], network=True)
    if p.returncode:
        raise RuntimeError(f"the list of known holes didn't download: {last_line(p.stderr)}")


def holes(report):
    """Grype's matches as one entry per hole: the same hole in several packages counts once."""
    out = {}
    for m in report.get("matches") or []:
        v, art = m["vulnerability"], m["artifact"]
        # A system package matched only by name against the general list is usually a false alarm (the distribution
        # fixes holes without changing the version number).
        if v.get("namespace", "").startswith("nvd:cpe") and art.get("type") in ("apk", "deb", "rpm"):
            continue
        related = m.get("relatedVulnerabilities") or []
        cve = next((r["id"] for r in [v, *related] if r["id"].startswith("CVE-")), v["id"])
        records = [v, *related]
        score = max((c["metrics"]["baseScore"] for r in records for c in r.get("cvss") or []), default=None)
        epss = max((e["epss"] for r in records for e in r.get("epss") or []), default=0.0)
        fix = v.get("fix") or {}
        severity = v.get("severity", "").lower()
        severe = score >= LIKELY_SCORE if score is not None else severity in SERIOUS
        h = {"id": cve, "severity": severity, "score": score, "epss": round(epss, 4),
             "exploited": any(r.get("knownExploited") for r in records), "likely": epss >= LIKELY_EPSS and severe,
             "package": art["name"], "version": art["version"],
             "fixed_in": (fix.get("versions") or [None])[0] if fix.get("state") == "fixed" else None}
        old = out.get(cve)
        if old is None:
            out[cve] = h
            continue
        worst = h if rank(h) < rank(old) else old
        out[cve] = {**worst, "exploited": h["exploited"] or old["exploited"], "likely": h["likely"] or old["likely"],
                    "fixed_in": worst["fixed_in"] or h["fixed_in"] or old["fixed_in"]}
    return sorted(out.values(), key=rank)


def rank(h):
    order = {"critical": 0, "high": 1, "medium": 2}
    return (not h["exploited"], not h["likely"], order.get(h["severity"], 3), h["fixed_in"] is None, -h["epss"])


def summary(found):
    serious = [h for h in found if h["severity"] in SERIOUS]
    return {"exploited": sum(h["exploited"] for h in found),
            "likely": sum(h["likely"] and not h["exploited"] for h in found),
            "serious": len(serious), "serious_fixable": sum(h["fixed_in"] is not None for h in serious),
            "all": len(found),
            "top": [h for h in found if h["exploited"] or h["likely"] or h["severity"] in SERIOUS][:KEEP_TOP]}


def scan(image, image_id=None):
    out = {"at": dt.datetime.now().astimezone().isoformat(timespec="seconds")}
    try:
        p = subprocess.run(["docker", "image", "inspect", "-f", "{{.Id}}", image_id or image], capture_output=True, text=True)
        if p.returncode:
            raise RuntimeError("this image isn't on the machine")
        out["image_id"] = p.stdout.strip()
        with tempfile.TemporaryDirectory(dir=CACHE) as tmp:   # mode 700
            (Path(tmp) / "scratch").mkdir()
            p = subprocess.run(["docker", "save", "-o", f"{tmp}/image.tar", out["image_id"]],
                               capture_output=True, text=True, timeout=600)
            if p.returncode:
                raise RuntimeError(f"couldn't save the image: {last_line(p.stderr)}")
            p = grype(["docker-archive:/image.tar", "-o", "json", "-q"],
                      [(CACHE / "db", "/db", True), (f"{tmp}/image.tar", "/image.tar", True),
                       (f"{tmp}/scratch", "/scratch", False)])
        if p.returncode:
            raise RuntimeError(f"the scan failed ({p.returncode}): {last_line(p.stderr)}")
        out.update(summary(holes(json.loads(p.stdout))))
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as e:
        out["error"] = str(e)[:300]
    return out


def running_images():
    """{image as its containers name it: the image ID they run}. A container started from an image pinned by digest,
    or whose tag moved since, names an image that has no such tag here, so it is scanned by ID."""
    p = subprocess.run(["docker", "ps", "--format", "{{.ID}} {{.Image}}"], capture_output=True, text=True, timeout=60)
    if p.returncode:
        raise RuntimeError(f"docker ps failed: {last_line(p.stderr)}")
    named = [line.split(" ", 1) for line in p.stdout.splitlines() if " " in line]   # the name the dashboard knows
    if not named:
        return {}
    p = subprocess.run(["docker", "inspect", "-f", "{{.Id}} {{.Image}}", *[c for c, _ in named]],
                       capture_output=True, text=True, timeout=60)
    ids = dict(line.split(" ", 1) for line in p.stdout.splitlines() if " " in line)
    return {name: next((v for k, v in ids.items() if k.startswith(c)), None) for c, name in named}


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".new")
    tmp.write_text(json.dumps(data, indent=1))
    tmp.replace(path)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("images", nargs="*")
    ap.add_argument("--running", action="store_true", help="every image a running container uses")
    ap.add_argument("--out", type=Path, help="write the results here (replaced in one step) instead of printing them")
    ap.add_argument("--jobs", type=int, default=1, help="images scanned at the same time (each: up to 2 CPUs, 2 GB)")
    a = ap.parse_args()
    CACHE.mkdir(parents=True, exist_ok=True)
    lock = open(CACHE / "lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        sys.exit("another scan is running")
    try:
        images = {**(running_images() if a.running else {}), **{i: None for i in a.images}}
        if not images:
            sys.exit("no images to scan")
        free = shutil.disk_usage(CACHE).free / 1e9
        if free < MIN_FREE_GB:
            raise RuntimeError(f"only {free:.1f} GB free for the image copies; scans need {MIN_FREE_GB}")
        update_db()
        with cf.ThreadPoolExecutor(max_workers=a.jobs) as pool:
            found = dict(zip(images, pool.map(scan, images, images.values())))
    except RuntimeError as e:   # the whole run failed: say so where the results would be
        found = {"error": str(e)[:300], "at": dt.datetime.now().astimezone().isoformat(timespec="seconds")}
        if not a.out:
            raise
    if a.out:
        write(a.out, found)
    else:
        json.dump(found, sys.stdout, indent=1)
    return 1 if "error" in found or any("error" in s for s in found.values() if isinstance(s, dict)) else 0


if __name__ == "__main__":
    sys.exit(main())
