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

Power (the Add dialog's Power choices; agent.py invite --on-demand --wake-via MACHINE --sleep): the installer also
reports the network card of the default route (interface, MAC, LAN address and broadcast, Wi-Fi or USB). With
--wake-via it checks Wake-on-LAN with `sudo ethtool` and turns it on (NetworkManager keeps it after a restart), and the
coordinator lists the machine in the wake_via machine's own facts.json (facts.py `wake-add`, which keeps a backup):
that machine sends the packet and wakes only machines listed there. On demand adds "lan" for the quick off check;
--sleep adds the Sleep button (needs the Update buttons' sudo rule). Wi-Fi can't be woken; a USB network adapter
usually wakes from Sleep only, not from Power off.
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
MAC_RE = re.compile(r"^[0-9a-f]{2}(:[0-9a-f]{2}){5}$")
HOSTKEY_RE = re.compile(r"^ssh-ed25519 [A-Za-z0-9+/]{68}$")
TSNAME_RE = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.[a-z0-9-]+\.ts\.net$")   # a MagicDNS name: host.tailnet.ts.net

FACTS_FILES = ["install-facts.sh", "facts/facts.py"]
UPDATE_FILES = ["install-updates.sh", "updates/update_ctl.py", "updates/home-update", "updates/home-update.service"]


def make_bundle(updates: bool) -> bytes:
    """The repo files the new machine needs, as a .tar.gz made in memory."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for rel in FACTS_FILES + (UPDATE_FILES if updates else []):
            tar.add(ROOT / rel, arcname=rel)
    return buf.getvalue()


# Wake-on-LAN on the new machine (only when the invite asks for it): read and turn on with sudo ethtool; NetworkManager
# keeps it through a restart. Leaves wol_ok / wol_note / wol_supports / wol_on for the report; never stops the join.
WOL_STEP = r"""
wol_ok=0; wol_note=""; wol_supports=""; wol_on=""
dev=$(ip route show default 2>/dev/null | awk '{for (i = 1; i < NF; i++) if ($i == "dev") { print $(i + 1); exit }}')
if [ -z "$dev" ]; then
  wol_note="no default route, so no network card to wake"
elif [ -e "/sys/class/net/$dev/wireless" ]; then
  wol_note="$dev is Wi-Fi, which can't be woken: plug in a network cable and add it again for Power on"
else
  echo "Wake-on-LAN: checking $dev (asks for sudo)..."
  if ! command -v ethtool >/dev/null && command -v apt-get >/dev/null; then
    sudo apt-get install -y -q ethtool >/dev/null || true
  fi
  if ! command -v ethtool >/dev/null; then
    wol_note="ethtool isn't installed, so Wake-on-LAN couldn't be checked"
  else
    info=$(sudo ethtool "$dev" 2>/dev/null || true)
    wol_supports=$(sed -n 's/^[[:space:]]*Supports Wake-on: *//p' <<<"$info" | head -1)
    wol_on=$(sed -n 's/^[[:space:]]*Wake-on: *//p' <<<"$info" | head -1)
    if [[ "$wol_supports" != *g* ]]; then
      wol_note="$dev doesn't support Wake-on-LAN (supports: ${wol_supports:-nothing}); it may need turning on in the BIOS"
    else
      if [[ "$wol_on" != *g* ]]; then sudo ethtool -s "$dev" wol g && wol_on=g || true; fi
      conn=""
      command -v nmcli >/dev/null && conn=$(nmcli -g GENERAL.CONNECTION device show "$dev" 2>/dev/null || true)
      if [ -n "$conn" ]; then
        sudo nmcli connection modify "$conn" 802-3-ethernet.wake-on-lan magic || wol_note="NetworkManager didn't keep Wake-on-LAN: it may be off after a restart"
      else
        wol_note="no NetworkManager here: Wake-on-LAN is on until the next restart"
      fi
      [[ "$wol_on" == *g* ]] && wol_ok=1
      [ "$wol_ok" = 1 ] && echo "Wake-on-LAN is on for $dev."
    fi
  fi
fi
sudo -k 2>/dev/null || true
export wol_ok wol_note wol_supports wol_on
"""

# The report's network part: the card of the default route, for the quick off check and the wake packet.
NET_PY = r"""
def net():
    try:
        dev = json.loads(subprocess.run(["ip", "-j", "route", "show", "default"], capture_output=True, text=True,
                                        timeout=5).stdout or "[]")[0]["dev"]
        a = json.loads(subprocess.run(["ip", "-j", "-4", "addr", "show", "dev", dev], capture_output=True, text=True,
                                      timeout=5).stdout)[0]["addr_info"][0]
        return {"iface": dev, "mac": open(f"/sys/class/net/{dev}/address").read().strip().lower(),
                "ip": a["local"], "broadcast": a.get("broadcast", ""),
                "wireless": os.path.exists(f"/sys/class/net/{dev}/wireless"),
                "usb": "/usb" in os.path.realpath(f"/sys/class/net/{dev}/device")}
    except Exception:
        return {}
"""


def make_script(base: str, address: str, facts_key: str, update_key: str | None, sha: str, wake: bool = False) -> str:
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
{WOL_STEP if wake else "# (no Wake-on-LAN asked for)"}
python3 -c 'import json, socket, getpass, subprocess
key = " ".join(open("/etc/ssh/ssh_host_ed25519_key.pub").read().split()[:2])
import os
{NET_PY}try:   # its Tailscale name, if it has one: the dashboard keeps that instead of an address that can change
    ts = json.loads(subprocess.run(["tailscale", "status", "--json"], capture_output=True, text=True, timeout=10).stdout)
    tsname = (ts.get("Self") or {{}}).get("DNSName", "").rstrip(".").lower()
except Exception:
    tsname = ""
print(json.dumps({{"user": getpass.getuser(), "hostname": socket.gethostname(), "hostkey": key, "tsname": tsname,
                  "updates": os.environ.get("updates_ok") == "1", "net": net(),
                  "wol": {{k: os.environ.get("wol_" + k, "") for k in ("ok", "note", "supports", "on")}}}}))' > "$work/me.json"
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


def stable_name(tsname: str, ip: str, resolve=None) -> str | None:
    """The machine's Tailscale name, if it reported one that this coordinator resolves to the address it joined from
    (so SSH to the name reaches the same machine); else None and the address is kept."""
    if not tsname or not TSNAME_RE.match(tsname):
        return None
    import socket
    resolve = resolve or (lambda n: {a[4][0] for a in socket.getaddrinfo(n, 22, proto=socket.IPPROTO_TCP)})
    try:
        return tsname if ip in resolve(tsname) else None
    except OSError:
        return None


def lan_ok(addr: str) -> bool:
    import ipaddress
    try:
        ip = ipaddress.IPv4Address(addr)
    except ValueError:
        return False
    return str(ip) == addr and ip.is_private and not ip.is_loopback


def plan_power(power: dict, report: dict, with_updates: bool) -> tuple[dict, dict | None, list[str]]:
    """What the join's Power choices become, from what the machine reported: (config.json keys to set, the wake
    entry to add on the wake_via machine or None, notes for the person)."""
    keys, notes, wake = {}, [], None
    net = report.get("net") if isinstance(report.get("net"), dict) else {}
    wol = report.get("wol") if isinstance(report.get("wol"), dict) else {}
    mac, ip, brd = str(net.get("mac", "")).lower(), str(net.get("ip", "")), str(net.get("broadcast", ""))
    net_ok = bool(MAC_RE.match(mac)) and lan_ok(ip)
    if power.get("on_demand"):
        keys["on_demand"] = True
        if net_ok:
            keys["lan"] = {"ip": ip, "mac": mac}
    if power.get("sleep"):
        if with_updates:
            keys["sleep"] = True
        else:
            notes.append("no Sleep button: it needs the Update buttons (their sudo rule), which weren't installed")
    via = power.get("wake_via")
    if via:
        if not net_ok:
            notes.append("no Power on: the machine didn't report a LAN address and MAC")
        elif net.get("wireless"):
            notes.append(str(wol.get("note") or "no Power on: it's on Wi-Fi, which can't be woken"))
        elif not lan_ok(brd):
            notes.append("no Power on: the machine didn't report its LAN broadcast address")
        elif wol.get("ok") != "1" and wol.get("supports") and "g" not in str(wol.get("supports")):
            notes.append(str(wol.get("note") or "no Power on: its network card doesn't support Wake-on-LAN"))
        else:
            wake = {"via": via, "mac": mac, "broadcast": brd}
            if wol.get("ok") != "1":
                notes.append(f"Power on added, but Wake-on-LAN isn't confirmed on: {wol.get('note') or 'not checked'}"
                             "; press Power on once to test it")
            elif wol.get("note"):
                notes.append(str(wol["note"]))
            if net.get("usb"):
                notes.append("its network card is a USB adapter: those usually wake from Sleep only, "
                             "so use Sleep rather than Power off")
    return keys, wake, notes


def register(cfg_path: Path, name: str, user: str, ip: str, hostkey: str, updates: bool, host: str | None = None,
             extra: dict | None = None) -> dict:
    """Add the host key and the machine; returns the machine's config entry. host: its Tailscale name, kept in
    config.json in place of the address when given (the known_hosts line lists both). extra: more keys for the
    entry (the Power choices: on_demand, lan, sleep, wake_via)."""
    cfg = json.loads(cfg_path.read_text())
    ssh = cfg.setdefault("ssh", {})
    known = Path(os.path.expanduser(ssh.get("known_hosts", "~/.ssh/agent_known_hosts")))
    known.parent.mkdir(mode=0o700, exist_ok=True)
    if known.exists():
        for h in filter(None, (ip, host)):
            subprocess.run(["ssh-keygen", "-R", h, "-f", str(known)], capture_output=True)
        Path(str(known) + ".old").unlink(missing_ok=True)
    with open(known, "a") as f:
        f.write(f"{host + ',' if host else ''}{ip} {hostkey}\n")
    os.chmod(known, 0o600)

    backup = cfg_path.with_name(f"{cfg_path.name}.before-join-{name}")
    backup.write_text(cfg_path.read_text())
    os.chmod(backup, 0o600)
    machines = cfg.setdefault("machines", [])
    entry = next((m for m in machines if m.get("name") == name), None)
    if entry is None:
        entry = {"name": name}
        machines.append(entry)
    entry["ssh"] = f"{user}@{host or ip}"
    if updates:
        entry["updates"] = True
    entry.update(extra or {})
    cfg_path.write_text(json.dumps(cfg, indent=2) + "\n")
    os.chmod(cfg_path, 0o600)
    return entry


def check_power(cfg: dict, power: dict) -> None:
    """Refuses Power choices that can't work before an invite is made."""
    via = power.get("wake_via")
    if via:
        m = next((m for m in cfg.get("machines") or [] if m.get("name") == via), None)
        if not m:
            raise SystemExit(f"wake via: there is no machine called {via}")
        if any(m.get(k) for k in ("on_demand", "power_via", "wake_via", "tailcat", "local", "jump")):
            raise SystemExit(f"wake via: {via} must be an always-on machine reached over SSH")
        if not power.get("on_demand"):
            raise SystemExit("wake via: only for an on-demand machine")
    if power.get("sleep") and not power.get("on_demand"):
        raise SystemExit("sleep: only for an on-demand machine")


def invite(cfg_path: Path, name: str, updates: bool = False, minutes: int = 15, port: int = 8791,
           address: str | None = None, check=None, power: dict | None = None, add_wake=None) -> bool:
    """Serve one invite until a machine joins or time runs out. check(entry, cfg) proves the first facts read.
    power: {"on_demand", "wake_via", "sleep"}; add_wake(via_name, name, mac, broadcast) lists the machine on the
    wake_via machine and returns None or an error."""
    if not NAME_RE.match(name):
        raise SystemExit("name: lower-case letters, digits and dashes (e.g. office-pc)")
    power = power or {}
    cfg = json.loads(cfg_path.read_text())
    check_power(cfg, power)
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
    script = make_script(base, address, facts_key, update_key, sha, wake=bool(power.get("wake_via"))).encode()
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
                body = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length", 0)), 8192)))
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
                    host = stable_name(str(body.get("tsname", ""))[:120], ip)
                    keys, wake, notes = plan_power(power, body, with_updates)
                    if wake:
                        err = add_wake(wake["via"], name, wake["mac"], wake["broadcast"]) if add_wake else "no way to ask"
                        if err:
                            notes.insert(0, f"no Power on: {wake['via']} couldn't list it for Wake-on-LAN ({err})")
                        else:
                            keys["wake_via"] = wake["via"]
                    entry = register(cfg_path, name, user, ip, hostkey, with_updates, host, keys)
                    msg = f"added {name} ({entry['ssh']})" + (
                        "" if not updates else ", with Update buttons" if with_updates else ", without Update buttons")
                    msg += "".join(t for k, t in (("on_demand", ", on demand"), ("wake_via", f", Power on through "
                                   f"{keys.get('wake_via')} (Wake-on-LAN)"), ("sleep", ", Sleep button")) if keys.get(k))
                    for n in notes:
                        print(f"  note: {n}", flush=True)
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
          f"{', and asks for sudo' if updates or power.get('wake_via') else ''}):\n\n"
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
