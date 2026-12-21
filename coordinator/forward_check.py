"""Watchdog for the tailcat forwards in config.json ("tailcat": {"forward": port, "unit": name}): when a machine
answers on the LAN but its forward doesn't, restart the forward (tailcat forward doesn't reconnect after the
machine restarts). Switched-off machines are left alone. Run by tailcat-forward-check.timer every 2 minutes."""
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import agent  # noqa: E402

cfg = json.loads((HERE.parent / "config.json").read_text())
for m in cfg["machines"]:
    t = m.get("tailcat") or {}
    if not t.get("forward") or not t.get("unit") or not agent.lan_answers(m):
        continue
    p = agent.forward_ask(t["forward"], "update-status\n", 20)
    if p.returncode:
        print(f"{m['name']}: forward not answering ({p.stderr}); restarting {t['unit']}")
        subprocess.run(["systemctl", "--user", "restart", t["unit"]], timeout=30)
    else:
        print(f"{m['name']}: forward ok")
