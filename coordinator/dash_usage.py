"""How much of the Claude and Codex plans is used (the laptop's workers/ai_usage.py, sent through the Room's
connection), for the Models tab and the Board: a bar per limit with when it resets, and Codex's tokens per day.
Reading it costs no tokens. Shown as stale when the laptop hasn't sent it for a while (off or asleep)."""
import datetime as dt
import time

from dash_base import badge, esc, icon

STALE = 30 * 60     # the laptop sends every 10 minutes
NEAR = 90           # percent used: the Board says so


def latest():
    from dash_live import room_con, room_mod
    try:
        return room_mod().usage(room_con())
    except Exception:
        return None, None


def until(ts, now=None):
    if not isinstance(ts, (int, float)):
        return ""
    s = ts - (now or time.time())
    if s <= 0:
        return "resets now"
    if s < 3600:
        return f"resets in {s / 60:.0f} min"
    if s < 86400:
        return f"resets in {s // 3600:.0f} h {s % 3600 / 60:.0f} min"
    return "resets " + dt.datetime.fromtimestamp(ts).strftime("%a %b %-d, %-I %p").replace(" 0", " ")


def limit_row(w, now=None):
    pct = w.get("used_pct") or 0
    cls = "hot" if pct >= NEAR else "warmish" if pct >= 70 else ""
    return (f'<div class="us-row"><div class="us-top"><span>{esc(w.get("name"))}</span><b>{pct:.0f}% used</b></div>'
            f'<span class="meter"><i class="{cls}" style="width:{max(0, min(100, pct)):.0f}%"></i></span>'
            f'<div class="muted small">{esc(until(w.get("resets"), now))}</div></div>')


def days_chart(days):
    days = [d for d in days or [] if isinstance(d.get("tokens"), int)][-14:]
    if not days:
        return ""
    top = max(d["tokens"] for d in days) or 1
    cols = "".join(f'<div class="bk-bcol" title="{esc(d["date"])}: {d["tokens"]:,} tokens"><div class="bk-bbar" '
                   f'style="height:{max(3, 100 * d["tokens"] / top):.0f}%"></div><div class="bk-bday">'
                   f'{esc(str(d["date"])[8:10])}</div></div>' for d in days)
    return f'<div class="muted small">Tokens per day</div><div class="bk-bchart us-chart">{cols}</div>'


def card(name, d, stale, now=None):
    if not isinstance(d, dict) or "error" in d:
        why = (d or {}).get("error") if isinstance(d, dict) else "not sent yet"
        return (f'<div class="card us-card"><div class="head"><b>{esc(name)}</b>{badge("unknown", "info")}</div>'
                f'<p class="muted small">{esc(why)}</p></div>')
    plan = f'<span class="muted small">{esc(d["plan"])} plan</span>' if d.get("plan") else ""
    top = max((w.get("used_pct") or 0 for w in d.get("limits") or []), default=0)
    state = badge("old numbers", "info") if stale else badge("nearly used up", "warning") if top >= NEAR else \
        badge("fine", "ok")
    return (f'<div class="card us-card"><div class="head"><b>{esc(name)}</b>{plan}<span class="grow"></span>{state}</div>'
            + "".join(limit_row(w, now) for w in d.get("limits") or []) + days_chart(d.get("days")) + "</div>")


def section(now=None):
    """The Models tab's "Plan use" heading and two cards."""
    now = now or time.time()
    u, at = latest()
    stale = not at or now - at > STALE
    when = "never sent" if not at else f"from the laptop, {esc(ago(at, now))}" + (" (off or asleep?)" if stale else "")
    if not u:
        return (f'<h2>{icon("gauge")}Plan use <span class="muted">{when}</span></h2><p class="muted">The laptop\'s room '
                "agent sends Claude's and Codex's plan use every 10 minutes (workers/ai_usage.py).</p>")
    return (f'<h2>{icon("gauge")}Plan use <span class="muted">{when} · reading it uses no tokens</span></h2>'
            f'<div class="grid us-grid">{card("Claude", u.get("claude"), stale, now)}{card("Codex", u.get("codex"), stale, now)}'
            f"</div><style>{CSS}</style>")


def ago(at, now):
    s = now - at
    return "just now" if s < 90 else f"{s / 60:.0f} min ago" if s < 3600 else f"{s / 3600:.0f} h ago"


def board_cards(card_fn, now=None):
    """A "waiting on you" card for each limit at NEAR% or more, so work goes to the workers before it runs out."""
    now = now or time.time()
    u, at = latest()
    if not u or not at or now - at > STALE:
        return []
    out = []
    for name in ("claude", "codex"):
        for w in (u.get(name) or {}).get("limits") or []:
            if (w.get("used_pct") or 0) >= NEAR:
                other = "codex or a free worker" if name == "claude" else "Claude or a free worker"
                out.append(card_fn("waiting", "usage", name, f'{name.title()} {w["name"].lower()}: {w["used_pct"]:.0f}% used',
                                   f"{until(w.get('resets'), now)} · hand the next tasks to {other}",
                                   dt.datetime.fromtimestamp(at).astimezone().isoformat(timespec="seconds"),
                                   [("plan", "warning")], "/models"))
    return out


def pulse_bit(now=None):
    """'Claude 10% · Codex 6%' for the Board's line: the fullest limit of each."""
    now = now or time.time()
    u, at = latest()
    if not u or not at or now - at > STALE:
        return ""
    bits = []
    for name in ("claude", "codex"):
        top = max(((w.get("used_pct") or 0) for w in (u.get(name) or {}).get("limits") or []), default=None)
        if top is not None:
            bits.append(f'<span class="{"warmish" if top >= NEAR else ""}">{name.title()} <b>{top:.0f}%</b></span>')
    return f'<a class="pulse-use" href="/models">{" ".join(bits)}</a>' if bits else ""


CSS = """
.us-grid { grid-template-columns:repeat(auto-fill, minmax(min(100%, 340px), 1fr)) }
.us-card .head { display:flex; gap:8px; align-items:center; margin-bottom:10px } .us-card .grow { flex:1 }
.us-row { margin:8px 0 12px } .us-top { display:flex; justify-content:space-between; margin-bottom:4px; font-size:13.5px }
.us-row .meter { width:100%; height:8px; display:block }
.us-chart { height:80px }
.pulse-use { color:inherit; text-decoration:none; display:inline-flex; gap:10px }
"""
