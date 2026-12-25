"""The Disks tab: what fills each machine's drives and what can be cleaned up, without a model. The layout follows
Disk Usage (MIT, github.com/hudy9x/disk-usage), its four views per machine (Overview, Browse, Changes, Clean up),
in the Backups tab's frame: the machines on the left, the chosen one on the right.

Everything shown comes from data/disk.db (coordinator/disks.py: the machines' `disk scan` answers). Folder names
are shown only to the owner. The buttons (Scan now, Clean up, Put back, Delete now) POST /api/disk from this page
only; the machine checks every rule again before it touches anything.
"""
import datetime as dt
import json
import time
from urllib.parse import urlencode

import disks
from dash_base import badge, esc, icon, is_owner, page, page_head

VIEWS = [("overview", "Overview"), ("browse", "Browse"), ("changes", "Changes"), ("clean", "Clean up")]
GROUPS = [("safe", "Safe", "Made again with nothing lost. Deleted at once."),
          ("rebuildable", "Rebuildable", "Downloaded or built again, at the cost of time. Kept in the holding folder "
                                         "for {days} days first."),
          ("review", "Look first", "May hold something still wanted. Kept in the holding folder for {days} days first.")]


def size(n):
    if not isinstance(n, (int, float)):
        return "—"
    for unit, s in (("TB", 1e12), ("GB", 1e9), ("MB", 1e6), ("KB", 1e3)):
        if abs(n) >= s:
            v = n / s
            return f"{v:.1f} {unit}" if abs(v) < 100 else f"{v:.0f} {unit}"
    return f"{n:.0f} B"


def when(ts):
    if not ts:
        return "never"
    s = time.time() - ts
    if s < 90:
        return "just now"
    if s < 3600:
        return f"{s / 60:.0f} min ago"
    if s < 172800:
        return f"{s / 3600:.0f} h ago"
    return f"{s / 86400:.0f} days ago"


def date_text(ts):
    return dt.datetime.fromtimestamp(ts).strftime("%a %b %-d, %-I:%M %p") if ts else ""


def short(path, d):
    home = (d or {}).get("home") or ""
    return "~" + path[len(home):] if home and (path == home or path.startswith(home + "/")) else path


def link(m, v, **kw):
    return "/disks?" + urlencode({"m": m, "v": v, **{k: x for k, x in kw.items() if x}})


def bar(pct, cls=""):
    w = max(0, min(100, pct or 0))
    hot = "hot" if w >= 90 else "warmish" if w >= 75 else ""
    return f'<span class="meter {cls}"><i class="{hot}" style="width:{w:.1f}%"></i></span>'


def drive_pct(dr):
    return 100 * dr["used"] / dr["total"] if dr.get("total") else 0


def cleanable(d):
    if not (d or {}).get("can_clean", True):
        return 0   # scan only: nothing can be cleaned from here
    return sum(f["size"] for f in (d or {}).get("findings") or [] if f.get("ok"))


def side(con, machines, chosen, v):
    rows = []
    for m in machines:
        d, at, err, err_at = disks.latest(con, m["name"])
        fullest = max((d or {}).get("drives") or [], key=drive_pct, default=None)
        sub = (f"{size(cleanable(d))} to clean · {when(at)}" if d else "not scanned yet") if not err or \
            (at and err_at and at > err_at) else f"last scan failed {when(err_at)}"
        dot = "failed" if err and (not at or (err_at or 0) > at) else "ok" if d else "info"
        on = " on" if m["name"] == chosen else ""
        rows.append(f'<a class="bk-bl-item{on}" href="{esc(link(m["name"], v))}"><span class="bk-sdot {dot}"></span>'
                    f'<span class="bk-bl-name">{esc(m["name"])}<span class="muted small">{esc(sub)}</span></span>'
                    f'<span class="dk-sbar">{bar(drive_pct(fullest)) if fullest else ""}</span></a>')
    return '<nav class="bk-bl">' + "".join(rows) + "</nav>"


def tiles(d):
    drives = d.get("drives") or []
    used, total = sum(x["used"] for x in drives), sum(x["total"] for x in drives)
    held = sum(h.get("size") or 0 for h in d.get("held") or [])
    t = [("Used", size(used), f"of {size(total)}"), ("Free", size(total - used), f"{100 - 100 * used / total:.0f}% free"
                                                    if total else ""),
         ("Can be cleaned", size(cleanable(d)), f"{sum(1 for f in d['findings'] if f.get('ok'))} suggestions"),
         ("In the holding folder", size(held), f"emptied after {d.get('hold_days', 7)} days" if held else "empty")]
    return '<div class="bk-bts">' + "".join(f'<div class="card bk-bt"><div class="muted small">{a}</div>'
                                            f'<div class="bk-bt-v">{b}</div><div class="muted small">{c}</div></div>'
                                            for a, b, c in t) + "</div>"


def chart(points, h=120):
    """Used space over time as a small SVG line; points: [(time, used, total)]."""
    pts = [(t, u) for t, u, _ in points if u]
    if len(pts) < 2:
        return '<p class="muted small">The chart starts after the second scan.</p>'
    t0, t1 = pts[0][0], pts[-1][0]
    lo, hi = min(u for _, u in pts), max(u for _, u in pts)
    pad = max((hi - lo) * 0.15, 1e9)
    lo, hi = max(0, lo - pad), hi + pad
    x = lambda t: 8 + (t - t0) / ((t1 - t0) or 1) * 584
    y = lambda u: 8 + (1 - (u - lo) / (hi - lo)) * (h - 16)
    line = " ".join(f"{x(t):.1f},{y(u):.1f}" for t, u in pts)
    dots = "".join(f'<circle cx="{x(t):.1f}" cy="{y(u):.1f}" r="2.5"><title>{esc(date_text(t))}: {size(u)}</title>'
                   f"</circle>" for t, u in pts[-60:])
    return (f'<svg class="dk-chart" viewBox="0 0 600 {h}" preserveAspectRatio="none" role="img" '
            f'aria-label="Used space from {size(pts[0][1])} to {size(pts[-1][1])}">'
            f'<polyline points="8,{h - 8} {line} 592,{h - 8}" class="area"/><polyline points="{line}" class="ln"/>{dots}</svg>'
            f'<div class="dk-axis muted small"><span>{esc(date_text(t0))} · {size(pts[0][1])}</span>'
            f'<span>{esc(date_text(t1))} · {size(pts[-1][1])}</span></div>')


def rows_html(m, d, items, parent_size, finds, full=False):
    out = []
    for p, n in items:
        f = finds.get(p)
        tag = badge("can be cleaned", "ok") if f and f.get("ok") else badge(f["title"], "info") if f else ""
        out.append(f'<a class="dk-row" href="{esc(link(m, "browse", p=p))}"><span class="dk-name">{icon("archive")}'
                   f'{esc(short(p, d) if full else p.rsplit("/", 1)[-1])} {tag}</span>{bar(100 * n / parent_size if parent_size else 0, "dk-share")}'
                   f'<span class="dk-size">{size(n)}</span></a>')
    return "".join(out)


def overview(con, m, d):
    biggest = []
    for root in d.get("roots") or []:
        kids, _ = disks.children(d.get("tree") or [], root)
        biggest += [(p, n) for p, n in kids]
    biggest.sort(key=lambda r: -r[1])
    finds = {f["path"]: f for f in d.get("findings") or []}
    top = max((n for _, n in biggest[:1]), default=0)
    drives = "".join(f'<div class="dk-drive"><div><b>{esc(dr["mount"])}</b> <span class="muted small">'
                     f'{size(dr["used"])} of {size(dr["total"])} · {size(dr["free"])} free</span></div>'
                     f'{bar(drive_pct(dr))}</div>' for dr in d.get("drives") or [])
    folders = (rows_html(m, d, biggest[:12], top, finds, full=True) if is_owner() else
               '<p class="muted">Sign in to see the folders.</p>')
    return (tiles(d) + f'<div class="card"><div class="sub">Drives</div>{drives}</div>'
            f'<div class="card"><div class="sub">Used space, last 90 days</div>'
            f'{chart(disks.totals(con, m, time.time() - 90 * 86400))}</div>'
            f'<div class="card"><div class="sub">Biggest folders <a class="muted small" href="{esc(link(m, "browse"))}">'
            f"browse all →</a></div>{folders}</div>")


def browse(m, d, path):
    roots = d.get("roots") or []
    tree = d.get("tree") or []
    sizes = dict(map(tuple, tree))
    if path not in sizes:
        path = roots[0] if roots else ""
    root = max((r for r in roots if path == r or path.startswith(r + "/")), key=len, default=path)
    crumbs, acc = [f'<a href="{esc(link(m, "browse", p=root))}">{esc(short(root, d))}</a>'], root
    for part in path[len(root):].strip("/").split("/") if path != root else []:
        acc += "/" + part
        crumbs.append(f'<a href="{esc(link(m, "browse", p=acc))}">{esc(part)}</a>')
    kids, rest = disks.children(tree, path)
    finds = {f["path"]: f for f in d.get("findings") or []}
    f = finds.get(path)
    here = (f'<p class="small">{badge(f["title"], "ok" if f.get("ok") else "info")} {esc(f["why"])}. '
            f'<a href="{esc(link(m, "clean"))}#f-{esc(f["id"])}">In Clean up →</a></p>') if f else ""
    roots_seg = "".join(f'<a class="sbtn{" on" if r == root else ""}" href="{esc(link(m, "browse", p=r))}">'
                        f"{esc(short(r, d))}</a>" for r in roots) if len(roots) > 1 else ""
    body = rows_html(m, d, kids, sizes.get(path), finds)
    if rest >= 1e6:
        body += (f'<div class="dk-row rest"><span class="dk-name muted">Files here and smaller folders</span>'
                 f'{bar(100 * rest / sizes[path] if sizes.get(path) else 0, "dk-share")}<span class="dk-size">{size(rest)}'
                 f"</span></div>")
    return (f'<div class="card"><div class="dk-crumbs">{" / ".join(crumbs)}<span class="grow"></span>{roots_seg}'
            f'<b>{size(sizes.get(path))}</b></div>{here}<div class="dk-rows">{body or "<p class=muted>Nothing big inside.</p>"}'
            f'</div><p class="muted small">Below the first two levels a scan keeps only folders over 50 MB. Inside '
            f"protected folders (browser data, keys, private folders) only the total shows.</p></div>")


def changes(con, m, d, since):
    seg = "".join(f'<a class="sbtn{" on" if k == since else ""}" href="{esc(link(m, "changes", since=k))}">{t}</a>'
                  for k, t in (("prev", "Last scan"), ("24h", "24 hours"), ("7d", "7 days"), ("30d", "30 days")))
    new, old, _ = disks.baseline(con, m, since)
    head = f'<div class="dk-crumbs"><span>Compared with</span>{seg}</div>'
    if not new or not old:
        return f'<div class="card">{head}<p class="muted">Nothing to compare yet: changes show after a second scan' \
               f'{"" if since == "prev" else " that old"}.</p></div>'
    grew, shrank = disks.changes(new[1], old[1], d.get("roots") or [])
    pts = disks.totals(con, m, old[0] - 1)
    total = lambda at: next((u for t, u, _ in pts if abs(t - at) < 1), None)
    a, b = total(old[0]), total(new[0])
    diff = f'{"+" if (b or 0) >= (a or 0) else "−"}{size(abs((b or 0) - (a or 0)))}' if a and b else ""

    def lst(rows, sign):
        if not rows:
            return '<p class="muted small">None over 10 MB.</p>'
        top = max(abs(r[1]) for r in rows)
        return "".join(f'<a class="dk-row" href="{esc(link(m, "browse", p=p))}"><span class="dk-name">{esc(short(p, d))}'
                       f'<span class="muted small"> {size(o)} → {size(n)}</span></span>'
                       f'{bar(100 * abs(x) / top, "dk-share " + sign)}<span class="dk-size {sign}">'
                       f'{"+" if x > 0 else "−"}{size(abs(x))}</span></a>' for p, x, n, o in rows)

    names = is_owner()
    return (f'<div class="card">{head}<p>Used <b>{size(a)}</b> on {esc(date_text(old[0]))} → <b>{size(b)}</b> now '
            f'<b class="{"grew" if diff.startswith("+") else "shrank"}">{diff}</b></p>{chart(pts)}</div>'
            + (f'<div class="dk-two"><div class="card"><div class="sub">Grew most</div>{lst(grew, "grew")}</div>'
               f'<div class="card"><div class="sub">Shrank most</div>{lst(shrank, "shrank")}</div></div>'
               if names else '<div class="card"><p class="muted">Sign in to see which folders changed.</p></div>')
            + '<p class="muted small">Each line is the deepest folder behind a change, so a parent that only grew '
              "because of it isn't listed twice.</p>")


def clean(m, d):
    if not is_owner():
        return '<div class="card"><p class="muted">Sign in to see and clean up the suggestions.</p></div>'
    days = d.get("hold_days", 7)
    can = d.get("can_clean", True)
    finds = [f if can else {**f, "how": "show", "ok": False, "_off": True}
             for f in d.get("findings") or []]
    out = [] if can else ['<div class="card"><b>Scan only</b><p class="muted small">Clean-up is off on this machine, '
                          'so nothing here can be removed from the dashboard. It is switched on in the machine\'s '
                          'facts.json: "disk": {"clean": true}.</p></div>']
    for g, title, note in GROUPS:
        items = [f for f in finds if f["group"] == g and f.get("ok")]
        shown = [f for f in finds if f["group"] == g and (f["how"] == "show" or f.get("_off"))]
        if not items and not shown:
            continue
        rows = []
        for f in items:
            rows.append(f'<label class="dk-item" id="f-{esc(f["id"])}"><input type="checkbox" data-id="{esc(f["id"])}" '
                        f'data-size="{f["size"]}" data-how="{esc(f["how"])}" data-name="{esc(short(f["path"], d))}">'
                        f'<span class="dk-what"><b>{esc(f["title"])}</b><span class="dk-path">{esc(short(f["path"], d))}'
                        f'</span><span class="muted small">{esc(f["why"])}</span></span><span class="dk-size">'
                        f'{size(f["size"])}</span></label>')
        for f in shown:
            rows.append(f'<div class="dk-item show" id="f-{esc(f["id"])}"><span class="dk-lock">{icon("lock")}</span>'
                        f'<span class="dk-what"><b>{esc(f["title"])}</b><span class="dk-path">{esc(short(f["path"], d))}'
                        f'</span><span class="muted small">{esc(f["why"])}</span></span><span class="dk-size">'
                        f'{size(f["size"])}</span></div>')
        total = sum(f["size"] for f in items)
        pick = (f'<button type="button" class="sbtn ghost" data-pick="{g}">Select all</button>' if items else "")
        out.append(f'<section class="card dk-group" data-group="{g}"><div class="dk-ghead"><i class="dk-gdot {g}"></i>'
                   f'<div><b>{title}</b> <span class="muted small">{size(total)}</span><div class="muted small">'
                   f'{esc(note.format(days=days))}</div></div><span class="grow"></span>{pick}</div>{"".join(rows)}</section>')
    waiting = [f for f in finds if not f.get("ok") and f["how"] != "show" and not f.get("_off")]
    if waiting:
        out.append(f'<details class="card dk-wait"><summary><b>Kept for now</b> <span class="muted small">'
                   f'{len(waiting)} · {size(sum(f["size"] for f in waiting))} · the rules would allow them, but not yet'
                   f'</span></summary>' + "".join(
                       f'<div class="dk-item show"><span class="dk-lock">{icon("clock")}</span><span class="dk-what">'
                       f'<b>{esc(f["title"])}</b><span class="dk-path">{esc(short(f["path"], d))}</span>'
                       f'<span class="muted small">{esc(f["note"])}</span></span><span class="dk-size">{size(f["size"])}'
                       f"</span></div>" for f in waiting) + "</details>")
    held = d.get("held") or []
    if held:
        out.append('<section class="card dk-held"><div class="dk-ghead"><i class="dk-gdot held"></i><div><b>Holding '
                   f'folder</b> <span class="muted small">{size(sum(h.get("size") or 0 for h in held))}</span>'
                   '<div class="muted small">Moved out of the way, not deleted yet. Put back works until it is emptied.'
                   '</div></div><span class="grow"></span><button type="button" class="sbtn danger" data-empty="all">'
                   'Delete all now</button></div>' + "".join(
                       f'<div class="dk-item show"><span class="dk-lock">{icon("archive")}</span><span class="dk-what">'
                       f'<b>{esc(short(h.get("path") or "", d))}</b><span class="muted small">deleted '
                       f'{esc(date_text(h.get("until")))} unless put back</span></span><span class="dk-size">'
                       f'{size(h.get("size"))}</span><span class="dk-acts"><button type="button" class="sbtn" '
                       f'data-restore="{esc(h["id"])}">Put back</button><button type="button" class="sbtn danger" '
                       f'data-empty="{esc(h["id"])}">Delete now</button></span></div>' for h in held) + "</section>")
    prot = d.get("protected") or []
    if prot:
        out.append('<details class="card dk-wait"><summary><b>Never suggested</b> <span class="muted small">browser '
                   'data, keys and sign-ins, backups and protected folders</span></summary>' + "".join(
                       f'<div class="dk-item show"><span class="dk-lock">{icon("shield-check")}</span><span class="dk-what">'
                       f'<span class="dk-path">{esc(short(p, d))}</span></span><span class="dk-size">{size(n)}</span>'
                       "</div>" for p, n in prot) + "</details>")
    if not out:
        out.append('<div class="card"><p class="muted">Nothing to clean up here.</p></div>')
    bar_html = ('<div class="dk-go" hidden><span><b data-sel-n>0</b> selected · <b data-sel-size>0 B</b></span>'
                '<span class="grow"></span><button type="button" class="sbtn primary" data-clean>Clean up…</button></div>'
                '<div class="dk-confirm card" hidden><b>Clean up on ' + esc(m) + '?</b><div data-confirm-text></div>'
                '<div class="dk-cbtns"><button type="button" class="sbtn primary" data-confirm>Yes, clean up</button>'
                '<button type="button" class="sbtn" data-cancel>Cancel</button></div></div>')
    return "".join(out) + bar_html


def disks_page(config_path, query):
    cfg = json.loads(open(config_path).read())
    machines = cfg.get("machines") or []
    con = disks.connect()
    try:
        names = [m["name"] for m in machines]
        chosen = query.get("m") if query.get("m") in names else (names[0] if names else None)
        v = query.get("v") if query.get("v") in dict(VIEWS) else "overview"
        head = page_head("Disks", "What fills each machine's drives, what grew, and what can go. A scan runs after "
                                  "each daily check; nothing is deleted without your OK.")
        if not chosen:
            return page("Disks · agent dashboard", head + '<p class="muted">No machines yet.</p>', "disks")
        d, at, err, err_at = disks.latest(con, chosen)
        busy = disks.scanning(chosen)
        scan_btn = (f'<button type="button" class="sbtn" data-scan="{esc(chosen)}"{" disabled" if busy else ""}>'
                    f'{icon("refresh-cw")}{"Scanning…" if busy else "Scan now"}</button>' if is_owner() else "")
        sub = (f"Scanned {esc(when(at))} · took {esc(d.get('took_s'))} s" if d else "Not scanned yet")
        if err and (not at or (err_at or 0) > at):
            sub += f' · <span class="err">last try {esc(when(err_at))}: {esc(err)}</span>'
        tabs = "".join(f'<a href="{esc(link(chosen, k))}" aria-pressed="{"true" if k == v else "false"}">{t}'
                       + (f' <span class="muted">{sum(1 for f in d["findings"] if f.get("ok"))}</span>'
                          if k == "clean" and d else "") + "</a>" for k, t in VIEWS)
        if d:
            view = {"overview": lambda: overview(con, chosen, d), "browse": lambda: browse(chosen, d, query.get("p", "")),
                    "changes": lambda: changes(con, chosen, d, query.get("since") or "prev"),
                    "clean": lambda: clean(chosen, d)}[v]()
            errs = "".join(f'<p class="small err">{esc(e)}</p>' for e in d.get("errors") or [])
        else:
            view, errs = ('<div class="card"><p>No scan yet. Press <b>Scan now</b>, or wait for the next daily check. '
                          "A machine whose facts program is older says so here after the scan.</p></div>"), ""
        detail = (f'<div class="bk-bdetail" data-disk="{esc(chosen)}"><div><div class="bk-title">{icon("server")}'
                  f'{esc(chosen)}<span class="grow"></span>{scan_btn}</div><div class="muted small">{sub}</div></div>'
                  f'<div class="seg dk-tabs" role="group" aria-label="View">{tabs}</div>{errs}{view}</div>')
        body = (head + f'<style>{CSS}</style><div class="bk-bwrap">{side(con, machines, chosen, v)}{detail}</div>'
                '<div class="dk-toast" role="status" hidden></div><script src="/static/disks.js"></script>')
        return page("Disks · agent dashboard", body, "disks")
    finally:
        con.close()


def status(name):
    return {"running": disks.scanning(name)}


CSS = """
.dk-tabs { align-self:flex-start } .dk-tabs a { font-size:13px; font-weight:500; padding:6px 14px; color:var(--muted); text-decoration:none; border-left:1px solid var(--line) }
.dk-tabs a:first-child { border-left:0 } .dk-tabs a:hover { background:var(--soft); color:var(--fg) }
.dk-tabs a[aria-pressed=true] { background:color-mix(in srgb, var(--accent) 14%, transparent); color:var(--accent) }
.dk-sbar { width:54px } .dk-sbar .meter { width:54px }
.bk-title .sbtn { font-size:13px; display:inline-flex; gap:6px; align-items:center }
.sbtn { font:inherit; font-size:13px; font-weight:500; padding:6px 12px; border-radius:6px; border:1px solid var(--line);
  background:var(--card); color:var(--fg); cursor:pointer; text-decoration:none; display:inline-flex; gap:6px; align-items:center }
.sbtn:hover { border-color:var(--accent); color:var(--accent) } .sbtn:disabled { opacity:.45; cursor:default }
.sbtn.primary { background:var(--accent); border-color:var(--accent); color:#fff } .sbtn.primary:hover { filter:brightness(1.08); color:#fff }
.sbtn.danger { color:var(--crit); border-color:color-mix(in srgb, var(--crit) 45%, var(--line)) } .sbtn.danger.armed { background:var(--crit); color:#fff }
.sbtn.ghost { border-color:transparent; background:transparent; color:var(--accent) }
.sbtn.on { background:color-mix(in srgb, var(--accent) 14%, transparent); color:var(--accent); border-color:var(--accent) }
.dk-drive { display:grid; gap:6px; margin:8px 0 12px } .dk-drive .meter { width:100%; height:8px }
.dk-chart { width:100%; height:120px; display:block } .dk-chart .ln { fill:none; stroke:var(--accent); stroke-width:2; vector-effect:non-scaling-stroke }
.dk-chart .area { fill:color-mix(in srgb, var(--accent) 12%, transparent); stroke:none } .dk-chart circle { fill:var(--accent) }
.dk-axis { display:flex; justify-content:space-between; margin-top:4px }
.dk-rows { display:flex; flex-direction:column }
.dk-row { display:grid; grid-template-columns:minmax(0, 1fr) minmax(80px, 34%) 80px; gap:12px; align-items:center; padding:7px 4px;
  border-top:1px solid var(--line); color:inherit; text-decoration:none }
.dk-row:first-child { border-top:0 } a.dk-row:hover { background:var(--soft) } .dk-row.rest { cursor:default }
.dk-name { display:flex; gap:7px; align-items:center; min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap }
.dk-name .i { color:var(--muted); flex:none }
.dk-share { width:100%; height:7px } .dk-share.shrank i { background:var(--ok) } .dk-share.grew i { background:var(--warn-solid) }
.dk-size { text-align:right; font-variant-numeric:tabular-nums; white-space:nowrap } .dk-size.grew, b.grew { color:var(--warn) } .dk-size.shrank, b.shrank { color:var(--ok) }
.dk-crumbs { display:flex; gap:8px; align-items:center; flex-wrap:wrap; margin-bottom:8px } .dk-crumbs a { color:var(--accent); text-decoration:none }
.dk-two { display:grid; grid-template-columns:1fr 1fr; gap:14px } .dk-two .dk-row { grid-template-columns:minmax(0, 1fr) 56px 76px }
.dk-ghead { display:flex; gap:10px; align-items:flex-start; margin-bottom:6px }
.dk-gdot { width:10px; height:10px; border-radius:50%; margin-top:5px; flex:none; background:var(--ok) }
.dk-gdot.rebuildable { background:var(--accent) } .dk-gdot.review { background:var(--warn-solid) } .dk-gdot.held { background:var(--muted) }
.dk-item { display:grid; grid-template-columns:22px minmax(0, 1fr) auto; gap:10px; align-items:center; padding:9px 4px;
  border-top:1px solid var(--line); cursor:pointer }
.dk-item.show { cursor:default } .dk-held .dk-item { grid-template-columns:22px minmax(0, 1fr) auto auto }
.dk-item:hover { background:var(--soft) } .dk-item input { width:16px; height:16px; accent-color:var(--accent) }
.dk-lock .i { color:var(--muted); width:16px; height:16px }
.dk-what { display:flex; flex-direction:column; min-width:0; gap:1px }
.dk-path { font-family:ui-monospace, monospace; font-size:12.5px; overflow-wrap:anywhere }
.dk-acts { display:flex; gap:6px }
.dk-wait summary { cursor:pointer } .dk-wait[open] summary { margin-bottom:6px }
.dk-go { position:sticky; bottom:12px; display:flex; gap:12px; align-items:center; padding:10px 14px; border-radius:var(--radius);
  background:var(--card); border:1px solid var(--accent); box-shadow:0 6px 24px rgba(0,0,0,.18); z-index:5 }
.dk-confirm { position:sticky; bottom:12px; z-index:6; border-color:var(--accent); box-shadow:0 6px 24px rgba(0,0,0,.18) }
.dk-confirm ul { margin:8px 0; padding-left:20px; max-height:220px; overflow:auto } .dk-cbtns { display:flex; gap:8px; margin-top:8px }
.dk-toast { position:fixed; right:18px; bottom:18px; max-width:420px; padding:12px 16px; border-radius:8px; background:var(--fg);
  color:var(--bg); box-shadow:0 6px 24px rgba(0,0,0,.25); z-index:20 }
.err { color:var(--crit) } .grow { flex:1 } .dk-go[hidden], .dk-confirm[hidden], .dk-toast[hidden] { display:none }
@media (max-width:1000px) { .dk-two { grid-template-columns:1fr } .dk-row { grid-template-columns:minmax(0, 1fr) 70px } .dk-row .dk-share { display:none } }
"""

JS = r"""(function () {
  var box = document.querySelector("[data-disk]");
  if (!box) return;
  var machine = box.dataset.disk, toast = document.querySelector(".dk-toast");
  function human(n) {
    var u = [["TB", 1e12], ["GB", 1e9], ["MB", 1e6], ["KB", 1e3]];
    for (var i = 0; i < u.length; i++) if (n >= u[i][1]) return (n / u[i][1]).toFixed(1) + " " + u[i][0];
    return n + " B";
  }
  function say(text) {
    toast.textContent = text; toast.hidden = false;
    clearTimeout(say.t); say.t = setTimeout(function () { toast.hidden = true; }, 6000);
  }
  function post(body) {
    body.machine = machine;
    return fetch("/api/disk", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })
      .then(function (r) { return r.json().catch(function () { return { error: "no answer (" + r.status + ")" }; }); });
  }
  function done(d, again) {
    if (d.error) { say(d.error); return; }
    var bad = (d.results || []).filter(function (r) { return !r.ok; });
    say(d.summary + (bad.length ? " · not done: " + bad.map(function (r) { return (r.path || r.id) + " (" + r.error + ")"; }).join("; ") : ""));
    setTimeout(function () { location.reload(); }, again ? 2500 : 1800);
  }
  var scan = box.querySelector("[data-scan]");
  function watch() {
    fetch("/api/disk/status?m=" + encodeURIComponent(machine), { cache: "no-store" }).then(function (r) { return r.json(); })
      .then(function (d) { if (d.running) setTimeout(watch, 4000); else location.reload(); });
  }
  if (scan) {
    if (scan.disabled) setTimeout(watch, 4000);
    scan.addEventListener("click", function () {
      scan.disabled = true; scan.lastChild.textContent = "Scanning…";
      post({ action: "scan" }).then(function (d) { if (d.error) { say(d.error); scan.disabled = false; } else setTimeout(watch, 4000); });
    });
  }
  var go = document.querySelector(".dk-go"), confirmBox = document.querySelector(".dk-confirm");
  function picked() { return Array.prototype.slice.call(document.querySelectorAll(".dk-item input:checked")); }
  function sums() {
    var p = picked(), total = p.reduce(function (s, c) { return s + Number(c.dataset.size); }, 0);
    if (!go) return;
    go.hidden = !p.length; go.querySelector("[data-sel-n]").textContent = p.length;
    go.querySelector("[data-sel-size]").textContent = human(total);
    if (!p.length) confirmBox.hidden = true;
  }
  document.addEventListener("change", function (e) { if (e.target.matches(".dk-item input")) sums(); });
  document.querySelectorAll("[data-pick]").forEach(function (b) {
    b.addEventListener("click", function () {
      var boxes = b.closest(".dk-group").querySelectorAll("input[type=checkbox]");
      var all = Array.prototype.every.call(boxes, function (c) { return c.checked; });
      boxes.forEach(function (c) { c.checked = !all; });
      b.textContent = all ? "Select all" : "Select none"; sums();
    });
  });
  function list(items) {
    var ul = document.createElement("ul");
    items.forEach(function (c) { var li = document.createElement("li"); li.textContent = c.dataset.name + " · " + human(Number(c.dataset.size)); ul.appendChild(li); });
    return ul;
  }
  if (go) go.querySelector("[data-clean]").addEventListener("click", function () {
    var p = picked(), now = p.filter(function (c) { return c.dataset.how === "delete"; }), hold = p.filter(function (c) { return c.dataset.how !== "delete"; });
    var t = confirmBox.querySelector("[data-confirm-text]"); t.textContent = "";
    function part(label, items) {
      if (!items.length) return;
      var h = document.createElement("div"); h.className = "small";
      h.textContent = label + " (" + human(items.reduce(function (s, c) { return s + Number(c.dataset.size); }, 0)) + "):";
      t.appendChild(h); t.appendChild(list(items));
    }
    part("Deleted now", now);
    part("Moved to the holding folder, deleted after the holding days unless you put them back", hold);
    confirmBox.hidden = false; go.hidden = true;
  });
  if (confirmBox) {
    confirmBox.querySelector("[data-cancel]").addEventListener("click", function () { confirmBox.hidden = true; sums(); });
    confirmBox.querySelector("[data-confirm]").addEventListener("click", function (e) {
      e.target.disabled = true; e.target.textContent = "Cleaning up…";
      post({ action: "clean", ids: picked().map(function (c) { return c.dataset.id; }) }).then(done);
    });
  }
  document.querySelectorAll("[data-restore]").forEach(function (b) {
    b.addEventListener("click", function () { b.disabled = true; post({ action: "restore", ids: [b.dataset.restore] }).then(done); });
  });
  document.querySelectorAll("[data-empty]").forEach(function (b) {
    b.addEventListener("click", function () {
      if (!b.classList.contains("armed")) { b.classList.add("armed"); b.textContent = "Sure? Delete"; return; }
      b.disabled = true; post({ action: "empty", ids: [b.dataset.empty] }).then(done);
    });
  });
})();
"""
