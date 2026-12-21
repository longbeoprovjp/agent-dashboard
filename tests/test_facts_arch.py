"""facts.py on Arch/CachyOS (the Precision): pending pacman updates, and AppImage mounts left out of the disks."""
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "facts"))
import facts  # noqa: E402


def only(*present):
    real = Path.exists
    return lambda self: str(self) in present if str(self).startswith("/usr/bin/") else real(self)


class ArchFactsTest(unittest.TestCase):
    def test_pacman_updates(self):
        with mock.patch.object(Path, "exists", only("/usr/bin/pacman")), \
                mock.patch.object(facts, "run", return_value=(0, "linux 7.3.8-1 -> 7.3.9-1\nmesa 26.0-1 -> 26.0-2\n", "")):
            u = facts.updates()
        self.assertEqual(u["upgradable"], 2)
        self.assertEqual(u["examples"], ["linux", "mesa"])
        self.assertEqual(u["security"], 0)
        self.assertIsNone(u["auto"])   # no "automatic security updates are off" warning on Arch

    def test_pacman_nothing_to_update(self):
        with mock.patch.object(Path, "exists", only("/usr/bin/pacman")), \
                mock.patch.object(facts, "run", return_value=(1, "", "")):
            self.assertEqual(facts.updates()["upgradable"], 0)

    def test_neither_apt_nor_pacman(self):
        with mock.patch.object(Path, "exists", only()):
            self.assertIsNone(facts.updates())

    def test_appimage_mount_skipped(self):
        mounts = ("/dev/sda2 / btrfs rw 0 0\n"
                  "EpicGame /tmp/.mount_EpicGankIOoI fuse.EpicGame ro 0 0\n")
        st = mock.Mock(f_blocks=100, f_frsize=4096, f_bavail=50)
        with mock.patch("builtins.open", mock.mock_open(read_data=mounts)), mock.patch.object(facts.os, "statvfs", return_value=st):
            self.assertEqual([d["mount"] for d in facts.disks()], ["/"])

    def test_smart_from_cache(self):
        import json, os, tempfile, time
        with tempfile.TemporaryDirectory() as t:
            dev, cache = Path(t) / "dev", Path(t) / "c.json"
            dev.touch()
            cfg = {"smart": [{"name": "HDD", "device": str(dev), "cache": str(cache)}]}
            self.assertIn("no reading yet", facts.smart(cfg)[0]["error"])
            cache.write_text(json.dumps({"smart_status": {"passed": True}, "temperature": {"current": 41},
                                         "ata_smart_attributes": {"table": [{"id": 5, "raw": {"value": 0}}]}}))
            r = facts.smart(cfg)[0]
            self.assertEqual((r["state"], r["passed"], r["temp_c"], r["reallocated"]), ("ok", True, 41, 0))
            old = time.time() - 5 * 3600
            os.utime(cache, (old, old))
            self.assertIn("hours ago", facts.smart(cfg)[0]["error"])


if __name__ == "__main__":
    unittest.main()
