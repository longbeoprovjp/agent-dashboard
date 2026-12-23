"""Numbers from Beszel (https://beszel.dev), the metrics hub, for the machine cards: network speed, uptime and the
last 24 hours of CPU, memory and network use. Beszel keeps the history; the dashboard only shows a slice of it.

config.json: {"beszel": {"login_file": "~/.config/agent-dashboard/beszel.json"}}; that file (mode 600) holds
{"url": "https://hub:8095", "email": ..., "password": ...} for a Beszel user with the "readonly" role. Machines match
by name (Beszel's system name = the machine's name in config.json, or "beszel_name"). Everything here is optional: any
error gives {} and the cards simply leave the Beszel parts out. Standard library only.
"""
import json
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

CACHE_SECONDS = 60
TIMEOUT = 6
DAY = 24 * 3600

_cache = {"at": 0.0, "key": None, "data": {}}
_token = {"value": None, "at": 0.0}
_lock = threading.Lock()


def _login(cfg):
    path = (cfg.get("beszel") or {}).get("login_file")
    if not path:
        return None
    return json.loads(Path(path).expanduser().read_text())


def _get(base, path, token=None, body=None):
    req = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json", **({"Authorization": token} if token else {})})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return json.load(r)


def _auth(login):
    if _token["value"] and time.time() - _token["at"] < 3600:
        return _token["value"]
    d = _get(login["url"], "/api/collections/users/auth-with-password",
             body={"identity": login["email"], "password": login["password"]})
    _token.update(value=d["token"], at=time.time())
    return d["token"]


def _records(base, token, flt, per_page=200, sort="created"):
    q = urllib.parse.urlencode({"filter": flt, "perPage": per_page, "sort": sort, "skipTotal": 1})
    return _get(base, f"/api/collections/system_stats/records?{q}", token)["items"]


def _point(rec):
    st = rec.get("stats") or {}
    b = st.get("b") or [0, 0]   # bytes per second: sent, received
    return {"t": rec.get("created"), "cpu": st.get("cpu"), "mem": st.get("mp"),
            "net": (b[0] or 0) + (b[1] or 0) if isinstance(b, list) and len(b) == 2 else None}   # bytes/s


def _history(base, token, sid):
    """Last 24 h at the finest Beszel step that covers it; a new hub has only short steps yet, so take the one
    with the most points."""
    since = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(time.time() - DAY))
    best = []
    for step in ("20m", "10m", "1m"):
        recs = _records(base, token, f"system='{sid}' && type='{step}' && created>='{since}'")
        if len(recs) > len(best):
            best = recs
        if len(recs) >= 36:   # at least 12 h of 20-minute points
            break
    return [_point(r) for r in best]


def human_rate(bps):
    """Bytes per second as '1.2 MB/s' / '340 KB/s'."""
    if not isinstance(bps, (int, float)):
        return None
    for unit, size in (("GB/s", 1e9), ("MB/s", 1e6), ("KB/s", 1e3)):
        if bps >= size:
            return f"{bps / size:.1f} {unit}" if bps < 10 * size else f"{bps / size:.0f} {unit}"
    return f"{bps:.0f} B/s"


def machines(cfg):
    """name -> {"up", "net_down", "net_up", "uptime_s", "hist": [{t, cpu, mem, net (bytes/s)}], "url"}; cached CACHE_SECONDS."""
    try:
        login = _login(cfg)
    except Exception:
        return {}
    if not login:
        return {}
    with _lock:
        if _cache["key"] == login["url"] and time.monotonic() - _cache["at"] < CACHE_SECONDS:
            return _cache["data"]
        data = {}
        try:
            base = login["url"].rstrip("/")
            token = _auth(login)
            systems = _get(base, "/api/collections/systems/records?perPage=200", token)["items"]
            names = {m.get("beszel_name", m["name"]): m["name"] for m in cfg.get("machines", [])}
            for s in systems:
                name = names.get(s.get("name"))
                if not name:
                    continue
                info = s.get("info") or {}
                last = _records(base, token, f"system='{s['id']}' && type='1m'", per_page=1, sort="-created")
                b = ((last[0].get("stats") or {}).get("b") if last else None) or [None, None]
                data[name] = {"up": s.get("status") == "up", "uptime_s": info.get("u"),
                              "net_up": human_rate(b[0]), "net_down": human_rate(b[1]),
                              "hist": _history(base, token, s["id"]) if s.get("status") == "up" else [],
                              "url": f"{base}/system/{urllib.parse.quote(s.get('name') or '')}"}
        except Exception:
            _token["value"] = None   # log in again next time
            data = _cache["data"] if _cache["key"] == login["url"] else {}   # keep the last good numbers
        _cache.update(at=time.monotonic(), key=login["url"], data=data)
        return data


def drives(cfg):
    """Drive health (S.M.A.R.T.) the Beszel agents report: [{"machine", "model", "dev", "type", "state", "hours",
    "temp", "attrs": {name: raw value}}], or None when Beszel isn't set up or can't be reached. Not cached: the daily
    check asks once."""
    try:
        login = _login(cfg)
        if not login:
            return None
        base = login["url"].rstrip("/")
        with _lock:
            token = _auth(login)
        names = {m.get("beszel_name", m["name"]): m["name"] for m in cfg.get("machines", [])}
        systems = {s["id"]: names.get(s.get("name"), s.get("name"))
                   for s in _get(base, "/api/collections/systems/records?perPage=200", token)["items"]}
        items = _get(base, "/api/collections/smart_devices/records?perPage=200", token)["items"]
    except Exception:
        _token["value"] = None
        return None
    return [{"machine": systems.get(d.get("system")), "model": d.get("model") or d.get("name"), "dev": d.get("name"),
             "type": d.get("type"), "state": d.get("state"), "hours": d.get("hours"), "temp": d.get("temp"),
             "attrs": {a.get("n"): a.get("rv") for a in d.get("attributes") or [] if a.get("n")}} for d in items]
