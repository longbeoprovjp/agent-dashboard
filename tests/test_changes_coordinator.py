"""The lab dashboard's changes coordinator."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "coordinator")]
import changes


class ChangesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "changes.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_first_report_and_new_findings(self):
        self.assertEqual(changes.compare(self.path, "host", {"items": {"ssh_keys": ["key1"]}}), [])
        found = changes.compare(self.path, "host", {"items": {"ssh_keys": ["key1", "key2"]}})
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["severity"], "critical")
        self.assertIn("SSH key: ", found[0]["detail"])

    def test_warning_removed_and_sticky_login(self):
        changes.compare(self.path, "host", {"items": {"ports": ["p"], "logins": ["l"]}})
        changes.compare(self.path, "host", {"items": {"ports": [], "logins": []}})
        state = json.loads(self.path.read_text())
        self.assertEqual(state["machines"]["host"]["approved"]["ports"], [])
        self.assertEqual(state["machines"]["host"]["approved"]["logins"], ["l"])

    def test_new_category_is_silent_and_approve(self):
        changes.compare(self.path, "host", {"items": {"users": ["u"]}})
        self.assertEqual(changes.compare(self.path, "host", {"items": {"users": ["u"], "logins": ["l"]}}), [])
        changes.approve(self.path, "host")
        self.assertEqual(changes.compare(self.path, "host", {"items": {"users": ["u"], "logins": ["l"]}}), [])

    def test_device_change(self):
        changes.compare(self.path, "host", {"items": {"devices": ["a (Linux) node=1 key=old"]}})
        found = changes.compare(self.path, "host", {"items": {"devices": [
            "a (Linux) node=1 key=new", "b (Linux) node=2 key=x"]}})
        self.assertEqual([f["severity"] for f in found], ["critical", "warning"])

    def test_login_error_and_detail_limit(self):
        changes.compare(self.path, "host", {"items": {"logins": []}})
        found = changes.compare(self.path, "host", {
            "items": {"logins": [str(i) for i in range(10)]},
            "errors": {"logins": "unavailable"},
        })
        self.assertEqual(found[-1]["severity"], "info")
        self.assertIn("(+2 more)", found[0]["detail"])

    def test_tailnet_local_and_api(self):
        status = {"Self": {"HostName": "h", "OS": "Linux", "ID": "1", "PublicKey": "abc"}}
        run = mock.Mock(return_value=mock.Mock(returncode=0, stdout=json.dumps(status)))
        local = changes.read_tailnet(self.path, run=run)
        self.assertEqual(local["source"], "local")
        self.assertEqual(local["items"]["devices"][0], "h (Linux) node=1 key=abc")
        self.assertEqual(changes.api_devices({"devices": [{"hostname": "h", "os": "Linux",
                                                           "nodeId": "1", "nodeKey": "abc"}]}),
                         ["h (Linux) node=1 key=abc"])

    def test_api_failure(self):
        self.path.write_text(json.dumps({"client_id": "id", "client_secret": "secret"}))
        failed = changes.read_tailnet(self.path, urlopen=mock.Mock(side_effect=OSError("offline")))
        self.assertEqual(failed["source"], "api")
        self.assertIn("devices", failed["errors"])
        self.assertNotIn("items", failed)


if __name__ == "__main__":
    unittest.main()
