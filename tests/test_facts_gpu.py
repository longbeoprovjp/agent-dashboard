"""facts.py's GPU parts: token totals from the counter's database, Ollama's loaded models, the wake packet."""
import json
import socket
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "facts"))
sys.path.insert(0, str(ROOT / "gpu"))
import facts  # noqa: E402
import ollama_counter  # noqa: E402
from test_ollama_counter import FakeOllama, serve  # noqa: E402


class GpuFactsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / "t.db")

    def tearDown(self):
        self.tmp.cleanup()

    def test_token_totals(self):
        st = ollama_counter.Store(self.db)
        now = time.time()
        st.add("qwen2.5:7b", 100, 40, 2_000_000_000, now=now)
        st.add("qwen2.5:7b", 50, 20, 1_000_000_000, now=now)
        st.add("llama3.1:8b", 10, 30, 1_000_000_000, now=now)
        st.add("old", 1, 1, 1, now=now - 3 * 86400)   # not today, not in the last 24 h
        st.con.close()
        t = facts.ollama_tokens(self.db, now)
        self.assertEqual(t["today"], {"requests": 3, "in": 160, "out": 90, "tokens_per_s": 22.5})
        self.assertEqual([m["model"] for m in t["models_today"]], ["qwen2.5:7b", "llama3.1:8b"])
        self.assertEqual(t["models_today"][0]["tokens_per_s"], 20.0)
        self.assertEqual(len(t["hours"]), 1)
        self.assertTrue(t["last_request"])

    def test_no_database_yet(self):
        self.assertIn("error", facts.ollama_tokens(self.db))

    def test_ollama_up_and_down(self):
        class PS(FakeOllama):
            def do_GET(self):
                self.send({"models": [{"name": "qwen2.5:7b", "size": 5_400_000_000, "size_vram": 5_400_000_000,
                                       "expires_at": "2026-12-06T17:00:00-06:00"}]})
        srv = serve(PS)
        try:
            out = facts.ollama({"ollama": {"url": f"http://127.0.0.1:{srv.server_address[1]}", "db": self.db}})
        finally:
            srv.shutdown()
            srv.server_close()
        self.assertTrue(out["up"])
        self.assertEqual(out["models"][0], {"name": "qwen2.5:7b", "vram_gb": 5.4, "size_gb": 5.4,
                                            "until": "2026-12-06T17:00:00-06:00"})
        down = facts.ollama({"ollama": {"url": "http://127.0.0.1:9", "db": self.db}})
        self.assertFalse(down["up"])

    def test_wake_sends_magic_packet_only_to_listed_machines(self):
        rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        rx.bind(("127.0.0.1", 0))
        rx.settimeout(3)
        cfg = {"wake": {"precision": {"mac": "AA-BB-CC-DD-EE-01", "broadcast": "127.0.0.1",
                                      "port": rx.getsockname()[1]}}}
        try:
            self.assertEqual(facts.wake(cfg, "precision"), {"sent": "precision", "mac": "aa:bb:cc:dd:ee:01"})
            pkt = rx.recv(200)
        finally:
            rx.close()
        self.assertEqual(pkt, b"\xff" * 6 + bytes.fromhex("aabbccddee01") * 16)
        self.assertIn("error", facts.wake(cfg, "optiplex"))
        self.assertIn("error", facts.wake({"wake": {"x": {"mac": "nope"}}}, "x"))

    def test_wake_add_lists_a_machine_and_keeps_the_rest(self):
        p = Path(self.tmp.name) / "facts.json"
        p.write_text(json.dumps({"smart": [1], "wake": {"precision": {"mac": "aa:bb:cc:dd:ee:01", "broadcast": "192.168.1.255"}}}))
        self.assertTrue(facts.wake_add(p, "office-pc", "AA-BB-CC-DD-EE-02", "192.168.1.255")["changed"])
        cfg = json.loads(p.read_text())
        self.assertEqual(cfg["smart"], [1])
        self.assertEqual(cfg["wake"]["precision"]["mac"], "aa:bb:cc:dd:ee:01")
        self.assertEqual(cfg["wake"]["office-pc"], {"mac": "aa:bb:cc:dd:ee:02", "broadcast": "192.168.1.255"})
        self.assertTrue((p.parent / "facts.json.before-wake-office-pc").exists())
        self.assertFalse(facts.wake_add(p, "office-pc", "aa:bb:cc:dd:ee:02", "192.168.1.255")["changed"])
        for bad in (("x", "aa:bb:cc:dd:ee:02", "8.8.8.8"), ("x", "nope", "192.168.1.255"),
                    ("../x", "aa:bb:cc:dd:ee:02", "192.168.1.255"), ("x", "aa:bb:cc:dd:ee:02", "127.0.0.1")):
            self.assertIn("error", facts.wake_add(p, *bad))
        self.assertEqual(json.loads(p.read_text()), cfg)


if __name__ == "__main__":
    unittest.main()
