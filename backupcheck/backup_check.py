#!/usr/bin/env python3
"""Weekly check that the backups on this machine can really be restored.

Runs where the backups are kept (backupbox), on Sunday while the backup drive is attached, from cron. For each restic
repository: the newest snapshot is recent, `restic check` reads one slice of the data (a different slice each week,
so all of it is read every `read_data_weeks` weeks), and a few known files are restored into a temporary folder and
opened (SQLite databases must pass `integrity_check`, gzip files must decompress and contain what they should).
For plain encrypted files (an app's .age files, whose key is kept elsewhere): the newest file of each kind is
recent, not empty and really age-encrypted, and (with "max_per_kind") old ones are not piling up: the cleanup that
keeps the newest few runs on its own and could stop without a sound.

Writes one line to the log: "<time> check ok: ..." or "<time> FAILED: ...". The daily server check reads that
line (backup_logs in facts.json) and alerts on FAILED or when no check ran for 8 days.

Settings: backup-check.json next to this file (see backup-check.example.json). Needs Docker (restic runs in the
restic/restic image, with no network) and the repositories' password files. Standard library only.
"""

import fcntl
import fnmatch
import gzip
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
RESTIC_TIMEOUT = 3 * 3600


def expand(p):
    return Path(os.path.expanduser(p))


class Failed(Exception):
    pass


def restic(cfg, repo, args, mounts=(), timeout=RESTIC_TIMEOUT):
    name = f"backup-check-{os.getpid()}"
    cmd = ["docker", "run", "--rm", "--name", name, "--network", "none", "--user", f"{os.getuid()}:{os.getgid()}",
           "-v", f"{repo['repo']}:/repo", "-v", f"{expand(repo['password_file'])}:/password:ro"]
    for src, dst in mounts:
        cmd += ["-v", f"{src}:{dst}"]
    cmd += [cfg.get("restic_image", "restic/restic:0.18.1"), "-r", "/repo", "--password-file", "/password",
            "--no-cache", "--retry-lock", "2h"] + args
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        subprocess.run(["docker", "kill", name], capture_output=True)
        raise Failed(f"restic {args[0]} took over {timeout // 3600} h")
    if p.returncode != 0:
        last = (p.stderr.strip() or p.stdout.strip()).splitlines()[-1:] or ["no output"]
        raise Failed(f"restic {args[0]} exit {p.returncode}: {last[0][:200]}")
    return p.stdout


def parse_time(s):
    s = re.sub(r"(\.\d{6})\d+", r"\1", s).replace("Z", "+00:00")
    return datetime.fromisoformat(s)


def hours_since(dt):
    return (datetime.now(timezone.utc) - dt).total_seconds() / 3600


def check_sqlite(path):
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        if db.execute("pragma integrity_check").fetchone() != ("ok",):
            raise Failed(f"{path.name} fails integrity_check")
        if not db.execute("select count(*) from sqlite_master where type='table'").fetchone()[0]:
            raise Failed(f"{path.name} has no tables")
    finally:
        db.close()


def check_gzip(path, must_contain):
    needle, tail, size = must_contain.encode(), b"", 0
    found = not needle
    with gzip.open(path, "rb") as f:   # reading to the end checks the CRC
        while chunk := f.read(1 << 20):
            size += len(chunk)
            if not found:
                found = needle in tail + chunk
                tail = chunk[-len(needle):]
    if not found:
        raise Failed(f"{path.name} doesn't contain {must_contain!r}")
    return size


def restore_test(cfg, repo, work):
    """Restore the files named in repo['restore'] from the newest snapshot and open them."""
    r = repo["restore"]
    if "newest_in" in r:   # the newest file in a folder whose name matches a pattern (e.g. nightly DB dumps)
        out = restic(cfg, repo, ["ls", "--json", "latest", r["newest_in"]])
        names = []
        for line in out.splitlines():
            try:
                n = json.loads(line)
            except ValueError:
                continue
            if n.get("type") == "file" and n.get("path", "").rsplit("/", 1)[0] == r["newest_in"].rstrip("/") \
                    and fnmatch.fnmatch(n["name"], r["pattern"]):
                names.append(n["path"])
        if not names:
            raise Failed(f"no {r['pattern']} in {r['newest_in']}")
        paths = [max(names)]
    elif "files" in r:   # plain files (settings): restored, not empty, and JSON ones still parse
        paths = [r["path"].rstrip("/") + "/" + f for f in r["files"]]
    else:
        paths = [r["path"].rstrip("/") + "/" + f for f in r.get("sqlite", [])]
    args = ["restore", "latest", "--target", "/restore", "--verify"]
    for p in paths:
        args += ["--include", p]
    restic(cfg, repo, args, mounts=[(work, "/restore")])
    done = []
    for p in paths:
        local = Path(work) / p.lstrip("/")
        if not local.is_file() or local.stat().st_size == 0:
            raise Failed(f"{p} missing or empty after restore")
        if local.name.endswith(".gz"):
            mb = check_gzip(local, r.get("must_contain", "")) / 1e6
            done.append(f"{local.name} ({mb:.0f} MB) ok")
            m = re.search(r"(\d{8}T\d{6})", local.name)
            if m and "max_dump_age_hours" in r:
                age = hours_since(datetime.strptime(m.group(1), "%Y%m%dT%H%M%S").astimezone())
                if age > r["max_dump_age_hours"]:
                    raise Failed(f"newest database dump in the backup is {age / 24:.1f} days old")
        elif "files" in r:
            if local.suffix == ".json":
                try:
                    json.loads(local.read_text())
                except ValueError:
                    raise Failed(f"{p} isn't valid JSON after restore")
            done.append(f"{local.name} ok")
        else:
            check_sqlite(local)
            done.append(f"{local.name} ok")
    return ", ".join(done)


def check_restic(cfg, repo, week):
    if not Path(repo["repo"]).is_dir():
        raise Failed(f"{repo['repo']} not found (is the drive attached?)")
    snaps = json.loads(restic(cfg, repo, ["snapshots", "--json"]) or "[]")
    if not snaps:
        raise Failed("no snapshots")
    newest = max(parse_time(s["time"]) for s in snaps)
    age = hours_since(newest)
    if age > repo.get("max_age_hours", 192):
        raise Failed(f"newest snapshot is {age / 24:.1f} days old")
    n = cfg.get("read_data_weeks", 12)
    part = week % n + 1
    restic(cfg, repo, ["check", f"--read-data-subset={part}/{n}"])
    parts = [f"{len(snaps)} snapshots, newest {age / 24:.1f} days", f"data {part}/{n} read ok"]
    if repo.get("restore"):
        work = tempfile.mkdtemp(prefix="backup-check-", dir=expand(cfg.get("work_dir", "~/.cache")))
        try:
            parts.append("restored " + restore_test(cfg, repo, work))
        finally:
            shutil.rmtree(work, ignore_errors=True)
    return ", ".join(parts)


def check_files(f):
    d = Path(f["dir"])
    if not d.is_dir():
        raise Failed(f"{d} not found (is the drive attached?)")
    def made(p):   # the time in the name (kind-YYYYmmdd-HHMMSS...), else the file's own time
        m = re.search(r"-(\d{8}-\d{6})", p.name)
        return datetime.strptime(m.group(1), "%Y%m%d-%H%M%S").timestamp() if m else p.stat().st_mtime

    oldest, counts = 0.0, []
    for kind in f["kinds"]:
        files = sorted(d.glob(f"{kind}-*.age"), key=made)
        if not files:
            raise Failed(f"no {kind} backup")
        if f.get("max_per_kind") and len(files) > f["max_per_kind"]:
            raise Failed(f"{len(files)} {kind} backups (at most {f['max_per_kind']} expected): is the cleanup running?")
        counts.append(str(len(files)))
        p = files[-1]
        age = (time.time() - made(p)) / 3600
        if age > f.get("max_age_hours", 192):
            raise Failed(f"newest {kind} backup is {age / 24:.1f} days old")
        with open(p, "rb") as fh:
            if fh.readline().strip() != b"age-encryption.org/v1":
                raise Failed(f"{p.name} is not an age-encrypted file")
        if p.stat().st_size < 200:
            raise Failed(f"{p.name} is almost empty ({p.stat().st_size} bytes)")
        oldest = max(oldest, age)
    return (f"all {len(f['kinds'])} kinds present and encrypted ({'/'.join(counts)} files), "
            f"newest within {oldest / 24:.1f} days")


def main():
    cfg = json.loads((HERE / "backup-check.json").read_text())
    log = expand(cfg.get("log", "~/backup-check.log"))
    lock = open(expand(cfg.get("lock", "~/.cache/backup-check.lock")), "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("already running", file=sys.stderr)
        return 1
    expand(cfg.get("work_dir", "~/.cache")).mkdir(parents=True, exist_ok=True)
    week = int(time.strftime("%V"))
    ok, bad = [], []
    for repo in cfg.get("restic", []):
        try:
            ok.append(f"{repo['name']}: {check_restic(cfg, repo, week)}")
        except Exception as e:
            bad.append(f"{repo['name']}: {e}")
    for f in cfg.get("files", []):
        try:
            ok.append(f"{f['name']}: {check_files(f)}")
        except Exception as e:
            bad.append(f"{f['name']}: {e}")
    stamp = datetime.now().astimezone().isoformat(timespec="seconds")
    line = f"{stamp} FAILED: " + "; ".join(bad) if bad else f"{stamp} check ok: " + "; ".join(ok)
    if bad and ok:
        line += " (passed: " + "; ".join(ok) + ")"
    with open(log, "a") as fh:
        fh.write(line + "\n")
    print(line)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
