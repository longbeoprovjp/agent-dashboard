"""Drive health findings from Beszel's S.M.A.R.T. data."""
import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "coordinator"))
from agent import drive_rules  # noqa: E402


def drive(**kw):
    d = {"machine": "optiplex", "model": "TOSHIBA", "dev": "/dev/sda", "type": "sat", "state": "PASSED",
         "hours": 60680, "temp": 31, "attrs": {"Reallocated_Sector_Ct": 0, "Current_Pending_Sector": 0}}
    d.update(kw)
    return d


class DriveRules(unittest.TestCase):
    def test_healthy_drives_quiet(self):
        nvme = drive(type="nvme", attrs={"PercentageUsed": 2, "AvailableSpare": 100, "AvailableSpareThreshold": 10,
                                         "MediaErrors": 0})
        self.assertEqual(drive_rules([drive(), nvme]), [])
        self.assertEqual(drive_rules(None), [])

    def test_failing_self_check_critical(self):
        (f,) = drive_rules([drive(state="FAILED")])
        self.assertEqual((f["severity"], f["machine"]), ("critical", "optiplex"))

    def test_bad_sectors(self):
        (f,) = drive_rules([drive(attrs={"Reallocated_Sector_Ct": 8})])
        self.assertEqual(f["severity"], "warning")
        self.assertIn("reallocated sector ct 8", f["detail"])
        (f,) = drive_rules([drive(attrs={"Current_Pending_Sector": 1})])
        self.assertEqual(f["severity"], "critical")

    def test_nvme_wear_spare_heat(self):
        out = drive_rules([drive(type="nvme", temp=75, attrs={"PercentageUsed": 85, "AvailableSpare": 5,
                                                              "AvailableSpareThreshold": 10, "MediaErrors": 3})])
        self.assertEqual(sorted(f["what"].split(" ", 1)[1] for f in out),
                         ["has media errors", "is out of spare blocks", "is running hot", "is wearing out"])


if __name__ == "__main__":
    unittest.main()
