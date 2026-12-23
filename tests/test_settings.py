"""settings.py: what the Settings page may change in config.json, and how it saves."""
import json
import os
import stat
import sys
import tempfile
import textwrap
import time
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "coordinator"))
import settings  # noqa: E402

CFG = {
    "machines": [
        {"name": "hub", "local": True},
        {"name": "nas", "ssh": "alice@100.64.0.2", "links": [{"name": "Cockpit", "url": "https://nas:9090"}]},
        {"name": "gpu", "ssh": "alice@100.64.0.3", "power_via": "nas"},
        {"name": "box", "ssh": "alice@100.64.0.4"},
    ],
    "shortcuts": [{"name": "Photos", "url": "https://photos.example", "machines": ["nas", "box"]}],
    "room": {"box": {"url": "http://box:11434", "model": "m"}},
    "wake_api": {"token_file": "~/t", "machines": ["box"]},
}


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.cfg = self.dir / "config.json"
        self.cfg.write_text(json.dumps(CFG, indent=2) + "\n")
        os.chmod(self.cfg, 0o600)
        patch = unittest.mock.patch.object(settings, "ROOT", self.dir)
        patch.start()
        self.addCleanup(patch.stop)

    def post(self, **req):
        _, v = settings.load(self.cfg)
        return settings.handle(self.cfg, {"version": v, **req})

    def now(self):
        return json.loads(self.cfg.read_text())


class ShortcutsTest(Base):
    def test_save_keeps_order_and_machine_order(self):
        code, out = self.post(what="shortcuts", shortcuts=[
            {"name": "Git", "url": "http://git.example:3000", "about": " code ", "machines": ["box", "hub", "box"]},
            {"name": "Photos", "url": "https://photos.example", "machines": []}])
        self.assertEqual(code, 200, out)
        self.assertEqual(self.now()["shortcuts"], [
            {"name": "Git", "url": "http://git.example:3000", "about": "code", "machines": ["hub", "box"]},
            {"name": "Photos", "url": "https://photos.example", "machines": []}])

    def test_refuses_bad_input(self):
        for bad, word in [([{"name": "x", "url": "javascript:alert(1)"}], "http"),
                          ([{"name": "", "url": "https://a"}], "empty"),
                          ([{"name": "x", "url": "https://a", "machines": ["ghost"]}], "ghost"),
                          ([{"name": "x", "url": "https://a"}, {"name": "X", "url": "https://b"}], "two"),
                          ([{"name": "x\n", "url": "https://a", "about": "a\x07"}], "control"),
                          ("nope", "list")]:
            code, out = self.post(what="shortcuts", shortcuts=bad)
            self.assertEqual(code, 400, bad)
            self.assertIn(word, out["error"])
        self.assertEqual(self.now(), CFG)   # nothing written

    def test_old_page_is_refused(self):
        _, v = settings.load(self.cfg)
        self.assertEqual(self.post(what="shortcuts", shortcuts=[])[0], 200)
        code, out = settings.handle(self.cfg, {"what": "shortcuts", "version": v, "shortcuts": []})
        self.assertEqual(code, 409)
        self.assertIn("reload", out["error"])

    def test_backup_before_write_and_owner_only(self):
        self.post(what="shortcuts", shortcuts=[])
        backups = list((self.dir / "data" / "config-backups").glob("config.json.*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(json.loads(backups[0].read_text()), CFG)
        for p in (self.cfg, backups[0]):
            self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o600)

    def test_backups_are_capped(self):
        with unittest.mock.patch.object(settings, "KEEP_BACKUPS", 3):
            for i in range(5):
                self.post(what="shortcuts", shortcuts=[{"name": f"s{i}", "url": "https://a"}])
        self.assertEqual(len(list((self.dir / "data" / "config-backups").glob("config.json.*"))), 3)

    def test_no_change_writes_nothing(self):
        self.post(what="shortcuts", shortcuts=CFG["shortcuts"])
        self.assertFalse((self.dir / "data" / "config-backups").exists())


class MachineTest(Base):
    def test_options_set_and_cleared(self):
        code, out = self.post(what="machine", machine="box", options={
            "on_demand": True, "ai": "yes", "expect_stopped": ["spare-*", " ", "spare-*"], "no_internet": []})
        self.assertEqual(code, 200, out)
        box = self.now()["machines"][3]
        self.assertEqual(box, {"name": "box", "ssh": "alice@100.64.0.4", "on_demand": True,
                               "expect_stopped": ["spare-*"]})
        self.post(what="machine", machine="box", options={})
        self.assertEqual(self.now()["machines"][3], {"name": "box", "ssh": "alice@100.64.0.4"})

    def test_bad_options(self):
        for opts in ({"expect_stopped": ["a;rm"]}, {"expect_stopped": ["x"] * 31}):
            self.assertEqual(self.post(what="machine", machine="box", options=opts)[0], 400, opts)
        self.assertEqual(self.post(what="machine", machine="ghost", options={})[0], 400)

    def test_rename_updates_every_reference(self):
        code, out = self.post(what="rename", machine="box", name="office-pc")
        self.assertEqual(code, 200, out)
        c = self.now()
        self.assertEqual(c["machines"][3]["name"], "office-pc")
        self.assertEqual(c["machines"][3]["old_names"], ["box"])
        self.assertEqual(c["shortcuts"][0]["machines"], ["nas", "office-pc"])
        self.assertIn("office-pc", c["room"])
        self.assertEqual(c["wake_api"]["machines"], ["office-pc"])

    def test_rename_refused(self):
        for machine, name, word in [("nas", "storage", "tied"), ("gpu", "big", "tied"), ("box", "nas", "already"),
                                    ("box", "Bad Name", "lower-case")]:
            code, out = self.post(what="rename", machine=machine, name=name)
            self.assertEqual(code, 400, (machine, name))
            self.assertIn(word, out["error"])

    def test_remove(self):
        code, _ = self.post(what="remove", machine="box")
        self.assertEqual(code, 200)
        c = self.now()
        self.assertEqual(settings.machine_names(c), ["hub", "nas", "gpu"])
        self.assertEqual(c["shortcuts"][0]["machines"], ["nas"])
        self.assertNotIn("box", c["room"])
        self.assertEqual(c["wake_api"]["machines"], [])

    def test_jump_by_address_counts(self):
        cfg = self.now()
        cfg["machines"].append({"name": "relay", "ssh": "debian@10.0.0.1", "jump": "alice@100.64.0.4"})
        self.cfg.write_text(json.dumps(cfg))
        self.assertIn("relay (jump)", self.post(what="remove", machine="box")[1]["error"])
        self.assertIn("tied", self.post(what="rename", machine="box", name="x")[1]["error"])

    def test_remove_refused(self):
        self.assertIn("own machine", self.post(what="remove", machine="hub")[1]["error"])
        self.assertIn("gpu (power_via)", self.post(what="remove", machine="nas")[1]["error"])


class OtherPagesTest(Base):
    def test_limits_keep_only_what_differs(self):
        import agent
        self.assertEqual(sorted(k for k, *_ in settings.LIMITS), sorted(agent.DEFAULT_LIMITS))
        code, _ = self.post(what="limits", limits={**agent.DEFAULT_LIMITS, "disk_warn": 80, "temp_crit": "90"})
        self.assertEqual(code, 200)
        self.assertEqual(self.now()["limits"], {"disk_warn": 80, "temp_crit": 90})
        code, _ = self.post(what="limits", limits=dict(agent.DEFAULT_LIMITS))
        self.assertEqual(code, 200)
        self.assertNotIn("limits", self.now())

    def test_limits_refused(self):
        import agent
        for bad in ({"disk_warn": 101}, {"disk_warn": "x"}, {"disk_warn": True}, {"disk_warn": 96},
                    {"cert_crit_days": 30}, {"temp_warn": None}):
            code, out = self.post(what="limits", limits={**agent.DEFAULT_LIMITS, **bad})
            self.assertEqual(code, 400, bad)
        self.assertNotIn("limits", self.now())

    def test_backup_schedules(self):
        code, _ = self.post(what="backups", backups=[{"name": "Photos (weekly)", "when": "Sun 02:15"},
                                                      {"name": "Git", "when": "Wed 23:59"}])
        self.assertEqual(code, 200)
        self.assertEqual(self.now()["backup_schedules"], {"Photos (weekly)": "Sun 02:15", "Git": "Wed 23:59"})
        for bad in ([{"name": "A", "when": "Sunday 2am"}], [{"name": "A", "when": "Sun 24:00"}],
                    [{"name": "", "when": "Sun 02:00"}], [{"name": "A", "when": "Sun 01:00"}, {"name": "A", "when": "Mon 01:00"}]):
            self.assertEqual(self.post(what="backups", backups=bad)[0], 400, bad)
        self.assertEqual(self.post(what="backups", backups=[])[0], 200)
        self.assertNotIn("backup_schedules", self.now())

    def test_room_models(self):
        self.assertEqual(self.post(what="room", models={"box": "qwen3:8b"})[0], 200)
        self.assertEqual(self.now()["room"]["box"], {"url": "http://box:11434", "model": "qwen3:8b"})
        self.assertEqual(self.post(what="room", models={"nas": "m"})[0], 400)    # no Room entry: not added here
        self.assertEqual(self.post(what="room", models={"box": "bad model;"})[0], 400)

    def test_panel_data(self):
        d = settings.panel_data(self.now())
        by = {m["name"]: m for m in d["machines"]}
        self.assertTrue(by["hub"]["local"])
        self.assertIn("gpu", by["nas"]["locked"])                 # gpu's power goes through nas
        self.assertTrue(by["gpu"]["locked"])                      # names power_via
        self.assertEqual(by["box"]["locked"], "")
        self.assertEqual(by["gpu"]["fixed"], ["Power through nas"])
        self.assertEqual(set(d["flags"]), set(settings.FLAGS))
        self.assertNotIn("wake_api", json.dumps(d))

    def test_every_page_renders(self):
        import dash_settings
        cfg = {**self.now(), "limits": {"disk_warn": 80}, "backup_schedules": {"Photos": "Sun 02:15"},
               "alerts": {"telegram": {"bot_token": "SECRET-TOKEN", "chat_id": 1}}}
        self.cfg.write_text(json.dumps(cfg))
        for sub in sorted(dash_settings.SUBS) + ["nope", ""]:
            html = dash_settings.settings_page(self.cfg, sub)
            self.assertIn('class="smenu"', html, sub)
            self.assertNotIn("SECRET-TOKEN", html)
        self.assertIn('value="80"', dash_settings.settings_page(self.cfg, "limits"))
        self.assertIn("Sun 02:15", dash_settings.settings_page(self.cfg, "backups"))
        self.assertIn('data-edit-m="box"', dash_settings.settings_page(self.cfg, "machines"))


class InviteTest(Base):
    """The invite runner, with a stand-in for agent.py that prints like the real one."""
    def fake_agent(self, body):
        (self.dir / "coordinator").mkdir(exist_ok=True)
        (self.dir / "coordinator" / "agent.py").write_text(textwrap.dedent(body))

    def test_joined(self):
        self.fake_agent("""
            import sys, time
            print("Run this on the new machine:\\n\\n  curl -fsSL http://x/join/t/install.sh | bash\\n", flush=True)
            time.sleep(0.5); print("  added office-pc (bob@1.2.3.4); first facts read: OK", flush=True)
        """)
        inv = settings.Invite()
        st = inv.start(self.cfg, "office-pc")
        self.assertEqual(st["state"], "waiting")
        self.assertEqual(st["command"], "curl -fsSL http://x/join/t/install.sh | bash")
        for _ in range(50):
            if inv.status()["state"] != "waiting":
                break
            time.sleep(0.1)
        self.assertEqual(inv.status()["state"], "joined")
        self.assertIn("bob@1.2.3.4", inv.status()["result"])

    def test_one_at_a_time_and_cancel(self):
        self.fake_agent("""
            import time
            print("  curl -fsSL http://x/join/t/install.sh | bash", flush=True); time.sleep(30)
        """)
        inv = settings.Invite()
        inv.start(self.cfg, "a-pc")
        with self.assertRaises(settings.SettingsError):
            inv.start(self.cfg, "b-pc")
        self.assertEqual(inv.cancel(), {"state": "none"})
        self.assertEqual(inv.start(self.cfg, "b-pc")["state"], "waiting")
        inv.cancel()

    def test_expired_and_refused_names(self):
        self.fake_agent("""
            import sys
            print("The invite expired; nothing was added."); sys.exit(1)
        """)
        inv = settings.Invite()
        inv.start(self.cfg, "late")
        for _ in range(50):
            if inv.status()["state"] != "waiting":
                break
            time.sleep(0.1)
        self.assertEqual(inv.status()["state"], "expired")
        for bad in ("nas", "Bad", "", "x" * 40):
            with self.assertRaises(settings.SettingsError):
                inv.start(self.cfg, bad)

    def test_power_choices_reach_the_command_and_notes_come_back(self):
        self.fake_agent("""
            import sys
            print("  curl -fsSL http://x/join/t/install.sh | bash", flush=True)
            print("  note: " + " ".join(sys.argv[sys.argv.index("invite"):]), flush=True)
            print("  added lap (bob@1.2.3.4), on demand; first facts read: OK", flush=True)
        """)
        inv = settings.Invite()
        inv.start(self.cfg, "lap", updates=True, on_demand=True, wake_via="nas", sleep=True)
        for _ in range(50):
            if inv.status()["state"] != "waiting":
                break
            time.sleep(0.1)
        st = inv.status()
        self.assertEqual(st["state"], "joined")
        self.assertEqual(st["notes"], ["invite lap --minutes 15 --updates --on-demand --wake-via nas --sleep"])

    def test_power_choices_that_cant_work_are_refused(self):
        inv = settings.Invite()
        for kw in ({"wake_via": "nas"}, {"on_demand": True, "wake_via": "gpu"}, {"on_demand": True, "wake_via": "hub"},
                   {"on_demand": True, "sleep": True}):
            with self.assertRaises(settings.SettingsError, msg=kw):
                inv.start(self.cfg, "lap", **kw)
        self.assertEqual(settings.wake_senders(json.loads(self.cfg.read_text())), ["nas", "box"])


class RealInviteCommandTest(unittest.TestCase):
    def test_agent_invite_imports_join_under_isolated_mode(self):
        """The page runs `python3 -I agent.py invite`; -I leaves the script's folder off sys.path."""
        import subprocess
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / "config.json"
            cfg.write_text(json.dumps({"machines": [], "dashboard": {"listen": "127.0.0.1"}}))
            p = subprocess.run([sys.executable, "-I", str(ROOT / "coordinator" / "agent.py"), "--config", str(cfg),
                                "invite", "x-pc"], capture_output=True, text=True, timeout=30)
        self.assertNotIn("ModuleNotFoundError", p.stderr)
        self.assertIn("tailnet address", p.stdout + p.stderr)   # got as far as join.invite's own check


if __name__ == "__main__":
    unittest.main()
