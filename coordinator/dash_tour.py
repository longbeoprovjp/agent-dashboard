"""The Settings tour: a few driver.js popups on Settings → Machines that say how machines join, what can be changed
here, and where the power buttons are (on Summary, not in Settings). Offered once per browser in a small card, never
started by itself; "Take the tour" in the Settings menu (a link to /settings/machines#tour) starts it any time.

driver.js 1.14.0 is vendored unchanged in vendor/driver.js/ (MIT, LICENSE there), served from /static/vendor/driver.js
because the pages' Content-Security-Policy allows scripts from this address only; its CSS goes inline with the page,
which the same policy allows. Imports only dash_base, like the other pages."""
from pathlib import Path

VENDOR = Path(__file__).resolve().parent / "vendor" / "driver.js"
DRIVER_JS = (VENDOR / "driver.js").read_text()
DRIVER_CSS = (VENDOR / "driver.css").read_text()

TOUR_CSS = """
.driver-popover.dash-tour { background:var(--card); color:var(--fg); border:1px solid var(--line); border-radius:12px;
  padding:16px 18px; max-width:min(360px, calc(100vw - 24px)); box-shadow:0 18px 50px #0007; font-family:inherit }
.dash-tour .driver-popover-title { font-family:inherit; font-size:16px; line-height:1.35; padding-right:22px }
.dash-tour .driver-popover-description { font-family:inherit; font-size:14px; line-height:1.55 }
.dash-tour .driver-popover-description code { background:var(--soft); padding:1px 6px; border-radius:5px; white-space:nowrap }
.dash-tour .driver-popover-progress-text, .dash-tour .driver-popover-close-btn { color:var(--muted); font-family:inherit }
.dash-tour .driver-popover-close-btn:hover { color:var(--fg) }
.dash-tour .driver-popover-footer-btn { background:var(--card); color:var(--fg); border:1px solid var(--line); border-radius:6px;
  padding:6px 12px; font-family:inherit; font-size:13px; font-weight:500; text-shadow:none }
.dash-tour .driver-popover-footer-btn:hover { border-color:var(--accent); color:var(--accent) }
.dash-tour .driver-popover-next-btn, .dash-tour .driver-popover-next-btn:hover { background:var(--accent); border-color:var(--accent); color:#fff }
.dash-tour .driver-popover-arrow-side-left { border-left-color:var(--card) } .dash-tour .driver-popover-arrow-side-right { border-right-color:var(--card) }
.dash-tour .driver-popover-arrow-side-top { border-top-color:var(--card) } .dash-tour .driver-popover-arrow-side-bottom { border-bottom-color:var(--card) }
.tourcard { position:fixed; right:18px; bottom:18px; z-index:25; width:min(330px, calc(100vw - 24px)); padding:16px 18px;
  border-radius:12px; background:var(--card); color:var(--fg); border:1px solid var(--line); box-shadow:0 12px 36px #0006 }
.tourcard b { font-size:15px } .tourcard p { margin:4px 0 12px; color:var(--muted); font-size:13.5px }
.tourcard div { display:flex; gap:8px; justify-content:flex-end }
"""

TOUR_JS = r"""/* The Settings tour (dash_tour.py). Steps point at what is on the page; one whose part isn't there is left out. */
(function () {
  "use strict";
  var KEY = "dash-settings-tour";
  function asked() { try { return localStorage.getItem(KEY); } catch (e) { return "no storage"; } }
  function remember(v) { try { localStorage.setItem(KEY, v); } catch (e) {} }
  function shown(sel) {
    return Array.prototype.slice.call(document.querySelectorAll(sel)).find(function (e) { return e.getClientRects().length; });
  }
  var STEPS = [
    { at: ".smenu", title: "Settings, one page each", side: "right",
      text: "<b>Shortcuts</b> and <b>Machines</b> are what the Summary and Shortcuts tabs show. <b>Limits</b>, " +
            "<b>Phone alerts</b> and <b>Backups</b> are for the morning check. Changes save to the dashboard's config.json, " +
            "with a backup of the old one." },
    { at: "table.slist", title: "Every machine it watches", side: "top",
      text: "Each row is one machine and how the dashboard reaches it. The labels say what is set up: " +
            "<b>Power through</b> or <b>Wake-on-LAN through</b> another machine, <b>Update buttons</b>. A new machine gets " +
            "them in <b>Add machine</b> (its Power part: On demand, Power on by Wake-on-LAN, Sleep); after that they " +
            "are changed by hand on the machines." },
    { at: "[data-edit-m]", title: "Change a machine", side: "left",
      text: "Rename it, mark it <b>On demand</b> (off is normal, no alert), say it has no Docker or has a GPU, and list " +
            "containers that are stopped on purpose. <b>Remove</b> only stops the checks; nothing is deleted on the machine." },
    { at: "[data-add-m]", title: "Add a machine", side: "bottom", align: "end",
      text: "Give it a name and you get <b>one line to run on the new machine</b>. It installs a key that can only read " +
            "that machine's numbers. With <b>Update buttons</b> on, it also asks for your sudo password <i>there</i>, " +
            "in your own terminal, once. The dashboard never asks for or keeps your password or keys. The line works " +
            "once and expires after 15 minutes." },
    { at: "header nav a[href='/']", title: "Power is on Summary", side: "bottom",
      text: "<b>Power on</b>, <b>Sleep</b>, <b>Power off</b>, <b>Restart</b> and <b>Update now</b> are on each machine's " +
            "card on the Summary tab, for the machines set up for them. Restart, Sleep and Power off ask for a second " +
            "click, and say first if something is still running there." },
    { at: "[data-tour]", title: "That's it", side: "right",
      text: "This tour is here in the menu whenever you want it again." }
  ];

  function start() {
    var card = document.getElementById("tourcard"); if (card) card.remove();
    remember("seen");
    if (!window.driver || !window.driver.js) return;
    var list = STEPS.filter(function (s) { return shown(s.at); });
    if (!list.length) return;
    window.driver.js.driver({
      popoverClass: "dash-tour", showProgress: list.length > 1, progressText: "{{current}} of {{total}}",
      nextBtnText: "Next", prevBtnText: "Back", doneBtnText: "Done", closeBtnLabel: "Close the tour",
      animate: !matchMedia("(prefers-reduced-motion: reduce)").matches, stagePadding: 6, stageRadius: 8,
      disableActiveInteraction: true, overlayClickBehavior: "none",
      steps: list.map(function (s) {
        return { element: shown(s.at), popover: { title: s.title, description: s.text, side: s.side, align: s.align || "start" } };
      })
    }).drive();
  }

  function offer() {
    if (asked()) return;
    var c = document.createElement("section");
    c.id = "tourcard"; c.className = "tourcard"; c.setAttribute("aria-label", "Tour");
    c.innerHTML = "<b>New to Settings?</b><p>A one-minute tour: how machines join, and where the power buttons are.</p>" +
      '<div><button type="button" class="sbtn ghost" data-no>No thanks</button><button type="button" class="sbtn primary" data-yes>Show me</button></div>';
    c.querySelector("[data-no]").onclick = function () { remember("no"); c.remove(); };
    c.querySelector("[data-yes]").onclick = function () {
      if (location.pathname !== "/settings/machines") { remember("seen"); location.href = "/settings/machines#tour"; return; }
      start();
    };
    document.body.appendChild(c);
  }

  function fromLink() {
    if (location.hash !== "#tour") return false;
    history.replaceState(history.state, "", location.pathname + location.search);   // a reload doesn't start it again
    start(); return true;
  }
  addEventListener("hashchange", fromLink);
  if (!fromLink()) offer();
})();
"""


def tour_head():
    """Inline CSS for the tour (the pages' Content-Security-Policy allows inline styles only)."""
    return f"<style>{DRIVER_CSS}{TOUR_CSS}</style>"


TOUR_TAIL = '<script src="/static/vendor/driver.js" defer></script><script src="/static/tour.js" defer></script>'
TOUR_LINK = '<a href="/settings/machines#tour" data-tour>Take the tour</a>'
