"""The dashboard's static parts: icons (SVG paths), the stylesheet and the page script."""



# ---------- pages ----------

# Icons from Lucide 1.88.0 (https://lucide.dev, ISC license): the shapes inside each 24x24 icon.
ICONS = {
    "hard-drive": '<line x1="22" x2="2" y1="12" y2="12"/><path d="M5.45 5.11 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z"/><line x1="6" x2="6.01" y1="16" y2="16"/><line x1="10" x2="10.01" y1="16" y2="16"/>',
    "gauge": '<path d="m12 14 4-4"/><path d="M3.34 19a10 10 0 1 1 17.32 0"/>',
    "lock": '<rect width="18" height="11" x="3" y="11" rx="2" ry="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/>',
    "moon": '<path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/>',
    "plus": '<path d="M5 12h14"/> <path d="M12 5v14"/>',
    "pencil": '<path d="M21.174 6.812a1 1 0 0 0-3.986-3.987L3.842 16.174a2 2 0 0 0-.5.83l-1.321 4.352a.5.5 0 0 0 .623.622l4.353-1.32a2 2 0 0 0 .83-.497z"/> <path d="m15 5 4 4"/>',
    "grip-vertical": '<circle cx="9" cy="12" r="1"/> <circle cx="9" cy="5" r="1"/> <circle cx="9" cy="19" r="1"/> <circle cx="15" cy="12" r="1"/> <circle cx="15" cy="5" r="1"/> <circle cx="15" cy="19" r="1"/>',
    "sliders-horizontal": '<path d="M10 5H3"/> <path d="M12 19H3"/> <path d="M14 3v4"/> <path d="M16 17v4"/> <path d="M21 12h-9"/> <path d="M21 19h-5"/> <path d="M21 5h-7"/> <path d="M8 10v4"/> <path d="M8 12H3"/>',
    "list": '<path d="M3 5h.01"/> <path d="M3 12h.01"/> <path d="M3 19h.01"/> <path d="M8 5h13"/> <path d="M8 12h13"/> <path d="M8 19h13"/>',
    "layout-grid": '<rect width="7" height="7" x="3" y="3" rx="1"/> <rect width="7" height="7" x="14" y="3" rx="1"/> <rect width="7" height="7" x="14" y="14" rx="1"/> <rect width="7" height="7" x="3" y="14" rx="1"/>',
    "panel-left": '<rect width="18" height="18" x="3" y="3" rx="2"/> <path d="M9 3v18"/>',
    "panel-top": '<rect width="18" height="18" x="3" y="3" rx="2"/> <path d="M3 9h18"/>',
    "panel-right": '<rect width="18" height="18" x="3" y="3" rx="2"/> <path d="M15 3v18"/>',
    "square-kanban": '<rect width="18" height="18" x="3" y="3" rx="2"/> <path d="M8 7v7"/> <path d="M12 7v4"/> <path d="M16 7v9"/>',
    "cpu": '<path d="M12 20v2"/> <path d="M12 2v2"/> <path d="M17 20v2"/> <path d="M17 2v2"/> <path d="M2 12h2"/> <path d="M2 17h2"/> <path d="M2 7h2"/> <path d="M20 12h2"/> <path d="M20 17h2"/> <path d="M20 7h2"/> <path d="M7 20v2"/> <path d="M7 2v2"/> <rect x="4" y="4" width="16" height="16" rx="2"/> <rect x="8" y="8" width="8" height="8" rx="1"/>',
    "bot": '<path d="M12 8V4H8"/> <rect width="16" height="12" x="4" y="8" rx="2"/> <path d="M2 14h2"/> <path d="M20 14h2"/> <path d="M15 13v2"/> <path d="M9 13v2"/>',
    "server": '<rect width="20" height="8" x="2" y="2" rx="2" ry="2"/> <rect width="20" height="8" x="2" y="14" rx="2" ry="2"/> <line x1="6" x2="6.01" y1="6" y2="6"/> <line x1="6" x2="6.01" y1="18" y2="18"/>',
    "globe": '<circle cx="12" cy="12" r="10"/> <path d="M12 2a14.5 14.5 0 0 0 0 20 14.5 14.5 0 0 0 0-20"/> <path d="M2 12h20"/>',
    "archive": '<rect width="20" height="5" x="2" y="3" rx="1"/> <path d="M4 8v11a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8"/> <path d="M10 12h4"/>',
    "user": '<path d="M19 21v-2a4 4 0 0 0-4-4H9a4 4 0 0 0-4 4v2"/> <circle cx="12" cy="7" r="4"/>',
    "shield-check": '<path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z"/> <path d="m9 12 2 2 4-4"/>',
    "triangle-alert": '<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3"/> <path d="M12 9v4"/> <path d="M12 17h.01"/>',
    "circle-check": '<circle cx="12" cy="12" r="10"/> <path d="m16 9-5.5 5.5L8 12"/>',
    "circle-x": '<circle cx="12" cy="12" r="10"/> <path d="m15 9-6 6"/> <path d="m9 9 6 6"/>',
    "link": '<path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/> '
            '<path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/>',
    "history": '<path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/> <path d="M3 3v5h5"/> <path d="M12 7v5l4 2"/>',
    "activity": '<path d="M22 12h-2.48a2 2 0 0 0-1.93 1.46l-2.35 8.36a.25.25 0 0 1-.48 0L9.24 2.18a.25.25 0 0 0-.48 0l-2.35 8.36A2 2 0 0 1 4.49 12H2"/>',
    "layout-dashboard": '<rect width="7" height="9" x="3" y="3" rx="1"/> <rect width="7" height="5" x="14" y="3" rx="1"/> <rect width="7" height="9" x="14" y="12" rx="1"/> <rect width="7" height="5" x="3" y="16" rx="1"/>',
    "refresh-cw": '<path d="M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8"/> <path d="M21 3v5h-5"/> <path d="M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16"/> <path d="M8 16H3v5"/>',
    "clock": '<circle cx="12" cy="12" r="10"/> <path d="M12 6v6l4 2"/>',
}


CSS = """
:root { --bg:#f9fafb; --card:#ffffff; --fg:#1f2937; --muted:#6b7280; --line:#e6e7e9; --soft:#f6f8fb; --accent:#066fd1;
  --crit:#d63939; --crit-bg:#fbebeb; --warn:#b97300; --warn-solid:#f59f00; --warn-bg:#fef5e6; --ok:#2fb344; --ok-bg:#eaf7ec;
  --shadow:0 2px 4px rgba(31,41,55,.04); --radius:8px; }
@media (prefers-color-scheme: dark) { :root { --bg:#151f2c; --card:#1b2434; --fg:#dce1e7; --muted:#9aa0ac; --line:#2c3a4f;
  --soft:#212c3d; --accent:#4299e1; --crit:#f06a6a; --crit-bg:#3a1f25; --warn:#f5b83d; --warn-solid:#f59f00;
  --warn-bg:#3a2e17; --ok:#5fd07a; --ok-bg:#1b3527; --shadow:none; } }
* { box-sizing:border-box }
body { margin:0; background:var(--bg); color:var(--fg); font-family:system-ui, -apple-system, BlinkMacSystemFont, "San Francisco", "Segoe UI", Roboto, "Helvetica Neue", sans-serif;
  font-size:14px; line-height:1.43; font-feature-settings:"cv03","cv04","cv11" }
a { color:inherit }
.meters { display:flex; flex-direction:column; gap:3px; font-variant-numeric:tabular-nums }
.meters .m { display:grid; grid-template-columns:52px 1fr 44px; gap:8px; align-items:center; color:var(--muted) }
.meters .m > span:last-child { color:var(--fg); text-align:right }
.meter { height:6px; border-radius:3px; background:var(--soft); box-shadow:inset 0 0 0 1px var(--line); overflow:hidden; display:block }
.meter i { display:block; height:100%; background:var(--accent); border-radius:3px; transition:width .4s }
.meter i.warmish { background:var(--warn-solid) } .meter i.hot { background:var(--crit) }
.allrow { justify-content:flex-end; margin-top:10px }
.machine .sub { font-size:12.5px; font-weight:600; color:var(--muted); margin:12px 0 4px }
table.mini td { padding:3px 0; border:0; font-size:13px } table.mini td.num { padding-left:10px }
table.mini td:last-child { text-align:right }
.vram { display:flex; gap:8px; align-items:center } .vram .meter { width:110px } .vram > span:nth-child(2) { display:none }
.mcard .upd [data-ud] { cursor:help }
.more { margin-top:14px } .more a { color:var(--accent); text-decoration:none }
.machine .links { margin-top:4px } .machine .links a { color:var(--accent); text-decoration:none }
.machine .links a:hover { text-decoration:underline }
.i { width:16px; height:16px; vertical-align:-3px; flex-shrink:0 }
header { position:sticky; top:0; z-index:5; height:56px; background:var(--card);
  border-bottom:1px solid var(--line); }
.bar { max-width:1240px; margin:0 auto; padding:10px 24px; display:flex; gap:18px; align-items:center }
.brand { font-weight:600; font-size:16px; display:flex; gap:8px; align-items:center }
.brand .i { color:var(--accent); width:18px; height:18px }
nav { display:flex; gap:4px }
nav a { text-decoration:none; color:var(--muted); padding:8px 12px; border-radius:6px; display:flex; gap:6px; align-items:center; font-weight:500 }
nav a:hover { background:var(--soft); color:var(--fg) }
nav a.on { background:none; color:var(--accent); font-weight:600; border-radius:0; box-shadow:inset 0 -2px 0 var(--accent) }
#live { margin-left:auto; font-size:12.5px }
.who { font-size:12.5px; display:inline-flex; gap:6px; align-items:center; white-space:nowrap }
.who svg { width:14px; height:14px }
form.who { margin:0; flex-wrap:wrap; gap:8px } form.who > span { display:inline-flex; gap:6px; align-items:center } .who .linkbtn { font:inherit; background:none; border:0; padding:0; color:var(--accent); cursor:pointer }
.login { max-width:380px; margin:48px auto } .login form { display:flex; flex-direction:column; gap:12px; margin-top:16px }
.login label { display:flex; flex-direction:column; gap:6px; font-weight:500 }
.login input { font:inherit; padding:8px 10px; border-radius:6px; border:1px solid var(--line); background:var(--card, transparent); color:inherit }
.login .err { color:var(--crit) }
.login .sbtn { font:inherit; font-weight:500; padding:8px 12px; border-radius:6px; border:1px solid var(--accent); background:var(--accent); color:#fff; cursor:pointer }
.badge.private { gap:4px }
main { max-width:1240px; margin:0 auto; padding:24px 24px 64px }
h1 { font-size:20px; font-weight:600; margin:0 0 14px }
h2 { font-size:11px; font-weight:600; text-transform:uppercase; letter-spacing:.04em; color:var(--muted); margin:32px 0 12px; display:flex; gap:8px; align-items:center }
h2 .i { color:var(--muted) } h2 .muted { font-weight:400; font-size:13px; text-transform:none; letter-spacing:normal }
.muted { color:var(--muted) } .small { font-size:12.5px }
.card { background:var(--card); border:1px solid var(--line); border-radius:var(--radius); padding:20px; box-shadow:var(--shadow) }
.grid { display:grid; gap:12px; grid-template-columns:repeat(auto-fill, minmax(260px, 1fr)) }
.grid.machines { grid-template-columns:repeat(auto-fill, minmax(min(100%, 440px), 1fr)) }
.banner { display:flex; gap:14px; align-items:center; padding:16px 20px; border-radius:var(--radius); border:1px solid var(--line); border-left:4px solid var(--line); background:var(--card); color:var(--fg) }
.banner .i { width:30px; height:30px }
.banner b { font-size:18px; display:block }
.banner.ok { border-left-color:var(--ok) } .banner.ok .i, .banner.ok b { color:var(--ok) }
.banner.warning { border-left-color:var(--warn) } .banner.warning .i, .banner.warning b { color:var(--warn) }
.banner.critical { border-left-color:var(--crit) } .banner.critical .i, .banner.critical b { color:var(--crit) }
.banner .muted { color:inherit; opacity:.8 }
.tablewrap { overflow-x:auto; border:1px solid var(--line); border-radius:var(--radius); background:var(--card); box-shadow:var(--shadow) }
table { width:100%; border-collapse:collapse }
th, td { text-align:left; padding:10px 16px; border-bottom:1px solid var(--line); vertical-align:middle }
th { font-weight:600; color:var(--muted); font-size:11px; letter-spacing:.04em; text-transform:uppercase; background:var(--soft) }
td.num, th.num { text-align:right; font-variant-numeric:tabular-nums; white-space:nowrap }
tr:last-child td { border-bottom:none }
.badge { display:inline-flex; gap:4px; align-items:center; padding:2px 8px; border-radius:4px; font-size:11px;
  font-weight:600; text-transform:uppercase; letter-spacing:.04em; background:var(--soft); white-space:nowrap }
.badge.critical, .badge.failed, .badge.stuck, .badge.late, .badge.down { color:var(--crit); background:var(--crit-bg) }
.badge.warning, .badge.running { color:var(--warn); background:var(--warn-bg) }
.badge.ok, .badge.done, .badge.up { color:var(--ok); background:var(--ok-bg) }
.badge.info { color:var(--muted) }
.machine .head { display:flex; gap:8px; align-items:center; margin-bottom:2px }
.machine .head b { font-size:15.5px } .machine .head .badge { margin-left:auto }
.machine.down { border-color:var(--crit) }
table.spec { width:100%; margin-top:10px; border-collapse:collapse; table-layout:fixed; font-variant-numeric:tabular-nums }
table.spec th, table.spec td { border:0; padding:3px 0; text-align:left; white-space:nowrap; overflow:hidden;
  text-overflow:ellipsis; font-size:13.5px; background:none }
table.spec th { color:var(--muted); font-weight:normal; width:34%; text-transform:none; letter-spacing:normal; font-size:13.5px }
table.spec tr.hd th { font-size:11.5px; text-transform:uppercase; letter-spacing:.04em; padding-bottom:5px }
table.spec td:last-child, table.spec tr.hd th:last-child { text-align:right }
.stats { display:grid; grid-template-columns:auto 1fr auto; gap:5px 10px; margin-top:10px; align-items:center }
.stats dt { color:var(--muted); font-size:13px; white-space:nowrap }
.stats dd { margin:0; font-variant-numeric:tabular-nums; white-space:nowrap }
.spark { width:84px; height:22px; color:var(--accent); display:block }
.hot { color:var(--crit) } .warmish { color:var(--warn) }
.bars { display:flex; gap:2px; align-items:flex-end; height:22px }
.bars span { width:6px; height:22px; border-radius:2px; background:var(--line) }
.bars span.ok { background:var(--ok) } .bars span.bad { background:var(--crit) }
.secstats { display:grid; grid-template-columns:repeat(auto-fill, minmax(170px, 1fr)); gap:12px }
.secstats .card div:last-child { font-size:22px; font-weight:650; font-variant-numeric:tabular-nums }
.tabs { display:flex; gap:6px; margin:0 0 12px; flex-wrap:wrap }
.tabs a { text-decoration:none; padding:4px 12px; border-radius:999px; border:1px solid var(--line); color:var(--muted) }
.tabs a.on { background:var(--fg); color:var(--bg); border-color:var(--fg) }
.pager { display:flex; gap:12px; margin-top:12px }
details summary { cursor:pointer }
.holes { margin:8px 0 4px; padding:0; list-style:none; font-size:12.5px; line-height:1.9 }
table.apps td { vertical-align:top } table.apps td:last-child { width:48% }
@media (max-width:760px) { table.apps tr { display:block; padding:8px 0; border-bottom:1px solid var(--line) }
  table.apps tr:first-child { display:none } table.apps td, table.apps td:last-child { display:block; width:auto; border:0; padding:2px 16px } }
pre { background:var(--bg); border:1px solid var(--line); border-radius:8px; padding:10px; overflow:auto;
  max-height:480px; font-size:12.5px; white-space:pre-wrap; word-break:break-word }
svg text { fill:var(--muted); font-size:11px }
.upd { margin-top:10px; padding-top:10px; border-top:1px solid var(--line); display:flex; flex-wrap:wrap; gap:8px;
  align-items:center; justify-content:space-between }
.btns { display:flex; gap:6px }
.btns a.button { font-size:13px; font-weight:500; padding:5px 12px; border-radius:6px; border:1px solid var(--line);
  background:var(--card); color:var(--fg); text-decoration:none } .btns a.button:hover { border-color:var(--accent); color:var(--accent) }
.btns button { font:inherit; font-size:13px; font-weight:500; padding:5px 12px; border-radius:6px; border:1px solid var(--line);
  background:var(--card); color:var(--fg); box-shadow:0 1px 1px rgba(0,0,0,.04); cursor:pointer }
.btns button:hover { border-color:var(--accent); color:var(--accent) }
.btns button.confirm { background:var(--warn-bg); color:var(--warn); border-color:var(--warn) }
.workask { flex-basis:100%; margin-top:4px; padding:10px 12px; border:1px solid var(--warn); border-radius:var(--radius);
  background:var(--warn-bg); font-size:13px }
.workask b { color:var(--warn) }
.workask ul { margin:6px 0 8px; padding-left:18px; word-break:break-word }
.workask .btns button.danger { color:var(--crit); border-color:var(--crit) }
.btns button:disabled { opacity:.45; cursor:default }
h2 .btns.all, .banner .btns.all { margin-left:auto; font-weight:400 }
.hidden-list { margin-top:8px }
.legend span { display:inline-block; width:10px; height:10px; border-radius:2px; margin:0 4px 0 12px }
@media (max-width:640px) { .bar { flex-wrap:wrap; gap:8px } #live { width:100%; margin:0 } main { padding:16px 12px 40px } }
.carousel .car-track { display:grid; grid-template-columns:repeat(auto-fill, minmax(270px, 1fr)); gap:14px; align-items:start }
.machine .plan { display:flex; gap:6px; align-items:flex-start; color:var(--muted); font-size:12.5px; margin-top:4px }
.machine .plan .i { margin-top:2px }
.mcard.off .meters, .mcard.off .upd, .mcard.off .mmore, .mcard.off .muted.small[data-os] { display:none }
.mcard.off { opacity:.8 }
.machine.off:not(.mcard) table.spec, .machine.off:not(.mcard) .small.more, .machine.off:not(.mcard) .rb { display:none }
.grid.machines .machine.off:not(.mcard) { grid-column:1 / -1; opacity:.8 }
.grid.machines .machine.off:not(.mcard) .head { margin-bottom:0 }
.ph { display:flex; align-items:flex-end; gap:12px; margin:0 0 16px } .ph h1 { margin:0 } .ph p { margin:3px 0 0; color:var(--muted) }
.ph .grow { flex:1 }
.dwrap { display:grid; grid-template-columns:170px minmax(0, 1fr); gap:26px; align-items:start }
.toc { position:sticky; top:16px; display:flex; flex-direction:column; gap:2px }
.toc a { padding:6px 10px; border-radius:6px; color:var(--fg); text-decoration:none; font-size:13.5px }
.toc a:hover { background:var(--soft) } .toc a.on { background:color-mix(in srgb, var(--accent) 13%, transparent); color:var(--accent); font-weight:600 }
.dwrap section > h2:first-child { margin-top:0 } .dwrap section { scroll-margin-top:12px }
@media (max-width:900px) { .dwrap { grid-template-columns:1fr } .toc { position:static; flex-direction:row; flex-wrap:wrap } }
tr.folded td { color:var(--muted); font-size:12.5px }
table.runs td:nth-child(2), table.runs td:nth-child(3) { white-space:nowrap }
.carousel .mcard { display:flex; flex-direction:column; gap:10px; min-width:0 }
.carousel .mcard .head b { font-size:16px }
.carousel .mcard .head .badge { margin-left:auto }
.carousel .mcard.down { border-color:var(--crit); border-top:3px solid var(--crit) }
.carousel .mcard .upd { margin:0; padding-top:10px; border-top:1px solid var(--line) }
.carousel .mcard .upd .btns { flex-wrap:wrap }
.carousel .mcard .meters .m { grid-template-columns:56px 1fr 44px }
.meters .m.net { grid-template-columns:56px 1fr } .meters .m.net .nt { color:var(--fg); text-align:right; white-space:nowrap }
.mcard .bz { border-top:1px solid var(--line); padding-top:8px }
.mcard .bzh { display:flex; justify-content:space-between; align-items:baseline; margin-bottom:4px }
.mcard .acs { display:grid; grid-template-columns:repeat(3, minmax(0, 1fr)); gap:8px }
.mcard .ac .ach { display:flex; flex-direction:column; font-size:11.5px; line-height:1.3; color:var(--muted); white-space:nowrap; overflow:hidden; text-overflow:ellipsis }
.mcard .ac .ach .muted { font-size:10.5px }
.mcard .ac .ach span:first-child { color:var(--fg) }
.mcard .ac svg { display:block; width:100%; height:34px; margin-top:2px }
.mcard .ac .ln { stroke:var(--c); stroke-width:1.5; stroke-linejoin:round }
.mcard .ac .fill { fill:color-mix(in srgb, var(--c) 22%, transparent) }
.mcard .ac.cpu { --c:var(--accent) } .mcard .ac.mem { --c:#a77bf3 } .mcard .ac.net { --c:var(--ok) }
.mcard.off .bz { display:none }
/* Backups tab (dash_backups.py), after Backrest: list on the left, the chosen backup on the right */
.bk-bts { display:grid; grid-template-columns:repeat(4, minmax(0, 1fr)); gap:12px; margin-bottom:14px }
.bk-bts.top { grid-template-columns:repeat(3, minmax(0, 1fr)) }
.bk-bt .bk-bt-v { font-size:20px; font-weight:600; margin:2px 0; font-variant-numeric:tabular-nums }
.bk-bt.bad { border-top:3px solid var(--crit) } .bk-bt.ok { border-top:3px solid var(--ok) }
.bk-bwrap { display:grid; grid-template-columns:290px minmax(0, 1fr); gap:16px; align-items:start }
.bk-bl { position:sticky; top:16px; display:flex; flex-direction:column; gap:2px; background:var(--card);
  border:1px solid var(--line); border-radius:var(--radius); padding:8px; box-shadow:var(--shadow) }
.bk-bl-group { display:flex; gap:6px; align-items:center; font-size:11.5px; text-transform:uppercase; letter-spacing:.04em;
  color:var(--muted); padding:10px 8px 4px }
.bk-bl-item { display:grid; grid-template-columns:10px 1fr auto; gap:9px; align-items:center; padding:7px 8px; border-radius:6px;
  color:var(--fg); text-decoration:none }
.bk-bl-item:hover { background:var(--soft) }
.bk-bl-item.on { background:color-mix(in srgb, var(--accent) 14%, transparent) }
.bk-bl-name { display:flex; flex-direction:column; min-width:0; font-size:13.5px; line-height:1.3 }
.bk-bl-name .small { font-size:11.5px }
.bk-sdot { width:9px; height:9px; border-radius:50%; background:var(--ok) }
.bk-sdot.failed, .bk-sdot.late { background:var(--crit) } .bk-sdot.running { background:var(--warn-solid) } .bk-sdot.info { background:var(--muted) }
.bk-bl-dots { display:flex; gap:3px }
.bk-bd { display:block; width:7px; height:16px; border-radius:2px; background:var(--ok); opacity:.85 }
.bk-bd.failed { background:var(--crit) } .bk-bd.none { background:var(--line); opacity:.6 }
.bk-bdetail { display:flex; flex-direction:column; gap:14px; min-width:0 }
.bk-bdetail .bk-bts { margin:0 }
.bk-title { font-size:20px; font-weight:600; margin:0 0 4px; display:flex; gap:10px; align-items:center }
.bk-bdetail .sub { font-weight:600; margin-bottom:10px }
.bk-bchart { display:flex; gap:10px; align-items:flex-end; height:150px; padding-top:4px }
.bk-bcol { flex:1; display:flex; flex-direction:column; align-items:center; justify-content:flex-end; height:100%; min-width:0 }
.bk-bbar { width:100%; max-width:46px; border-radius:4px 4px 0 0; background:linear-gradient(var(--accent), color-mix(in srgb, var(--accent) 55%, transparent)) }
.bk-bbar.failed { background:var(--crit) }
.bk-bval { font-size:11px; color:var(--muted); margin-bottom:3px; white-space:nowrap }
.bk-bday { font-size:11px; color:var(--muted); margin-top:4px; white-space:nowrap }
.bk-ops { display:flex; flex-direction:column }
.bk-op { display:grid; grid-template-columns:20px 1fr; gap:10px; padding:10px 2px; border-top:1px solid var(--line) }
.bk-op:first-child { border-top:0 }
.bk-op > .i { color:var(--ok); margin-top:2px } .bk-op.failed > .i { color:var(--crit) }
.bk-op-text { margin-top:2px; overflow-wrap:anywhere }
@media (max-width:1000px) { .bk-bwrap { grid-template-columns:1fr } .bk-bl { position:static } .bk-bts { grid-template-columns:1fr 1fr } }
.list-view .mcard .acs, [data-view="list"] .mcard .acs { grid-template-columns:repeat(3, minmax(90px, 160px)) }
.carousel .mmore summary { list-style:none; cursor:pointer; color:var(--accent); font-weight:500; font-size:13px;
  display:flex; align-items:center; gap:6px }
.carousel .mmore summary::-webkit-details-marker { display:none }
.carousel .mmore summary::before { content:"▸"; transition:transform .2s }
.carousel .mmore[open] summary::before { transform:rotate(90deg) }
.carousel .mmore[open] summary { margin-bottom:8px }
.carousel .mmore table.spec { margin-top:0 }
.stats-row { display:grid; grid-template-columns:repeat(auto-fit, minmax(200px, 1fr)); gap:16px; margin:20px 0 0 }
.stats-row .stat { padding:16px 20px }
.stats-row .stat-label { font-size:11px; font-weight:600; text-transform:uppercase; letter-spacing:.04em; color:var(--muted) }
.stats-row .stat-value { font-size:28px; font-weight:600; line-height:1.2; margin:4px 0 2px; font-variant-numeric:tabular-nums }
.stats-row .stat.ok { box-shadow:inset 0 3px 0 var(--ok), var(--shadow) }
.stats-row .stat.warning { box-shadow:inset 0 3px 0 var(--warn-solid), var(--shadow) }
.stats-row .stat.critical { box-shadow:inset 0 3px 0 var(--crit), var(--shadow) }
.stats-row .stat.info { box-shadow:inset 0 3px 0 var(--accent), var(--shadow) }
.stats-row .stat.critical .stat-value { color:var(--crit) }
.stats-row .stat.warning .stat-value { color:var(--warn) }
.grid.shortcuts { grid-template-columns:repeat(auto-fill, minmax(min(100%, 280px), 1fr)) }
.scard { display:flex; flex-direction:column; gap:10px; color:inherit; text-decoration:none }
.scard:hover { border-color:var(--accent) }
.scard .head { display:flex; gap:12px; align-items:center }
.scard .head b { font-size:15.5px }
.scard .url { overflow:hidden; text-overflow:ellipsis; white-space:nowrap }
.scard .on { display:flex; flex-wrap:wrap; gap:6px; align-items:center }
.grid.workers { grid-template-columns:repeat(auto-fill, minmax(min(100%, 300px), 1fr)); gap:16px }
.wcard .head { display:flex; gap:12px; align-items:center; margin-bottom:14px }
.wcard .head .badge { margin-left:auto }
.wcard .who { min-width:0 }
.wcard .who .small { white-space:nowrap; overflow:hidden; text-overflow:ellipsis }
.wcard .avatar { width:40px; height:40px; flex-shrink:0; border-radius:6px; display:grid; place-items:center; background:color-mix(in srgb, var(--accent) 14%, transparent); color:var(--accent); font-weight:600; font-size:14px }
.wcard .wnums { display:grid; grid-template-columns:repeat(4, 1fr); gap:8px; margin-bottom:12px }
.wcard .wnums b { display:block; font-size:18px; font-weight:600; font-variant-numeric:tabular-nums }
.wcard .wnums span { display:block; font-size:11px; text-transform:uppercase; letter-spacing:.04em; color:var(--muted) }
.wcard .meter { margin:0 0 8px }
td a { color:var(--accent); text-decoration:none }
td a:hover { text-decoration:underline }
.tabs { display:inline-flex; gap:2px; padding:3px; background:var(--soft); border:1px solid var(--line); border-radius:8px }
.tabs a { border:0; border-radius:6px; padding:4px 12px; color:var(--muted); font-weight:500 }
.tabs a.on { background:var(--card); color:var(--fg); border:0; box-shadow:0 1px 2px rgba(0,0,0,.08) }
code { font-size:12.5px; background:var(--soft); border:1px solid var(--line); border-radius:4px; padding:1px 5px }
.seg { display:inline-flex; border:1px solid var(--line); border-radius:999px; background:var(--card); overflow:hidden }
.seg button { font:inherit; font-size:13px; font-weight:500; border:0; border-left:1px solid var(--line); background:none;
  color:var(--muted); padding:5px 12px; cursor:pointer; display:inline-flex; align-items:center; gap:6px; white-space:nowrap }
.seg button:first-child { border-left:0 }
.seg button:hover { background:var(--soft); color:var(--fg) }
.seg button:focus-visible { outline:2px solid var(--accent); outline-offset:-2px; border-radius:999px }
.seg button[aria-pressed=true] { background:color-mix(in srgb, var(--accent) 14%, transparent); color:var(--accent) }
h2 .seg { margin-left:auto; text-transform:none; letter-spacing:normal } h2 .seg .i { color:inherit }
.carousel .mcard .who, .carousel .mcard .act { display:flex; flex-direction:column; gap:6px; min-width:0 }
.carousel[data-view=list] .car-track { display:block; padding:0; overflow:hidden; border:1px solid var(--line);
  border-radius:var(--radius); background:var(--card); box-shadow:var(--shadow) }
.carousel[data-view=list] .mcard { display:grid; grid-template-columns:minmax(170px, 1fr) minmax(200px, 1.2fr) minmax(280px, 1.7fr);
  gap:8px 18px; align-items:center; padding:14px 20px; border:0; border-bottom:1px solid var(--line); border-radius:0; box-shadow:none }
.carousel[data-view=list] .mcard:last-child { border-bottom:0 }
.carousel[data-view=list] .mcard.down { background:var(--crit-bg) }
.carousel[data-view=list] .mcard .head .badge { margin-left:0 }
.carousel[data-view=list] .mcard .upd { padding:0; border:0 }
.carousel[data-view=list] .mmore { grid-column:1 / -1 }
.carousel[data-view=list] .mmore table.spec { max-width:640px }
@media (max-width:1180px) { .carousel[data-view=list] .mcard { grid-template-columns:1fr 1fr }
  .carousel[data-view=list] .mcard .act { grid-column:1 / -1 } }
@media (max-width:640px) { .carousel[data-view=list] .mcard { grid-template-columns:1fr } }
.pulse { display:flex; flex-wrap:wrap; gap:6px 22px; align-items:center; padding:12px 20px; border:1px solid var(--line);
  border-radius:var(--radius); background:var(--card); box-shadow:var(--shadow); color:var(--muted); font-variant-numeric:tabular-nums }
.pulse b { color:var(--fg) } .pulse .warmish, .pulse .warmish b { color:var(--warn) }
a.pulse { text-decoration:none; margin-top:16px } a.pulse:hover { border-color:var(--accent) }
.pulse-go { margin-left:auto; color:var(--accent); font-weight:500 }
main > h2:first-child { margin-top:4px }
.btools { display:flex; flex-wrap:wrap; gap:10px; align-items:center; justify-content:space-between; margin-bottom:12px }
.btools .seg { max-width:100%; overflow-x:auto }
#board-filter { font:inherit; width:min(280px, 100%); padding:6px 12px; border:1px solid var(--line); border-radius:6px;
  background:var(--card); color:var(--fg) }
#board-filter:focus { outline:none; border-color:var(--accent) }
.board { display:grid; grid-template-columns:repeat(var(--bcols, 4), minmax(0, 1fr)); gap:14px; margin-top:14px; align-items:start }
.bcol { display:flex; flex-direction:column; gap:10px; min-width:0; padding:12px; border:1px solid var(--line);
  border-radius:var(--radius); background:var(--soft) }
.bcol h3 { margin:0 0 2px; font-size:12px; font-weight:600; text-transform:uppercase; letter-spacing:.04em; display:flex; gap:8px; align-items:center }
.bdot { width:9px; height:9px; border-radius:50%; background:var(--muted) }
.bdot.waiting { background:var(--warn-solid) } .bdot.running { background:var(--accent) } .bdot.review { background:var(--ok) }
.bcard { display:flex; flex-direction:column; gap:6px; padding:12px; border:1px solid var(--line); border-radius:var(--radius);
  background:var(--card); box-shadow:var(--shadow); text-decoration:none; overflow-wrap:anywhere }
.bcard:hover { border-color:var(--accent) } .bcard[hidden] { display:none }
.bcard.waiting { border-left:3px solid var(--warn-solid) }
.btop { display:flex; gap:8px; align-items:center; font-size:12px }
.btop .muted { min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap }
.bkind { flex-shrink:0; padding:1px 6px; border-radius:4px; background:var(--soft); font-size:10.5px; font-weight:600; text-transform:uppercase; letter-spacing:.04em }
.bage { margin-left:auto; color:var(--muted); white-space:nowrap; font-variant-numeric:tabular-nums } .bcard.waiting .bage { color:var(--warn); font-weight:600 }
.btext { font-size:13px; color:var(--muted); display:-webkit-box; -webkit-line-clamp:3; -webkit-box-orient:vertical; overflow:hidden }
.bchips { display:flex; flex-wrap:wrap; gap:6px }
.bpct { display:grid; grid-template-columns:1fr auto; gap:8px; align-items:center; font-size:12px }
.bempty { margin:2px 0 } .bmore { color:var(--accent); text-decoration:none }
@media (max-width:1180px) { .board { grid-template-columns:repeat(2, minmax(0, 1fr)) } }
@media (max-width:640px) { .board { grid-template-columns:1fr } }
.navpos button { padding:5px 9px }
@media (max-width:760px) { header { height:auto } .bar { flex-wrap:wrap; gap:4px 12px; padding:8px 12px }
  nav { order:3; width:100%; overflow-x:auto; scrollbar-width:none } nav a { flex-shrink:0; padding:8px 10px }
  #live { width:auto; margin-left:auto } .navpos { display:none } }
@media (min-width:761px) {
  html[data-nav=left] body { padding-left:212px } html[data-nav=right] body { padding-right:212px }
  html:not([data-nav=top]) header { position:fixed; top:0; bottom:0; width:212px; height:auto; border:0; overflow-y:auto }
  html[data-nav=left] header { left:0; border-right:1px solid var(--line) }
  html[data-nav=right] header { right:0; border-left:1px solid var(--line) }
  html:not([data-nav=top]) .bar { flex-direction:column; align-items:stretch; min-height:100%; padding:18px 12px; gap:12px }
  html:not([data-nav=top]) .brand { padding:0 10px 4px; font-size:15px }
  html:not([data-nav=top]) nav { flex-direction:column; gap:2px }
  html:not([data-nav=top]) nav a { padding:9px 10px; gap:10px }
  html:not([data-nav=top]) nav a.on { border-radius:6px; background:color-mix(in srgb, var(--accent) 12%, transparent); box-shadow:inset 3px 0 0 var(--accent) }
  html[data-nav=right] nav a.on { box-shadow:inset -3px 0 0 var(--accent) }
  html:not([data-nav=top]) #live { margin:auto 0 0; padding:0 10px }
  html:not([data-nav=top]) .navpos { align-self:flex-start; margin-left:10px }
}
"""


# Refreshes the live numbers (machines, backups, security) every minute while the page is visible, and reloads the
# overview every 5 minutes for new check results. Only reads this server's own /api addresses.
APP_JS = """(function () {
  var live = document.getElementById("live");
  function get(url) { return fetch(url, { cache: "no-store" }).then(function (r) { return r.ok ? r.json() : null; }); }
  function put(root, key, value) {
    root.querySelectorAll('[data-k="' + key + '"]').forEach(function (el) {
      if (value !== null && value !== undefined) el.textContent = value;
    });
  }
  function machines() {
    if (!document.querySelector("[data-m]")) return Promise.resolve();
    return get("/api/machines").then(function (d) {
      if (!d) return;
      (d.machines || []).forEach(function (m) {
        var card = document.querySelector('[data-m="' + CSS.escape(m.name) + '"]');
        if (!card) return;
        card.classList.toggle("down", !m.up && !m.off);
        card.classList.toggle("off", !m.up && !!m.off);
        var up = card.querySelector("[data-up]");
        if (up) {
          up.textContent = m.up ? "up" : m.off ? "on demand" : "down";
          up.className = "badge " + (m.up ? "up" : m.off ? "info" : "down");
        }
        var pw = card.querySelector("[data-pwr]");
        if (pw) pw.hidden = !m.off && !pw._starting;
        if (pw && m.up) { pw._starting = false; pw.hidden = true; }
        if (!m.up) { if (m.off) put(card, "sub", "on demand"); return; }
        ["sub", "net_down", "net_up", "cpu_pct", "load_1m", "mem_used_gb", "mem_total_gb", "mem_used_pct", "drives", "ai_gpu", "disk_used_pct", "disk_free_gb", "temp_max_f",
         "containers_running", "containers_total", "ai_gpu_use", "ai_gpu_temp_f", "ai_gpu_w", "ai_vram_used", "ai_vram_total",
         "ai_models", "ai_in", "ai_out", "ai_requests", "ai_tok_s"].forEach(function (k) { put(card, k, m[k]); });
        card.querySelectorAll("[data-bar]").forEach(function (bar) {
          var v = m[bar.dataset.bar];
          if (typeof v !== "number") return;
          bar.style.width = Math.max(0, Math.min(100, v)) + "%";
          bar.className = v >= 90 ? "hot" : v >= 75 ? "warmish" : "";
        });
        (m.disks || []).forEach(function (d) {
          put(card, "disk_used_pct:" + d.mount, d.used_pct); put(card, "disk_used_gb:" + d.mount, d.used_gb);
        });
        var t = card.querySelector('[data-k="temp_max_f"]');
        if (t && m.temp_max_f) t.className = m.temp_max_f >= 167 ? "hot" : m.temp_max_f >= 149 ? "warmish" : "";
      });
      (d.backups || []).forEach(function (b) {
        var row = document.querySelector('[data-b="' + CSS.escape(b.machine + "|" + b.name) + '"]');
        var table = document.getElementById("backups");
        if (!row && table) {
          var sched = JSON.parse(table.dataset.schedules || "{}")[b.name];
          row = table.insertRow(-1);
          row.dataset.b = b.machine + "|" + b.name;
          [b.name, b.machine, sched || "—"].forEach(function (t, i) {
            var c = row.insertCell(-1); c.textContent = t; if (i === 1) c.className = "muted";
          });
          var c = row.insertCell(-1);
          c.innerHTML = '<span data-state></span> <span class="muted small" data-k="ago"></span>';
        }
        if (!row) return;
        var s = row.querySelector("[data-state]");
        if (s) { s.textContent = b.text; s.className = "badge " + b.state; }
        put(row, "ago", b.ago);
      });
    });
  }
  function security() {
    if (!document.querySelector("[data-s]")) return Promise.resolve();
    return get("/api/security").then(function (d) {
      if (!d) return;
      var unknown = 0, readable = (d.machines || []).some(function (m) { return m.ok; });
      (d.machines || []).forEach(function (m) { unknown += (m.unknown_logins || []).length; });
      var set = function (k, v) {
        var el = document.querySelector('[data-s="' + k + '"]'); if (el) el.textContent = readable ? v : "—";
      };
      set("unknown", unknown);
      set("ssh", (d.ssh_blocked_24h || 0).toLocaleString());
      set("scans", (d.scans_24h || 0).toLocaleString());
      set("failed", (d.failed_24h || 0).toLocaleString());
      var u = document.querySelector('[data-s="unknown"]');
      if (u) u.className = unknown ? "hot" : "";
    });
  }
  function tick() {
    if (document.hidden) return;
    Promise.all([machines(), security()]).then(function () {
      if (live) live.textContent = "live numbers " + new Date().toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
    }).catch(function () { if (live) live.textContent = "live numbers unavailable"; });
  }
  // Updates: status on load, every 5 s while an update runs or a restart is planned. Restart asks for a second click.
  // "All" buttons act on every machine card that has update buttons.
  // The row with Update all / Restart all (the banner's Check again row has the same classes, so find it by a button).
  var allBox = (document.querySelector("[data-all]") || {}).parentNode || null;
  function refreshAll() {
    if (!allBox) return;
    var boxes = Array.prototype.slice.call(document.querySelectorAll("[data-upd]"));
    var planned = boxes.some(function (b) { return b._restart; });
    var busy = boxes.some(function (b) { return b._busy; });
    var set = function (act, prop, v) { var b = allBox.querySelector('[data-all="' + act + '"]'); if (b) b[prop] = v; };
    set("restart", "hidden", planned);
    set("restart-cancel", "hidden", !planned);
    set("update", "disabled", busy);
  }
  // After a button: ask every 2 s (skipping the server's cache) until the action shows as running, follow it while
  // it runs, and when it has finished run the server check again so problems and update lines match; the page
  // reloads when that check is done. An action that finishes before it's ever seen running counts as done after 20 s.
  var refreshing = false;
  function refreshPage(why) {
    if (refreshing) return;
    refreshing = true;
    if (live) live.textContent = why + " · refreshing the check…";
    // The check is started without waiting: look for it running (6 s at most) before waiting for it to end.
    var started = Date.now();
    function seen() {
      get("/api/check").then(function (d) {
        if (d && d.running) return check ? waitCheck() : setTimeout(function () { location.reload(); }, 20000);
        if (Date.now() - started < 6000) return setTimeout(seen, 1000);
        location.reload();   // it already finished (a quick check) or couldn't start
      });
    }
    post("/api/check", {}).then(seen).catch(function () { location.reload(); });
  }
  function updates(box, fresh) {
    var name = box.dataset.upd;
    return get("/api/updates?m=" + encodeURIComponent(name) + (fresh ? "&fresh=1" : "")).then(function (d) {
      if (!d) return;
      // After a planned restart the machine can't answer while it boots: say so and keep asking (5 min at most).
      // (a planned power-off is followed by "off", not by a boot: nothing to wait for)
      if (d.restart_at && d.shutdown_mode !== "poweroff") box._restartAt = d.restart_at * 1000;
      if (d.state === "down" && box._restartAt && Date.now() - box._restartAt < 300000) {
        d = { text: "restarting…", state: "running", detail: "", busy: true, retry: 10000 };
      } else if (!d.restart_at) {
        box._restartAt = null;
      }
      var t = box.querySelector("[data-ut]");
      t.textContent = d.text; t.className = "badge " + d.state;
      var ud = box.querySelector("[data-ud]");
      ud.textContent = d.short || d.detail || ""; ud.title = d.detail || "";
      box._off = !!d.off;
      box.querySelector('[data-act="update"]').disabled = d.busy || box._off;
      box.querySelector('[data-act="restart"]').disabled = box._off;
      box.querySelector('[data-act="restart"]').hidden = !!d.restart_at;
      box.querySelector('[data-act="restart-cancel"]').hidden = !d.restart_at;
      box.querySelector('[data-act="restart-cancel"]').textContent = d.shutdown_mode === "poweroff" ? "Cancel power off" : "Cancel restart";
      var po = box.querySelector('[data-act="poweroff"]');
      if (po) { po.hidden = !!d.restart_at; po.disabled = box._off; }
      var sl = box.querySelector('[data-act="sleep"]');
      if (sl) { sl.hidden = !!d.restart_at; sl.disabled = box._off; }
      box._restart = !!d.restart_at; box._busy = d.busy && !d.restart_at;
      refreshAll();
      clearTimeout(box._poll);
      if (d.busy) {
        box._sawBusy = true; box._watchUntil = 0;
        box._poll = setTimeout(function () { updates(box, true); }, d.retry || 3000);
      } else if (box._watchUntil && Date.now() < box._watchUntil) {
        box._poll = setTimeout(function () { updates(box, true); }, 2000);
      } else if (box._sawBusy || box._watchUntil) {
        box._sawBusy = false; box._watchUntil = 0;
        refreshPage(name + ": " + d.text);
      }
    });
  }
  function send(box, action) {
    box._watchUntil = action === "restart-cancel" ? 0 : Date.now() + 20000;
    return fetch("/api/updates", { method: "POST", headers: { "Content-Type": "application/json" },
                                   body: JSON.stringify({ machine: box.dataset.upd, action: action }) })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        var t = box.querySelector("[data-ut]");
        if (d.error) { t.textContent = d.error; t.className = "badge failed"; }
        return d;
      })
      .catch(function () { return {}; })
      .then(function (d) { return updates(box, true).then(function () { return d; }, function () { return d; }); });
  }
  // Restart / Power off found work running on the machine: show it, and only the person can say "anyway".
  function askWork(box, action, work) {
    var old = box.querySelector(".workask");
    if (old) old.remove();
    var verb = action === "poweroff" ? "Power off" : action === "sleep" ? "Sleep" : "Restart";
    var ask = document.createElement("div");
    ask.className = "workask";
    var head = document.createElement("b");
    head.textContent = "Still running on " + box.dataset.upd + ":";
    var list = document.createElement("ul");
    work.forEach(function (w) { var li = document.createElement("li"); li.textContent = w; list.appendChild(li); });
    var row = document.createElement("div");
    row.className = "btns";
    var go = document.createElement("button");
    go.textContent = verb + " anyway";
    go.className = "danger";
    var keep = document.createElement("button");
    keep.textContent = "Keep it on";
    go.addEventListener("click", function () {
      go.disabled = keep.disabled = true;
      send(box, action + "-force").then(function () { ask.remove(); });
    });
    keep.addEventListener("click", function () { ask.remove(); });
    row.appendChild(go); row.appendChild(keep);
    ask.appendChild(head); ask.appendChild(list); ask.appendChild(row);
    box.appendChild(ask);
  }
  // Restart asks for a second click within 5 seconds.
  function confirmed(button, label) {
    if (button.classList.contains("confirm")) return true;
    var plain = button.textContent;
    button.classList.add("confirm"); button.textContent = label;
    setTimeout(function () { button.classList.remove("confirm"); button.textContent = plain; }, 5000);
    return false;
  }
  function reset(button, plain) { button.disabled = false; button.classList.remove("confirm"); button.textContent = plain; }
  document.querySelectorAll("[data-upd]").forEach(function (box) {
    box.querySelectorAll("[data-act]").forEach(function (b) {
      var plain = b.textContent;
      b.addEventListener("click", function () {
        if (b.dataset.act === "restart" && !confirmed(b, "Restart " + box.dataset.upd + "?")) return;
        if (b.dataset.act === "poweroff" && !confirmed(b, "Switch " + box.dataset.upd + " off?")) return;
        if (b.dataset.act === "sleep" && !confirmed(b, "Put " + box.dataset.upd + " to sleep?")) return;
        b.disabled = true;
        var action = b.dataset.act;
        send(box, action).then(function (d) {
          reset(b, plain);
          if (d && Array.isArray(d.work) && d.work.length && (action === "restart" || action === "poweroff" || action === "sleep")) askWork(box, action, d.work);
        });
      });
    });
    updates(box);
  });
  if (allBox) allBox.querySelectorAll("[data-all]").forEach(function (b) {
    var plain = b.textContent;
    b.addEventListener("click", function () {
      var action = b.dataset.all;
      if (action === "restart" && !confirmed(b, "Restart every machine?")) return;
      var boxes = Array.prototype.slice.call(document.querySelectorAll("[data-upd]")).filter(function (box) {
        if (box.dataset.solo && action !== "restart-cancel") return false;   // the gaming PC: only its own buttons
        return action === "restart-cancel" ? box._restart : action === "update" ? !box._busy && !box._restart && !box._off : !box._restart && !box._off;
      });
      b.disabled = true;
      if (action === "update") {
        Promise.all(boxes.map(function (box) { return send(box, action); })).then(function () { reset(b, plain); });
        return;
      }
      var dir = action === "restart" ? 1 : -1;
      boxes.sort(function (x, y) { return dir * (x.dataset.order - y.dataset.order); });
      boxes.reduce(function (chain, box) { return chain.then(function () { return send(box, action); }); },
                   Promise.resolve()).then(function () { reset(b, plain); });
    });
  });
  // Power on (on-demand machines): asks the BMC (or sends Wake-on-LAN) through backupbox, then checks every 10 s until the machine answers.
  document.querySelectorAll("[data-pwr]").forEach(function (box) {
    var b = box.querySelector("[data-pwr-on]");
    b.addEventListener("click", function () {
      b.disabled = true; b.textContent = "starting…";
      post("/api/power", { machine: box.dataset.pwr }).then(function (d) {
        if (d.error) { b.textContent = d.error; b.disabled = false; return; }
        box._starting = true;
        b.textContent = d.sent ? "starting… (about a minute)" : "already on";
        var tries = 0, wait = setInterval(function () {
          machines().then(function () {
            if (!box._starting) { clearInterval(wait); refreshPage(box.dataset.pwr + " is on"); return; }
            if (++tries > 18) { clearInterval(wait); b.disabled = false; b.textContent = "Power on"; }
          });
        }, 10000);
      }).catch(function () { b.disabled = false; b.textContent = "Power on"; });
    });
  });
  function post(url, body) {
    return fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })
      .then(function (r) { return r.json(); });
  }
  // Check again: runs the server check now; the page reloads when it's done.
  var check = document.querySelector("[data-check]");
  function waitCheck() {
    check.disabled = true; check.textContent = "checking…";
    get("/api/check").then(function (d) {
      if (d && d.running) setTimeout(waitCheck, 5000); else location.reload();
    });
  }
  if (check) {
    get("/api/check").then(function (d) { if (d && d.running) waitCheck(); });
    check.addEventListener("click", function () {
      post("/api/check", {}).then(function (d) {
        if (d.error) { check.textContent = d.error; return; }
        waitCheck();
      });
    });
  }
  document.querySelectorAll("[data-approve]").forEach(function (b) {
    b.addEventListener("click", function () {
      b.disabled = true;
      post("/api/changes", { machine: b.dataset.approve }).then(function (d) {
        if (d.error) { b.textContent = d.error; return; }
        b.textContent = "Approved, checking again…";
        setTimeout(function () { location.reload(); }, 30000);
      });
    });
  });
  document.querySelectorAll("[data-hide], [data-unhide]").forEach(function (b) {
    b.addEventListener("click", function () {
      b.disabled = true;
      var hide = b.hasAttribute("data-hide");
      post("/api/hide", { key: b.dataset.hide || b.dataset.unhide, hide: hide,
                          detail: hide ? JSON.parse(b.dataset.detail) : null })
        .then(function () { location.reload(); });
    });
  });
  tick();
  setInterval(tick, 60000);
  document.addEventListener("visibilitychange", tick);
  if (location.pathname === "/") setInterval(function () {   // not while editing (Settings edit mode or its side panel)
    if (!document.hidden && !document.body.classList.contains("editing") && !document.querySelector(".spanel.show")) location.reload();
  }, 300000);
  // Details: the section menu follows the page
  var toc = document.querySelectorAll(".toc a");
  if (toc.length && "IntersectionObserver" in window) {
    var obs = new IntersectionObserver(function (es) {
      es.forEach(function (en) {
        if (en.isIntersecting) toc.forEach(function (a) { a.classList.toggle("on", a.getAttribute("href") === "#" + en.target.id); });
      });
    }, { rootMargin: "-15% 0px -75% 0px" });
    document.querySelectorAll(".dwrap section[id]").forEach(function (s) { obs.observe(s); });
  }
})();
(function () {
  // Two choices kept in this browser (cookies the server reads, so a page opens in the right layout at once).
  function keep(name, value) { document.cookie = name + "=" + value + "; path=/; max-age=31536000; samesite=lax"; }
  function choose(attr, use) {
    var all = document.querySelectorAll("[" + attr + "]");
    all.forEach(function (b) {
      b.addEventListener("click", function () {
        all.forEach(function (o) { o.setAttribute("aria-pressed", String(o === b)); });
        use(b.getAttribute(attr));
        window.dispatchEvent(new Event("resize"));   // the carousel counts its cards again
      });
    });
  }
  choose("data-nav-to", function (v) { document.documentElement.dataset.nav = v; keep("dash_nav", v); });
  choose("data-view-to", function (v) {
    document.querySelectorAll("[data-carousel]").forEach(function (c) { c.dataset.view = v; });
    keep("dash_machines", v);
  });
  function text(url) {
    return fetch(url, { cache: "no-store" }).then(function (r) { if (!r.ok) throw new Error(r.status); return r.text(); });
  }
  // The Summary's one-line count.
  var strip = document.querySelector("[data-pulse]");
  function pulse() {
    if (!document.hidden) text("/board/pulse").then(function (h) { strip.innerHTML = h; }).catch(function () {});
  }
  if (strip) { pulse(); setInterval(pulse, 60000); }
  // The Board: refreshed every 15 s; the filters apply again after each refresh.
  var feed = document.getElementById("board-feed"), find = document.getElementById("board-filter"), kind = "all", last = "";
  if (!feed) return;
  function filter() {
    var q = find.value.trim().toLowerCase();
    feed.querySelectorAll(".bcol").forEach(function (col) {
      var any = false;
      col.querySelectorAll(".bcard").forEach(function (c) {
        c.hidden = (kind !== "all" && c.dataset.kind !== kind) || (q && c.textContent.toLowerCase().indexOf(q) < 0);
        any = any || !c.hidden;
      });
      col.querySelector(".bempty").hidden = any;
    });
  }
  function load() {
    if (document.hidden) return;
    text("/board/feed").then(function (h) { if (h !== last) { last = h; feed.innerHTML = h; filter(); } }).catch(function () {});
  }
  choose("data-kind-to", function (v) { kind = v; filter(); });
  find.addEventListener("input", filter);
  load(); setInterval(load, 15000);
  document.addEventListener("visibilitychange", load);
})();
(function () {
  // The Room: the list, the conversation and the side panel refresh every 10 s. What you opened stays open, and the
  // conversation stays at the bottom if you were there (otherwise "Latest" appears when something new comes in).
  var room = document.querySelector(".room");
  if (!room) return;
  var scroll = document.getElementById("room-scroll"), latest = document.getElementById("room-latest");
  var find = document.getElementById("thread-find"), form = document.getElementById("room-form"), last = {};
  function part(name) { return room.querySelector('[data-part="' + name + '"]'); }
  function atEnd() { return scroll.scrollHeight - scroll.scrollTop - scroll.clientHeight < 80; }
  function toEnd() { scroll.scrollTop = scroll.scrollHeight; latest.hidden = true; }
  function filter() {
    var q = find.value.trim().toLowerCase();
    part("threads").querySelectorAll("a").forEach(function (a) { a.hidden = !!q && a.textContent.toLowerCase().indexOf(q) < 0; });
  }
  function load(stick) {
    if (document.hidden) return Promise.resolve();
    return fetch("/room/feed?t=" + encodeURIComponent(room.dataset.view), { cache: "no-store" }).then(function (r) {
      if (!r.ok) throw new Error(r.status);
      return r.text();
    }).then(function (html) {
      var t = document.createElement("template"), end = stick || atEnd();
      t.innerHTML = html;
      t.content.querySelectorAll("[data-part]").forEach(function (fresh) {
        var name = fresh.dataset.part, box = part(name);
        if (last[name] === fresh.innerHTML) return;
        var first = last[name] === undefined, open = {};
        last[name] = fresh.innerHTML;
        box.querySelectorAll("details[open]").forEach(function (d) { open[d.dataset.key] = true; });
        box.replaceChildren.apply(box, Array.prototype.slice.call(fresh.childNodes));
        box.querySelectorAll("details").forEach(function (d) { if (open[d.dataset.key]) d.open = true; });
        if (name === "feed") { if (end) toEnd(); else if (!first) latest.hidden = false; }
      });
      filter();
    }).catch(function () {});
  }
  find.addEventListener("input", filter);
  latest.addEventListener("click", toEnd);
  scroll.addEventListener("scroll", function () { if (atEnd()) latest.hidden = true; });
  var opener = document.getElementById("threads-open");
  opener.addEventListener("click", function () {
    opener.setAttribute("aria-expanded", String(room.classList.toggle("list-open")));
  });
  toEnd(); load();
  setInterval(load, 10000);
  document.addEventListener("visibilitychange", function () { load(); });
  if (!form) return;
  var box = document.getElementById("room-text"), button = form.querySelector("[type=submit]");
  var draft = "room-draft-" + room.dataset.view;
  function grow() { box.style.height = "auto"; box.style.height = Math.min(box.scrollHeight, 180) + "px"; }
  function typed() {
    box.setCustomValidity(""); grow();
    try { sessionStorage.setItem(draft, box.value); } catch (e) {}
  }
  try { box.value = sessionStorage.getItem(draft) || ""; } catch (e) {}
  grow();
  function send() {
    var text = box.value.trim();
    if (!text || button.disabled) return;
    button.disabled = true;
    fetch("/api/room", { method: "POST", headers: { "Content-Type": "application/json" },
                         body: JSON.stringify({ text: form.dataset.about + text }) })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        button.disabled = false;
        if (d.error) { box.setCustomValidity(d.error); box.reportValidity(); return; }
        box.value = ""; typed(); load(true);
      })
      .catch(function () { button.disabled = false; box.setCustomValidity("couldn't send"); box.reportValidity(); });
  }
  form.addEventListener("submit", function (e) { e.preventDefault(); send(); });
  box.addEventListener("keydown", function (e) {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); }
  });
  box.addEventListener("input", typed);
  form.querySelectorAll("[data-at]").forEach(function (b) {
    b.addEventListener("click", function () {
      if (box.value.indexOf(b.dataset.at.trim()) < 0) box.value = b.dataset.at + box.value;
      typed(); box.focus();
    });
  });
})();
"""


ROOM_CSS = """
body{display:flex;flex-direction:column;height:100vh;height:100dvh}
main{flex:1;min-height:0;width:100%;max-width:none;padding:0}
.room{display:grid;grid-template-columns:270px minmax(0,1fr) 250px;height:100%}
.room h3{margin:18px 0 6px;font-size:11px;font-weight:600;text-transform:uppercase;letter-spacing:.04em;color:var(--muted)}
.threads,.about{overflow-y:auto;padding:14px 12px;background:var(--card)}
.threads{border-right:1px solid var(--line)}.about{border-left:1px solid var(--line);padding:0 16px 16px}
.threads h3{padding:0 8px}
#thread-find{width:100%;font:inherit;padding:7px 12px;margin-bottom:8px;border:1px solid var(--line);border-radius:6px;background:var(--bg);color:var(--fg)}
#thread-find:focus{outline:none;border-color:var(--accent)}
.threads a{display:grid;grid-template-columns:8px minmax(0,1fr);gap:1px 9px;align-items:center;padding:8px;border-radius:6px;text-decoration:none}
.threads a[hidden]{display:none}.threads a:hover{background:var(--soft)}
.threads a.on{background:color-mix(in srgb,var(--accent) 12%,transparent);box-shadow:inset 3px 0 0 var(--accent)}
.tt,.ts{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.tt{font-weight:500}.ts{grid-column:2;font-size:12px}
.tdot{width:8px;height:8px;border-radius:50%;background:var(--line)}
.tdot.ok{background:var(--ok)}.tdot.warning{background:var(--warn-solid)}.tdot.info{background:var(--accent)}
.tdot.running{background:var(--accent);box-shadow:0 0 0 3px color-mix(in srgb,var(--accent) 25%,transparent)}
.chat{position:relative;display:flex;flex-direction:column;min-width:0;min-height:0}
.chead{display:flex;gap:10px;align-items:center;padding:12px 24px;border-bottom:1px solid var(--line);background:var(--card)}
.chead b{font-size:15px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
#threads-open{display:none;border:1px solid var(--line);border-radius:6px;background:none;color:var(--fg);padding:5px 8px;cursor:pointer}
#room-scroll{flex:1;min-height:0;overflow-y:auto;padding:8px 24px 20px;outline:none}
#room-feed{display:flex;flex-direction:column;gap:20px;max-width:860px;margin:0 auto}
.day{display:flex;align-items:center;gap:12px;color:var(--muted);font-size:12px;margin-top:8px}
.day::before,.day::after{content:"";flex:1;height:1px;background:var(--line)}
.av{width:32px;height:32px;flex-shrink:0;border-radius:8px;display:grid;place-items:center;font-size:11.5px;font-weight:700;background:color-mix(in srgb,var(--ok) 16%,transparent);color:var(--ok)}
.av.claude{background:color-mix(in srgb,#8b5cf6 18%,transparent);color:#8b5cf6}
.av.error{background:var(--crit-bg);color:var(--crit)}
.msg{display:flex;gap:12px;min-width:0}.msg .in{flex:1;min-width:0}
.msg .who{display:flex;flex-wrap:wrap;gap:2px 8px;align-items:baseline;margin-bottom:3px}.msg .muted{font-size:12px}
.msg .when{margin-left:auto;white-space:nowrap}
.msg p{margin:0 0 6px;font-size:14px;line-height:1.55;overflow-wrap:anywhere}.msg ul{margin:0 0 6px;padding-left:20px;line-height:1.55}
.msg pre{max-height:420px}.msg.error .in p{color:var(--crit)}.msg a{color:var(--accent)}
.msg.you{flex-direction:column;align-items:flex-end;gap:3px}
.msg.you .bubble{max-width:min(600px,88%);padding:9px 14px;border-radius:14px 14px 4px 14px;background:color-mix(in srgb,var(--accent) 16%,var(--card))}
.msg.you .bubble > :last-child{margin-bottom:0}
.at{color:var(--accent);font-weight:500}
.tlink{color:var(--accent);text-decoration:none;font-weight:600}.tlink:hover{text-decoration:underline}
.msg .bchips{align-items:center;margin-bottom:8px}
.fold{margin:0 0 6px;border:1px solid var(--line);border-radius:8px;background:var(--card);overflow:hidden}
.fold summary{display:flex;gap:8px;align-items:center;padding:8px 12px;font-size:13px;font-weight:500;list-style:none}
.fold summary::-webkit-details-marker{display:none}.fold summary:hover{background:var(--soft)}
.fold summary::after{content:"";width:6px;height:6px;margin:-3px 3px 0 auto;border:solid var(--muted);border-width:0 1.5px 1.5px 0;transform:rotate(45deg)}
.fold[open] summary::after{transform:rotate(225deg);margin-top:3px}
.fold pre{margin:0;border:0;border-top:1px solid var(--line);border-radius:0;background:var(--bg)}
.okc{color:var(--ok)}
.note{display:flex;gap:8px;align-items:flex-start;color:var(--muted)}.note .av,.owed .av{width:20px;height:20px;border-radius:5px;font-size:9px}
.owed{display:flex;gap:8px;align-items:center}
.lab{align-self:center;max-width:100%;text-align:center;font-size:12px;color:var(--muted);padding:3px 12px;border-radius:12px;background:var(--soft);border:1px solid var(--line)}
#room-latest{position:absolute;bottom:130px;left:50%;transform:translateX(-50%);font:inherit;font-size:13px;padding:5px 14px;border-radius:999px;border:1px solid var(--accent);background:var(--card);color:var(--accent);cursor:pointer;box-shadow:0 2px 8px rgba(0,0,0,.2)}
#room-form{width:calc(100% - 48px);max-width:860px;margin:0 auto 16px;padding:10px 12px;border:1px solid var(--line);border-radius:12px;background:var(--card);box-shadow:var(--shadow)}
#room-form:focus-within{border-color:var(--accent)}
#room-text{display:block;width:100%;resize:none;border:0;outline:none;background:none;color:var(--fg);padding:4px;font:inherit;line-height:1.5}
#room-form .tools{display:flex;gap:6px;align-items:center;margin-top:6px}
#room-form .names{display:flex;gap:6px;min-width:0;flex:1;overflow-x:auto;scrollbar-width:none}#room-form .names button{flex-shrink:0}
#room-form button{font:inherit;font-size:12.5px;padding:4px 10px;border-radius:999px;border:1px solid var(--line);background:none;color:var(--muted);cursor:pointer}
#room-form button:hover{color:var(--accent);border-color:var(--accent)}
#room-form button[type=submit]{border-radius:8px;padding:6px 16px;background:var(--accent);border-color:var(--accent);color:#fff;font-weight:600}
#room-form button:disabled{opacity:.5}
.hint{margin-left:auto;margin-right:6px;white-space:nowrap}
kbd{font:inherit;font-size:11px;padding:1px 5px;border:1px solid var(--line);border-radius:4px;background:var(--soft)}
.about .now{display:grid;gap:4px;text-decoration:none;color:var(--muted)}.about .now b{color:var(--fg)}.about .now .warmish,.about .now .warmish b{color:var(--warn)}
.about dl{display:grid;grid-template-columns:auto 1fr;gap:5px 12px;margin:0 0 8px}.about dt{color:var(--muted)}.about dd{margin:0;overflow-wrap:anywhere}
.person{display:flex;gap:10px;align-items:center;margin:10px 0}.person > div{min-width:0;flex:1}.person .small{overflow-wrap:anywhere}
@media (max-width:1240px){.room{grid-template-columns:250px minmax(0,1fr)}.about{display:none}}
@media (max-width:900px){.room{grid-template-columns:minmax(0,1fr)}#threads-open{display:block}.chead{padding:8px 12px}
  .threads{display:none;position:absolute;z-index:3;inset:auto 0 0 0;border:0}.room{position:relative}.room.list-open .threads{display:block;top:45px}
  #room-scroll{padding:8px 12px 16px}#room-form{width:calc(100% - 24px);margin-bottom:12px}.hint{display:none}#room-form button[type=submit]{margin-left:auto}}
"""
