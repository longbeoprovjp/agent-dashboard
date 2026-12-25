"""Settings the dashboard page can change in config.json: the Shortcuts tab's apps, each machine's simple options,
renaming or removing a machine, and adding one (agent.py invite, run in the background).

Every change goes through save(): the page sends the version (a hash of config.json) it was built from, and a change
made from a page built on an older config.json is refused, so two tabs (or an edit by hand) never overwrite each
other. Before each write the old file is copied to data/config-backups/ (the newest KEEP_BACKUPS stay), and the new
file replaces the old one in one step (a temporary file, then rename), owner-only like before.

Only these are editable here; anything that needs setup on another machine (power_via, wake_via, tailcat, jump,
security, ssh) stays a config.json edit, and a machine that others depend on can't be renamed or removed here.
Standard library only.
"""
import datetime as dt
import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KEEP_BACKUPS = 30
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,30}$")        # the same rule as agent.py invite
MAX_SHORTCUTS, MAX_PATTERNS = 40, 30
FLAGS = {   # machine options shown as checkboxes: key -> what the page says
    "on_demand": "Switched on only when needed: off or unreachable is normal, not an alert",
    "no_docker": "No Docker on this machine",
    "ai": "GPU machine with local AI models (shown on the Models tab)",
}
FLAG_TEXT = {   # the same options in the side panel: short label, then what it does
    "on_demand": ["On demand", "Switched on only when needed: off or unreachable is normal, not an alert"],
    "no_docker": ["No Docker", "Skip the container checks"],
    "ai": ["GPU machine", "Local AI models, shown on the Models tab"],
}
LISTS = {   # machine options that are lists of names or patterns
    "expect_stopped": "Containers stopped on purpose; * matches anything",
    "no_internet": "Containers cut off from the internet on purpose",
}
DEPENDS = ("power_via", "wake_via", "jump")   # keys that name another machine
# (key, what the page says, smallest, largest); must match agent.py's DEFAULT_LIMITS keys (a test checks)
LIMITS = [("disk_warn", "Disk: warning at % full", 50, 100), ("disk_crit", "Disk: critical at % full", 50, 100),
          ("temp_warn", "Temperature: warning at °C", 40, 110), ("temp_crit", "Temperature: critical at °C", 40, 110),
          ("mem_free_warn_pct", "Memory: warning below % free", 1, 50),
          ("cert_warn_days", "Certificates: warning days before they expire", 1, 120),
          ("cert_crit_days", "Certificates: critical days before they expire", 1, 120),
          ("update_crit_days", "Security updates: critical after waiting days", 1, 365),
          ("ssh_fail_hour_warn", "Relay: warning at failed SSH logins per hour", 10, 100000)]
HIDEABLE_TABS = ["board", "details", "disks", "models", "room", "history", "shortcuts"]   # Summary and Settings always show
# the Board's columns and how long finished work stays; must match dash_board.py (a test checks)
BOARD_COLUMNS = ["waiting", "running", "review", "done"]
BOARD_DONE_HOURS = 48
REPORTS = {"backup-report": "Backups (Sundays)", "leftover-report": "Leftover images and volumes",
           "app-security": "App security scan"}
HHMM_RE = re.compile(r"^([01][0-9]|2[0-3]):[0-5][0-9]$")
SCHEDULE_RE = re.compile(r"^(Mon|Tue|Wed|Thu|Fri|Sat|Sun) ([01][0-9]|2[0-3]):[0-5][0-9]$")
MODEL_RE = re.compile(r"^[A-Za-z0-9._:/-]{1,80}$")


class SettingsError(ValueError):
    """A change that can't be made; the message is shown on the page as it is."""


class Conflict(SettingsError):
    pass


def version(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def load(cfg_path):
    """(config, version) as the page should see them."""
    text = Path(cfg_path).read_text()
    return json.loads(text), version(text)


def save(cfg_path, expected: str, change, what: str):
    """Apply change(cfg) to config.json if it is still the version the page saw; returns the new version."""
    cfg_path = Path(cfg_path)
    with open(cfg_path.with_name(cfg_path.name + ".lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        text = cfg_path.read_text()
        if version(text) != expected:
            raise Conflict("config.json changed since this page was opened: reload the page and try again")
        cfg = json.loads(text)
        change(cfg)
        new = json.dumps(cfg, indent=2) + "\n"
        if new == text:
            return expected
        backups = ROOT / "data" / "config-backups"
        backups.mkdir(parents=True, exist_ok=True, mode=0o700)
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        bak = backups / f"config.json.{stamp}.{re.sub(r'[^a-z0-9-]', '-', what.lower())[:30]}"
        bak.write_text(text)
        os.chmod(bak, 0o600)
        for old in sorted(backups.glob("config.json.*"))[:-KEEP_BACKUPS]:
            old.unlink()
        tmp = cfg_path.with_name(cfg_path.name + ".tmp")
        with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
            f.write(new)
        os.replace(tmp, cfg_path)
        return version(new)


# ---------- checking what the page sent ----------

def _text(v, field, limit, required=False):
    if v is None:
        v = ""
    if not isinstance(v, str):
        raise SettingsError(f"{field}: text expected")
    v = v.strip()
    if required and not v:
        raise SettingsError(f"{field} is empty")
    if len(v) > limit:
        raise SettingsError(f"{field}: at most {limit} characters")
    if any(ord(c) < 32 for c in v):
        raise SettingsError(f"{field}: no control characters")
    return v


def _url(v, field):
    v = _text(v, field, 500, required=True)
    if not re.match(r"^https?://[^\s/?#]+", v):
        raise SettingsError(f"{field}: must start with http:// or https:// and a host")
    return v


def machine_names(cfg):
    return [m.get("name") for m in cfg.get("machines") or [] if isinstance(m, dict) and m.get("name")]


def clean_shortcuts(raw, names):
    """The Shortcuts list as config.json keeps it: [{name, url, about?, machines}], in the page's order."""
    if not isinstance(raw, list):
        raise SettingsError("shortcuts: a list expected")
    if len(raw) > MAX_SHORTCUTS:
        raise SettingsError(f"at most {MAX_SHORTCUTS} shortcuts")
    out, seen = [], set()
    for i, sc in enumerate(raw, 1):
        if not isinstance(sc, dict):
            raise SettingsError(f"shortcut {i}: bad entry")
        name = _text(sc.get("name"), f"shortcut {i} name", 60, required=True)
        if name.lower() in seen:
            raise SettingsError(f"two shortcuts are called {name}")
        seen.add(name.lower())
        entry = {"name": name, "url": _url(sc.get("url"), f"{name}: address")}
        about = _text(sc.get("about"), f"{name}: description", 200)
        if about:
            entry["about"] = about
        if sc.get("private") is True:   # shown only to owners (Tailscale owner login, or the dashboard password)
            entry["private"] = True
        ms = sc.get("machines") or []
        if not isinstance(ms, list) or not all(isinstance(m, str) for m in ms):
            raise SettingsError(f"{name}: machines must be a list of names")
        unknown = [m for m in ms if m not in names]
        if unknown:
            raise SettingsError(f"{name}: no machine called {', '.join(unknown)}")
        entry["machines"] = [m for m in names if m in ms]   # the machine list's order, no repeats
        out.append(entry)
    return out


def clean_machine(raw):
    """The editable options of one machine: {flag: bool, list: [str]}. Links to its apps are Shortcuts, not machine options."""
    if not isinstance(raw, dict):
        raise SettingsError("bad request")
    out = {}
    for k in FLAGS:
        out[k] = raw.get(k) is True
    for k in LISTS:
        v = raw.get(k) or []
        if not isinstance(v, list) or len(v) > MAX_PATTERNS:
            raise SettingsError(f"{LISTS[k]}: at most {MAX_PATTERNS} names")
        items = [_text(x, LISTS[k], 80) for x in v]
        if any(not re.match(r"^[A-Za-z0-9_.*?-]+$", x) for x in items if x):
            raise SettingsError(f"{LISTS[k]}: letters, digits, - _ . and * only")
        out[k] = list(dict.fromkeys(x for x in items if x))
    return out


# ---------- the changes ----------

def _machine(cfg, name):
    m = next((m for m in cfg.get("machines") or [] if isinstance(m, dict) and m.get("name") == name), None)
    if m is None:
        raise SettingsError(f"no machine called {name}")
    return m


def set_shortcuts(cfg, raw):
    cfg["shortcuts"] = clean_shortcuts(raw, machine_names(cfg))


def set_machine(cfg, name, raw):
    m, opts = _machine(cfg, name), clean_machine(raw)
    for k in list(FLAGS) + list(LISTS):
        if opts[k]:
            m[k] = opts[k]
        else:
            m.pop(k, None)   # unset options leave no empty keys behind


def dependents(cfg, name):
    """Machines whose settings name this one (power, wake, jump), and why. A jump can also be written as this
    machine's own user@address (config.json's "ssh"), so that counts too."""
    me = next((m for m in cfg.get("machines") or [] if isinstance(m, dict) and m.get("name") == name), {})
    ids = {name} | ({me["ssh"]} if me.get("ssh") else set())
    return [f"{m['name']} ({k})" for m in cfg.get("machines") or [] for k in DEPENDS
            if isinstance(m, dict) and m.get("name") != name and m.get(k) in ids]


def rename_machine(cfg, old, new):
    new = _text(new, "new name", 31, required=True)
    if not NAME_RE.match(new):
        raise SettingsError("name: lower-case letters, digits and dashes (e.g. office-pc)")
    m = _machine(cfg, old)
    if new == old:
        return
    if new in machine_names(cfg):
        raise SettingsError(f"there is already a machine called {new}")
    deps = dependents(cfg, old)
    if deps or any(m.get(k) for k in ("power_via", "wake_via", "tailcat")):
        raise SettingsError(f"{old} is tied to other machines' settings ({', '.join(deps) or 'power or wake'}): "
                            "rename it in config.json and on those machines")
    m["name"] = new
    m["old_names"] = list(dict.fromkeys([*(m.get("old_names") or []), old]))   # its history keeps counting
    for sc in cfg.get("shortcuts") or []:
        if isinstance(sc, dict) and old in (sc.get("machines") or []):
            sc["machines"] = [new if x == old else x for x in sc["machines"]]
    if isinstance(cfg.get("room"), dict) and old in cfg["room"]:
        cfg["room"][new] = cfg["room"].pop(old)
    wake = cfg.get("wake_api")
    if isinstance(wake, dict) and old in (wake.get("machines") or []):
        wake["machines"] = [new if x == old else x for x in wake["machines"]]


def remove_machine(cfg, name):
    m = _machine(cfg, name)
    if m.get("local"):
        raise SettingsError("this is the dashboard's own machine: it can't be removed")
    deps = dependents(cfg, name)
    if deps:
        raise SettingsError(f"other machines depend on {name}: {', '.join(deps)}")
    cfg["machines"] = [x for x in cfg["machines"] if x is not m]
    for sc in cfg.get("shortcuts") or []:
        if isinstance(sc, dict) and name in (sc.get("machines") or []):
            sc["machines"] = [x for x in sc["machines"] if x != name]
    if isinstance(cfg.get("room"), dict):
        cfg["room"].pop(name, None)
    wake = cfg.get("wake_api")
    if isinstance(wake, dict) and name in (wake.get("machines") or []):
        wake["machines"] = [x for x in wake["machines"] if x != name]


def set_limits(cfg, raw, defaults):
    if not isinstance(raw, dict):
        raise SettingsError("bad request")
    out = {}
    for key, label, lo, hi in LIMITS:
        v = raw.get(key, defaults[key])
        if isinstance(v, str) and v.strip().isdigit():
            v = int(v)
        if not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= hi:
            raise SettingsError(f"{label}: a whole number from {lo} to {hi}")
        out[key] = v
    for warn, crit, word in (("disk_warn", "disk_crit", "Disk"), ("temp_warn", "temp_crit", "Temperature")):
        if out[warn] >= out[crit]:
            raise SettingsError(f"{word}: the warning must come before critical")
    if out["cert_crit_days"] >= out["cert_warn_days"]:
        raise SettingsError("Certificates: the warning must come before critical (more days left)")
    changed = {k: v for k, v in out.items() if v != defaults[k]}   # only what differs, so new defaults still reach you
    if changed:
        cfg["limits"] = changed
    else:
        cfg.pop("limits", None)


def set_backups(cfg, raw):
    if not isinstance(raw, list) or len(raw) > 60:
        raise SettingsError("bad request")
    out = {}
    for i, b in enumerate(raw, 1):
        if not isinstance(b, dict):
            raise SettingsError("bad request")
        name = _text(b.get("name"), f"backup {i} name", 80, required=True)
        when = _text(b.get("when"), f"{name}: when", 20, required=True)
        if not SCHEDULE_RE.match(when):
            raise SettingsError(f"{name}: write the day and time like Sun 02:15")
        if name in out:
            raise SettingsError(f"{name} is listed twice")
        out[name] = when
    if out:
        cfg["backup_schedules"] = out
    else:
        cfg.pop("backup_schedules", None)


def set_room(cfg, raw):
    room = cfg.get("room")
    if not isinstance(raw, dict) or not isinstance(room, dict):
        raise SettingsError("no Room models in config.json yet")
    for name, model in raw.items():
        if name not in room or not isinstance(room[name], dict):
            raise SettingsError(f"no Room model for {name}")
        model = _text(model, f"{name}: model", 80, required=True)
        if not MODEL_RE.match(model):
            raise SettingsError(f"{name}: a model name like qwen3:8b")
        room[name]["model"] = model


def set_look(cfg, raw):
    if not isinstance(raw, dict):
        raise SettingsError("bad request")
    d = cfg.setdefault("dashboard", {})
    name = _text(raw.get("name"), "Dashboard name", 40)
    if name and name != "Agent dashboard":
        d["name"] = name
    else:
        d.pop("name", None)
    hide = raw.get("hide_tabs") or []
    if not isinstance(hide, list) or any(t not in HIDEABLE_TABS for t in hide):
        raise SettingsError("unknown tab")
    if hide:
        d["hide_tabs"] = [t for t in HIDEABLE_TABS if t in hide]
    else:
        d.pop("hide_tabs", None)


def set_alerts(cfg, raw):
    """Only the alert options: the Telegram token and chat stay as setup-telegram wrote them."""
    if not isinstance(raw, dict) or not isinstance(raw.get("warnings", False), bool):
        raise SettingsError("bad request")
    a = cfg.setdefault("alerts", {})
    if raw.get("warnings"):
        a["warnings"] = True
    else:
        a.pop("warnings", None)
    f, t = (str(raw.get(k) or "").strip() for k in ("quiet_from", "quiet_to"))
    if not f and not t:
        a.pop("quiet", None)
        return
    if not HHMM_RE.match(f) or not HHMM_RE.match(t):
        raise SettingsError("Quiet hours: two times like 23:00 and 07:00, or both empty for none")
    if f == t:
        raise SettingsError("Quiet hours: the start and end must differ")
    a["quiet"] = {"from": f, "to": t}


def set_board(cfg, raw):
    if not isinstance(raw, dict):
        raise SettingsError("bad request")
    cols = raw.get("columns")
    if not isinstance(cols, list) or not cols or any(c not in BOARD_COLUMNS for c in cols):
        raise SettingsError("Board: show at least one column")
    hours = raw.get("done_hours", BOARD_DONE_HOURS)
    if isinstance(hours, str) and hours.strip().isdigit():
        hours = int(hours)
    if not isinstance(hours, int) or isinstance(hours, bool) or not 1 <= hours <= 720:
        raise SettingsError("Board: finished work stays 1 to 720 hours")
    b = {}
    if set(cols) != set(BOARD_COLUMNS):
        b["columns"] = [c for c in BOARD_COLUMNS if c in cols]
    if hours != BOARD_DONE_HOURS:
        b["done_hours"] = hours
    if b:
        cfg["board"] = b
    else:
        cfg.pop("board", None)


def set_reports(cfg, raw):
    if not isinstance(raw, dict) or any(k not in REPORTS or not isinstance(v, bool) for k, v in raw.items()):
        raise SettingsError("bad request")
    off = [k for k in REPORTS if raw.get(k) is False]
    if off:
        cfg["reports"] = {k: False for k in off}
    else:
        cfg.pop("reports", None)


def wake_senders(cfg):
    """Machines that can send a Wake-on-LAN packet for a new one: always on (not switched on through another machine)
    and reached over the facts SSH key (their
    facts.py lists it with wake-add). Ones already sending for another machine first: they're known to be on the LAN."""
    ms = [m for m in cfg.get("machines") or [] if isinstance(m, dict) and m.get("name") and m.get("ssh")
          and not any(m.get(k) for k in ("on_demand", "power_via", "wake_via", "tailcat", "local", "jump"))]
    used = {m.get("wake_via") for m in cfg.get("machines") or [] if isinstance(m, dict)}
    return [m["name"] for m in sorted(ms, key=lambda m: m["name"] not in used)]


def panel_data(cfg):
    """What the page's side panel needs: the shortcuts and each machine's editable options (and what is locked)."""
    machines = []
    for m in cfg.get("machines") or []:
        if not isinstance(m, dict) or not m.get("name"):
            continue
        deps = dependents(cfg, m["name"])
        locked = (f"tied to {', '.join(deps)}" if deps else
                  "its power or wake setup names it" if any(m.get(k) for k in ("power_via", "wake_via", "tailcat")) else "")
        machines.append({
            "name": m["name"], "local": bool(m.get("local")),
            "how": "this machine" if m.get("local") else (m.get("ssh") or ("tailcat" if m.get("tailcat") else "")),
            "fixed": [f"{w} {m[k]}" for k, w in (("power_via", "Power through"), ("wake_via", "Wake-on-LAN through"),
                                                 ("jump", "Reached through")) if m.get(k)]
                     + (["Update buttons"] if m.get("updates") else []),
            "locked": locked,
            **{k: bool(m.get(k)) for k in FLAGS}, **{k: list(m.get(k) or []) for k in LISTS},
        })
    return {"shortcuts": [s for s in cfg.get("shortcuts") or [] if isinstance(s, dict)], "machines": machines,
            "wake_senders": wake_senders(cfg),
            "flags": FLAG_TEXT, "lists": LISTS}


# ---------- adding a machine: agent.py invite in the background ----------

class Invite:
    """One invite at a time. start() runs `agent.py invite` and waits for the line to run on the new machine;
    status() says whether the machine joined, the invite expired, or it is still waiting."""
    START_WAIT = 10

    def __init__(self):
        self.lock = threading.Lock()
        self.proc, self.name, self.lines, self.started = None, None, [], 0.0

    def _read(self, proc):
        with proc.stdout:
            for line in proc.stdout:
                with self.lock:
                    if self.proc is proc:   # a cancelled invite's last lines don't mix into the next one
                        self.lines.append(line.rstrip("\n"))
        proc.wait()

    def start(self, cfg_path, name, updates=False, minutes=15, on_demand=False, wake_via=None, sleep=False):
        name = _text(name, "name", 31, required=True)
        if not NAME_RE.match(name):
            raise SettingsError("name: lower-case letters, digits and dashes (e.g. office-pc)")
        cfg, _ = load(cfg_path)
        if name in machine_names(cfg):
            raise SettingsError(f"there is already a machine called {name}")
        wake_via = wake_via or None
        if (wake_via or sleep) and not on_demand:
            raise SettingsError("Power on and Sleep are for an on-demand machine")
        if wake_via and wake_via not in wake_senders(cfg):
            raise SettingsError(f"{wake_via} can't send Wake-on-LAN: pick an always-on machine reached over SSH")
        if sleep and not updates:
            raise SettingsError("the Sleep button needs the Update buttons (their sudo rule)")
        power = (["--on-demand"] if on_demand else []) + (["--wake-via", wake_via] if wake_via else []) + (
            ["--sleep"] if sleep else [])
        with self.lock:
            if self.proc and self.proc.poll() is None:
                raise SettingsError(f"an invite for {self.name} is still open: cancel it first")
            cmd = [sys.executable, "-I", str(ROOT / "coordinator" / "agent.py"), "--config", str(cfg_path),
                   "invite", name, "--minutes", str(int(minutes))] + (["--updates"] if updates else []) + power
            self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                         stdin=subprocess.DEVNULL, cwd=ROOT)
            self.name, self.lines, self.started = name, [], time.time()
            threading.Thread(target=self._read, args=(self.proc,), daemon=True).start()
        deadline = time.monotonic() + self.START_WAIT
        while time.monotonic() < deadline:
            st = self.status()
            if st.get("command") or st["state"] != "waiting":
                return st
            time.sleep(0.1)
        return self.status()

    def status(self):
        with self.lock:
            if not self.proc:
                return {"state": "none"}
            text = "\n".join(self.lines)
            cmd = next((l.strip() for l in self.lines if l.strip().startswith("curl ")), None)
            code = self.proc.poll()
            joined = next((l.strip() for l in self.lines if l.strip().startswith("added ")), None)
            if code is None:
                state = "waiting"
            elif code == 0:
                state = "joined"
            elif joined:
                state = "joined-check-failed"
            elif "expired" in text:
                state = "expired"
            else:
                state = "failed"
            notes = [l.strip()[len("note: "):] for l in self.lines if l.strip().startswith("note: ")]
            return {"state": state, "name": self.name, "command": cmd, "result": joined, "notes": notes,
                    "log": text[-1500:] if state in ("failed", "joined-check-failed") else None}

    def cancel(self):
        with self.lock:
            if self.proc and self.proc.poll() is None:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
            self.proc, self.name, self.lines = None, None, []
        return {"state": "none"}


INVITE = Invite()


def handle(cfg_path, req, invite=INVITE):
    """One POST /api/settings from the page: {"what": ..., "version": ..., ...} -> (http code, answer)."""
    what = req.get("what")
    try:
        if what == "invite":
            return 200, invite.start(cfg_path, req.get("name"), updates=req.get("updates") is True,
                                     on_demand=req.get("on_demand") is True, wake_via=_text(req.get("wake_via"), "wake via", 31),
                                     sleep=req.get("sleep") is True)
        if what == "invite-cancel":
            return 200, invite.cancel()
        if what == "test-alert":
            p = subprocess.run([sys.executable, "-I", str(ROOT / "coordinator" / "agent.py"), "--config", str(cfg_path),
                                "test-alert"], capture_output=True, text=True, timeout=60, cwd=ROOT)
            return (200, {"ok": True}) if p.returncode == 0 else (400, {"error": (p.stdout + p.stderr).strip()[-300:] or "failed"})
        expected = str(req.get("version", ""))
        if what == "shortcuts":
            v = save(cfg_path, expected, lambda c: set_shortcuts(c, req.get("shortcuts")), "shortcuts")
        elif what == "machine":
            name = str(req.get("machine", ""))
            v = save(cfg_path, expected, lambda c: set_machine(c, name, req.get("options")), f"machine-{name}")
        elif what == "rename":
            old, new = str(req.get("machine", "")), req.get("name")
            v = save(cfg_path, expected, lambda c: rename_machine(c, old, new), f"rename-{old}")
        elif what == "limits":
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            from agent import DEFAULT_LIMITS
            v = save(cfg_path, expected, lambda c: set_limits(c, req.get("limits"), DEFAULT_LIMITS), "limits")
        elif what == "backups":
            v = save(cfg_path, expected, lambda c: set_backups(c, req.get("backups")), "backups")
        elif what == "room":
            def room_and_reports(c):
                if req.get("models"):
                    set_room(c, req["models"])
                set_reports(c, req.get("reports") or {})
            v = save(cfg_path, expected, room_and_reports, "room")
        elif what == "look":
            v = save(cfg_path, expected, lambda c: set_look(c, req.get("look")), "look")
        elif what == "alerts":
            v = save(cfg_path, expected, lambda c: set_alerts(c, req.get("alerts")), "alerts")
        elif what == "board":
            v = save(cfg_path, expected, lambda c: set_board(c, req.get("board")), "board")
        elif what == "remove":
            name = str(req.get("machine", ""))
            v = save(cfg_path, expected, lambda c: remove_machine(c, name), f"remove-{name}")
        else:
            return 400, {"error": "unknown setting"}
        return 200, {"ok": True, "version": v}
    except Conflict as e:
        return 409, {"error": str(e)}
    except SettingsError as e:
        return 400, {"error": str(e)}
