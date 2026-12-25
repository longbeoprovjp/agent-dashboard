"""The Disks tab's machine side (facts.py disk ...): the scan's suggestions, and clean / restore / empty refusing
anything its rules don't allow at that moment. Runs in a throwaway home folder."""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "facts")]
import facts  # noqa: E402

MB = 1000 ** 2
OLD = time.time() - 60 * 86400


def big(path, mb=12, when=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        if mb:
            os.posix_fallocate(f.fileno(), 0, mb * MB)
    if when:
        os.utime(path, (when, when))


class DiskTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(os.path.realpath(self.tmp.name)) / "home"
        h = self.home
        big(h / ".cache/thumbnails/large/a.png")
        big(h / ".cache/someapp/blob")
        big(h / ".cache/mozilla/firefox/cache2")            # browser: protected
        big(h / ".ssh/huge_known_hosts")                     # secrets: protected
        big(h / "old/node_modules/x/index.js")
        big(h / "old/package.json", 0, OLD)
        os.utime(h / "old", (OLD, OLD))
        big(h / "busy/.venv/lib/python/site.py")
        big(h / "busy/requirements.txt", 0)                  # changed today: waits
        big(h / ".nvm/versions/node/lib/node_modules/npm/a.js")   # inside an installed tool: never
        (h / ".nvm/versions/node/lib/package.json").write_text("{}")
        big(h / "Downloads/setup.iso", 12, time.time() - 30 * 86400)
        big(h / "Downloads/new.zip", 12)                     # downloaded this week: not yet
        big(h / "private/films/a.mkv")
        os.utime(h / "old/node_modules", (OLD, OLD))
        self.cfg = {"disk": {"clean": True, "protect": [str(h / "private")]}}
        self.patches = [mock.patch.object(facts, "DISK_STATE", Path(self.tmp.name) / "state.json"),
                        mock.patch.object(facts, "disk_docker", lambda cfg: []),
                        mock.patch.object(facts, "du_gb", lambda paths: 0),
                        mock.patch.object(facts, "disk_in_use", lambda: (set(), "")),
                        mock.patch.dict(os.environ, {"HOME": str(h)})]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def scan(self):
        d = facts.disk(self.cfg, ["scan"])
        self.assertEqual(d["errors"], [])
        return {f["path"].removeprefix(str(self.home) + "/"): f for f in d["findings"]}, d

    def test_suggestions_follow_the_rules(self):
        found, d = self.scan()
        self.assertEqual(found[".cache/thumbnails"]["kind"], "thumbnails")
        self.assertEqual(found[".cache/thumbnails"]["how"], "delete")
        self.assertEqual(found[".cache/someapp"]["kind"], "other-cache")
        self.assertEqual(found["old/node_modules"]["kind"], "node-modules")
        self.assertTrue(found["old/node_modules"]["ok"])
        self.assertFalse(found["busy/.venv"]["ok"])           # its project changed today
        self.assertIn("quiet days", found["busy/.venv"]["note"])
        self.assertTrue(found["Downloads/setup.iso"]["ok"])
        for never in (".cache/mozilla", ".ssh", "Downloads/new.zip", "private", "private/films"):
            self.assertNotIn(never, found)
        self.assertFalse(any(p.startswith(".nvm") for p in found))
        shielded = [p.removeprefix(str(self.home) + "/") for p, _ in d["protected"]]
        self.assertIn(".cache/mozilla", shielded)
        self.assertIn("private", shielded)
        tree = [p for p, _ in d["tree"]]
        self.assertIn(str(self.home / "private"), tree)       # the protected folder's size shows...
        self.assertNotIn(str(self.home / "private/films"), tree)   # ...its names don't

    def test_clean_hold_restore_empty(self):
        found, _ = self.scan()
        nm, th = found["old/node_modules"]["id"], found[".cache/thumbnails"]["id"]
        out = facts.disk(self.cfg, ["clean", nm, th])
        did = {r["id"]: r.get("did") for r in out["results"]}
        self.assertEqual(did, {nm: "held", th: "deleted"})
        self.assertFalse((self.home / "old/node_modules").exists())
        self.assertFalse((self.home / ".cache/thumbnails").exists())
        self.assertEqual([h["id"] for h in out["held"]], [nm])
        self.assertTrue((self.home / facts.HOLDING / nm / "node_modules/x/index.js").exists())
        again = facts.disk(self.cfg, ["clean", nm])           # once only
        self.assertFalse(again["results"][0]["ok"])
        back = facts.disk(self.cfg, ["restore", nm])
        self.assertTrue(back["results"][0]["ok"])
        self.assertTrue((self.home / "old/node_modules/x/index.js").exists())
        self.assertEqual(back["held"], [])
        found, _ = self.scan()
        facts.disk(self.cfg, ["clean", found["old/node_modules"]["id"]])
        gone = facts.disk(self.cfg, ["empty", "all"])
        self.assertTrue(gone["results"][0]["ok"])
        self.assertEqual(list((self.home / facts.HOLDING).iterdir()), [])

    def test_clean_checks_again(self):
        found, _ = self.scan()
        iso, nm, venv = (found[k]["id"] for k in ("Downloads/setup.iso", "old/node_modules", "busy/.venv"))
        os.replace(self.home / "Downloads/setup.iso", self.home / "Downloads/moved.iso")
        os.symlink(self.home / ".ssh", self.home / "Downloads/setup.iso")   # swapped for a link after the scan
        (self.home / "old/package.json").touch()                            # the project is busy again
        out = {r["id"]: r for r in facts.disk(self.cfg, ["clean", iso, nm, venv, "0123456789ab"])["results"]}
        self.assertIn("link", out[iso]["error"])
        self.assertIn("rules", out[nm]["error"])
        self.assertIn("not in the last scan", out[venv]["error"])            # never offered: ok was false
        self.assertIn("not in the last scan", out["0123456789ab"]["error"])
        self.assertTrue((self.home / ".ssh/huge_known_hosts").exists())
        self.assertTrue((self.home / "old/node_modules").exists())

    def test_in_use_and_old_scan(self):
        with mock.patch.object(facts, "disk_in_use", lambda: ({str(self.home / "old/node_modules/x")}, "")):
            found, _ = self.scan()
        self.assertFalse(found["old/node_modules"]["ok"])
        self.assertEqual(found["old/node_modules"]["note"], "a running program uses it")
        state = json.loads(facts.DISK_STATE.read_text())
        state["scanned_at"] -= 9 * 86400
        facts.DISK_STATE.write_text(json.dumps(state))
        self.assertIn("too old", facts.disk(self.cfg, ["clean", found[".cache/someapp"]["id"]])["error"])

    def test_docker_mounts_count_as_in_use(self):
        mounted = str(self.home / "old")    # a container mounts the whole project
        with mock.patch.object(facts, "disk_in_use", lambda: (set(), "", {mounted})):
            found, _ = self.scan()
        self.assertFalse(found["old/node_modules"]["ok"])
        self.assertIn("Docker", found["old/node_modules"]["note"])

    def test_tree_depth_keeps_names_shallow(self):
        self.cfg["disk"]["tree_depth"] = 1
        _, d = self.scan()
        self.assertTrue(all(p.count("/") <= str(self.home).count("/") + 1 for p, _ in d["tree"]))

    def test_held_things_expire(self):
        found, _ = self.scan()
        facts.disk(self.cfg, ["clean", found[".cache/someapp"]["id"]])
        with mock.patch.object(facts.time, "time", lambda: 10 ** 11):
            _, d = self.scan()
        self.assertEqual((d["emptied"], d["held"]), (1, []))

    def test_clean_is_off_unless_switched_on(self):
        found, _ = self.scan()
        self.cfg["disk"].pop("clean")
        self.assertIn("clean-up is off", facts.disk(self.cfg, ["clean", found[".cache/someapp"]["id"]])["error"])
        self.assertTrue((self.home / ".cache/someapp").exists())

    def test_undo_images_are_only_shown(self):
        df = {"Images": [{"Repository": "immich-before-update", "Tag": "server", "Containers": "0", "UniqueSize": "2GB",
                          "ID": "sha256:" + "a" * 64},
                         {"Repository": "alpine", "Tag": "3.22", "Containers": "0", "UniqueSize": "20MB",
                          "ID": "sha256:" + "b" * 64}]}
        self.patches[1].stop()   # the real disk_docker, with docker's answer made up
        try:
            with mock.patch.object(facts, "run", lambda cmd, timeout=20: (0, facts.json.dumps(df), "")), \
                    mock.patch.object(facts.Path, "exists", lambda self: True):
                kinds = {f["path"]: facts.DISK_KINDS[f["kind"]][3] for f in facts.disk_docker({})}
        finally:
            self.patches[1].start()
        self.assertEqual(kinds, {"immich-before-update:server": "show", "alpine:3.22": "delete"})

    def test_words_are_checked(self):
        self.assertIn("error", facts.disk(self.cfg, ["format"]))
        self.assertEqual(facts.disk(self.cfg, ["clean", "../../etc", "rm -rf"]), {"error": "no ids"})


if __name__ == "__main__":
    unittest.main()


class DiskSettingsTest(unittest.TestCase):
    """`disk settings` / `disk set B64`: the machine panel may change only clean and protect, with checked paths."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "facts.json"
        self.path.write_text(json.dumps({"ollama": {"url": "x"}, "disk": {"tree_depth": 1, "protect": ["~/a"]}}))

    def tearDown(self):
        self.tmp.cleanup()

    def set(self, change):
        import base64
        word = base64.urlsafe_b64encode(json.dumps(change).encode()).decode().rstrip("=")
        return facts.disk(json.loads(self.path.read_text()), ["set", word], self.path)

    def test_read(self):
        d = facts.disk(json.loads(self.path.read_text()), ["settings"], self.path)
        self.assertEqual((d["clean"], d["protect"], d["tree_depth"]), (False, ["~/a"], 1))

    def test_change_keeps_the_rest(self):
        out = self.set({"clean": True, "protect": ["~/a", "/srv/films/", "~/my films"]})
        self.assertEqual(out["protect"], ["~/a", "/srv/films", "~/my films"])
        saved = json.loads(self.path.read_text())
        self.assertEqual(saved["ollama"], {"url": "x"})
        self.assertEqual(saved["disk"], {"tree_depth": 1, "protect": ["~/a", "/srv/films", "~/my films"], "clean": True})
        self.assertTrue((self.path.parent / "facts.json.before-disk-set").exists())
        self.set({"protect": []})
        self.assertNotIn("protect", json.loads(self.path.read_text())["disk"])

    def test_refusals_change_nothing(self):
        before = self.path.read_text()
        for bad in ({"clean": "yes"}, {"roots": ["/"]}, {"tree_depth": 9}, {"protect": ["relative"]},
                    {"protect": ["/a/../etc"]}, {"protect": ["/"]}, {"protect": ["~"]}, {"protect": ["/a\nb"]},
                    {"protect": ["/x"] * 51}, ["clean"]):
            self.assertIn("error", self.set(bad), bad)
        for words in (["set"], ["set", "a", "b"], ["set", "!!"], ["set", "e30" * 3000]):
            self.assertIn("error", facts.disk({}, words, self.path), words)
        self.assertEqual(self.path.read_text(), before)
