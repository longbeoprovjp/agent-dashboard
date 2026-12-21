"""One-command join: add a machine to the dashboard with a single line run on that machine.

On the coordinator:   python3 agent.py invite <name> [--updates] [--minutes 15]
prints one line to run on the new machine:
    curl -fsSL http://<coordinator>:8791/join/<token>/install.sh | bash

That line downloads this repo's facts files (checked against a SHA-256 sum), runs install-facts.sh with the
coordinator's restricted key (it may only run facts.py; with --updates also install-updates.sh, which asks for
sudo and needs Debian/Ubuntu) and reports back the machine's user name and SSH host key. The coordinator checks
that key against what the machine presents (ssh-keyscan), adds it to agent_known_hosts and config.json (backup
kept), reads facts once to prove it works, and stops. The invite works once and expires. It listens on the
dashboard's address (the tailnet) on its own port; the dashboard itself stays read-only. Afterwards the
coordinator still pulls over SSH: the new machine has no way to reach the coordinator.
"""
import hashlib
import io
import json
import os
import re
import secrets
import shlex
import subprocess
import tarfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,30}$")
USER_RE = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")
HOSTKEY_RE = re.compile(r"^ssh-ed25519 [A-Za-z0-9+/]{68}$")

FACTS_FILES = ["install-facts.sh", "facts/facts.py"]
UPDATE_FILES = ["install-updates.sh", "updates/update_ctl.py", "updates/home-update", "updates/home-update.service"]


def make_bundle(updates: bool) -> bytes:
    """The repo files the new machine needs, as a .tar.gz made in memory."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for rel in FACTS_FILES + (UPDATE_FILES if updates else []):
            tar.add(ROOT / rel, arcname=rel)
    return buf.getvalue()


def make_script(base: str, address: str, facts_key: str, update_key: str | None, sha: str) -> str:
    q = shlex.quote
    if update_key:
        updates = (
            "if ! command -v apt-get >/dev/null; then\n"
            "  echo 'Not Debian/Ubuntu: skipped the Update now / Restart buttons.'\n"
            f"elif bash install-updates.sh {q(update_key)} {q(address)}; then\n"
            "  updates_ok=1\n"
            "else\n"
            "  echo 'The Update now / Restart buttons could not be installed (see above); joining without them.'\n"
            "fi")
    else:
        updates = "# (no --updates: the Update now / Restart buttons are not installed)"
    return f"""#!/usr/bin/env bash
# Joins this machine to the agent dashboard at {address}. Made for one invite; it expires.
set -euo pipefail
base={q(base)}
for need in python3 curl tar sha256sum; do
  command -v "$need" >/dev/null || {{ echo "Needs $need first." >&2; exit 1; }}
done
[ -r /etc/ssh/ssh_host_ed25519_key.pub ] || {{ echo "No SSH server here: install openssh-server and start it." >&2; exit 1; }}
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
curl -fsS --connect-timeout 10 -m 120 "$base/bundle.tar.gz" -o "$work/bundle.tar.gz"
echo "{sha}  $work/bundle.tar.gz" | sha256sum -c --quiet - || {{ echo "Download damaged; nothing installed." >&2; exit 1; }}
tar -xzf "$work/bundle.tar.gz" -C "$work"
cd "$work"
bash install-facts.sh {q(facts_key)} {q(address)}
updates_ok=0
{updates}
export updates_ok
python3 -c 'import json, socket, getpass, sys
key = " ".join(open("/etc/ssh/ssh_host_ed25519_key.pub").read().split()[:2])
import os
print(json.dumps({{"user": getpass.getuser(), "hostname": socket.gethostname(), "hostkey": key,
                  "updates": os.environ.get("updates_ok") == "1"}}))' > "$work/me.json"
echo "Telling the dashboard..."
curl -fsS --connect-timeout 10 -m 120 -X POST "$base/done" -H 'Content-Type: application/json' --data-binary @"$work/me.json"
echo
"""


def keyscan(ip: str) -> str | None:
    """The ed25519 host key the machine presents, as "ssh-ed25519 AAAA..." (None if it doesn't answer)."""
    p = subprocess.run(["ssh-keyscan", "-T", "5", "-t", "ed25519", ip], capture_output=True, text=True, timeout=20)
    for line in p.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[1] == "ssh-ed25519":
            return f"{parts[1]} {parts[2]}"
    return None


def fingerprint(key: str) -> str:
    """SHA256:... as ssh shows it, so two keys can be told apart at a glance."""
    import base64
    raw = base64.b64decode(key.split()[1])
    return "SHA256:" + base64.b64encode(hashlib.sha256(raw).digest()).decode().rstrip("=")


def register(cfg_path: Path, name: str, user: str, ip: str, hostkey: str, updates: bool) -> dict:
    """Add the host key and the machine; returns the machine's config entry."""
    cfg = json.loads(cfg_path.read_text())
    ssh = cfg.setdefault("ssh", {})
    known = Path(os.path.expanduser(ssh.get("known_hosts", "~/.ssh/agent_known_hosts")))
    known.parent.mkdir(mode=0o700, exist_ok=True)
    if known.exists():
        subprocess.run(["ssh-keygen", "-R", ip, "-f", str(known)], capture_output=True)
        Path(str(known) + ".old").unlink(missing_ok=True)
    with open(known, "a") as f:
        f.write(f"{ip} {hostkey}\n")
    os.chmod(known, 0o600)

    backup = cfg_path.with_name(f"{cfg_path.name}.before-join-{name}")
    backup.write_text(cfg_path.read_text())
    os.chmod(backup, 0o600)
    machines = cfg.setdefault("machines", [])
    entry = next((m for m in machines if m.get("name") == name), None)
    if entry is None:
        entry = {"name": name}
        machines.append(entry)
    entry["ssh"] = f"{user}@{ip}"
    if updates:
        entry["updates"] = True
    cfg_path.write_text(json.dumps(cfg, indent=2) + "\n")
    os.chmod(cfg_path, 0o600)
    return entry


def invite(cfg_path: Path, name: str, updates: bool = False, minutes: int = 15, port: int = 8791,
           address: str | None = None, check=None) -> bool:
    """Serve one invite until a machine joins or time runs out. check(entry, cfg) proves the first facts read."""
    if not NAME_RE.match(name):
        raise SystemExit("name: lower-case letters, digits and dashes (e.g. office-pc)")
    cfg = json.loads(cfg_path.read_text())
    address = address or (cfg.get("dashboard") or {}).get("listen")
    if not address or address.startswith("127.") or address in ("0.0.0.0", "localhost"):
        raise SystemExit("needs the coordinator's tailnet address: set dashboard.listen in config.json or pass --address")
    ssh = cfg.get("ssh", {})
    facts_pub = Path(os.path.expanduser(ssh.get("key", "~/.ssh/agent_facts") + ".pub"))
    facts_key = facts_pub.read_text().strip()
    update_key = None
    if updates:
        update_key = Path(os.path.expanduser(ssh.get("update_key", "~/.ssh/agent_update") + ".pub")).read_text().strip()

    token = secrets.token_urlsafe(24)
    base = f"http://{address}:{port}/join/{token}"
    data = make_bundle(updates)
    sha = hashlib.sha256(data).hexdigest()
    script = make_script(base, address, facts_key, update_key, sha).encode()
    deadline = time.monotonic() + minutes * 60
    result = {"ok": False}
    done = threading.Event()
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body: bytes, ctype="text/plain; charset=utf-8"):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _path_ok(self, rest):
            prefix = "/join/"
            p = self.path
            if not p.startswith(prefix) or "/" not in p[len(prefix):]:
                return False
            tok, tail = p[len(prefix):].split("/", 1)
            return secrets.compare_digest(tok, token) and tail == rest and not done.is_set()

        def do_GET(self):
            if self._path_ok("install.sh"):
                print(f"  {self.client_address[0]} is downloading the installer", flush=True)
                return self._send(200, script, "text/x-shellscript")
            if self._path_ok("bundle.tar.gz"):
                return self._send(200, data, "application/gzip")
            self._send(404, b"no such invite\n")

        def do_POST(self):
            if not self._path_ok("done"):
                return self._send(404, b"no such invite\n")
            ip = self.client_address[0]
            try:
                body = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length", 0)), 4096)))
                user, hostkey = str(body.get("user", "")), str(body.get("hostkey", "")).strip()
                if not USER_RE.match(user) or not HOSTKEY_RE.match(hostkey):
                    return self._send(400, b"bad report\n")
                with lock:
                    if done.is_set():
                        return self._send(409, b"this invite was already used\n")
                    seen = keyscan(ip)
                    if seen != hostkey:
                        print(f"  {ip}: host key mismatch: reported {fingerprint(hostkey)}, the machine presents "
                              f"{fingerprint(seen) if seen else 'nothing (no SSH answer)'}. Not added.", flush=True)
                        return self._send(409, b"host key mismatch: not added. Ask for a new invite.\n")
                    with_updates = updates and body.get("updates") is True
                    entry = register(cfg_path, name, user, ip, hostkey, with_updates)
                    msg = f"added {name} ({user}@{ip})" + (
                        "" if not updates else ", with Update buttons" if with_updates else ", without Update buttons")
                    if check:
                        err = check(entry, json.loads(cfg_path.read_text()))
                        msg += "; first facts read: " + ("OK" if not err else f"FAILED: {err}")
                        result["ok"] = not err
                    else:
                        result["ok"] = True
                    done.set()
                print("  " + msg, flush=True)
                self._send(200, (f"Joined: {msg}. It shows on the dashboard at the next refresh.\n").encode())
            except Exception as e:  # report, don't crash the invite
                self._send(500, f"error: {type(e).__name__}: {e}\n".encode())

    server = ThreadingHTTPServer((address, port), Handler)
    server.timeout = 1
    print(f"Run this on the new machine (works once, for {minutes} minutes"
          f"{', and asks for sudo' if updates else ''}):\n\n"
          f"  curl -fsSL --connect-timeout 10 {base}/install.sh | bash\n")
    print("Waiting...", flush=True)
    try:
        while not done.is_set() and time.monotonic() < deadline:
            server.handle_request()
    except KeyboardInterrupt:
        print("Stopped.", flush=True)
    finally:
        server.server_close()
    if not done.is_set():
        print("The invite expired; nothing was added.", flush=True)
    return result["ok"]
