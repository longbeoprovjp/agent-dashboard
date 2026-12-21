"""running_work (updates/update_ctl.py, copied in gpu/idle_shutdown.py): what a restart or power-off would cut short."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "updates"))
sys.path.insert(0, str(ROOT / "gpu"))
sys.path.insert(0, str(ROOT / "coordinator"))
import agent  # noqa: E402
import idle_shutdown  # noqa: E402
import update_ctl  # noqa: E402

HZ = os.sysconf("SC_CLK_TCK")


def stat(ppid, cpu_seconds, comm="x"):
    ticks = int(cpu_seconds * HZ)
    # fields after "(comm)": state ppid pgrp session tty tpgid flags minflt cminflt majflt cmajflt utime stime ...
    return f"1 ({comm}) S {ppid} 1 1 0 -1 0 0 0 0 0 {ticks} 0 0 0 20 0 1 0\n"


class FakeProc:
    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def add(self, pid, cmd, cgroup, cpu, ppid=1):
        d = self.root / str(pid)
        d.mkdir()
        (d / "stat").write_text(stat(ppid, cpu))
        (d / "cgroup").write_text(f"0::{cgroup}\n")
        (d / "cmdline").write_bytes(b"\0".join(a.encode() for a in cmd) + b"\0")


def gpu(apps="", use="0"):
    def runner(cmd, timeout=60):
        if "--query-compute-apps=pid,process_name,used_memory" in cmd:
            return 0, apps, ""
        return 0, use + "\n", ""
    return runner


def no_gpu(cmd, timeout=60):
    return -1, "", "nvidia-smi: not installed"


SESSION = "/user.slice/user-1000.slice/session-12.scope"
SERVICE = "/user.slice/user-1000.slice/user@1000.service/app.slice/nightly-batch.service"


class RunningWorkTest(unittest.TestCase):
    def setUp(self):
        self.proc = FakeProc()
        self.addCleanup(self.proc.tmp.cleanup)
        p = self.proc
        p.add(100, ["/usr/bin/python3", "run_all.sh", "--all"], SESSION, cpu=7200)   # the setsid training job
        p.add(101, ["-bash"], SESSION, cpu=2)                                         # an idle shell
        p.add(102, ["/usr/bin/python3", "batch.py"], SERVICE, cpu=9000)              # a service: started again on boot
        p.add(103, ["sshd: alice@notty"], SESSION, cpu=1)
        p.add(200, ["python3", "update_ctl.py", "restart"], SESSION, cpu=999, ppid=103)   # this check and its login

    def work(self, mod, runner=no_gpu, load=0.2, cores=8):
        return mod.running_work(proc=self.proc.root, runner=runner, own=200, load=load, cores=cores)

    def test_setsid_job_found_service_and_own_login_not(self):
        for mod in (update_ctl, idle_shutdown):
            self.assertEqual(self.work(mod), ["python3 run_all.sh --all (pid 100, 2.0 h of CPU)"], mod.__name__)

    def test_gpu_programs_but_not_ollama_or_services(self):
        self.proc.add(719, ["python", "main.py", "--port", "8188"], "/system.slice/comfyui.service", cpu=50)
        self.proc.add(825, ["kwin_wayland"], "/user.slice/user-957.slice/user@957.service/session.slice/plasma-login-kwin_wayland.service", cpu=5)
        apps = ("100, /usr/bin/python3, 9000\n555, /usr/local/bin/ollama, 5400\n719, python, 106\n"
                "825, /usr/bin/kwin_wayland, 12\n")
        self.assertEqual(self.work(update_ctl, gpu(apps, "87")),
                         ["on the GPU: python3 (pid 100, 9000 MB)", "GPU 87% busy"])   # pid 100 listed once

    def test_remote_shell_jobs_count(self):
        """precision-ssh runs commands under tailcat-cmd.service: a job there is a person's, on the GPU or not."""
        shell = "/system.slice/tailcat-cmd.service"
        self.proc.add(400, ["python3", "widar.py"], shell, cpu=90)
        self.proc.add(401, ["python3", "gpu_test.py"], shell, cpu=3)
        out = self.work(update_ctl, gpu("401, python3, 2048\n"))
        self.assertIn("on the GPU: python3 (pid 401, 2048 MB)", out)
        self.assertIn("python3 widar.py (pid 400, 2 min of CPU)", out)

    def test_desktop_login_isnt_work(self):
        self.proc.add(1193, ["/usr/bin/gnome-shell"], "/user.slice/user-1000.slice/session-3.scope", cpu=600)

        def runner(cmd, timeout=60):
            if cmd[:2] == ["loginctl", "show-session"]:
                return 0, "wayland\n" if cmd[2] == "3" else "tty\n", ""
            return -1, "", "nvidia-smi: not installed"
        self.assertEqual(self.work(update_ctl, runner), ["python3 run_all.sh --all (pid 100, 2.0 h of CPU)"])

    def test_high_load(self):
        self.assertIn("high CPU load (7.0 on 8 cores)", self.work(update_ctl, load=7.0))
        self.assertNotIn("high CPU load (1.9 on 2 cores)", self.work(update_ctl, load=1.9, cores=2))

    def test_nothing_running(self):
        empty = FakeProc()
        self.addCleanup(empty.tmp.cleanup)
        self.assertEqual(update_ctl.running_work(proc=empty.root, runner=gpu("", "3"), own=1, load=0.1, cores=4), [])

    def test_long_list_is_cut(self):
        for i in range(10):
            self.proc.add(300 + i, ["job", str(i)], SESSION, cpu=600 + i)
        out = self.work(update_ctl)
        self.assertEqual(len(out), 7)
        self.assertEqual(out[-1], "and 5 more")


class ActTest(unittest.TestCase):
    def setUp(self):
        p = [mock.patch.object(update_ctl, "ARCH", False),
             mock.patch.object(update_ctl, "unit_prop", return_value="inactive"),
             mock.patch.object(update_ctl, "restart_at", return_value=None)]
        for x in p:
            x.start()
            self.addCleanup(x.stop)

    def test_restart_waits_for_a_yes(self):
        calls = []
        with mock.patch.object(update_ctl, "running_work", return_value=["train.py (pid 7, 3.0 h of CPU)"]), \
                mock.patch.object(update_ctl, "run", side_effect=lambda cmd, timeout=60: calls.append(cmd) or (0, "", "")):
            out = update_ctl.act("restart")
            self.assertEqual(out, {"error": "still working: 1 thing running", "work": ["train.py (pid 7, 3.0 h of CPU)"]})
            self.assertEqual(calls, [])
            self.assertEqual(update_ctl.act("restart-force")["done"], "restart")
            self.assertEqual(calls, [["sudo", "-n", "/usr/sbin/shutdown", "-r", "+1"]])

    def test_idle_restarts_at_once(self):
        with mock.patch.object(update_ctl, "running_work", return_value=[]), \
                mock.patch.object(update_ctl, "run", return_value=(0, "", "")):
            self.assertEqual(update_ctl.act("restart")["done"], "restart")


class PowerCommandTest(unittest.TestCase):
    """agent.py power <machine> soft (the command line) asks the same question as the dashboard's button."""
    cfg = {"machines": [{"name": "gpu", "power_via": "box", "updates": True}, {"name": "box"}]}

    def test_soft_refuses_while_busy(self):
        with mock.patch.object(agent, "control", return_value={"work": ["on the GPU: python3 (pid 1, 10 MB)"]}), \
                mock.patch.object(agent, "collect") as collect:
            out = agent.power(self.cfg, "gpu", "soft")
            self.assertEqual(out["work"], ["on the GPU: python3 (pid 1, 10 MB)"])
            collect.assert_not_called()


if __name__ == "__main__":
    unittest.main()
