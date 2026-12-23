"""join.py: the invite's bundle and script, and how a joining machine is registered."""
import base64
import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "coordinator"))
import join  # noqa: E402

KEY = "ssh-ed25519 " + base64.b64encode(b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00 " + b"k" * 32).decode()


class BundleTest(unittest.TestCase):
    def names(self, updates):
        with tarfile.open(fileobj=io.BytesIO(join.make_bundle(updates)), mode="r:gz") as t:
            return sorted(t.getnames())

    def test_facts_only(self):
        self.assertEqual(self.names(False), sorted(join.FACTS_FILES))

    def test_with_updates(self):
        self.assertEqual(self.names(True), sorted(join.FACTS_FILES + join.UPDATE_FILES))


class ScriptTest(unittest.TestCase):
    def test_checksum_and_quoting(self):
        s = join.make_script("http://100.1.2.3:8791/join/tok", "100.1.2.3", "ssh-ed25519 AAAA it's me", None, "ab" * 32)
        self.assertIn("ab" * 32, s)
        self.assertIn("'ssh-ed25519 AAAA it'\"'\"'s me'", s)   # the key comment can't break out of the quotes
        self.assertNotIn("install-updates.sh", s)

    def test_updates_are_optional(self):
        s = join.make_script("http://x/join/t", "100.1.2.3", "ssh-ed25519 A k", "ssh-ed25519 B u", "0" * 64)
        self.assertIn("elif bash install-updates.sh", s)
        self.assertIn("joining without them", s)

    def test_script_is_valid_bash(self):
        s = join.make_script("http://x/join/t", "100.1.2.3", "ssh-ed25519 A k", "ssh-ed25519 B u", "0" * 64)
        self.assertEqual(subprocess.run(["bash", "-n"], input=s, text=True).returncode, 0)


class RegisterTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.cfg = self.dir / "config.json"
        self.known = self.dir / "known_hosts"
        self.cfg.write_text(json.dumps({"machines": [{"name": "home", "local": True}],
                                        "ssh": {"known_hosts": str(self.known)}}))

    def test_adds_machine_key_and_backup(self):
        entry = join.register(self.cfg, "office-pc", "alice", "100.64.0.9", KEY, updates=True)
        self.assertEqual(entry, {"name": "office-pc", "ssh": "alice@100.64.0.9", "updates": True})
        cfg = json.loads(self.cfg.read_text())
        self.assertEqual([m["name"] for m in cfg["machines"]], ["home", "office-pc"])
        self.assertEqual(self.known.read_text(), f"100.64.0.9 {KEY}\n")
        self.assertTrue((self.dir / "config.json.before-join-office-pc").exists())
        self.assertEqual(oct(os.stat(self.cfg).st_mode & 0o777), "0o600")

    def test_joining_again_updates_instead_of_duplicating(self):
        join.register(self.cfg, "office-pc", "alice", "100.64.0.9", KEY, updates=False)
        join.register(self.cfg, "office-pc", "bob", "100.64.0.10", KEY, updates=False)
        machines = json.loads(self.cfg.read_text())["machines"]
        self.assertEqual([m for m in machines if m["name"] == "office-pc"],
                         [{"name": "office-pc", "ssh": "bob@100.64.0.10"}])

    def test_new_key_for_same_address_replaces_old(self):
        join.register(self.cfg, "a", "alice", "100.64.0.9", KEY, updates=False)
        other = KEY[:-8] + "AAAAAAA="
        join.register(self.cfg, "a", "alice", "100.64.0.9", other, updates=False)
        self.assertEqual(self.known.read_text().count("100.64.0.9"), 1)
        self.assertIn(other, self.known.read_text())


class StableNameTest(unittest.TestCase):
    """A machine that reports its Tailscale name is kept by that name, if the name really leads to it."""
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.cfg = self.dir / "config.json"
        self.known = self.dir / "known_hosts"
        self.cfg.write_text(json.dumps({"machines": [], "ssh": {"known_hosts": str(self.known)}}))

    def test_name_kept_when_it_resolves_to_the_joining_address(self):
        name = join.stable_name("office-pc.tailnet-xyz.ts.net", "100.64.0.9", resolve=lambda n: {"100.64.0.9"})
        self.assertEqual(name, "office-pc.tailnet-xyz.ts.net")
        entry = join.register(self.cfg, "office-pc", "alice", "100.64.0.9", KEY, updates=False, host=name)
        self.assertEqual(entry["ssh"], "alice@office-pc.tailnet-xyz.ts.net")
        self.assertEqual(self.known.read_text(), f"office-pc.tailnet-xyz.ts.net,100.64.0.9 {KEY}\n")

    def test_address_kept_otherwise(self):
        self.assertIsNone(join.stable_name("", "100.64.0.9"))
        self.assertIsNone(join.stable_name("evil.example.com", "100.64.0.9", resolve=lambda n: {"100.64.0.9"}))
        self.assertIsNone(join.stable_name("pc.tailnet-xyz.ts.net", "100.64.0.9", resolve=lambda n: {"100.64.0.77"}))
        def fail(n):
            raise OSError("no such name")
        self.assertIsNone(join.stable_name("pc.tailnet-xyz.ts.net", "100.64.0.9", resolve=fail))
        entry = join.register(self.cfg, "pc", "alice", "100.64.0.9", KEY, updates=False, host=None)
        self.assertEqual(entry["ssh"], "alice@100.64.0.9")

    def test_script_reports_the_name(self):
        script = join.make_script("http://h:8791/join/t", "100.64.0.1", "ssh-ed25519 AAAA f", None, "0" * 64)
        self.assertIn('"tailscale", "status", "--json"', script)
        self.assertIn('"tsname": tsname', script)


class CheckTest(unittest.TestCase):
    def test_fingerprint_matches_ssh_keygen(self):
        d = Path(tempfile.mkdtemp())
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(d / "k")], check=True)
        pub = " ".join((d / "k.pub").read_text().split()[:2])
        want = subprocess.run(["ssh-keygen", "-lf", str(d / "k.pub")], capture_output=True, text=True).stdout.split()[1]
        self.assertEqual(join.fingerprint(pub), want)

    def test_refuses_bad_names_and_local_addresses(self):
        d = Path(tempfile.mkdtemp())
        (d / "config.json").write_text(json.dumps({"dashboard": {"listen": "127.0.0.1"}}))
        with self.assertRaises(SystemExit):
            join.invite(d / "config.json", "Bad Name!")
        with self.assertRaises(SystemExit):
            join.invite(d / "config.json", "ok-name")   # 127.0.0.1 can't be reached from another machine

    def test_report_patterns(self):
        self.assertTrue(join.USER_RE.match("alice"))
        self.assertFalse(join.USER_RE.match("root;rm"))
        self.assertFalse(join.HOSTKEY_RE.match("ssh-rsa AAAA"))


class PowerTest(unittest.TestCase):
    """The Add dialog's Power choices, from what the machine reported."""
    NET = {"iface": "eno1", "mac": "AA:BB:CC:DD:EE:01", "ip": "192.168.1.50", "broadcast": "192.168.1.255",
           "wireless": False, "usb": False}
    WOL_ON = {"ok": "1", "note": "", "supports": "pumbg", "on": "g"}

    def plan(self, power, net=None, wol=None, updates=True):
        return join.plan_power(power, {"net": net if net is not None else self.NET, "wol": wol or self.WOL_ON}, updates)

    def test_always_on_sets_nothing(self):
        self.assertEqual(self.plan({}), ({}, None, []))

    def test_on_demand_with_wake_and_sleep(self):
        keys, wake, notes = self.plan({"on_demand": True, "wake_via": "hub", "sleep": True})
        self.assertEqual(keys, {"on_demand": True, "lan": {"ip": "192.168.1.50", "mac": "aa:bb:cc:dd:ee:01"}, "sleep": True})
        self.assertEqual(wake, {"via": "hub", "mac": "aa:bb:cc:dd:ee:01", "broadcast": "192.168.1.255"})
        self.assertEqual(notes, [])

    def test_sleep_needs_the_update_buttons(self):
        keys, _, notes = self.plan({"on_demand": True, "sleep": True}, updates=False)
        self.assertNotIn("sleep", keys)
        self.assertIn("Update buttons", notes[0])

    def test_no_wake_on_wifi_or_unsupported_cards(self):
        _, wake, notes = self.plan({"on_demand": True, "wake_via": "hub"}, net={**self.NET, "wireless": True},
                                   wol={"ok": "0", "note": "wlan0 is Wi-Fi, which can't be woken"})
        self.assertIsNone(wake)
        self.assertIn("Wi-Fi", notes[0])
        _, wake, notes = self.plan({"on_demand": True, "wake_via": "hub"},
                                   wol={"ok": "0", "note": "eno1 doesn't support Wake-on-LAN", "supports": "pumb"})
        self.assertIsNone(wake)
        self.assertIn("doesn't support", notes[0])

    def test_unchecked_wake_is_added_with_a_note_and_usb_warns(self):
        _, wake, notes = self.plan({"on_demand": True, "wake_via": "hub"}, net={**self.NET, "usb": True},
                                   wol={"ok": "0", "note": "ethtool isn't installed", "supports": ""})
        self.assertIsNotNone(wake)
        self.assertIn("isn't confirmed", notes[0])
        self.assertIn("USB adapter", notes[1])

    def test_bad_reports_are_ignored(self):
        for net in ({}, {**self.NET, "mac": "x; rm -rf /"}, {**self.NET, "ip": "8.8.8.8"}, {**self.NET, "broadcast": "1.2.3.4"}):
            keys, wake, _ = self.plan({"on_demand": True, "wake_via": "hub"}, net=net)
            self.assertIsNone(wake, net)
            if net.get("broadcast") != "1.2.3.4":   # the quick off check needs only the address and MAC
                self.assertNotIn("lan", keys, net)

    def test_register_writes_the_power_keys(self):
        d = Path(tempfile.mkdtemp())
        cfg = d / "config.json"
        cfg.write_text(json.dumps({"machines": [], "ssh": {"known_hosts": str(d / "kh")}}))
        join.register(cfg, "lap", "bob", "100.64.0.9", KEY, True, None, {"on_demand": True, "wake_via": "hub"})
        m = json.loads(cfg.read_text())["machines"][0]
        self.assertEqual((m["on_demand"], m["wake_via"], m["updates"]), (True, "hub", True))

    def test_check_power_refuses_what_cant_work(self):
        cfg = {"machines": [{"name": "hub", "ssh": "c@x"}, {"name": "pc", "ssh": "p@x", "on_demand": True},
                            {"name": "home", "local": True}]}
        join.check_power(cfg, {"on_demand": True, "wake_via": "hub", "sleep": True})
        for bad in ({"on_demand": True, "wake_via": "nope"}, {"on_demand": True, "wake_via": "pc"},
                    {"on_demand": True, "wake_via": "home"}, {"wake_via": "hub"}, {"sleep": True}):
            with self.assertRaises(SystemExit, msg=bad):
                join.check_power(cfg, bad)

    def test_wake_step_only_when_asked_and_valid_bash(self):
        plain = join.make_script("http://x/join/t", "100.1.2.3", "ssh-ed25519 A k", None, "0" * 64)
        wake = join.make_script("http://x/join/t", "100.1.2.3", "ssh-ed25519 A k", None, "0" * 64, wake=True)
        self.assertNotIn("sudo ethtool", plain)
        self.assertIn("sudo ethtool", wake)
        self.assertEqual(subprocess.run(["bash", "-n"], input=wake, text=True).returncode, 0)

    def test_report_runs_here(self):
        """The report's Python part runs and gives the network keys (on whatever this machine has)."""
        s = join.make_script("http://x/join/t", "100.1.2.3", "ssh-ed25519 A k", None, "0" * 64, wake=True)
        code = s.split("python3 -c '", 1)[1].split("' > \"$work/me.json\"", 1)[0]
        code = code.replace('open("/etc/ssh/ssh_host_ed25519_key.pub").read()', '"ssh-ed25519 AAAA"')
        out = json.loads(subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30).stdout)
        self.assertIn("net", out)
        self.assertEqual(set(out["wol"]), {"ok", "note", "supports", "on"})
        if out["net"]:
            self.assertTrue(join.MAC_RE.match(out["net"]["mac"]))


if __name__ == "__main__":
    unittest.main()
