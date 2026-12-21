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


if __name__ == "__main__":
    unittest.main()
