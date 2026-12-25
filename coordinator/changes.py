"""The lab dashboard's break-in check: what each machine (and the tailnet) looked like when the owner last approved,
compared with what it reports now (facts.py "changes"); anything new becomes a finding, "That was me" approves it.
State: one JSON file (data/changes.json)."""
import contextlib
import fcntl
import json
import os
import subprocess
import urllib.parse
import urllib.request
from datetime import datetime

LABELS = {
    "users": "account",
    "admin_groups": "admin group",
    "ssh_keys": "SSH key",
    "logins": "SSH login",
    "ssh_config": "sshd setting",
    "devices": "tailnet device",
    "services": "service",
    "cron": "cron",
    "ports": "port",
    "containers": "container",
}
CRITICAL = {"users", "admin_groups", "ssh_keys", "logins", "ssh_config", "devices"}
STICKY = {"logins"}
WHAT_CRITICAL = "new account, admin, SSH key, login or device since you approved"
WHAT_WARNING = "new service, cron job, port or container since you approved"
WHAT_PREFIX_LIST = (WHAT_CRITICAL, WHAT_WARNING)


def _now(now):
    return (now or datetime.now()).isoformat(timespec="seconds")


def _load(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and isinstance(data.get("machines"), dict):
            return data
    except (OSError, ValueError, TypeError):
        pass
    return {"machines": {}}


@contextlib.contextmanager
def _locked(path):
    """One writer at a time: the 15-minute check and the dashboard's button."""
    with open(os.fspath(path) + ".lock", "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def _save(path, state):
    path = os.fspath(path)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, sort_keys=True)
    os.replace(tmp, path)


def _items(items):
    return {cat: list(values) for cat, values in items.items() if isinstance(values, list)}


def _detail(entries):
    shown = [f"{LABELS.get(cat, cat)}: {item}"[:120] for cat, item in entries[:8]]
    if len(entries) > 8:
        shown.append(f"(+{len(entries) - 8} more)")
    return "; ".join(shown)


def compare(path, machine, report, now=None):
    with _locked(path):
        return _compare(path, machine, report, now)


def _compare(path, machine, report, now=None):
    items = report.get("items")
    if not isinstance(items, dict):
        return []
    stamp = _now(now)
    state = _load(path)
    machines = state["machines"]
    current = _items(items)
    old = machines.get(machine)
    if old is None:
        machines[machine] = {
            "approved": current,
            "seen": current,
            "approved_at": stamp,
            "seen_at": stamp,
        }
        _save(path, state)
        return []

    approved = old.setdefault("approved", {})
    findings = []
    critical, warning = [], []
    for cat, values in current.items():
        if cat not in approved:
            approved[cat] = values
            continue
        prior = approved[cat]
        new = [item for item in values if item not in prior]
        if cat == "devices":
            node_ids = {part.split(" node=", 1)[1].split(" ", 1)[0]
                        for part in prior if " node=" in part}
            changed = [item for item in new if " node=" in item and
                       item.split(" node=", 1)[1].split(" ", 1)[0] in node_ids]
            if changed:
                findings.append({
                    "severity": "warning", "machine": machine,
                    "what": "tailnet device key or name changed",
                    "detail": _detail([(cat, item) for item in changed]),
                })
            new = [item for item in new if item not in changed]
        (critical if cat in CRITICAL else warning).extend((cat, item) for item in new)
        if cat not in STICKY:
            approved[cat] = [item for item in prior if item in values]

    if critical:
        findings.append({"severity": "critical", "machine": machine,
                         "what": WHAT_CRITICAL, "detail": _detail(critical)})
    if warning:
        findings.append({"severity": "warning", "machine": machine,
                         "what": WHAT_WARNING, "detail": _detail(warning)})
    errors = report.get("errors", {})
    if isinstance(errors, dict) and errors.get("logins"):
        findings.append({"severity": "info", "machine": machine,
                         "what": "can't check SSH logins", "detail": str(errors["logins"])})
    old["seen"] = current
    old["seen_at"] = stamp
    _save(path, state)
    return sorted(findings, key=lambda f: {"critical": 0, "warning": 1, "info": 2}[f["severity"]])


def approve(path, machine, now=None):
    with _locked(path):
        return _approve(path, machine, now)


def _approve(path, machine, now=None):
    state = _load(path)
    old = state["machines"].get(machine)
    if old is None:
        return {"error": f"nothing seen from {machine} yet"}
    approved = old.setdefault("approved", {})
    seen = old.get("seen", {})
    for cat, values in seen.items():
        if cat in STICKY:
            approved[cat] = list(dict.fromkeys(approved.get(cat, []) + values))
        else:
            approved[cat] = list(values)
    old["approved_at"] = _now(now)
    _save(path, state)
    return {"ok": True, "machine": machine,
            "items": sum(len(values) for values in approved.values())}


def status(path):
    machines = _load(path)["machines"]
    result = {}
    for machine, data in machines.items():
        approved = data.get("approved", {})
        seen = data.get("seen", {})
        count = sum(1 for cat, values in seen.items()
                    for item in values if item not in approved.get(cat, []))
        result[machine] = {"approved_at": data.get("approved_at"),
                           "seen_at": data.get("seen_at"), "new": count}
    return result


def local_devices(status_json):
    devices = []
    values = [status_json.get("Self", {})] + list(status_json.get("Peer", {}).values())
    for device in values:
        devices.append(f"{device.get('HostName', '?')} ({device.get('OS', '?')}) "
                       f"node={device.get('ID', '?')} key={device.get('PublicKey', '?')[:24]}")
    return devices


def api_devices(api_json):
    return [f"{d.get('hostname', '?')} ({d.get('os', '?')}) "
            f"node={d.get('nodeId', '?')} key={d.get('nodeKey', '?')[:24]}"
            for d in api_json.get("devices", [])]


def read_tailnet(oauth_file, run=subprocess.run, urlopen=urllib.request.urlopen):
    try:
        with open(oauth_file, encoding="utf-8") as f:
            creds = json.load(f)
    except (OSError, ValueError, TypeError):
        creds = None

    if isinstance(creds, dict) and creds.get("client_id") and creds.get("client_secret"):
        try:
            body = urllib.parse.urlencode({
                "client_id": creds["client_id"],
                "client_secret": creds["client_secret"],
                "grant_type": "client_credentials",
            }).encode()
            req = urllib.request.Request(
                "https://api.tailscale.com/api/v2/oauth/token", data=body,
                headers={"Content-Type": "application/x-www-form-urlencoded"})
            with urlopen(req, timeout=20) as response:
                token = json.loads(response.read())["access_token"]
            req = urllib.request.Request(
                "https://api.tailscale.com/api/v2/tailnet/-/devices",
                headers={"Authorization": f"Bearer {token}"})
            with urlopen(req, timeout=20) as response:
                data = json.loads(response.read())
            return {"items": {"devices": sorted(api_devices(data))}, "errors": {}, "source": "api"}
        except Exception as exc:
            return {"errors": {"devices": f"Tailscale API: {type(exc).__name__}: {exc}"[:200]},
                    "source": "api"}
    try:
        result = run(["tailscale", "status", "--json"], capture_output=True,
                     text=True, timeout=20)
        if result.returncode:
            raise RuntimeError(result.stderr.strip() or f"exit status {result.returncode}")
        data = json.loads(result.stdout)
        return {"items": {"devices": sorted(local_devices(data))}, "errors": {}, "source": "local"}
    except Exception as exc:
        return {"errors": {"devices": f"tailscale status: {exc}"[:200]}, "source": "local"}
