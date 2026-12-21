"""IPMI power for on-demand machines: facts.py's power command (with a fake ipmitool), the daily check's "switched
off" rule instead of "unreachable", and the dashboard's off tile and AI numbers."""
import os
import stat
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "facts"))
sys.path.insert(0, str(ROOT / "coordinator"))
import facts  # noqa: E402
import agent  # noqa: E402
import dashboard  # noqa: E402

FAKE = """#!/bin/sh
# fake ipmitool: remembers the power state in a file next to it; logs every call
state="$(dirname "$0")/state"; echo "$*" >> "$(dirname "$0")/calls"
case "$*" in
  *"power status"*) echo "Chassis Power is $(cat "$state")" ;;
  *"power on"*) echo on > "$state"; echo "Chassis Power Control: Up/On" ;;
  *"power soft"*) echo off > "$state"; echo "Chassis Power Control: Soft" ;;
  *) exit 1 ;;
esac
"""


class PowerCommandTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        (d / "ipmitool").write_text(FAKE)
        (d / "ipmitool").chmod(stat.S_IRWXU)
        (d / "state").write_text("off\n")
        self.dir, self.old_path = d, os.environ["PATH"]
        os.environ["PATH"] = f"{d}:{self.old_path}"
        self.cfg = {"ipmi": {"supermicro": {"host": "192.0.2.1", "user": "poweron", "password_file": str(d / "pw")}}}

    def tearDown(self):
        os.environ["PATH"] = self.old_path
        self.tmp.cleanup()

    def test_status_and_on(self):
        self.assertEqual(facts.power(self.cfg, "supermicro", "status"), {"machine": "supermicro", "power": "off"})
        out = facts.power(self.cfg, "supermicro", "on")
        self.assertEqual(out, {"machine": "supermicro", "power": "off", "sent": "on"})
        self.assertEqual(facts.power(self.cfg, "supermicro", "on"), {"machine": "supermicro", "power": "on"})
        calls = (self.dir / "calls").read_text()
        self.assertIn("-L OPERATOR", calls)       # never more than the operator account allows
        self.assertEqual(calls.count("power on"), 1)   # already on: no second "on"

    def test_soft_power_off(self):
        self.assertEqual(facts.power(self.cfg, "supermicro", "soft"), {"machine": "supermicro", "power": "off"})
        (self.dir / "state").write_text("on\n")
        self.assertEqual(facts.power(self.cfg, "supermicro", "soft"), {"machine": "supermicro", "power": "on", "sent": "soft"})
        calls = (self.dir / "calls").read_text()
        self.assertEqual(calls.count("power soft"), 1)   # already off: no second press
        self.assertNotIn("power off", calls)           # never the hard off

    def test_only_listed_machines_and_actions(self):
        self.assertIn("error", facts.power(self.cfg, "optiplex", "on"))
        self.assertIn("error", facts.power(self.cfg, "supermicro", "off"))
        self.assertIn("error", facts.power(self.cfg, "supermicro", "cycle"))
        self.assertFalse((self.dir / "calls").exists())


class PowerOffButtonTest(unittest.TestCase):
    """The dashboard's Power off for a machine with a BMC goes to IPMI soft through power(), not to its update script."""
    cfg = {"machines": [{"name": "supermicro", "power_via": "backupbox", "updates": True}, {"name": "backupbox"}]}

    def setUp(self):
        self.calls, self.old = [], (agent.power, agent.collect)
        self.updating, self.work = False, {"work": []}
        agent.power = lambda cfg, name, action, source="", checked=False: self.calls.append((name, action)) or \
            {"machine": name, "power": "on", "sent": "soft"}
        agent.collect = None

    def tearDown(self):
        agent.power, agent.collect = self.old

    def fake_control(self):
        real_control = agent.control
        agent.control = lambda cfg, name, word, source="": {"running": self.updating} if word == "status" else \
            self.work if word == "work" else real_control(cfg, name, word, source)
        self.addCleanup(setattr, agent, "control", real_control)

    def test_soft_through_power(self):
        self.fake_control()
        self.assertEqual(agent.control(self.cfg, "supermicro", "poweroff"), {"done": "poweroff", "restart_at": None})
        self.assertEqual(self.calls, [("supermicro", "soft")])
        self.updating = True
        self.assertIn("error", agent.control(self.cfg, "supermicro", "poweroff"))
        self.assertEqual(len(self.calls), 1)   # not while installing updates

    def test_running_work_asks_first(self):
        self.fake_control()
        self.work = {"work": ["on the GPU: python3 (pid 42, 9000 MB)", "\x1b[31mtrain.py\x07 (pid 43, 2.0 h of CPU)"]}
        out = agent.control(self.cfg, "supermicro", "poweroff")
        self.assertEqual(out["error"], "still working: 2 things running")
        self.assertEqual(out["work"][1], "?[31mtrain.py? (pid 43, 2.0 h of CPU)")   # escape codes from the machine made harmless
        self.assertEqual(self.calls, [])
        self.assertEqual(agent.control(self.cfg, "supermicro", "poweroff-force"), {"done": "poweroff", "restart_at": None})
        self.assertEqual(self.calls, [("supermicro", "soft")])   # after the person said yes

    def test_cant_check_is_not_idle(self):
        self.fake_control()
        self.work = {"error": "unknown command; use status, update, restart, restart-cancel or poweroff"}   # older update_ctl.py
        out = agent.control(self.cfg, "supermicro", "poweroff")
        self.assertEqual(out["error"], "couldn't check what is running on supermicro")
        self.assertEqual(self.calls, [])

    def test_button_shown(self):
        self.assertIn('data-act="poweroff"', dashboard.update_block(self.cfg["machines"][0]))
        self.assertNotIn('data-act="poweroff"', dashboard.update_block({"name": "optiplex", "updates": True}))


class OffRuleTest(unittest.TestCase):
    cfg = {"machines": [{"name": "supermicro", "power_via": "backupbox"}, {"name": "optiplex"}]}

    def test_switched_off_is_info_not_critical(self):
        found = agent.rules({"supermicro": {"error": "No route to host", "power": "off"},
                             "optiplex": {"error": "No route to host"}}, [], self.cfg)
        by = {f["machine"]: f for f in found}
        self.assertEqual(by["supermicro"]["severity"], "info")
        self.assertEqual(by["optiplex"]["severity"], "critical")

    def test_on_but_unreachable_stays_critical(self):
        found = agent.rules({"supermicro": {"error": "timeout", "power": "on"}}, [], {"machines": self.cfg["machines"][:1]})
        self.assertEqual(found[0]["severity"], "critical")


class IsolatedContainerTest(unittest.TestCase):
    def test_no_internet_on_purpose(self):
        facts_ = {"optiplex": {"docker": [{"name": n, "state": "running", "dns": "failed"} for n in ("tika", "immich")]}}
        found = agent.rules(facts_, [], {"machines": [{"name": "optiplex", "no_internet": ["tika"]}]})
        self.assertEqual([f["what"].split()[1] for f in found if "look up" in f["what"]], ["immich"])


class JustSwitchedTest(unittest.TestCase):
    """a scheduled job switches the Supermicro on at 07:00 and the daily check runs a minute later: still booting isn't broken."""
    m = {"name": "supermicro", "power_via": "backupbox"}

    def facts_after(self, summary, minutes_ago, status="ok"):
        at = (agent.dt.datetime.now().astimezone() - agent.dt.timedelta(minutes=minutes_ago)).isoformat(timespec="seconds")
        with tempfile.TemporaryDirectory() as tmp, unittest.mock.patch.object(agent, "DATA", Path(tmp)), \
                unittest.mock.patch.object(agent, "collect", side_effect=RuntimeError("No route to host")), \
                unittest.mock.patch.object(agent, "power", return_value={"power": "on"}):
            db = agent.sqlite3.connect(Path(tmp) / "agent.db")
            db.executescript(agent.SCHEMA)
            db.execute("INSERT INTO runs(job, started, status, summary) VALUES ('power', ?, ?, ?)", (at, status, summary))
            db.commit()
            db.close()
            f, _ = agent.collect_or_power(self.m, {"machines": [self.m]})
        return f["power"], agent.rules({"supermicro": f}, [], {"machines": [self.m]})[0]["severity"]

    def test_starting(self):
        on = "switched supermicro on through backupbox"
        self.assertEqual(self.facts_after(on, 1), ("changing", "info"))
        self.assertEqual(self.facts_after(on, 20), ("on", "critical"))       # it should have come up by now
        self.assertEqual(self.facts_after("switched other on through backupbox", 1), ("on", "critical"))
        self.assertEqual(self.facts_after("could not switch supermicro on", 1, "failed"), ("on", "critical"))


class DashboardTileTest(unittest.TestCase):
    def test_off_tile(self):
        t = dashboard.machine_tile("supermicro", {"error": "x", "power": "off"})
        self.assertFalse(t["up"])
        self.assertTrue(t["off"])

    def test_ai_numbers(self):
        o = {"up": True, "models": [{"name": "qwen3:8b", "vram_gb": 6.1}],
             "gpu": {"name": "NVIDIA GeForce GTX 1080 Ti", "use_pct": 3.0, "temp_c": 40.0, "power_w": 11.5,
                     "mem_used_mb": 6246.0, "mem_total_mb": 11264.0},
             "tokens": {"today": {"requests": 2, "in": 1200, "out": 300, "tokens_per_s": 41.2},
                        "models_today": [{"model": "qwen3:8b", "in": 1200, "out": 300}], "hours": []}}
        a = dashboard.ai_numbers(o)
        self.assertEqual(a["ai_gpu"], "GTX 1080 Ti")
        self.assertEqual(a["ai_gpu_temp_f"], 104)
        self.assertEqual(a["ai_models"], "qwen3:8b (6.1 GB)")
        self.assertEqual(a["ai_in"], "1,200")
        self.assertEqual(len(a["ai_per_hour"]), 24)
        self.assertIn("GTX 1080 Ti", dashboard.model_card({"name": "supermicro"}, a))
        self.assertIn("Models", dashboard.ai_link(a))
        self.assertEqual(dashboard.ai_numbers(None), {})


if __name__ == "__main__":
    unittest.main()
