"""The changes word reports read-only security settings for owner approval checks."""
import base64
import hashlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "facts")]
import facts


class ChangesTest(unittest.TestCase):
    def test_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            alice = home / "alice"
            ssh = alice / ".ssh"
            ssh.mkdir(parents=True)
            blob = base64.b64encode(b"fake key blob").decode()
            (ssh / "authorized_keys").write_text(
                f'command="x" ssh-ed25519 {blob} comment for forced key\n'
                f"ssh-ed25519 {blob} plain key\n"
                "garbage line\n"
            )
            passwd = root / "passwd"
            passwd.write_text(
                f"root:x:0:0:root:{root}:/bin/bash\n"
                f"service:x:998:998:service:{root}/service:/usr/sbin/nologin\n"
                f"alice:x:1000:1000:Alice:{alice}:/bin/bash\n"
            )
            group = root / "group"
            group.write_text("sudo:x:27:alice\ndocker:x:999:alice,bob\n")

            def fake_run(cmd, timeout=20):
                if cmd[:2] == ["systemctl", "--user"]:
                    return 1, "", "no user bus"
                if cmd[0] == "systemctl":
                    return 0, "ssh.service enabled\n", ""
                if cmd[0] == "crontab":
                    return 0, "5 * * * * /usr/bin/task --secret hidden\n", ""
                if cmd[0] == "ss":
                    return 0, "tcp LISTEN 0 128 0.0.0.0:22\nudp UNCONN 0 0 0.0.0.0:50000\nudp UNCONN 0 0 127.0.0.1:50000\n", ""
                if cmd[0] == "docker":
                    return 0, "web\thost:5000/x:1\n", ""
                return 1, "", "unexpected"

            expected = "SHA256:" + base64.b64encode(hashlib.sha256(b"fake key blob").digest()).decode().rstrip("=")
            with mock.patch.object(facts, "run", side_effect=fake_run), \
                    mock.patch.object(facts.os, "geteuid", return_value=1000), \
                    mock.patch.object(facts.os, "getgroups", return_value=[]):
                result = facts.changes(str(passwd), str(group), now=1)

            self.assertNotIn("service uid=998 shell=/usr/sbin/nologin", result["items"]["users"])
            self.assertEqual(result["items"]["admin_groups"], ["docker: alice", "docker: bob", "sudo: alice"])
            self.assertTrue(any(expected in x and "forced command" in x for x in result["items"]["ssh_keys"]))
            self.assertIn("alice: unreadable key line #3", result["items"]["ssh_keys"])
            cron = next(x for x in result["items"]["cron"] if x.startswith("crontab:"))
            self.assertRegex(cron, r"^crontab: 5 \* \* \* \* task #[0-9a-f]{8}$")
            self.assertNotIn("--secret", cron)
            self.assertNotIn("udp 0.0.0.0:50000", result["items"]["ports"])
            self.assertIn("web (host:5000/x)", result["items"]["containers"])
            self.assertIn("can't read the SSH log", result["errors"]["logins"])

    def test_ssh_ok_key_capture(self):
        match = facts.SSH_OK.search(
            "Accepted publickey for long from 100.1.2.3 port 5 ssh2: ED25519 SHA256:abc+/def"
        )
        self.assertEqual(match["key_type"], "ED25519")
        self.assertEqual(match["fingerprint"], "SHA256:abc+/def")


if __name__ == "__main__":
    unittest.main()
