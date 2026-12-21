"""The Ollama token counter against a fake Ollama: python3 -m unittest discover -s tests"""
import json
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "gpu"))
import ollama_counter  # noqa: E402


class FakeOllama(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def send(self, obj, status=200):
        b = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def stream(self, lines, ctype="application/x-ndjson"):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        for line in lines:
            b = line.encode()
            self.wfile.write(b"%x\r\n%s\r\n" % (len(b), b))
            self.wfile.flush()
            time.sleep(0.01)
        self.wfile.write(b"0\r\n\r\n")

    def do_GET(self):
        self.send({"models": []})

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        m = req.get("model")
        if self.path == "/api/chat" and req.get("stream", True):
            parts = [{"model": m, "message": {"content": w}, "done": False} for w in ("Hel", "lo")]
            # the final message is split over two chunks, to check the counter joins lines
            final = json.dumps({"model": m, "done": True, "prompt_eval_count": 12, "eval_count": 2,
                                "eval_duration": 50_000_000}) + "\n"
            self.stream([json.dumps(p) + "\n" for p in parts] + [final[:20], final[20:]])
        elif self.path == "/api/generate":
            self.send({"model": m, "response": "hi", "done": True, "prompt_eval_count": 5, "eval_count": 3,
                       "eval_duration": 30_000_000})
        elif self.path == "/api/embed":
            self.send({"model": m, "embeddings": [[0.1, 0.2]], "prompt_eval_count": 7})
        elif self.path == "/v1/chat/completions":
            self.stream(['data: {"model": "%s", "choices": [{"delta": {"content": "x"}}]}\n\n' % m,
                         'data: {"model": "%s", "choices": [], "usage": {"prompt_tokens": 9, "completion_tokens": 4}}\n\n' % m,
                         "data: [DONE]\n\n"], ctype="text/event-stream")
        elif self.path == "/api/chat":
            self.send({"error": "model not found"}, status=404)


def serve(handler):
    s = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    s.daemon_threads = True
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s


class CounterTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "t.db"
        self.ollama = serve(FakeOllama)
        self.store = ollama_counter.Store(str(self.db))
        up = f"http://127.0.0.1:{self.ollama.server_address[1]}"
        self.proxy = serve(ollama_counter.make_handler(up, self.store, 10))
        self.base = f"http://127.0.0.1:{self.proxy.server_address[1]}"

    def tearDown(self):
        for srv in (self.proxy, self.ollama):
            srv.shutdown()
            srv.server_close()
        self.store.con.close()
        self.tmp.cleanup()

    def post(self, path, body):
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.read().decode()

    def rows(self, until=None):
        con = sqlite3.connect(self.db)
        try:
            result = {m: (r, i, o, ns) for m, r, i, o, ns in
                      con.execute("select model, requests, tokens_in, tokens_out, eval_ns from tokens")}
            if until:
                start_time = time.time()
                while not until(result) and time.time() - start_time < 2:
                    time.sleep(0.02)
                    result = {m: (r, i, o, ns) for m, r, i, o, ns in
                              con.execute("select model, requests, tokens_in, tokens_out, eval_ns from tokens")}
        finally:
            con.close()
        return result

    def test_streamed_chat_passes_through_and_counts(self):
        out = self.post("/api/chat", {"model": "llama3.1:8b", "messages": []})
        self.assertEqual(len(out.strip().splitlines()), 3)   # the reply reached the client unchanged
        self.assertEqual(self.rows(until=lambda r: 'llama3.1:8b' in r)["llama3.1:8b"], (1, 12, 2, 50_000_000))

    def test_totals_add_up_per_model(self):
        self.post("/api/generate", {"model": "qwen2.5:7b", "prompt": "a", "stream": False})
        self.post("/api/generate", {"model": "qwen2.5:7b", "prompt": "b", "stream": False})
        self.post("/api/embed", {"model": "nomic-embed-text", "input": "c"})
        rows = self.rows(until=lambda r: r.get('qwen2.5:7b', (0,))[0] == 2 and 'nomic-embed-text' in r)
        self.assertEqual(rows["qwen2.5:7b"], (2, 10, 6, 60_000_000))
        self.assertEqual(rows["nomic-embed-text"], (1, 7, 0, 0))

    def test_openai_style_usage(self):
        out = self.post("/v1/chat/completions", {"model": "llama3.1:8b", "stream": True})
        self.assertIn("[DONE]", out)
        self.assertEqual(self.rows(until=lambda r: 'llama3.1:8b' in r)["llama3.1:8b"], (1, 9, 4, 0))

    def test_other_paths_and_errors_are_not_counted(self):
        with urllib.request.urlopen(self.base + "/api/tags", timeout=10) as r:
            self.assertEqual(json.loads(r.read()), {"models": []})
        with self.assertRaises(urllib.error.HTTPError) as e:
            self.post("/api/chat", {"model": "missing", "stream": False})
        self.assertEqual(e.exception.code, 404)
        self.assertEqual(self.rows(), {})
        start_time = time.time()
        while True:
            con = sqlite3.connect(self.db)
            last = con.execute("select value from meta where key='last_request'").fetchone()
            con.close()
            if last is not None or time.time() - start_time >= 2:
                break
            time.sleep(0.02)
        self.assertIsNotNone(last)   # but a request to a model still counts as use, for the idle timer

    def test_ollama_down_gives_502(self):
        self.ollama.shutdown()
        self.ollama.server_close()
        self.ollama.shutdown = lambda: None
        with self.assertRaises(urllib.error.HTTPError) as e:
            self.post("/api/generate", {"model": "x", "stream": False})
        self.assertEqual(e.exception.code, 502)


if __name__ == "__main__":
    unittest.main()
