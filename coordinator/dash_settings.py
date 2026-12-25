"""The Settings tab: a menu of pages (like Uptime Kuma's), each a short list or form, with Add and Edit in a side
panel. /static/settings.js also runs on the Shortcuts and Summary tabs: their Edit button turns on edit mode, where
clicking a card opens the same panel. Changes go to POST /api/settings (settings.py checks and saves them); the
panel reads GET /api/settings/data. Imports only dash_base, like the other pages."""
from pathlib import Path

from dash_base import esc, icon, is_owner, page
from dash_tour import TOUR_LINK, TOUR_TAIL, tour_head
import settings as st

MENU = [("Dashboard", [("shortcuts", "Shortcuts"), ("machines", "Machines"), ("look", "Look")]),
        ("Checks", [("limits", "Limits"), ("alerts", "Phone alerts"), ("backups", "Backups")]),
        ("Other tabs", [("board", "Board"), ("room", "Room and reports")])]
SUBS = {k for _, items in MENU for k, _ in items}
def can_invite(cfg):
    listen = (cfg.get("dashboard") or {}).get("listen", "")
    return bool(listen) and not listen.startswith("127.") and listen not in ("0.0.0.0", "localhost")


def head(title, lead, action=""):
    return (f'<div class="ph"><h1>{esc(title)}</h1><span class="grow"></span>{action}</div>'
            f'<p class="lead">{lead}</p>')


def badges(names):
    return " ".join(f'<span class="badge">{icon("server")}{esc(n)}</span>' for n in names) or '<span class="sub">—</span>'


def page_shortcuts(cfg):
    scs = [s for s in cfg.get("shortcuts") or [] if isinstance(s, dict) and (is_owner() or not s.get("private"))]
    add = f'<button class="sbtn primary" data-add-sc>{icon("plus")}Add shortcut</button>'
    if not scs:
        return head("Shortcuts", "The apps on the Shortcuts tab, and the machines they run on.") + (
            f'<div class="empty"><b>No shortcuts yet</b>Add the apps you open often, and the machines they run on.'
            f'<div style="margin-top:14px">{add}</div></div>')
    rows = "".join(
        f'<tr draggable="true" data-row="{i}"><td class="grip" title="Drag to reorder">{icon("grip-vertical")}</td>'
        f'<td><b>{esc(s.get("name", ""))}</b>' + (" <span class='sub'>(sign-in only)</span>" if s.get("private") else "")
        + f'<div class="sub">{esc(s.get("about", ""))}</div></td>'
        f'<td class="sub url">{esc(s.get("url", ""))}</td><td>{badges(s.get("machines") or [])}</td>'
        f'<td class="act"><button class="sbtn" data-edit-sc="{i}">Edit</button></td></tr>' for i, s in enumerate(scs))
    return (head("Shortcuts", "Shown on the Shortcuts tab in this order. Drag the handle to reorder.", add)
            + '<table class="slist" data-reorder><thead><tr><th></th><th>Name</th><th>Address</th><th>Runs on</th><th></th>'
            f'</tr></thead><tbody>{rows}</tbody></table>')


def page_machines(cfg):
    data = st.panel_data(cfg)
    rows = []
    for m in data["machines"]:
        opts = [st.FLAG_TEXT[k][0] for k in st.FLAGS if m[k]] + m["fixed"]
        rows.append(f'<tr><td><b>{esc(m["name"])}</b><div class="sub">{esc(m["how"])}</div></td>'
                    f'<td>{" ".join(f"<span class=badge>{esc(o)}</span>" for o in opts) or "<span class=sub>—</span>"}</td>'
                    f'<td class="act"><button class="sbtn" data-edit-m="{esc(m["name"])}">Edit</button></td></tr>')
    add = (f'<button class="sbtn primary" data-add-m>{icon("plus")}Add machine</button>' if can_invite(cfg) else
           f'<button class="sbtn" disabled title="The dashboard listens on 127.0.0.1 only: set dashboard.listen to its '
           f'Tailscale address first">{icon("plus")}Add machine</button>')
    return (head("Machines", "What the daily check watches. A new machine's power setup (On demand, Power on, Sleep) is "
                 "chosen in Add machine; after that, power, wake and how a machine is reached stay in config.json.", add)
            + '<table class="slist"><thead><tr><th>Machine</th><th>Options</th><th></th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table>')


def chip_set(items, on):
    return '<div class="chips">' + "".join(
        f'<button type="button" class="chip" data-v="{esc(k)}" aria-pressed="{"true" if k in on else "false"}">{esc(t)}</button>'
        for k, t in items) + "</div>"


def switch_input(name, on, label):
    return (f'<label class="switch"><input type="checkbox" name="{esc(name)}"{" checked" if on else ""} '
            f'aria-label="{esc(label)}"><span></span></label>')


TAB_NAMES = {"board": "Board", "details": "Details", "disks": "Disks", "models": "Models", "room": "Room", "history": "History",
             "shortcuts": "Shortcuts"}


def form_rows(rows):
    return "".join(f'<div class="frow"><div class="lbl"><b>{b}</b><span>{s}</span></div><div>{c}</div></div>'
                   for b, s, c in rows)


def page_look(cfg):
    def sel(name, opts):
        return (f'<select data-cookie="{name}" aria-label="{name}">'
                + "".join(f'<option value="{v}">{t}</option>' for v, t in opts) + "</select>")
    d = cfg.get("dashboard") or {}
    return (head("Look", "The first two are for this browser only, and save as soon as you choose.")
            + '<div class="fcard">' + form_rows([
                ("Tabs", "Where the list of tabs sits",
                 sel("dash_nav", [("left", "On the left"), ("top", "On top"), ("right", "On the right")])),
                ("Machines on Summary", "Cards, or a compact list",
                 sel("dash_machines", [("cards", "Cards"), ("list", "List")]))])
            + "</div><h3 class=\"fhead\">For everyone</h3>"
            + '<div class="fcard" data-form="look">' + form_rows([
                ("Dashboard name", "Shown at the top of every page",
                 f'<input name="name" maxlength="40" value="{esc(d.get("name") or "Agent dashboard")}" aria-label="Dashboard name">'),
                ("Tabs to show", "Summary and Settings always show. A hidden tab still opens from its address.",
                 chip_set([(k, TAB_NAMES[k]) for k in st.HIDEABLE_TABS],
                          [k for k in st.HIDEABLE_TABS if k not in (d.get("hide_tabs") or [])]))])
            + "</div>" + SAVEBAR)


def limit_defaults():
    import agent   # the defaults live with the rules that use them
    return agent.DEFAULT_LIMITS


def page_limits(cfg):
    defaults, mine = limit_defaults(), cfg.get("limits") or {}
    rows = [(esc(label), f"default {defaults[k]}" + (" · changed" if k in mine and mine[k] != defaults[k] else ""),
             f'<input type="number" name="{k}" min="{lo}" max="{hi}" value="{esc(mine.get(k, defaults[k]))}" class="num" '
             f'aria-label="{esc(label)}">') for k, label, lo, hi in st.LIMITS]
    return (head("Limits", "When the daily check calls something a warning or critical. Only critical problems "
                 "send a phone alert.")
            + f'<div class="fcard" data-form="limits">{form_rows(rows)}</div>'
            + '<p class="sub">The check itself runs every morning (agent-server-check.timer).</p>' + SAVEBAR)


def page_alerts(cfg):
    a = cfg.get("alerts") or {}
    tg = a.get("telegram") or {}
    connected = bool(tg.get("bot_token") and tg.get("chat_id"))
    status = '<span class="badge up">Connected</span>' if connected else '<span class="badge">Not set up</span>'
    rows = [("Telegram", "New critical problems, and when they clear",
             f'{status}<button class="sbtn" data-test-alert{"" if connected else " disabled"}>Send a test</button>'
             '<span class="msg"></span>'),
            ("Set up or change", "It needs the bot token, so it is done in a terminal on this machine",
             '<code>python3 coordinator/agent.py setup-telegram</code>'),
            ("Links in alerts", "Where an alert's link goes", f'<span class="sub">{esc(a.get("dashboard_url") or "—")}</span>')]
    quiet = a.get("quiet") or {}
    opts = [("Also alert on warnings", "Off: only critical problems (a full disk, a machine down, a backup failing)",
             switch_input("warnings", a.get("warnings"), "Also alert on warnings")),
            ("Quiet hours", "Alerts wait, then arrive together when quiet hours end. Leave both empty for none.",
             f'<input type="time" name="quiet_from" value="{esc(quiet.get("from", ""))}" class="num" aria-label="Quiet from">'
             f'<span class="sub">to</span><input type="time" name="quiet_to" value="{esc(quiet.get("to", ""))}" '
             'class="num" aria-label="Quiet until">')]
    return (head("Phone alerts", "New problems and fixes. Ongoing problems don't alert again.")
            + f'<div class="fcard">{form_rows(rows)}</div>'
            + f'<div class="fcard" data-form="alerts">{form_rows(opts)}</div>' + SAVEBAR)


def backup_row(name="", when=""):
    return (f'<div class="brow" data-brow><input name="bname" maxlength="80" value="{esc(name)}" placeholder="Backup name, '
            f'as on Details" aria-label="Backup name"><input name="bwhen" maxlength="20" value="{esc(when)}" '
            f'placeholder="Sun 02:15" aria-label="Day and time"><button type="button" class="sbtn ghost" data-brow-del '
            f'aria-label="Remove">✕</button></div>')


def page_backups(cfg):
    rows = "".join(backup_row(n, w) for n, w in (cfg.get("backup_schedules") or {}).items())
    return (head("Backups", "When each weekly backup runs, for the \"next run\" line on Details. The name must match "
                 "the backup's name there.")
            + f'<div class="fcard" data-form="backups"><div class="brow head"><span>Backup</span><span>Day and time</span>'
            f'<span></span></div><div data-brows>{rows}</div>'
            f'<button type="button" class="sbtn" data-brow-add style="margin:6px 0 12px">{icon("plus")}Add a schedule</button>'
            f'<template id="brow">{backup_row()}</template></div>' + SAVEBAR)


BOARD_NAMES = {"waiting": "Waiting on you", "running": "Running", "review": "Waiting for review", "done": "Done"}


def page_board(cfg):
    b = cfg.get("board") or {}
    rows = [("Columns", "At least one", chip_set([(k, BOARD_NAMES[k]) for k in st.BOARD_COLUMNS],
                                                  b.get("columns") or st.BOARD_COLUMNS)),
            ("Finished work stays", f"Hours in the Done column (default {st.BOARD_DONE_HOURS})",
             f'<input type="number" name="done_hours" min="1" max="720" class="num" '
             f'value="{esc(b.get("done_hours", st.BOARD_DONE_HOURS))}" aria-label="Hours finished work stays">')]
    return (head("Board", "What the Board tab shows.")
            + f'<div class="fcard" data-form="board">{form_rows(rows)}</div>' + SAVEBAR)


def page_room(cfg):
    room = cfg.get("room") if isinstance(cfg.get("room"), dict) else {}
    off = cfg.get("reports") or {}
    rows = [(f"@{esc(n)}", "Model that answers", f'<input name="{esc(n)}" data-model maxlength="80" '
             f'value="{esc(r.get("model", ""))}" aria-label="Model for {esc(n)}">') for n, r in room.items() if isinstance(r, dict)]
    rows += [(esc(t), "Weekly report posted in the Room (it still runs, and Details still shows it)",
              switch_input(k, off.get(k) is not False, t)) for k, t in st.REPORTS.items()]
    return (head("Room and reports", "Which model answers @mentions of each machine, and the weekly reports.")
            + f'<div class="fcard" data-form="room">{form_rows(rows)}</div>' + SAVEBAR)


SAVEBAR = ('<div class="savebar" data-savebar><span class="grow">Unsaved changes on this page</span><span class="msg"></span>'
           '<button type="button" class="sbtn" data-undo>Undo</button>'
           '<button type="button" class="sbtn primary" data-savepage>Save</button></div>')
PAGES = {"shortcuts": page_shortcuts, "machines": page_machines, "look": page_look, "limits": page_limits,
         "alerts": page_alerts, "backups": page_backups, "board": page_board, "room": page_room}


def settings_page(config_path, sub="shortcuts"):
    if not Path(config_path).is_file():
        return page("Settings", "<p>No config.json yet: run install.sh.</p>", "settings")
    cfg, v = st.load(config_path)
    sub = sub if sub in SUBS else "shortcuts"
    counts = {"shortcuts": len(cfg.get("shortcuts") or []), "machines": len(cfg.get("machines") or [])}
    menu = "".join(f'<div class="grp">{esc(g)}</div>' + "".join(
        f'<a href="/settings/{k}" class="{"on" if k == sub else ""}">{esc(t)}'
        + (f'<span class="n">{counts[k]}</span>' if k in counts else "") + "</a>" for k, t in items) for g, items in MENU)
    menu += f'<div class="grp">Help</div>{TOUR_LINK}'
    body = (edit_head() + f'<div class="settings" id="settings" data-version="{esc(v)}" data-sub="{sub}">'
            f'<nav class="smenu" aria-label="Settings">{menu}</nav><section>{PAGES[sub](cfg)}</section></div>' + EDIT_TAIL
            + tour_head() + TOUR_TAIL)
    return page("Settings", body, "settings")


def edit_head():
    """Inline, like every page's CSS: the pages' Content-Security-Policy allows inline styles only."""
    return f"<style>{SETTINGS_CSS}</style>"


EDIT_TAIL = '<script src="/static/settings.js" defer></script>'   # also on the Shortcuts and Summary tabs


SETTINGS_CSS = """
:root { --abg: color-mix(in srgb, var(--accent) 13%, transparent) }
.settings { display:grid; grid-template-columns:190px minmax(0, 1fr); gap:28px; align-items:start }
.smenu { position:sticky; top:16px; display:flex; flex-direction:column; gap:2px }
.smenu .grp { font-size:11px; text-transform:uppercase; letter-spacing:.06em; color:var(--muted); padding:12px 10px 4px }
.smenu a { padding:6px 10px; border-radius:6px; text-decoration:none; color:var(--fg); display:flex; justify-content:space-between }
.smenu a:hover { background:var(--soft) } .smenu a.on { background:var(--abg); color:var(--accent); font-weight:600 }
.smenu a .n { color:var(--muted); font-weight:400; font-size:12px }
.ph { display:flex; align-items:center; gap:12px; margin:0 0 4px } .ph h1 { font-size:19px; margin:0 } .ph .grow { flex:1 }
.lead { color:var(--muted); margin:0 0 16px }
.sbtn { font:inherit; font-size:13px; font-weight:500; padding:6px 12px; border-radius:6px; border:1px solid var(--line);
  background:var(--card); color:var(--fg); cursor:pointer; display:inline-flex; gap:6px; align-items:center; text-decoration:none; white-space:nowrap }
.sbtn:hover { border-color:var(--accent); color:var(--accent) } .sbtn:disabled { opacity:.45; cursor:default }
.sbtn.primary { background:var(--accent); border-color:var(--accent); color:#fff } .sbtn.primary:hover { filter:brightness(1.08); color:#fff }
.sbtn.danger { color:var(--crit); border-color:var(--crit) } .sbtn.danger.armed { background:var(--crit); color:#fff }
.sbtn.ghost { border-color:transparent; background:transparent; color:var(--muted) }
.sbtn.on { background:var(--abg); color:var(--accent); border-color:var(--accent) }
table.slist { width:100%; border-collapse:separate; border-spacing:0; background:var(--card); border:1px solid var(--line); border-radius:var(--radius); overflow:hidden }
table.slist th { text-align:left; font-size:12px; font-weight:600; color:var(--muted); padding:9px 12px; background:var(--soft); border-bottom:1px solid var(--line) }
table.slist td { padding:10px 12px; border-bottom:1px solid var(--line); vertical-align:middle }
table.slist tr:last-child td { border-bottom:0 } table.slist tbody tr:hover td { background:var(--soft) }
table.slist td.act { text-align:right; white-space:nowrap; width:1% } table.slist td.grip { width:1%; color:var(--muted); cursor:grab }
table.slist td.url { max-width:280px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap }
table.slist tr.dragging td { opacity:.4 } table.slist tr.over td { box-shadow:inset 0 2px 0 var(--accent) }
.sub { color:var(--muted); font-size:12.5px }
.empty { border:1px dashed var(--line); border-radius:var(--radius); padding:32px; text-align:center; color:var(--muted) }
.empty b { display:block; color:var(--fg); margin-bottom:4px }
.fcard { background:var(--card); border:1px solid var(--line); border-radius:var(--radius); padding:6px 18px; margin-bottom:12px }
.frow { display:grid; grid-template-columns:minmax(200px, 320px) 1fr; gap:14px; align-items:center; padding:11px 0; border-top:1px solid var(--line) }
.frow:first-child { border-top:0 } .frow .lbl b { display:block; font-weight:500 } .frow .lbl span { color:var(--muted); font-size:12.5px }
.frow > div:last-child { display:flex; gap:8px; align-items:center; flex-wrap:wrap }
.settings input:not([type=checkbox]), .settings select, .spanel input:not([type=checkbox]), .spanel textarea, dialog.sdlg input:not([type=checkbox]) {
  font:inherit; font-size:13.5px; color:var(--fg); background:var(--card); border:1px solid var(--line); border-radius:6px;
  padding:7px 10px; width:100%; min-width:0 }
.settings input.num { max-width:120px } .settings select { max-width:240px }
.settings input:focus, .settings select:focus, .spanel input:focus, .spanel textarea:focus, dialog.sdlg input:focus { outline:2px solid var(--accent); outline-offset:-1px; border-color:transparent }
.fhead { font-size:13px; font-weight:600; color:var(--muted); margin:18px 0 8px; text-transform:none; letter-spacing:normal }
.settings input[type=time] { max-width:130px }
.brow { display:grid; grid-template-columns:2fr 1fr auto; gap:8px; align-items:center; margin:6px 0 }
.brow.head { color:var(--muted); font-size:12px; margin-top:12px }
.savebar { position:sticky; bottom:16px; margin-top:14px; display:none; align-items:center; gap:10px; padding:10px 14px;
  background:var(--card); border:1px solid var(--accent); border-radius:var(--radius); box-shadow:0 6px 20px rgba(0,0,0,.14) }
.savebar.show { display:flex } .savebar .grow { flex:1; color:var(--muted) }
.msg { font-size:13px } .msg.ok { color:var(--ok) } .msg.err { color:var(--crit) }
.switch { position:relative; width:36px; height:20px; display:inline-block; flex-shrink:0 } .switch input { opacity:0; width:0; height:0; position:absolute }
.switch span { position:absolute; inset:0; background:var(--line); border-radius:999px; transition:.2s; cursor:pointer }
.switch span::before { content:""; position:absolute; width:14px; height:14px; left:3px; top:3px; background:#fff; border-radius:50%; transition:.2s }
.switch input:checked + span { background:var(--accent) } .switch input:checked + span::before { transform:translateX(16px) }
.switch input:focus-visible + span { outline:2px solid var(--accent); outline-offset:2px }
.sscrim { position:fixed; inset:0; background:rgba(15,23,42,.35); opacity:0; pointer-events:none; transition:opacity .2s; z-index:50 }
.sscrim.show { opacity:1; pointer-events:auto }
.spanel { position:fixed; top:0; right:0; bottom:0; width:min(440px, 100vw); background:var(--card); border-left:1px solid var(--line);
  transform:translateX(105%); visibility:hidden; transition:transform .22s ease, visibility 0s .22s; display:flex; flex-direction:column; z-index:51;
  box-shadow:-8px 0 30px rgba(0,0,0,.14) }
.spanel.show { transform:none; visibility:visible; transition:transform .22s ease }
.spanel > .phead { padding:14px 18px; border-bottom:1px solid var(--line); display:flex; align-items:center; gap:10px }
.spanel > .phead h2 { margin:0; font-size:16px; flex:1; text-transform:none; letter-spacing:normal; color:var(--fg) }
.settings input:disabled, .spanel input:disabled { opacity:.55; cursor:not-allowed }
.spanel .pbody { padding:16px 18px; overflow:auto; flex:1; display:flex; flex-direction:column; gap:14px }
.spanel label.f, .spanel div.f { display:flex; flex-direction:column; gap:5px; font-size:12.5px; color:var(--muted) }
.spanel .h { font-size:12px; color:var(--muted) }
.spanel > .pfoot { padding:12px 18px; border-top:1px solid var(--line); display:flex; gap:8px; align-items:center }
.spanel > .pfoot .grow { flex:1 }
.opt { display:flex; justify-content:space-between; align-items:center; gap:12px; padding:6px 0 }
.spanel .diskset { border-top:1px solid var(--line); padding-top:12px; display:flex; flex-direction:column; gap:10px }
.spanel .diskset > b { font-size:13.5px; color:var(--fg); font-weight:600 }
.spanel textarea { font:12.5px/1.5 ui-monospace,monospace; resize:vertical; min-height:84px }
.opt b { display:block; font-weight:500; font-size:13.5px; color:var(--fg) } .opt span.d { color:var(--muted); font-size:12.5px }
.spanel .lrow { display:grid; grid-template-columns:1fr 2fr auto; gap:6px; margin-bottom:6px }
.chips { display:flex; flex-wrap:wrap; gap:6px }
.chip { display:inline-flex; gap:6px; align-items:center; border:1px solid var(--line); border-radius:999px; padding:4px 11px;
  cursor:pointer; font:inherit; font-size:13px; user-select:none; background:var(--card); color:var(--fg) }
.chip[aria-pressed=true] { border-color:var(--accent); color:var(--accent); background:var(--abg) }
.dzone { margin-top:auto; border-top:1px solid var(--line); padding-top:14px } .dzone p { margin:6px 0 0; color:var(--muted); font-size:12.5px }
.guard { display:none; background:var(--warn-bg); color:var(--warn); padding:10px 18px; font-size:13px; align-items:center; gap:10px }
.guard.show { display:flex } .guard .grow { flex:1 }
dialog.sdlg { border:1px solid var(--line); border-radius:12px; padding:0; width:min(560px, 94vw); background:var(--card); color:var(--fg) }
dialog.sdlg::backdrop { background:rgba(15,23,42,.4) }
dialog.sdlg .phead { padding:14px 18px; border-bottom:1px solid var(--line); font-weight:600; display:flex; align-items:center }
dialog.sdlg .phead .grow { flex:1 } dialog.sdlg .dbody { padding:16px 18px; display:flex; flex-direction:column; gap:14px }
dialog.sdlg label.f { display:flex; flex-direction:column; gap:5px; font-size:12.5px; color:var(--muted) }
dialog.sdlg .dsec { font-weight:600; font-size:12.5px; color:var(--fg); border-top:1px solid var(--line); padding-top:12px; margin-top:2px }
dialog.sdlg .ipower { display:flex; flex-direction:column; gap:12px } dialog.sdlg .ipower[hidden] { display:none }
dialog.sdlg select { font:inherit; padding:7px 9px; border:1px solid var(--line); border-radius:8px; background:var(--card); color:var(--fg) }
dialog.sdlg .inotes { margin:0; padding-left:18px; color:var(--muted); font-size:12.5px; display:flex; flex-direction:column; gap:4px }
dialog.sdlg .inotes:empty { display:none }
dialog.sdlg .pfoot { padding:12px 18px; border-top:1px solid var(--line); display:flex; justify-content:flex-end; gap:8px; align-items:center }
.steps { display:flex; gap:8px; font-size:12.5px; color:var(--muted) } .steps b { color:var(--accent) }
pre.cmd { margin:0; padding:12px; background:var(--soft); border:1px solid var(--line); border-radius:8px; white-space:pre-wrap; word-break:break-all; font-size:12.5px; user-select:all }
.waiting { display:flex; gap:10px; align-items:center; color:var(--muted) }
.spin { width:14px; height:14px; border:2px solid var(--line); border-top-color:var(--accent); border-radius:50%; animation:sspin 1s linear infinite }
@keyframes sspin { to { transform:rotate(360deg) } }
.editbar { display:flex; align-items:center; gap:12px; background:var(--abg); color:var(--accent); border-radius:var(--radius); padding:9px 14px; margin:0 0 14px; font-size:13.5px }
.editbar .grow { flex:1 }
body.editing .scard, body.editing .mcard { outline:1.5px dashed var(--accent); outline-offset:-1px; cursor:pointer }
body.editing .scard > *, body.editing .mcard > * { pointer-events:none }
body.editing .scard.dragging { opacity:.4 } body.editing .scard.over { outline-style:solid; outline-width:2px }
.addtile { display:none; border:2px dashed var(--line); border-radius:var(--radius); color:var(--muted); align-items:center; justify-content:center;
  min-height:110px; gap:8px; cursor:pointer; background:transparent; font:inherit; width:100% }
.addtile:hover { color:var(--accent); border-color:var(--accent) } body.editing .addtile { display:flex }
.addtile.wide { min-height:56px; margin-top:12px }
.stoast { position:fixed; bottom:20px; left:50%; transform:translate(-50%, 90px); background:var(--fg); color:var(--bg); padding:8px 16px;
  border-radius:8px; font-size:13px; transition:transform .25s; z-index:60 } .stoast.show { transform:translate(-50%, 0) }
@media (max-width:760px) { .settings { grid-template-columns:1fr } .smenu { position:static; flex-direction:row; flex-wrap:wrap }
  .smenu .grp { display:none } .frow { grid-template-columns:1fr } table.slist td.url { display:none } }
"""

SETTINGS_JS = r"""(function () {
  "use strict";
  var root = document.getElementById("settings");
  var version = root ? root.dataset.version : null, data = null;
  function el(tag, attrs, html) { var e = document.createElement(tag); for (var k in attrs || {}) e.setAttribute(k, attrs[k]); if (html != null) e.innerHTML = html; return e; }
  function q(s, r) { return (r || document).querySelector(s); }
  function qa(s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); }
  function esc(s) { return String(s == null ? "" : s).replace(/[&<>"]/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]; }); }
  function say(box, text, ok) { if (box) { box.textContent = text; box.className = "msg " + (ok ? "ok" : "err"); } }
  function editing() { return document.body.classList.contains("editing"); }

  document.body.appendChild(el("div", { class: "sscrim" }));
  document.body.appendChild(el("aside", { class: "spanel", "aria-hidden": "true", role: "dialog", "aria-labelledby": "spanel-title" },
    '<div class="phead"><h2 id="spanel-title"></h2><button type="button" class="sbtn ghost" data-pclose aria-label="Close">✕</button></div>' +
    '<div class="guard"><span class="grow">You have unsaved changes.</span><button type="button" class="sbtn" data-keep>Keep editing</button>' +
    '<button type="button" class="sbtn danger" data-discard>Discard</button></div><div class="pbody"></div>' +
    '<div class="pfoot"><span class="grow msg"></span><button type="button" class="sbtn" data-pclose>Cancel</button>' +
    '<button type="button" class="sbtn primary" data-psave>Save</button></div>'));
  document.body.appendChild(el("dialog", { class: "sdlg", "aria-label": "Add a machine" }, '<div class="phead"><span class="grow">Add a machine</span>' +
    '<button type="button" class="sbtn ghost" data-dclose aria-label="Close">✕</button></div><div class="dbody"></div><div class="pfoot"></div>'));
  document.body.appendChild(el("div", { class: "stoast", role: "status" }));
  var panel = q(".spanel"), scrim = q(".sscrim"), dlg = q("dialog.sdlg"), toastEl = q(".stoast");
  function toast(t) { toastEl.textContent = t; toastEl.classList.add("show"); setTimeout(function () { toastEl.classList.remove("show"); }, 1800); }
  function reloadSoon() {   // edit mode stays on through the reload
    if (editing()) sessionStorage.setItem("dash_editing", location.pathname);
    setTimeout(function () { location.reload(); }, 450);
  }

  function load() {
    return fetch("/api/settings/data").then(function (r) { return r.json(); })
      .then(function (j) { data = j; version = j.version; return j; });
  }
  function post(body, msg, button) {
    body.version = version;
    if (button) button.disabled = true;
    return fetch("/api/settings", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })
      .then(function (r) { return r.json().then(function (j) { return { code: r.status, j: j }; }); })
      .then(function (a) {
        if (a.j.version) version = a.j.version;
        if (a.code !== 200) { say(msg, a.j.error || "Not saved", false); if (!msg) toast(a.j.error || "Not saved"); return null; }
        return a.j;
      })
      .catch(function (e) { say(msg, "Not saved: " + e.message, false); return null; })
      .finally(function () { if (button) button.disabled = false; });
  }

  // ---------- the side panel: every Add and Edit
  var dirty = false, onSave = null, opener = null;
  function openPanel(title, html, save) {
    opener = document.activeElement;
    q("h2", panel).textContent = title; q(".pbody", panel).innerHTML = html;
    say(q(".pfoot .msg", panel), "", true); q(".guard", panel).classList.remove("show");
    onSave = save; dirty = false;
    panel.classList.add("show"); scrim.classList.add("show"); panel.setAttribute("aria-hidden", "false");
    setTimeout(function () { var i = q(".pbody input:not([disabled]):not([type=checkbox])", panel); if (i) { i.focus(); i.setSelectionRange(i.value.length, i.value.length); } }, 230);
  }
  function closePanel(force) {
    if (!panel.classList.contains("show")) return;
    if (dirty && !force) { q(".guard", panel).classList.add("show"); return; }
    dirty = false;
    panel.classList.remove("show"); scrim.classList.remove("show"); panel.setAttribute("aria-hidden", "true");
    if (opener && opener.focus) opener.focus();
  }
  function chips(names, on) {
    return '<div class="chips">' + names.map(function (n) {
      return '<button type="button" class="chip" data-chip="' + esc(n) + '" aria-pressed="' + (on.indexOf(n) >= 0) + '">' + esc(n) + "</button>";
    }).join("") + "</div>";
  }
  function armed(b, text) {   // a remove button needs a second click
    if (b.classList.contains("armed")) return true;
    b.classList.add("armed"); b.dataset.t = b.textContent; b.textContent = text;
    setTimeout(function () { b.classList.remove("armed"); b.textContent = b.dataset.t; }, 4000);
    return false;
  }

  function shortcutPanel(i) {
    var list = data.shortcuts, s = i == null ? { name: "", url: "", about: "", machines: [] } : list[i];
    if (!s) return;
    var names = data.machines.map(function (m) { return m.name; });
    openPanel(i == null ? "Add shortcut" : "Edit " + s.name,
      '<label class="f">Name<input name="name" maxlength="60" value="' + esc(s.name) + '" placeholder="App name"></label>' +
      '<label class="f">Address<input name="url" maxlength="500" value="' + esc(s.url) + '" placeholder="https://app.example"></label>' +
      '<label class="f"><span>What it is <span class="h">(optional)</span></span><input name="about" maxlength="200" value="' +
      esc(s.about || "") + '" placeholder="What the app is for"></label>' +
      '<label class="f"><span><input type="checkbox" name="private"' + (s.private ? " checked" : "") +
      '> Sign-in only <span class="h">(hidden until someone signs in as the owner)</span></span></label>' +
      '<div class="f">Runs on' + (names.length ? chips(names, s.machines || []) : '<span class="h">no machines yet</span>') + "</div>" +
      (i == null ? "" : '<div class="dzone"><button type="button" class="sbtn danger" data-sc-remove>Remove this shortcut</button>' +
        "<p>It disappears from the Shortcuts tab. The app itself isn't touched.</p></div>"),
      function (msg, button) {
        var b = q(".pbody", panel), v = { name: q("[name=name]", b).value, url: q("[name=url]", b).value, about: q("[name=about]", b).value,
          private: q("[name=private]", b).checked, machines: qa(".chip[aria-pressed=true]", b).map(function (c) { return c.dataset.chip; }) };
        var next = list.slice(); if (i == null) next.push(v); else next[i] = v;
        return post({ what: "shortcuts", shortcuts: next }, msg, button);
      });
    var rm = q("[data-sc-remove]", panel);
    if (rm) rm.onclick = function () {
      if (!armed(rm, "Click again to remove " + s.name)) return;
      post({ what: "shortcuts", shortcuts: list.filter(function (_, k) { return k !== i; }) }, q(".pfoot .msg", panel), rm)
        .then(function (j) { if (j) { closePanel(true); toast("Removed " + s.name); reloadSoon(); } });
    };
  }

  // ---------- the machine's own disk settings (facts.json "disk" on that machine: clean, protect)
  var diskWas = null;   // what the machine said, to send only a real change
  function loadDisk(name) {
    diskWas = null;
    var box = q("[data-diskset]", panel);
    fetch("/api/disk/settings?m=" + encodeURIComponent(name)).then(function (r) { return r.json(); }).then(function (d) {
      if (!box.isConnected) return;
      if (d.error) { box.innerHTML = "<b>Disk clean-up</b><span class=\"h\">" + esc(d.error) + "</span>"; return; }
      diskWas = { clean: !!d.clean, protect: (d.protect || []).join("\n") };
      box.innerHTML = "<b>Disk clean-up</b>" +
        '<div class="opt"><div><b>Clean-up from the Disks tab</b><span class="d">Off: the machine is only scanned. On: what you tick ' +
        "there is deleted or moved to its holding folder, after the machine checks every rule again.</span></div>" +
        '<label class="switch"><input type="checkbox" name="disk_clean"' + (d.clean ? " checked" : "") +
        ' aria-label="Clean-up from the Disks tab"><span></span></label></div>' +
        '<label class="f"><span>Protected folders <span class="h">(one per line, starting with / or ~/; nothing inside is ever suggested)</span></span>' +
        '<textarea name="disk_protect" rows="4" spellcheck="false" placeholder="~/Pictures">' + esc(diskWas.protect) + "</textarea></label>" +
        '<span class="h">Always protected: ' + esc(d.always || "") + ".</span>";
    }).catch(function () { if (box.isConnected) box.innerHTML = '<b>Disk clean-up</b><span class="h">The machine didn\'t answer.</span>'; });
  }
  function diskChange(b) {
    var c = q("[name=disk_clean]", b), t = q("[name=disk_protect]", b);
    if (!diskWas || !c || !t) return null;
    var lines = t.value.split("\n").map(function (s) { return s.trim(); }).filter(Boolean);
    var out = {};
    if (c.checked !== diskWas.clean) out.clean = c.checked;
    if (lines.join("\n") !== diskWas.protect) out.protect = lines;
    return Object.keys(out).length ? out : null;
  }
  function saveDisk(name, change, msg, button) {
    if (button) button.disabled = true;
    return fetch("/api/disk", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ machine: name, action: "settings", settings: change }) })
      .then(function (r) { return r.json(); })
      .then(function (j) {
        if (j.error) { say(msg, "Disk settings not saved: " + j.error, false); return false; }
        diskWas = { clean: !!j.clean, protect: (j.protect || []).join("\n") };
        return true;
      })
      .catch(function (e) { say(msg, "Disk settings not saved: " + e.message, false); return false; })
      .finally(function () { if (button) button.disabled = false; });
  }

  function machinePanel(name) {
    var m = data.machines.filter(function (x) { return x.name === name; })[0];
    if (!m) return;
    var flags = Object.keys(data.flags).map(function (k) {
      return '<div class="opt"><div><b>' + esc(data.flags[k][0]) + '</b><span class="d">' + esc(data.flags[k][1]) +
        '</span></div><label class="switch"><input type="checkbox" name="' + k + '"' + (m[k] ? " checked" : "") +
        ' aria-label="' + esc(data.flags[k][0]) + '"><span></span></label></div>';
    }).join("");
    var lists = Object.keys(data.lists).map(function (k) {
      return '<label class="f"><span>' + esc(data.lists[k]) + ' <span class="h">(comma between names)</span></span><input name="' + k +
        '" value="' + esc(m[k].join(", ")) + '"></label>';
    }).join("");
    var end = m.local ? "<p>The dashboard's own machine can't be removed.</p>" :
      m.locked ? "<p>Rename and remove in config.json: " + esc(m.locked) + ".</p>" :
      '<button type="button" class="sbtn danger" data-m-remove>Remove from the dashboard</button><p>Only stops the checks. On the machine, ' +
      "delete the dashboard's line in ~/.ssh/authorized_keys to take its access away too.</p>";
    openPanel(m.name,
      '<div class="sub">' + esc(m.how) + (m.fixed.length ? " · " + esc(m.fixed.join(" · ")) : "") + "</div>" +
      "<div>" + flags + "</div>" + lists +
      '<div class="diskset" data-diskset><b>Disk clean-up</b><span class="h">Asking ' + esc(m.name) + " for its settings…</span></div>" +
      '<label class="f">Name<input name="newname" maxlength="31" value="' + esc(m.name) + '"' + (m.locked || m.local ? " disabled" : "") + "></label>" +
      '<div class="dzone">' + end + "</div>",
      function (msg, button) {
        var b = q(".pbody", panel), o = {};
        Object.keys(data.flags).forEach(function (k) { o[k] = q("[name=" + k + "]", b).checked; });
        Object.keys(data.lists).forEach(function (k) {
          o[k] = q("[name=" + k + "]", b).value.split(",").map(function (s) { return s.trim(); }).filter(Boolean); });
        var newname = q("[name=newname]", b).value.trim();
        var disk = diskChange(b);
        return post({ what: "machine", machine: m.name, options: o }, msg, button).then(function (j) {
          if (!j || !disk) return j;
          return saveDisk(m.name, disk, msg, button).then(function (ok) { return ok ? j : null; });
        }).then(function (j) {
          if (!j || !newname || newname === m.name) return j;
          return post({ what: "rename", machine: m.name, name: newname }, msg, button);
        });
      });
    loadDisk(m.name);
    var rm = q("[data-m-remove]", panel);
    if (rm) rm.onclick = function () {
      if (!armed(rm, "Click again to remove " + m.name)) return;
      post({ what: "remove", machine: m.name }, q(".pfoot .msg", panel), rm)
        .then(function (j) { if (j) { closePanel(true); toast("Removed " + m.name); reloadSoon(); } });
    };
  }

  // ---------- add a machine: name, the line to run, joined
  var poll = null;
  function addMachine() {
    clearTimeout(poll);
    if (!data) return load().then(addMachine);
    var senders = data.wake_senders || [];
    q(".dbody", dlg).innerHTML = '<div class="steps"><b>1 Name</b> → 2 Run the line → 3 Joined</div>' +
      '<label class="f">Its name<input name="iname" maxlength="31" placeholder="office-pc"></label>' +
      '<div class="opt"><div><b>Update buttons</b><span class="d">Update now / Restart on its card (asks for sudo there; Debian/Ubuntu)</span></div>' +
      '<label class="switch"><input type="checkbox" name="iupdates" aria-label="Update buttons"><span></span></label></div>' +
      '<div class="dsec">Power</div>' +
      '<div class="opt"><div><b>On demand</b><span class="d">Switched on only when needed: off is normal, not an alert</span></div>' +
      '<label class="switch"><input type="checkbox" name="iondemand" aria-label="On demand"><span></span></label></div>' +
      '<div class="ipower" hidden>' +
      '<label class="f">Power on button<select name="iwake"><option value="">None: switched on by hand</option>' +
      senders.map(function (n) { return '<option value="' + esc(n) + '">Wake-on-LAN, sent by ' + esc(n) + '</option>'; }).join("") +
      '</select><span class="d">Needs a network cable (Wi-Fi can\'t be woken). The installer turns Wake-on-LAN on (asks for sudo); ' +
      'the BIOS may need it too.</span></label>' +
      '<div class="opt"><div><b>Sleep button</b><span class="d">Needs the Update buttons. Use it for laptops and USB network adapters: ' +
      'they wake from Sleep, not from Power off</span></div>' +
      '<label class="switch"><input type="checkbox" name="isleep" aria-label="Sleep button"><span></span></label></div></div>';
    q(".pfoot", dlg).innerHTML = '<span class="msg" style="flex:1"></span><button type="button" class="sbtn" data-dclose>Cancel</button>' +
      '<button type="button" class="sbtn primary" data-dnext>Make the line</button>';
    if (!dlg.open) dlg.showModal();
    setTimeout(function () { q("[name=iname]", dlg).focus(); }, 50);
  }
  function pollInvite() {
    poll = setTimeout(function () { fetch("/api/settings/invite").then(function (r) { return r.json(); }).then(showInvite).catch(pollInvite); }, 3000);
  }
  function showInvite(s) {
    clearTimeout(poll);
    var body = q(".dbody", dlg), foot = q(".pfoot", dlg);
    if (s.state === "waiting") {
      body.innerHTML = '<div class="steps">1 Name → <b>2 Run the line</b> → 3 Joined</div><div>Run this on <b data-n></b>. ' +
        'It works once, for 15 minutes.</div><pre class="cmd"></pre><div class="waiting"><span class="spin"></span>Waiting for the machine…</div>';
      q("[data-n]", body).textContent = s.name; q("pre", body).textContent = s.command || "(starting…)";
      foot.innerHTML = '<button type="button" class="sbtn" data-icancel>Cancel the invite</button>';
      pollInvite();
    } else if (s.state === "joined") {
      body.innerHTML = '<div class="steps">1 Name → 2 Run the line → <b>3 Joined</b></div><div><span class="badge up">Joined</span> <span data-r></span></div>' +
        '<ul class="inotes"></ul>';
      q("[data-r]", body).textContent = (s.result || s.name).replace(/^added /, "").replace(/; first facts read: OK$/, "") + ". First facts read: OK.";
      (s.notes || []).forEach(function (n) { q(".inotes", body).appendChild(el("li", {}, esc(n))); });
      foot.innerHTML = '<button type="button" class="sbtn primary" data-idone>Done</button>';
    } else if (s.state && s.state !== "none") {
      body.innerHTML = '<p class="msg err"></p><pre class="cmd"></pre>';
      q("p", body).textContent = s.state === "expired" ? "The invite expired; nothing was added." :
        s.state === "joined-check-failed" ? "It joined, but the first read of its facts failed:" : "The invite stopped:";
      q("pre", body).textContent = s.log || s.result || "";
      foot.innerHTML = '<button type="button" class="sbtn" data-idone>Close</button>';
    }
    if (s.state && s.state !== "none" && !dlg.open) dlg.showModal();
  }

  // ---------- edit mode on the Shortcuts and Summary tabs
  function editMode(on) {
    document.body.classList.toggle("editing", on);
    qa("[data-editmode]").forEach(function (b) { b.classList.toggle("on", on); b.lastChild.textContent = on ? "Editing" : "Edit"; });
    var bar = q(".editbar"), shortcuts = !!q(".grid.shortcuts, [data-kind=sc]");
    if (on && !bar) {
      var what = shortcuts ? "shortcuts" : "machines";
      bar = el("div", { class: "editbar" }, '<span class="grow">Editing ' + what + ": click a card to change it" +
        (shortcuts ? ", drag one to reorder" : "") + ', or add a new one.</span><a class="sbtn" href="/settings/' + what +
        '">All ' + what + ' in Settings</a><button type="button" class="sbtn primary" data-editdone>Done</button>');
      var anchor = q("[data-editanchor]"); anchor.parentNode.insertBefore(bar, anchor.nextSibling);
    } else if (!on && bar) bar.remove();
    qa(".scard").forEach(function (c) { c.setAttribute("draggable", on ? "true" : "false"); });
  }

  // ---------- clicks
  document.addEventListener("click", function (e) {
    var t = e.target;
    if (t.closest("[data-pclose]") || t === scrim) return closePanel(false);
    if (t.closest("[data-keep]")) return q(".guard", panel).classList.remove("show");
    if (t.closest("[data-discard]")) return closePanel(true);
    var chip = t.closest(".spanel [data-chip]");
    if (chip) { chip.setAttribute("aria-pressed", chip.getAttribute("aria-pressed") !== "true"); dirty = true; return; }
    var fchip = t.closest("[data-form] .chip");
    if (fchip) { fchip.setAttribute("aria-pressed", fchip.getAttribute("aria-pressed") !== "true"); showBar(); return; }
    var ps = t.closest("[data-psave]");
    if (ps && onSave) {
      onSave(q(".pfoot .msg", panel), ps).then(function (j) { if (j) { closePanel(true); toast("Saved"); reloadSoon(); } });
      return;
    }
    if (t.closest("[data-dclose]")) { dlg.close(); return; }
    var nx = t.closest("[data-dnext]");
    if (nx) {
      var od = q("[name=iondemand]", dlg).checked;
      post({ what: "invite", name: q("[name=iname]", dlg).value.trim(), updates: q("[name=iupdates]", dlg).checked,
             on_demand: od, wake_via: od ? q("[name=iwake]", dlg).value : "", sleep: od && q("[name=isleep]", dlg).checked },
           q(".pfoot .msg", dlg), nx).then(function (j) { if (j) showInvite(j); });
      return;
    }
    var ic = t.closest("[data-icancel]");
    if (ic) { post({ what: "invite-cancel" }, null, ic).then(function () { clearTimeout(poll); dlg.close(); }); return; }
    var idn = t.closest("[data-idone]");
    if (idn) { post({ what: "invite-cancel" }, null, idn).then(function () { location.reload(); }); return; }
    var need = t.closest("[data-add-sc],[data-edit-sc],[data-edit-m],[data-add-m]") ||
      (editing() && t.closest(".scard,.mcard,.addtile"));
    if (need) {
      e.preventDefault();
      if (need.matches("[data-add-m]") || need.dataset.kind === "m") return addMachine();
      load().then(function () {
        if (need.matches("[data-add-sc]") || need.dataset.kind === "sc") shortcutPanel(null);
        else if (need.dataset.editSc != null) shortcutPanel(+need.dataset.editSc);
        else if (need.dataset.editM != null) machinePanel(need.dataset.editM);
        else if (need.classList.contains("scard")) shortcutPanel(+need.dataset.sc);
        else if (need.classList.contains("mcard")) machinePanel(need.dataset.m);
      }).catch(function () { toast("Couldn't read the settings"); });
      return;
    }
    if (t.closest("[data-editmode]")) return editMode(!editing());
    if (t.closest("[data-editdone]")) return editMode(false);
    var form = q("[data-form]");
    if (t.closest("[data-brow-add]")) { var row = q("#brow").content.firstElementChild.cloneNode(true); q("[data-brows]").appendChild(row);
      q("input", row).focus(); showBar(); return; }
    if (t.closest("[data-brow-del]")) { t.closest("[data-brow]").remove(); showBar(); return; }
    if (t.closest("[data-undo]")) { leaving = true; return location.reload(); }
    var sp = t.closest("[data-savepage]");
    if (sp && form) {
      var kind = form.dataset.form, body = { what: kind };
      if (kind === "limits") { body.limits = {}; qa("input", form).forEach(function (i) { body.limits[i.name] = i.value === "" ? null : +i.value; }); }
      if (kind === "backups") body.backups = qa("[data-brow]", form).map(function (r) {
        return { name: q("[name=bname]", r).value.trim(), when: q("[name=bwhen]", r).value.trim() }; })
        .filter(function (b) { return b.name || b.when; });
      var pressed = function () { return qa(".chip[aria-pressed=true]", form).map(function (c) { return c.dataset.v; }); };
      if (kind === "room") {
        body.models = {}; qa("input[data-model]", form).forEach(function (i) { body.models[i.name] = i.value; });
        body.reports = {}; qa("input[type=checkbox]", form).forEach(function (i) { body.reports[i.name] = i.checked; });
      }
      if (kind === "look") {
        var on = pressed();
        body.look = { name: q("[name=name]", form).value, hide_tabs: qa(".chip", form).map(function (c) { return c.dataset.v; })
          .filter(function (k) { return on.indexOf(k) < 0; }) };
      }
      if (kind === "alerts") body.alerts = { warnings: q("[name=warnings]", form).checked,
        quiet_from: q("[name=quiet_from]", form).value, quiet_to: q("[name=quiet_to]", form).value };
      if (kind === "board") body.board = { columns: pressed(), done_hours: +q("[name=done_hours]", form).value };
      post(body, q("[data-savebar] .msg"), sp).then(function (j) { if (j) { leaving = true; toast("Saved"); reloadSoon(); } });
      return;
    }
    var ta = t.closest("[data-test-alert]");
    if (ta) {
      var m = ta.parentNode.querySelector(".msg"); say(m, "Sending…", true);
      post({ what: "test-alert" }, m, ta).then(function (j) { if (j) say(m, "Sent: check your phone", true); });
    }
  });
  var leaving = false;
  function showBar() { var b = q("[data-savebar]"); if (b) b.classList.add("show"); }
  document.addEventListener("input", function (e) { if (e.target.closest(".spanel")) dirty = true; if (e.target.closest("[data-form]")) showBar(); });
  document.addEventListener("change", function (e) {
    if (e.target.matches("dialog.sdlg [name=iondemand]")) q(".ipower", dlg).hidden = !e.target.checked;
    if (e.target.matches("dialog.sdlg [name=isleep]") && e.target.checked) q("[name=iupdates]", dlg).checked = true;
    if (e.target.matches("dialog.sdlg [name=iupdates]") && !e.target.checked) q("[name=isleep]", dlg).checked = false;
    if (e.target.closest(".spanel")) dirty = true;
    if (e.target.closest("[data-form]")) showBar();
    var c = e.target.closest("[data-cookie]");
    if (c) {
      document.cookie = c.dataset.cookie + "=" + c.value + "; path=/; max-age=31536000; samesite=lax";
      if (c.dataset.cookie === "dash_nav") document.documentElement.dataset.nav = c.value;
      toast("Saved in this browser");
    }
  });
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape" && panel.classList.contains("show")) { e.preventDefault(); closePanel(false); }
  });
  window.addEventListener("beforeunload", function (e) {
    if (!leaving && (dirty || q("[data-savebar].show"))) { e.preventDefault(); e.returnValue = ""; }
  });
  qa("[data-cookie]").forEach(function (s) {
    var m = document.cookie.match(new RegExp("(?:^|; )" + s.dataset.cookie + "=([^;]*)")); if (m) s.value = m[1];
  });

  // ---------- drag to reorder shortcuts: Settings rows, or the cards in edit mode
  var from = null;
  qa("[data-reorder] tbody tr, .scard").forEach(function (r) {
    var idx = function () { return +(r.dataset.row != null ? r.dataset.row : r.dataset.sc); };
    var card = r.classList.contains("scard");
    r.addEventListener("dragstart", function (e) {
      if (card && !editing()) { from = null; return; }
      from = idx(); r.classList.add("dragging"); if (e.dataTransfer) e.dataTransfer.effectAllowed = "move";
    });
    r.addEventListener("dragend", function () { r.classList.remove("dragging"); qa(".over").forEach(function (o) { o.classList.remove("over"); }); });
    r.addEventListener("dragover", function (e) { if (from != null) { e.preventDefault(); r.classList.add("over"); } });
    r.addEventListener("dragleave", function () { r.classList.remove("over"); });
    r.addEventListener("drop", function (e) {
      e.preventDefault(); var to = idx(), f = from; from = null;
      if (f == null || f === to) return;
      load().then(function () {
        var next = data.shortcuts.slice(), x = next.splice(f, 1)[0]; next.splice(to, 0, x);
        return post({ what: "shortcuts", shortcuts: next }, null, null);
      }).then(function (j) { if (j) { toast("Order saved"); reloadSoon(); } });
    });
  });
  if (sessionStorage.getItem("dash_editing") === location.pathname && q("[data-editmode]")) editMode(true);
  sessionStorage.removeItem("dash_editing");
  // an invite still open (e.g. after a reload): show it again
  fetch("/api/settings/invite").then(function (r) { return r.json(); }).then(showInvite).catch(function () {});
})();
"""
