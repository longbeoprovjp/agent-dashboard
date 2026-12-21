"""A machine without Docker installed is not a problem; a Docker that is installed but not working still is."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "coordinator"))
import agent  # noqa: E402


def docker_findings(error, machine=None):
    m = {"name": "box", **(machine or {})}
    found = agent.rules({"box": {"docker": {"error": error}}}, [], {"machines": [m]})
    return [f["what"] for f in found if f["what"] == "can't read Docker"]


class NoDockerTest(unittest.TestCase):
    def test_python_facts_without_docker(self):
        self.assertEqual(docker_findings("FileNotFoundError: [Errno 2] No such file or directory: 'docker'"), [])

    def test_python_facts_without_docker_since_run_catches_it(self):
        self.assertEqual(docker_findings("docker: not installed"), [])

    def test_rust_facts_without_docker(self):
        self.assertEqual(docker_findings("docker: No such file or directory (os error 2)"), [])

    def test_daemon_down_still_warns(self):
        self.assertEqual(docker_findings("Cannot connect to the Docker daemon at unix:///var/run/docker.sock"),
                         ["can't read Docker"])

    def test_no_permission_still_warns(self):
        self.assertEqual(docker_findings("permission denied while trying to connect to the Docker daemon socket"),
                         ["can't read Docker"])

    def test_no_docker_setting_still_wins(self):
        self.assertEqual(docker_findings("Cannot connect to the Docker daemon", {"no_docker": True}), [])


if __name__ == "__main__":
    unittest.main()
