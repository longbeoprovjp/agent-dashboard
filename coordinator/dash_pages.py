"""The dashboard's HTML pages: Summary, Details, Models, History, one run; the open problems and
the overall verdict (also /api/status), and hiding problems."""

import datetime as dt
import json
import time
from pathlib import Path

import app_security
from dash_base import (
    page_head,
    ago, badge, clock_text, DATA, db, duration, esc, icon, LATE_HOURS, ms_text, page, parse, pretty, run_state,
    summary_badge, switch, when, choice, is_owner,
)
from dash_live import backup_rows, dash, live_update_clear, machine_tile, machines_summary, short_os


def chart(con, days=30):
    """Critical and warning findings per day, last `days` days (the latest run of each day counts)."""
    rows = con.execute("""
        SELECT substr(r.started, 1, 10) AS day,
               SUM(f.severity = 'critical'), SUM(f.severity = 'warning')
        FROM runs r LEFT JOIN findings f ON f.run_id = r.id
        WHERE r.id IN (SELECT MAX(id) FROM runs WHERE status = 'done' GROUP BY job, substr(started, 1, 10))
        GROUP BY day""").fetchall()
    per_day = {d: (c or 0, w or 0) for d, c, w in rows}
    today = dt.date.today()
    span = [today - dt.timedelta(days=i) for i in range(days - 1, -1, -1)]
    top = max([c + w for c, w in per_day.values()] + [4])
    W, H, pad = 1000, 140, 22
    bw = (W - pad) / days
    bars = []
    for i, d in enumerate(span):
        c, w = per_day.get(d.isoformat(), (0, 0))
        x = pad + i * bw + 2
        hc, hw = (H - 20) * c / top, (H - 20) * w / top
        tip = f"{d:%a %m-%d}: {c} critical, {w} warning" if d.isoformat() in per_day else f"{d:%a %m-%d}: no run"
        bars.append(f'<g><title>{esc(tip)}</title>'
                    f'<rect x="{x:.1f}" y="0" width="{bw - 4:.1f}" height="{H - 20}" fill="transparent"/>'
                    f'<rect x="{x:.1f}" y="{H - 20 - hc:.1f}" width="{bw - 4:.1f}" height="{hc:.1f}" rx="2" fill="var(--crit)"/>'
                    f'<rect x="{x:.1f}" y="{H - 20 - hc - hw:.1f}" width="{bw - 4:.1f}" height="{hw:.1f}" rx="2" fill="var(--warn)"/>'
                    + ("" if d.isoformat() in per_day else
                       f'<rect x="{x:.1f}" y="{H - 22}" width="{bw - 4:.1f}" height="2" fill="var(--line)"/>')
                    + "</g>")
        if i % 7 == days % 7 or i == days - 1:
            bars.append(f'<text x="{x:.1f}" y="{H - 4}">{d:%m-%d}</text>')
    axis = f'<text x="0" y="10">{top}</text><text x="0" y="{H - 22}">0</text>'
    return (f'<svg viewBox="0 0 {W} {H}" width="100%" role="img" aria-label="Problems found per day">{axis}'
            + "".join(bars) + "</svg>"
            '<div class="legend muted small"><span style="background:var(--crit)"></span>critical'
            '<span style="background:var(--warn)"></span>warning · latest run of each day</div>')


def open_problems(con, job):
    """Findings of the job's latest finished run, with how many runs in a row each one has been there."""
    run_ids = [r[0] for r in con.execute(
        "SELECT id FROM runs WHERE job = ? AND status = 'done' ORDER BY id DESC LIMIT 200", (job,))]
    if not run_ids:
        return None, []
    by_run = {}
    for rid, sev, machine, what, detail in con.execute(
            f"SELECT run_id, severity, machine, what, detail FROM findings WHERE run_id IN ({','.join('?' * len(run_ids))})",
            run_ids):
        by_run.setdefault(rid, []).append((sev, machine, what, detail))
    latest = by_run.get(run_ids[0], [])
    out = []
    for sev, machine, what, detail in latest:
        n = 0
        for rid in run_ids:
            if any(m == machine and w == what for _, m, w, _ in by_run.get(rid, [])):
                n += 1
            else:
                break
        first = con.execute("SELECT started FROM runs WHERE id = ?", (run_ids[n - 1],)).fetchone()[0]
        out.append((sev, machine, what, detail, n, first))
    out.sort(key=lambda x: (SEVERITY_RANK.get(x[0], 3), x[1] or "", x[2]))
    return run_ids[0], out


SEVERITY_RANK = {"critical": 0, "warning": 1, "info": 2}


HISTORY_RUNS = 30   # server checks shown in the service bars and machine trend lines


def recent_checks(con, n=HISTORY_RUNS):
    """The last n finished server checks, oldest first: [(run id, started)]."""
    return con.execute("SELECT id, started FROM runs WHERE job = 'server-check' AND status = 'done' "
                       "ORDER BY id DESC LIMIT ?", (n,)).fetchall()[::-1]


def steps_of(con, runs, kind):
    """{target: {run id: (ok, output as JSON or text, ms)}} for one kind of step in these runs."""
    out = {}
    if not runs:
        return out
    ids = [r for r, _ in runs]
    for rid, target, ok, output, ms in con.execute(
            f"SELECT run_id, target, ok, output, ms FROM steps WHERE kind = ? AND run_id IN ({','.join('?' * len(ids))})",
            [kind] + ids):
        try:
            output = json.loads(output) if output else None
        except ValueError:
            pass
        out.setdefault(target, {})[rid] = (ok, output, ms)
    return out


def sparkline(values, unit, min_span=10, what="checks"):
    """A small trend line over the server checks (None = no reading that day), or over other steps (what)."""
    pts = [(i, v) for i, v in enumerate(values) if isinstance(v, (int, float))]
    if len(pts) < 2:
        return ""
    W, H, n = 84, 22, len(values)
    lo, hi = min(v for _, v in pts), max(v for _, v in pts)
    if hi - lo < min_span:
        mid = (hi + lo) / 2
        lo, hi = mid - min_span / 2, mid + min_span / 2
    xy = [(2 + i * (W - 6) / max(n - 1, 1), H - 3 - (v - lo) / (hi - lo) * (H - 6)) for i, v in pts]
    line = " ".join(f"{x:.1f},{y:.1f}" for x, y in xy)
    vals = [v for _, v in pts]
    tip = f"last {len(vals)} {what}: {min(vals):g}–{max(vals):g} {unit}"
    return (f'<svg class="spark" viewBox="0 0 {W} {H}" role="img" aria-label="{esc(tip)}"><title>{esc(tip)}</title>'
            f'<polyline points="{line}" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"/>'
            f'<circle cx="{xy[-1][0]:.1f}" cy="{xy[-1][1]:.1f}" r="2.2" fill="currentColor"/></svg>')


def update_block(m):
    """Update status and buttons for a machine with "updates" in config.json; filled in by app.js."""
    if not m.get("updates"):
        return ""
    # Restart all goes in this order: machines reached through another one first (a machine with a restart planned
    # refuses logins, including the hop through it), the coordinator last. Cancel goes the other way.
    order = 0 if m.get("jump") else 2 if m.get("local") else 1
    solo = ' data-solo="1"' if m.get("on_demand") else ""   # left out of Update all / Restart all
    return (f'<div class="upd" data-upd="{esc(m["name"])}" data-order="{order}"{solo}><div><span class="badge" data-ut>checking…</span> '
            '<span class="muted small" data-ud></span></div><div class="btns">'
            '<button data-act="update">Update now</button><button data-act="restart">Restart</button>'
            + ('<button data-act="poweroff">Power off</button>' if m.get("poweroff") or m.get("power_via") else "")
            + ('<button data-act="sleep">Sleep</button>' if m.get("sleep") else "")
            + '<button data-act="restart-cancel" hidden>Cancel restart</button></div></div>')


def power_block(m):
    """Power on button for an on-demand machine (power_via in config.json); shown by app.js while it's off."""
    if not m.get("power_via") and not m.get("wake_via"):
        return ""
    how = "asks its BMC" if m.get("power_via") else "sends Wake-on-LAN"
    return (f'<div class="pwr" data-pwr="{esc(m["name"])}" hidden><div class="btns">'
            f'<button data-pwr-on title="{how}; it starts in about a minute">Power on</button></div></div>')


def ai_link(t):
    if not t.get("ai"):
        return ""
    return (f'<p class="small more" style="margin:10px 0 0"><a href="/models">{icon("cpu")} GPU, loaded models and '
            'tokens → Models</a></p>')


def unload_text(ts):
    """'unloads in 4 min' from Ollama's expires_at."""
    t = parse(ts) if ts else None
    if not t:
        return ""
    mins = (t - dt.datetime.now().astimezone()).total_seconds() / 60
    return "unloading" if mins < 0.5 else f"unloads in {mins:.0f} min" if mins < 90 else f"loaded until {clock_text(ts)}"


def model_card(m, t):
    """One GPU machine on the Models tab: GPU, VRAM, loaded and installed models, tokens."""
    name = m["name"]
    head = (f'<div class="head">{icon("cpu")}<b>{esc(name)}</b><span class="badge" data-up>…</span></div>'
            f'')
    if not t.get("ai"):
        msg = ("switched off: Power on below, or a worker task with --wake" if m.get("power_via") else
               "switched off: it's only on when someone uses it") if t.get("off") else \
            "no answer from Ollama" if t.get("up") else "can't reach it"
        return (f'<div class="card machine" data-m="{esc(name)}">{head}<p class="muted small">{esc(msg)}</p>'
                f'{power_block(m)}</div>')
    loaded = "".join(f'<tr><td>{esc(x["name"])}</td><td class="num">{esc(x["vram_gb"])} GB</td>'
                     f'<td class="muted small">{esc(unload_text(x.get("until")))}</td></tr>'
                     for x in t.get("ai_loaded") or []) or \
        '<tr><td colspan="3" class="muted small">none loaded (a model loads on its first request)</td></tr>'
    inst = "".join(f'<tr><td>{esc(x.get("name"))}</td><td class="muted small">{esc(x.get("params") or "")} · '
                   f'{esc(x.get("quant") or "")}</td><td class="num">{esc(x.get("size_gb"))} GB</td></tr>'
                   for x in sorted(t.get("ai_installed") or [], key=lambda x: x.get("name") or ""))
    used = "".join(f'<div class="muted small">{esc(x.get("model"))}: {x.get("requests", 0)} requests · '
                   f'{x.get("in", 0):,} in / {x.get("out", 0):,} out' + (f' · {x["tokens_per_s"]} tok/s' if x.get("tokens_per_s") else "") + "</div>"
                   for x in t.get("ai_models_today") or [])
    k = lambda key: f'<span data-k="{key}">{esc(t.get(key))}</span>'
    return (f'<div class="card machine" data-m="{esc(name)}">{head}'
            f'<dl class="stats"><dt>GPU</dt><dd>{k("ai_gpu_use")}% <span class="muted small">{esc(t.get("ai_gpu"))} · '
            f'{k("ai_gpu_temp_f")} °F · {k("ai_gpu_w")} W</span></dd><dd></dd>'
            f'<dt>VRAM</dt><dd class="vram">{meter("ai_vram_pct", t.get("ai_vram_pct"))} <span class="muted small">'
            f'{k("ai_vram_used")} of {esc(t.get("ai_vram_total"))} GB</span></dd><dd></dd>'
            f'<dt>Today</dt><dd>{k("ai_in")} in / {k("ai_out")} out <span class="muted small">{k("ai_requests")} '
            f'requests · {k("ai_tok_s")} tok/s</span></dd><dd>{sparkline(t.get("ai_per_hour") or [], "tokens out", 1, "hours")}</dd>'
            f'</dl>{used}'
            f'<div class="sub">Loaded</div><table class="mini">{loaded}</table>'
            f'<div class="sub">Installed</div><table class="mini">{inst or "<tr><td class=muted>none</td></tr>"}</table>'
            f'{power_block(m)}</div>')


def worker_tasks(con, days=30):
    """Worker tasks logged by agent.py log-task, newest first: (run id, started, status, record)."""
    since = (dt.datetime.now().astimezone() - dt.timedelta(days=days)).isoformat(timespec="seconds")
    out = []
    for rid, started, status, rec in con.execute(
            "SELECT r.id, r.started, r.status, s.output FROM runs r JOIN steps s ON s.run_id = r.id "
            "AND s.kind = 'note' AND s.target = 'task' WHERE r.job = 'worker-task' AND r.started >= ? "
            "ORDER BY r.id DESC", (since,)):
        try:
            out.append((rid, started, status, json.loads(rec or "{}")))
        except ValueError:
            pass
    return out


RESULT_STATE = {"running": "running", "question": "info", "check passed": "ok", "not checked": "info", "no change": "info", "check failed": "warning",
                "bad reply": "warning", "no answer": "down"}


def worker_stats(tasks):
    per = {}
    for _, _, _, r in tasks:
        if r.get("result") in ("running", "question"):
            continue   # counted once there is an answer to judge
        w = per.setdefault(r.get("worker") or "?", {"n": 0, "passed": 0, "failed": 0, "accepted": 0, "rejected": 0,
                                                     "out": 0, "speeds": [], "models": set()})
        w["n"] += 1
        w["passed"] += r.get("result") == "check passed"
        w["failed"] += r.get("result") in ("check failed", "bad reply", "no answer")
        w["accepted"] += r.get("verdict") == "accepted"
        w["rejected"] += r.get("verdict") == "rejected"
        w["out"] += r.get("tokens_out") or 0
        w["models"].add(r.get("model") or "?")
        if r.get("tokens_per_s"):
            w["speeds"].append(r["tokens_per_s"])
    return per


def duration_text(seconds):
    if seconds is None or seconds < 0:
        return ""
    m = round(seconds / 60)
    return "under a minute" if m < 1 else f"{m} min" if m < 90 else f"{m / 60:.1f} h"


def lab_job_row(machine, j):
    """One long job (training, ranking...) from its own progress file: progress, speed, time left."""
    done, total = j.get("done"), j.get("total")
    pct = round(done / total * 100) if isinstance(done, (int, float)) and total else None
    state = j.get("state") or "?"
    started = parse(j.get("started")) if j.get("started") else None
    elapsed = (dt.datetime.now().astimezone() - started).total_seconds() if started else None
    rate = done / elapsed * 60 if elapsed and done else None
    left = (total - done) / done * elapsed if state == "running" and elapsed and done and total else None
    unit = j.get("unit") or ""
    nums = f"{done:,} of {total:,} {unit}" if pct is not None else (f"{done:,} {unit}" if done else "")
    bits = [x for x in (nums, f"{rate:.1f} {unit}/min" if rate else "", f"about {duration_text(left)} left" if left
                        else "", f"updated {duration_text(j.get('age_s'))} ago" if j.get("age_s", 0) > 120 else "")
            if x]
    badge = {"running": "running", "done": "ok", "failed": "failed", "stopped": "warning"}.get(state, "info")
    return (f'<tr><td><b>{esc(j.get("name") or j.get("id"))}</b><div class="muted small">{esc(machine)}'
            f'{" · " + esc(j.get("detail")) if j.get("detail") else ""}</div></td>'
            f'<td><span class="badge {badge}">{esc(state)}</span></td>'
            f'<td style="min-width:180px">{meter("lab", pct) if pct is not None else ""}'
            f'<div class="muted small">{esc(" · ".join(bits))}</div></td></tr>')


def running_now(tiles):
    jobs = [(name, j) for name, t in tiles.items() for j in t.get("lab_jobs") or []]
    jobs.sort(key=lambda x: (x[1].get("state") != "running", x[1].get("age_s", 0)))
    head = f'<h2>{icon("activity")}Running now <span class="muted">long jobs on the lab machines</span></h2>'
    if not jobs:
        return head + ('<p class="muted small">Nothing running. Long jobs (training, batch runs) show here '
                       'while their machine is on.</p>')
    return head + ('<div class="tablewrap"><table><tr><th>Job</th><th>State</th><th>Progress</th></tr>'
                   + "".join(lab_job_row(n, j) for n, j in jobs) + "</table></div>")


def models_page(config_path):
    con = db()
    cfg = json.loads(Path(config_path).read_text()) if Path(config_path).is_file() else {}
    tiles = {t["name"]: t for t in machines_summary(config_path)["machines"]}
    gpu = [m for m in cfg.get("machines") or [] if m.get("ai") or tiles.get(m["name"], {}).get("ai")]
    import dash_usage
    body = [page_head("Models", "Plan use, the GPU machines, their models, and the workers' tasks."), running_now(tiles),
            dash_usage.section(),
            f'<h2>{icon("cpu")}GPU machines <span class="muted">live · Ollama</span></h2>']
    body.append('<div class="grid machines">' + "".join(model_card(m, tiles.get(m["name"], {})) for m in gpu) + "</div>"
                if gpu else '<p class="muted">No GPU machine yet: add "ai": true to one in config.json.</p>')

    tasks = worker_tasks(con)
    per = worker_stats(tasks)
    body.append(f'<h2>{icon("bot")}Workers <span class="muted">tasks from the captain, last 30 days</span></h2>')
    if per:
        cards = []
        for n, w in sorted(per.items(), key=lambda kv: -kv[1]["n"]):
            rate = round(w["accepted"] / w["n"] * 100) if w["n"] else 0
            speed = round(sum(w["speeds"]) / len(w["speeds"]), 1) if w["speeds"] else "—"
            state = "ok" if rate >= 50 else "warning" if w["accepted"] else "info"
            cards.append(
                f'<div class="card wcard"><div class="head"><span class="avatar">{esc(n[:2].upper())}</span>'
                f'<div class="who"><b>{esc(n)}</b><div class="muted small">{esc(", ".join(sorted(w["models"])))}</div></div>'
                f'{badge(f"{rate}% accepted", state)}</div>'
                f'<div class="wnums"><div><b>{w["n"]}</b><span>tasks</span></div><div><b>{w["passed"]}</b><span>check passed</span></div>'
                f'<div><b>{w["failed"]}</b><span>failed</span></div><div><b>{speed}</b><span>tok/s</span></div></div>'
                f'<span class="meter"><i class="{"" if state == "ok" else "warmish"}" style="width:{rate}%"></i></span>'
                f'<div class="muted small">{w["accepted"]} of {w["n"]} accepted · {w["rejected"]} sent back · {w["out"]:,} tokens out</div></div>')
        body.append('<div class="grid workers">' + "".join(cards) + '</div>')
    else:
        body.append('<p class="muted">No tasks yet. Tasks show up here when a program records them with <code>agent.py log-task</code>.</p>')

    if tasks:
        rows = []
        for rid, started, status, r in tasks[:25]:
            v = r.get("verdict")
            verdict = badge("accepted", "ok") if v == "accepted" else badge("sent back", "warning") if v == "rejected" \
                else '<span class="muted small">not reviewed</span>'
            ds = r.get("diff_stat") or {}
            change = f'+{ds.get("added", 0)} −{ds.get("removed", 0)}' if ds else "—"
            note = f'<div class="muted small">{esc(r["verdict_note"])}</div>' if r.get("verdict_note") else ""
            rows.append(f'<tr><td class="small" title="{esc(clock_text(started))}"><a href="/run/{rid}">{esc(ago(started))}</a></td><td>{esc(r.get("worker"))}'
                        f'<div class="muted small">{esc(r.get("model"))}</div></td><td>{esc(r.get("title"))}{note}</td>'
                        f'<td>{badge(r.get("result") or "?", RESULT_STATE.get(r.get("result"), "info"))}</td>'
                        f'<td>{verdict}</td><td class="num small">{change}</td>'
                        f'<td class="num small">{r.get("tokens_in") or 0:,} / {r.get("tokens_out") or 0:,}'
                        f'<div class="muted">{esc(r.get("seconds"))} s</div></td></tr>')
        body.append(f'<h2>{icon("history")}Recent tasks</h2><div class="tablewrap"><table><tr><th>When</th>'
                    '<th>Worker</th><th>Task</th><th>Check</th><th>Review</th><th class="num">Change</th>'
                    '<th class="num">Tokens in / out</th></tr>' + "".join(rows) + "</table></div>")
    return page("Agent dashboard · models", "".join(body), "models")

def meter(key, value):
    """A small bar plus the number (CPU, memory, disk %); app.js keeps both live."""
    w = max(0, min(100, value)) if isinstance(value, (int, float)) else 0
    cls = "hot" if w >= 90 else "warmish" if w >= 75 else ""
    return (f'<span class="meter"><i data-bar="{key}" class="{cls}" style="width:{w}%"></i></span>'
            f'<span><span data-k="{key}">{esc(value if value is not None else "—")}</span>%</span>')


import beszel  # noqa: E402  (rates for the network chart; the module itself only reads when asked)


def area_chart(values, label, unit="%", fixed_max=None, cls=""):
    """A small filled line over the last 24 h (Beszel's history), with the label, latest and peak above it."""
    pts = [(i, v) for i, v in enumerate(values) if isinstance(v, (int, float))]
    if len(pts) < 2:
        return ""
    W, H, n = 120, 34, len(values)
    hi = fixed_max or max(max(v for _, v in pts) * 1.15, 1e-9)
    xy = [(i * W / max(n - 1, 1), H - 1 - min(v, hi) / hi * (H - 3)) for i, v in pts]
    line = " ".join(f"{x:.1f},{y:.1f}" for x, y in xy)
    area = f"{xy[0][0]:.1f},{H} {line} {xy[-1][0]:.1f},{H}"
    vals = [v for _, v in pts]
    fmt = (lambda v: f"{v:.0f}{unit}") if unit == "%" else (lambda v: beszel.human_rate(v))
    tip = f"{label}, last 24 h: now {fmt(vals[-1])}, peak {fmt(max(vals))}, low {fmt(min(vals))}"
    return (f'<div class="ac {cls}"><div class="ach"><span>{esc(label)}</span><span class="muted">peak {esc(fmt(max(vals)))}</span></div>'
            f'<svg viewBox="0 0 {W} {H}" preserveAspectRatio="none" role="img" aria-label="{esc(tip)}"><title>{esc(tip)}</title>'
            f'<polygon points="{area}" class="fill"/><polyline points="{line}" fill="none" class="ln" '
            f'vector-effect="non-scaling-stroke"/></svg></div>')


def beszel_block(b):
    """Last 24 h from Beszel under the meters: CPU and memory charts, network, and a link to Beszel's own page."""
    hist = (b or {}).get("hist") or []
    if len(hist) < 2:
        return ""
    charts = (area_chart([h["cpu"] for h in hist], "CPU", fixed_max=100, cls="cpu")
              + area_chart([h["mem"] for h in hist], "Memory", fixed_max=100, cls="mem")
              + area_chart([h["net"] for h in hist], "Network", unit="B/s", cls="net"))
    first = hist[0].get("t") or ""
    span = "last 24 h"
    try:
        hours = (time.time() - dt.datetime.fromisoformat(first.replace("Z", "+00:00")).timestamp()) / 3600
        span = "last 24 h" if hours > 20 else f"last {max(1, round(hours))} h"
    except ValueError:
        pass
    return (f'<div class="bz"><div class="bzh"><span class="muted small">{span}</span>'
            f'<a class="small" href="{esc(b["url"])}" target="_blank" rel="noreferrer">Graphs ↗</a></div>'
            f'<div class="acs">{charts}</div></div>')


def machine_spec(m, last, sub):
    """A machine's numbers table (CPU, memory, disks, heat, GPU, containers); sub = no real reading yet."""
    temp = last.get("temp_max_f")
    temp_cls = "hot" if temp and temp >= 167 else "warmish" if temp and temp >= 149 else ""
    k = lambda key, v=None, cls="": f'<span data-k="{key}"{f" class={cls}" if cls else ""}>{esc(dash(v if v is not None else last.get(key)))}</span>'
    rows = [   # label, used, of, usage
        ("CPU", f'load {k("load_1m")}', f'{esc(dash(last.get("cpus")))} cores', k("cpu_pct") + "%"),
        ("Memory", k("mem_used_gb") + " GB", k("mem_total_gb") + " GB", k("mem_used_pct") + "%"),
        *disk_rows(last),
        ("Hottest", k("temp_max_f", cls=temp_cls) + " °F", "", ""),
        ("Drives", k("drives"), "", ""),
    ]
    if not sub:   # a real reading: leave out what this machine doesn't report (no sensors on the VPS, no SMART)
        rows = [r for r in rows if not (r[0] == "Hottest" and temp is None or r[0] == "Drives" and not last.get("drives"))]
    if last.get("ai"):
        rows.append((f'GPU <span class="muted" data-k="ai_gpu">{esc(last.get("ai_gpu") or "")}</span>',
                     k("ai_vram_used") + " GB", k("ai_vram_total") + " GB", k("ai_gpu_use") + "%"))
        rows.append(("GPU heat", k("ai_gpu_temp_f") + " °F", "", ""))
    if not m.get("no_docker"):
        rows.append(("Containers", k("containers_running") + " running", k("containers_total"), ""))
    stats = ('<tr class="hd"><th></th><th>Used</th><th>Of</th><th>Usage</th></tr>'
             + "".join(f'<tr><th>{a}</th><td>{u}</td><td>{o}</td><td>{p}</td></tr>' for a, u, o, p in rows))
    return f'<table class="spec">{stats}</table>'


def machine_carousel(con, cfg, runs, notes=None):
    """One card per machine, with live meters and expandable details. The same cards make the list view (one row per
    machine, as before the carousel): only the stylesheet differs, so switching needs no reload."""
    collected = steps_of(con, runs, "collect")
    machines = cfg.get("machines") or [{"name": n} for n in sorted(collected)]
    bz = beszel.machines(cfg)   # 24 h history and network speed ({} when it isn't set up or can't be reached)
    cards = []
    for m in machines:
        name, readings, last = m["name"], {}, {}
        for old in m.get("old_names", []):
            readings.update(collected.get(old, {}))
        readings.update(collected.get(name, {}))
        for rid, _ in runs:
            ok, f, _ = readings.get(rid, (0, None, None))
            t = machine_tile(name, f) if ok and isinstance(f, dict) else None
            if t and t.get("up"):
                last = t
        meters = "".join(f'<span class="m"><span>{label}</span>{meter(k, last.get(k))}</span>'
                         for label, k in (("CPU", "cpu_pct"), ("Memory", "mem_used_pct"), ("Disk", "disk_used_pct")))
        b = bz.get(name) or {}
        if b.get("net_down") or b.get("net_up"):
            meters += (f'<span class="m net"><span>Network</span><span class="nt">↓ <span data-k="net_down">'
                       f'{esc(b.get("net_down") or "—")}</span> &nbsp;↑ <span data-k="net_up">{esc(b.get("net_up") or "—")}</span></span></span>')
        up_h = last.get("uptime_hours")
        uptime = (f" · up {up_h / 24:.0f} days" if up_h >= 48 else f" · up {up_h:.0f} h") if isinstance(up_h, (int, float)) else ""
        spec = (machine_spec(m, last, None) + ai_link(last)
                + ('<div class="small" style="margin-top:8px">' + badge("restart needed for updates", "warning") + "</div>"
                   if last.get("reboot_required") else "")
                if last else machine_spec(m, {"ai": m.get("ai")}, "off"))
        cards.append(f'<article class="card machine mcard" data-m="{esc(name)}">'
                     f'<div class="who"><div class="head">{icon("server")}<b>{esc(name)}</b><span class="badge" data-up>…</span></div>'
                     f'<div class="muted small" data-os>{esc((short_os(last.get("os")) + uptime) if last.get("os") else "no readings yet")}</div>'
                     f'{plan_block((notes or {}).get(name, []))}</div>'
                     f'<div class="meters small">{meters}</div>{beszel_block(b)}<div class="act">{update_block(m)}{power_block(m)}</div>'
                     f'<details class="mmore"><summary>Details</summary>{spec}</details></article>')
    # every machine at once (a grid; the list view is the same cards, one row each)
    return (f'<div class="carousel" data-carousel data-view="{choice("dash_machines")}">'
            '<div class="car-track">' + "".join(cards) + '</div></div>')


def machine_cards(con, cfg, runs, notes=None):
    collected = steps_of(con, runs, "collect")
    machines = cfg.get("machines") or [{"name": n} for n in sorted(collected)]
    cards = []
    for m in machines:
        name, readings = m["name"], {}
        for old in m.get("old_names", []):   # readings from before a machine was renamed
            readings.update(collected.get(old, {}))
        readings.update(collected.get(name, {}))
        series = []
        for rid, _ in runs:
            ok, f, _ = readings.get(rid, (0, None, None))
            t = machine_tile(name, f) if ok and isinstance(f, dict) else None
            series.append(t if t and t.get("up") else None)
        last = next((t for t in reversed(series) if t), None)
        if not last and not m.get("on_demand"):
            cards.append(f'<div class="card machine" data-m="{esc(name)}"><div class="head">{icon("server")}'
                         f'<b>{esc(name)}</b><span class="badge" data-up>…</span></div>'
                         f'<div class="muted small">no readings yet</div>{power_block(m)}</div>')
            continue
        # A machine that's only on when someone uses it is often off at the daily check: show the card anyway, empty,
        # so the live numbers (every minute while it's on) have somewhere to go.
        sub = None if last else "off at the daily checks · live numbers while it's on"
        last = last or {"ai": m.get("ai")}
        reboot = ('<div class="small rb" style="margin-top:8px">' + badge("restart needed for updates", "warning") + "</div>"
                  if last.get("reboot_required") else "")
        cards.append(f'<div class="card machine" data-m="{esc(name)}"><div class="head">{icon("server")}<b>{esc(name)}</b>'
                     f'<span class="badge{" up" if not sub else ""}" data-up>{"up" if not sub else "…"}</span></div>'
                     f'<div class="muted small" data-k="sub">{esc(sub or last.get("sub"))}</div>'
                     f'{plan_block((notes or {}).get(name, []))}'
                     f'{machine_spec(m, last, sub)}{ai_link(last)}{reboot}{power_block(m)}</div>')
    return '<div class="grid machines">' + "".join(cards) + "</div>"


def disk_rows(last):
    """One row per disk (boot partitions left out): used, size, %."""
    disks = last.get("disks") or []
    if not disks:
        return [("Disk", "—", "", "")]
    rows = []
    for d in disks:
        mt = esc(d["mount"])
        size = round(d["size_gb"]) if d.get("size_gb") else None
        rows.append((f'Disk {esc(d["label"])}', f'<span data-k="disk_used_gb:{mt}">{esc(dash(d.get("used_gb")))}</span> GB',
                     f'{esc(dash(size))} GB', f'<span data-k="disk_used_pct:{mt}">{esc(dash(d.get("used_pct")))}</span>%'))
    return rows


def service_table(con, cfg, runs):
    checks = steps_of(con, runs, "check")
    names = [u["name"] for u in cfg.get("urls", [])] or sorted(checks)
    machine_of = {u["name"]: u.get("machine") for u in cfg.get("urls", [])}
    rows = []
    for name in names:
        hist = checks.get(name, {})
        bars, good, seen = [], 0, 0
        for rid, started in runs:
            if rid not in hist:
                bars.append(f'<span title="{esc(when(started))}: not checked yet"></span>')
                continue
            ok, r, ms = hist[rid]
            r = r if isinstance(r, dict) else {}
            fine = ok and "error" not in r and r.get("status", 0) < 400
            seen, good = seen + 1, good + fine
            what = r.get("error") or f"answered {r.get('status')} in {ms_text(ms)}"
            bars.append(f'<span class="{"ok" if fine else "bad"}" title="{esc(when(started))}: {esc(what)}"></span>')
        last_rid = max(hist) if hist else None
        ok, r, ms = hist[last_rid] if last_rid else (0, {}, None)
        r = r if isinstance(r, dict) else {}
        if not last_rid:
            now_ = badge("not checked yet", "info")
        elif "error" in r or r.get("status", 0) >= 400:
            now_ = badge(f"down · {r.get('status') or 'no answer'}", "critical")
        else:
            now_ = badge(f"{r.get('status')} · {ms_text(ms)}", "ok")
        extra = []
        cd = r.get("cert_days_left")
        if isinstance(cd, int):
            extra.append(f'<span class="{"hot" if cd <= 7 else "warmish" if cd <= 21 else "muted"}">cert {cd} d</span>')
        if r.get("version"):
            behind = r.get("latest") and r["version"] != r["latest"]
            extra.append(f'<span class="{"warmish" if behind else "muted"}">v{esc(r["version"])}'
                         + (f' → {esc(r["latest"])}' if behind else " (latest)") + "</span>")
        uptime = f"{good / seen * 100:.0f}%" if seen else ""
        rows.append(f'<tr><td><a href="{esc(r.get("url") or "#")}" target="_blank" rel="noreferrer">{esc(name)}</a>'
                    f'<div class="muted small">{esc(machine_of.get(name) or r.get("machine") or "")}</div></td>'
                    f'<td><div class="bars">{"".join(bars)}</div></td><td class="num small">{uptime}</td>'
                    f'<td>{now_}</td><td class="small">{" · ".join(extra)}</td></tr>')
    return ('<div class="tablewrap"><table><tr><th>Service</th><th>Last ' + str(len(runs)) + ' daily checks</th>'
            '<th class="num">Up</th><th>Now</th><th></th></tr>' + "".join(rows) + "</table></div>")


def hole_rows(scan):
    """The holes worth a name, inside the fold of one app."""
    out = []
    for h in scan.get("top", []):
        kind = ("used in attacks", "critical") if h["exploited"] else ("attacks likely", "warning") if h["likely"] \
            else (h["severity"], "info")
        fix = f'fixed in {esc(h["fixed_in"])}' if h["fixed_in"] else "no fix yet"
        out.append(f'<li>{badge(*kind)} <a href="https://nvd.nist.gov/vuln/detail/{esc(h["id"])}" target="_blank" '
                   f'rel="noreferrer">{esc(h["id"])}</a> in {esc(h["package"])} {esc(h["version"])} '
                   f'<span class="muted">· {fix}</span></li>')
    return "".join(out)


def app_table(con, cfg, runs):
    """Every running app container: newer version out? known holes in its image? (app_security.py)"""
    apps = app_security.running_containers(con, len(runs) or 1)
    versions, scans = app_security.load("app-versions.json"), app_security.load("app-scans.json")
    rows = app_security.app_rows(apps, versions.get("releases") or {}, scans, cfg.get("app_sources"))
    if not rows:
        return '<div class="card muted">No containers in the last server check.</div>'
    body, scanned, urgent, behind = [], 0, 0, 0
    for r in rows:
        s = r["scan"]
        scanned += bool(s) and "error" not in s
        behind += r["version"] in ("behind", "major")
        new = f'{esc(r["newest"])} <span class="muted small">out {esc(r["newest_date"])}</span>'
        version = {"latest": '<span class="muted">newest</span>', "unknown": '<span class="muted">—</span>',
                   "floating": f'<span class="muted">tag moves; newest is</span> {new}',
                   "behind": f'<span class="warmish">→</span> {new}',
                   "major": f'<span class="warmish">→</span> {new} {badge("big update", "info")}'}[r["version"]]
        if not s:
            holes = '<span class="muted">not scanned</span>'
        elif "error" in s:
            holes = f'{badge("scan failed", "warning")} <span class="muted small">{esc(s["error"])}</span>'
        else:
            urgent += bool(s["exploited"] or s["likely"])
            first = (badge(f'{s["exploited"]} used in attacks', "critical") + " " if s["exploited"] else "") + \
                (badge(f'{s["likely"]} attacks likely', "warning") if s["likely"] else "")
            first = first or badge("nothing urgent", "ok")
            holes = (f'<details><summary>{first} <span class="muted small">{s["serious"]} serious, '
                     f'{s["serious_fixable"]} with a fix</span></summary><ul class="holes">{hole_rows(s)}</ul></details>')
        body.append(f'<tr><td>{esc(", ".join(r["names"]))}<div class="muted small">{esc(r["machine"])}</div></td>'
                    f'<td class="small" title="{esc(r["image"])}">{esc(r["tag"])}</td><td class="small">{version}</td>'
                    f'<td>{holes}</td></tr>')
    scan_at = max((s["at"] for m in scans.values() if isinstance(m, dict) for s in m.values()
                   if isinstance(s, dict) and s.get("at")), default=None)
    head = [badge(f"{urgent} need a look" if urgent != 1 else "1 needs a look", "critical" if urgent else "ok"),
            f"{behind} with a newer version", f"{scanned} of {len(rows)} images scanned"]
    if scan_at:
        head.append(f"scanned {esc(ago(scan_at))}")
    return (f'<p class="small muted">{" · ".join(head)}. A hole counts only if the app uses the part it is in; '
            'nothing is updated from here.</p>'
            '<div class="tablewrap"><table class="apps"><tr><th>App</th><th>Version</th><th>Newest</th>'
            '<th>Known holes</th></tr>' + "".join(body) + "</table></div>")


def next_weekly(spec, now):
    """'Sun 02:15' -> the next time that happens (local), or None."""
    try:
        day, hm = spec.split()
        wd = DAYS.index(day[:3].lower())
        h, m = (int(x) for x in hm.split(":"))
    except (ValueError, AttributeError):
        return None
    t = now.replace(hour=h, minute=m, second=0, microsecond=0) + dt.timedelta(days=(wd - now.weekday()) % 7)
    return t if t > now else t + dt.timedelta(days=7)


DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def until_text(t, now):
    h = (t - now).total_seconds() / 3600
    return f"in {h * 60:.0f} min" if h < 1 else f"in {h:.0f} h" if h < 36 else f"in {h / 24:.0f} days"


def backup_table(con, cfg, runs):
    collected = steps_of(con, runs[-1:], "collect")
    schedules = cfg.get("backup_schedules", {})
    now = dt.datetime.now()
    rows = []
    for m in cfg.get("machines", []):
        ok, f, _ = next(iter(collected.get(m["name"], {}).values()), (0, None, None))
        for b in backup_rows(m["name"], f if ok and isinstance(f, dict) else None):
            spec = schedules.get(b["name"])
            nxt = next_weekly(spec, now) if spec else None
            when_ = (f'{esc(spec)} <span class="muted small">· next {esc(nxt.strftime("%a %b %-d"))}, '
                     f'{esc(until_text(nxt, now))}</span>') if nxt else '<span class="muted">—</span>'
            rows.append(f'<tr data-b="{esc(b["machine"] + "|" + b["name"])}"><td>{esc(b["name"])}</td>'
                        f'<td class="muted">{esc(b["machine"])}</td><td>{when_}</td>'
                        f'<td><span class="badge {esc(b["state"])}" data-state>{esc(b["text"])}</span> '
                        f'<span class="muted small" data-k="ago">{esc(b["ago"])}</span></td></tr>')
    sched = esc(json.dumps(schedules))
    return (f'<div class="tablewrap"><table id="backups" data-schedules="{sched}"><tr><th>Backup</th><th>From</th>'
            '<th>Schedule</th><th>Last run</th></tr>' + "".join(rows) + "</table></div>")


def security_block(con):
    rid, probs = open_problems(con, "security-check")
    if rid is None:
        return '<div class="card muted">No security check yet.</div>'
    started = con.execute("SELECT started FROM runs WHERE id = ?", (rid,)).fetchone()[0]
    boxes = [("Unknown logins", "unknown"), ("SSH blocked, 24 h", "ssh"), ("Port scans, 24 h", "scans"),
             ("Failed logins, 24 h", "failed")]
    stats = "".join(f'<div class="card"><div class="muted small">{k}</div><div data-s="{s}">…</div></div>'
                    for k, s in boxes)
    state = (badge(f"{len(probs)} finding{'s' if len(probs) > 1 else ''}", probs[0][0]) if probs
             else badge("no unknown logins, firewall counting", "ok"))
    return (f'<div class="secstats">{stats}</div><p class="small muted">{state} · last check '
            f'<a href="/run/{rid}">{esc(ago(started))}</a> (every 15 min, on the relay)</p>')


HIDDEN = DATA / "hidden-problems.json"


HIDE_DAYS = 7


def hidden_problems():
    """{"<machine>|<what>": {"detail": ..., "until": unix time}}: problems hidden with the Hide button. One comes back
    after HIDE_DAYS, or as soon as its detail changes (e.g. more updates waiting, a different error)."""
    try:
        data = json.loads(HIDDEN.read_text())
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if isinstance(v, dict) and v.get("until", 0) > time.time()}


def problem_key(machine, what):
    return f"{machine or ''}|{what}"


def set_hidden(key, detail, hide):
    data = hidden_problems()
    if hide:
        data[key] = {"detail": detail, "until": int(time.time()) + HIDE_DAYS * 86400}
    else:
        data.pop(key, None)
    tmp = HIDDEN.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1))
    tmp.replace(HIDDEN)


def overall_status(con, jobs=None):
    """What the banner says: late or stuck jobs plus every job's open findings, worst first."""
    now = dt.datetime.now().astimezone()
    if jobs is None:
        jobs = [r[0] for r in con.execute("SELECT DISTINCT job FROM runs ORDER BY job")]
    problems = []
    for job in jobs:
        last = con.execute("SELECT MAX(started) FROM runs WHERE job = ?", (job,)).fetchone()[0]
        limit = LATE_HOURS.get(job)
        if limit and parse(last) < now - dt.timedelta(hours=limit):
            problems.append(("critical", None, f"{job} hasn't run since {ago(last)}", "is its timer running?", None, None))
    for rid, job, started in con.execute("SELECT id, job, started FROM runs WHERE status = 'running' "
                                         "AND job != 'worker-task'"):
        if run_state("running", started) == "stuck":
            problems.append(("critical", None, f"run {rid} ({job}) is stuck", f"started {ago(started)}", None, None))
    server_check = None
    for job in jobs:
        rid, probs = open_problems(con, job)
        if rid is not None:
            if job == "server-check":
                server_check = con.execute("SELECT started FROM runs WHERE id = ?", (rid,)).fetchone()[0]
                try:   # updated since the check: its "updates waiting" is out of date once a live read says so
                    since = parse(server_check).timestamp()
                    probs = [p for p in probs if not (p[1] and p[2].endswith(("security update(s) waiting",
                             "updates waiting")) and live_update_clear(p[1], since))]
                except (TypeError, ValueError, AttributeError):
                    pass
            problems += probs
    problems.sort(key=lambda p: SEVERITY_RANK.get(p[0], 3))
    hid = hidden_problems()
    is_hidden = lambda p: (h := hid.get(problem_key(p[1], p[2]))) is not None and h.get("detail") == p[3]
    hidden = [p for p in problems if is_hidden(p)]
    problems = [p for p in problems if not is_hidden(p)]
    crit = sum(p[0] == "critical" for p in problems)
    warn = sum(p[0] == "warning" for p in problems)
    state = "critical" if crit else "warning" if warn else "ok"
    title = "All good" if state == "ok" else " · ".join(
        x for x in [f"{crit} critical" if crit else "", f"{warn} warning{'s' if warn > 1 else ''}" if warn else ""] if x)
    return {"state": state, "title": title, "critical": crit, "warnings": warn, "problems": problems, "hidden": hidden,
            "server_check": server_check}


def status_summary(config_path):
    """The overview's verdict for the home dashboard: state, headline and up to 3 problems (stored results only)."""
    st = overall_status(db())
    t = parse(st["server_check"])
    return {"state": st["state"], "title": st["title"], "critical": st["critical"], "warnings": st["warnings"],
            "checked": t.astimezone().strftime("%a %-I:%M %p") if t else None, "checked_ago": ago(st["server_check"]),
            "problems": [{"severity": s, "machine": m, "what": w, "detail": d}
                         for s, m, w, d, _, _ in st["problems"] if s in ("critical", "warning")][:3]}


NOT_ON_CARD = {"can't check SSH logins"}   # setup to do, with a long how-to: the notes table, not the card


def planned_notes(con, names):
    """Info notes (planned states: off on demand, a drive off as planned) for machines on the page: they go on the
    machine's card instead of the notes table. machine -> [(what, detail)]"""
    out = {}
    for sev, machine, what, detail, *_ in overall_status(con)["problems"]:
        if sev == "info" and machine in names and what not in NOT_ON_CARD:
            out.setdefault(machine, []).append((what, detail))
    return out


def plan_block(notes):
    # "on demand" is left out: the card's badge says it (app.js) while the live numbers say the machine is off
    return "".join(f'<div class="plan">{icon("moon")}<span>{esc(w)}' + (f" · {esc(d)}" if d else "") + "</span></div>"
                   for w, d in notes if w != "on demand")


APPROVABLE = (*__import__("changes").WHAT_PREFIX_LIST, "tailnet device key or name changed")


def status_top(con, jobs, names=()):
    """The status banner (with Check again), open problems with Hide, and the hidden ones; on both pages. Info notes
    about machines in names are left out here: the machine cards show them (planned_notes)."""

    st = overall_status(con, jobs)
    state, title = st["state"], st["title"]
    problems = [p for p in st["problems"] if p[0] != "info" or p[1] not in names or p[2] in NOT_ON_CARD]
    crit, warn = st["critical"], st["warnings"]
    sc = st["server_check"]
    sub = (f"Daily server check {clock_text(sc)} ({ago(sc)})" if sc else "No server check yet") + \
          " · security check every 15 min"
    body = [f'<div class="banner {state}">{icon("circle-check" if state == "ok" else "triangle-alert")}'
            f'<div><b>{esc(title)}</b><span class="muted small">{esc(sub)}</span></div>'
            '<span class="btns all"><button data-check>Check again</button></span></div>']

    if problems:
        heading = "Open problems" if crit or warn else "Notes"
        body.append(f'<h2>{icon("triangle-alert" if crit or warn else "clock")}{heading}</h2><div class="tablewrap"><table>'
                    "<tr><th>Severity</th><th>Machine</th><th>What</th><th>Since</th><th></th></tr>")
        for sev, machine, what, detail, n, first in problems:
            since = (f"{esc(clock_text(first))} <span class='muted small'>({n} check{'s' if n > 1 else ''} in a row)</span>"
                     if first else "")
            hide = (f'<span class="btns">'
                    + (f'<button data-approve="{esc(machine)}" title="Approve what {esc(machine)} reports now; '
                       f'anything new after this shows again">That was me</button>' if what in APPROVABLE else "")
                    + f'<button data-hide="{esc(problem_key(machine, what))}" '
                    f'data-detail="{esc(json.dumps(detail))}">Hide</button></span>')
            body.append(f"<tr><td>{badge(sev)}</td><td>{esc(machine or '—')}</td><td>{esc(what)}"
                        + (f"<div class='muted small'>{esc(detail)}</div>" if detail else "")
                        + f"</td><td>{since}</td><td>{hide}</td></tr>")
        body.append("</table></div>")
    if st["hidden"]:
        hid = hidden_problems()
        rows = "".join(
            f"<tr><td>{badge(sev)}</td><td>{esc(machine or '—')}</td><td>{esc(what)}</td>"
            f"<td class='muted small'>until {esc(dt.datetime.fromtimestamp(hid[problem_key(machine, what)]['until']).strftime('%a %b %-d'))}</td>"
            f'<td><span class="btns"><button data-unhide="{esc(problem_key(machine, what))}">Unhide</button></span></td></tr>'
            for sev, machine, what, *_ in st["hidden"])
        body.append(f'<details class="hidden-list"><summary class="muted small">{len(st["hidden"])} hidden '
                    f'(back after {HIDE_DAYS} days, or sooner if it changes)</summary><div class="tablewrap">'
                    f"<table>{rows}</table></div></details>")

    return body


def start_page(config_path, active):
    con = db()
    cfg = json.loads(Path(config_path).read_text()) if Path(config_path).is_file() else {}
    jobs = [r[0] for r in con.execute("SELECT DISTINCT job FROM runs ORDER BY job")]
    if not jobs:
        return con, cfg, None, page("Agent dashboard", "<h1>No runs yet</h1><p class='muted'>Start one: "
                                    "<code>python3 coordinator/agent.py run server-check</code></p>", active)
    names = {m.get("name") for m in cfg.get("machines") or []}
    return con, cfg, status_top(con, jobs, names), None


def stat_tiles(con, cfg, runs):
    """Four Tabler stat tiles under the banner: problems, services up, machines, worker tasks."""
    st = overall_status(con)
    problem_count = st["critical"] + st["warnings"]
    checks = steps_of(con, runs, "check")
    names = [u["name"] for u in cfg.get("urls", [])] or sorted(checks)
    up = 0
    for name in names:
        hist = checks.get(name, {})
        if hist:
            ok, r, ms = hist[max(hist)]
            r = r if isinstance(r, dict) else {}
            up += bool(ok and "error" not in r and r.get("status", 0) < 400)
    machines = cfg.get("machines") or []
    n = sum(bool(m.get("on_demand")) for m in machines)
    tasks = worker_tasks(con)
    acc = sum(r.get("verdict") == "accepted" for _, _, _, r in tasks)
    tiles = [
        ("Problems", problem_count, st["title"], st["state"]),
        ("Services up", f"{up}/{len(names)}", "at the last daily check",
         "ok" if up == len(names) else "critical"),
        ("Machines", len(machines), f"{n} switched on when needed" if n else "always on", "info"),
        ("Worker tasks", len(tasks), f"{acc} accepted · last 30 days", "info"),
    ]
    return '<div class="stats-row">' + "".join(
        f'<div class="card stat {esc(state)}"><div class="stat-label">{esc(label)}</div>'
        f'<div class="stat-value">{esc(value)}</div><div class="muted small">{esc(sub)}</div></div>'
        for label, value, sub, state in tiles) + "</div>"


def summary_page(config_path):
    """The short page: is everything fine, and the buttons for what needs doing (updates, restarts, power)."""
    con, cfg, body, empty = start_page(config_path, "summary")
    if empty:
        return empty
    runs = recent_checks(con, 1)
    notes = planned_notes(con, {m.get("name") for m in cfg.get("machines") or []})
    body.insert(0, page_head("Summary", "Is everything fine, and what needs you."))
    from dash_board import pulse_strip   # here: dash_board builds on this module
    body.insert(2, stat_tiles(con, cfg, runs) + f'<a class="pulse" href="/board" data-pulse>{pulse_strip(config_path)}</a>')
    all_btns = ('<div class="btns all allrow" data-allbox><button data-all="update">Update all</button>'
                '<button data-all="restart">Restart all</button>'
                '<button data-all="restart-cancel" hidden>Cancel all restarts</button></div>'
                if any(m.get("updates") for m in cfg.get("machines", [])) else "")
    head, tail = edit_mode_parts()
    body.append(head + f'<h2 data-editanchor>{icon("server")}Machines <span class="muted">live</span>'
                + switch("dash_machines", "data-view-to", "How machines are shown",
                         [("list", "list", "List"), ("cards", "layout-grid", "Cards")]) + edit_button() + "</h2>")
    body.append(machine_carousel(con, cfg, runs, notes) + all_btns
                + f'<button type="button" class="addtile wide" data-kind="m">{icon("plus")}Add machine</button>' + tail)
    body.append('<p class="muted small more"><a href="/details">Trends, AI models, services, backups and security '
                '→ Details</a></p>')
    return page("Agent dashboard", "".join(body), "summary")


def details_page(config_path):
    """Everything: machine cards with trends and the AI models section, services, backups, security."""
    con, cfg, body, empty = start_page(config_path, "details")
    if empty:
        return empty
    runs = recent_checks(con)
    notes = planned_notes(con, {m.get("name") for m in cfg.get("machines") or []})
    sections = [   # id, menu label, heading, content; the menu on the left follows the page
        ("machines", "Machines", f'{icon("server")}Machines <span class="muted">live</span>', machine_cards(con, cfg, runs, notes)),
        ("services", "Services", f'{icon("globe")}Services <span class="muted">hover a bar for that check</span>',
         service_table(con, cfg, runs)),
        ("app-security", "App security", f'{icon("shield-check")}App security <span class="muted">click a row\'s holes '
         'for the list</span>', app_table(con, cfg, runs)),
        ("backups", "Backups", f'{icon("archive")}Backups', backup_table(con, cfg, runs)),
        ("security", "Security", f'{icon("shield-check")}Security <span class="muted">relay, live</span>', security_block(con)),
    ]
    menu = "".join(f'<a href="#{k}">{t}</a>' for k, t, _, _ in sections)
    secs = "".join(f'<section id="{k}"><h2>{h}</h2>{c}</section>' for k, _, h, c in sections)
    body.insert(0, page_head("Details", "Trends, services, apps, backups and security."))
    body.append(f'<div class="dwrap"><nav class="toc" aria-label="Sections">{menu}</nav><div>{secs}</div></div>')
    return page("Agent dashboard · details", "".join(body), "details")


ACTION_JOBS = ("power", "wake", "updates")   # button presses: folded into one line under the default view
QUIET_SECURITY = "(r.job = 'security-check' AND r.status = 'done' AND r.summary = 'all good')"


def history_page(query):
    con = db()
    job = query.get("job", [""])[0]
    try:
        n = max(1, int(query.get("page", ["1"])[0]))
    except ValueError:
        n = 1
    per = 50
    tabs = [("", "Checks and reports"), ("all", "Everything"), ("server-check", "Server checks"),
            ("security-check", "Security checks"), ("actions", "Actions")]
    if job not in {k for k, _ in tabs}:
        job = ""
    actions = ", ".join(f"'{j}'" for j in ACTION_JOBS)
    tab_html = "".join(f'<a href="/history{"?job=" + k if k else ""}" class="{"on" if k == job else ""}">{t}</a>'
                       for k, t in tabs)
    where, args = "", []
    if job == "all":   # quiet security checks (every 15 min, nothing found) only under their own tab
        where = f"WHERE NOT {QUIET_SECURITY}"
    elif job == "actions":
        where = f"WHERE r.job IN ({actions})"
    elif job:
        where, args = "WHERE r.job = ?", [job]
    else:
        where = f"WHERE NOT {QUIET_SECURITY} AND r.job NOT IN ({actions})"
    total = con.execute(f"SELECT COUNT(*) FROM runs r {where}", args).fetchone()[0]
    rows, rows_started = [], []
    for rid, job_, started, finished, status, summary, steps, failed in con.execute(f"""
            SELECT r.id, r.job, r.started, r.finished, r.status, r.summary, COUNT(s.id), COALESCE(SUM(s.ok = 0), 0)
            FROM runs r LEFT JOIN steps s ON s.run_id = r.id {where}
            GROUP BY r.id ORDER BY r.id DESC LIMIT ? OFFSET ?""", args + [per, (n - 1) * per]):
        rows_started.append(started)
        st = run_state(status, started)
        result = summary_badge(summary) if st == "done" else badge(st)
        rows.append(f"<tr><td><a href='/run/{rid}'>{rid}</a></td><td>{esc(job_)}</td>"
                    f"<td>{esc(clock_text(started))} <span class='muted small'>{esc(ago(started))}</span></td>"
                    f"<td class='num'>{esc(duration(started, finished))}</td><td>{result}</td>"
                    f"<td class='num'>{steps}</td><td class='num'>{failed or ''}</td></tr>")
    if not job and rows:   # the button presses in the same stretch of time, as one line
        newest = None if n == 1 else rows_started[0]
        oldest = rows_started[-1]
        cnt, kinds = con.execute(
            f"SELECT COUNT(*), GROUP_CONCAT(DISTINCT job) FROM runs WHERE job IN ({actions}) AND started >= ?"
            + (" AND started <= ?" if newest else ""), [oldest] + ([newest] if newest else [])).fetchone()
        if cnt:
            words = sorted({"updates": "update"}.get(k, k) for k in (kinds or "").split(",") if k)
            what = ", ".join(words[:-1]) + " and " + words[-1] if len(words) > 1 else "".join(words)
            rows.append(f'<tr class="folded"><td></td><td colspan="6">+ {cnt} {esc(what)} '
                        f'action{"s" if cnt != 1 else ""} in this stretch · <a href="/history?job=actions">show</a></td></tr>')
    q = f"job={job}&" if job else ""
    pager = "".join([f'<a href="/history?{q}page={n - 1}">← newer</a>' if n > 1 else "",
                     f'<span class="muted">page {n} of {max(1, -(-total // per))}</span>',
                     f'<a href="/history?{q}page={n + 1}">older →</a>' if n * per < total else ""])
    body = [page_head("History", "Every run, newest first."), f'<div class="card">{chart(con)}</div><h2>{icon("history")}Runs</h2>',
            f'<div class="tabs">{tab_html}</div><div class="tablewrap"><table class="runs"><tr><th>#</th><th>Job</th><th>Started</th>'
            '<th class="num">Took</th><th>Result</th><th class="num">Steps</th><th class="num">Failed</th></tr>',
            "".join(rows) or "<tr><td colspan='7' class='muted'>No runs.</td></tr>", "</table></div>",
            f'<div class="pager">{pager}</div>']
    if job in ("", "all"):
        body.append("<p class='muted small'>Security checks that found nothing (every 15 min) are only under "
                    "<a href='/history?job=security-check'>Security checks</a>.</p>")
    return page("History", "".join(body), "history")


def run_page(rid):
    con = db()
    r = con.execute("SELECT id, job, started, finished, status, summary, report_path FROM runs WHERE id = ?",
                    (rid,)).fetchone()
    if not r:
        return None
    _, job, started, finished, status, summary, report_path = r
    state = run_state(status, started)
    prev = con.execute("SELECT MAX(id) FROM runs WHERE id < ?", (rid,)).fetchone()[0]
    nxt = con.execute("SELECT MIN(id) FROM runs WHERE id > ?", (rid,)).fetchone()[0]
    nav = " · ".join(x for x in [f"<a href='/run/{prev}'>← run {prev}</a>" if prev else "",
                                 f"<a href='/run/{nxt}'>run {nxt} →</a>" if nxt else ""] if x)
    body = [f"<p class='muted'>{nav}</p><h1>Run {rid}: {esc(job)}</h1>",
            f"<p>{summary_badge(summary) if state == 'done' else badge(state)} "
            f"<span class='muted'>started {esc(when(started))} ({esc(ago(started))})"
            + (f", took {esc(duration(started, finished))}" if finished else "") + "</span></p>"]

    findings = con.execute("SELECT severity, machine, what, detail FROM findings WHERE run_id = ? ORDER BY "
                           "CASE severity WHEN 'critical' THEN 0 WHEN 'warning' THEN 1 ELSE 2 END, machine, what",
                           (rid,)).fetchall()
    body.append("<h2>Findings</h2>")
    if findings:
        body.append("<table><tr><th>Severity</th><th>Machine</th><th>What</th><th>Detail</th></tr>" + "".join(
            f"<tr><td>{badge(s)}</td><td>{esc(m or '—')}</td><td>{esc(w)}</td><td class='muted'>{esc(d)}</td></tr>"
            for s, m, w, d in findings) + "</table>")
    else:
        body.append(f'<div class="card">{badge("none", "ok")}</div>')

    body.append("<h2>Steps</h2><p class='muted'>Everything the job did, in order. Open a step to see what went in "
                "and what came out.</p><table><tr><th>#</th><th>Kind</th><th>Target</th><th></th>"
                "<th class='num'>Time</th><th class='num'>Tokens in/out</th></tr>")
    for seq, kind, target, st, ms, ok, inp, out, tin, tout in con.execute(
            "SELECT seq, kind, target, started, ms, ok, input, output, tokens_in, tokens_out FROM steps "
            "WHERE run_id = ? ORDER BY seq", (rid,)):
        tokens = f"{tin or 0:,} / {tout or 0:,}" if tin or tout else ""
        detail = ""
        if inp:
            detail += f"<details><summary>input</summary><pre>{esc(pretty(inp))}</pre></details>"
        if out:
            detail += f"<details><summary>output</summary><pre>{esc(pretty(out))}</pre></details>"
        body.append(f"<tr><td>{seq}</td><td>{esc(kind)}</td><td>{esc(target or '')}{detail}</td>"
                    f"<td>{badge('ok') if ok else badge('failed')}</td><td class='num'>{esc(ms_text(ms))}</td>"
                    f"<td class='num'>{esc(tokens)}</td></tr>")
    body.append("</table>")

    if report_path and Path(report_path).is_file():
        body.append(f"<h2>Report</h2><details open><summary class='muted'>{esc(Path(report_path).name)}</summary>"
                    f"<pre>{esc(Path(report_path).read_text())}</pre></details>")
    return page(f"Run {rid}", "".join(body))


def edit_mode_parts():
    """Edit mode on the Shortcuts and Summary tabs: the Settings tab's styles and script (dash_settings.py)."""
    from dash_settings import EDIT_TAIL, edit_head
    return edit_head(), EDIT_TAIL


def edit_button():
    return f'<button type="button" class="sbtn" data-editmode>{icon("pencil")}Edit</button>'


def shortcut_card(sc, tiles, i=0):
    """One app on the Shortcuts tab: its name, what it is, its address, and the machines it runs on (up or not)."""
    url = str(sc.get("url") or "")
    if not url.startswith(("https://", "http://")):
        return ""
    chips = []
    for name in sc.get("machines") or []:
        t = tiles.get(name)
        state = "up" if t and t.get("up") else "info" if t and t.get("off") else "down" if t else "info"
        word = "up" if state == "up" else "off" if t and t.get("off") else "down" if t else "not checked"
        chips.append(f'<span class="badge {state}" title="{esc(name)}: {word}">{icon("server")}{esc(name)}</span>')
    return (f'<a class="card scard" data-sc="{i}" draggable="false" href="{esc(url)}" target="_blank" rel="noopener noreferrer">'
            f'<div class="head">{icon("link")}<b>{esc(sc.get("name") or url)}</b>'
            + (f'<span class="badge info private" title="Shown only after signing in">{icon("lock")}sign-in only</span>'
               if sc.get("private") else "") + '</div>'
            + (f'<div class="muted small">{esc(sc["about"])}</div>' if sc.get("about") else "")
            + f'<div class="small url">{esc(url)}</div>'
            f'<div class="on"><span class="muted small">Runs on</span>{"".join(chips) or "<span class=muted>—</span>"}'
            f'</div></a>')


def shortcuts_page(config_path):
    cfg = json.loads(Path(config_path).read_text()) if Path(config_path).is_file() else {}
    shortcuts = cfg.get("shortcuts") or []
    tiles = {t["name"]: t for t in machines_summary(config_path)["machines"]} if shortcuts else {}
    cards = "".join(shortcut_card(sc, tiles, i) for i, sc in enumerate(shortcuts)
                    if isinstance(sc, dict) and (is_owner() or not sc.get("private")))
    add = f'<button type="button" class="addtile" data-kind="sc">{icon("plus")}Add shortcut</button>'
    head, tail = edit_mode_parts()
    body = (head + page_head("Shortcuts", "The lab's apps, and the machines they run on.", edit_button(), " data-editanchor")
            + (f'<div class="grid shortcuts">{cards}{add}</div>' if cards else
               '<p class="muted">No shortcuts yet: <a href="/settings/shortcuts">add one in Settings</a>.</p>') + tail)
    return page("Shortcuts", body, "shortcuts")
