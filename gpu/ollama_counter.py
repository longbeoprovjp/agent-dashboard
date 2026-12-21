#!/usr/bin/env python3
"""Ollama token counter: sits on Ollama's usual port, passes every request through to Ollama on a private port,
and adds up tokens in/out per model per hour in SQLite. Ollama itself only reports counts per reply.

Runs on a GPU machine (Precision, Supermicro), standard library only:
    OLLAMA_HOST=127.0.0.1:11435 ollama serve          # Ollama moves to a private port
    python3 ollama_counter.py --listen 100.x.y.z:11434 --upstream http://127.0.0.1:11435 --db ~/ollama-tokens.db

Counted, from the final message of each reply (streamed or not):
- /api/generate, /api/chat:   prompt_eval_count (in), eval_count (out), eval_duration (for tokens per second)
- /api/embed, /api/embeddings: prompt_eval_count (in)
- /v1/... (OpenAI style):      usage.prompt_tokens / usage.completion_tokens (streamed replies only carry usage
                               when the client asks for it with stream_options.include_usage)
Everything else (/api/ps, /api/tags, pulls, ...) passes through uncounted. The counter never changes a request or a
reply. facts.py reads the database (read-only) for the dashboard; `last_request` tells when Ollama was last used,
for suspending an idle machine.
"""
import argparse
import http.client
import json
import os
import sqlite3
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers",
       "transfer-encoding", "upgrade", "host", "content-length"}
SCHEMA = """
create table if not exists tokens (hour text, model text, requests integer, tokens_in integer, tokens_out integer,
                                   eval_ns integer, primary key (hour, model));
create table if not exists meta (key text primary key, value text);
"""


class Store:
    """Hourly totals per model. One connection, guarded by a lock: requests finish one at a time anyway (one GPU)."""

    def __init__(self, path):
        self.lock = threading.Lock()
        self.con = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.con.execute("pragma journal_mode=wal")   # facts.py can read while the counter writes
        self.con.executescript(SCHEMA)

    def add(self, model, tokens_in, tokens_out, eval_ns, now=None):
        now = time.time() if now is None else now
        hour = time.strftime("%Y-%m-%dT%H:00", time.localtime(now))
        with self.lock:
            self.con.execute(
                "insert into tokens values (?, ?, 1, ?, ?, ?) on conflict (hour, model) do update set "
                "requests = requests + 1, tokens_in = tokens_in + excluded.tokens_in, "
                "tokens_out = tokens_out + excluded.tokens_out, eval_ns = eval_ns + excluded.eval_ns",
                (hour, model or "?", tokens_in, tokens_out, eval_ns))
            self.touch(now)

    def touch(self, now=None):
        """Any request to a model (counted or not) counts as use, for the idle timer."""
        now = time.time() if now is None else now
        self.con.execute("insert or replace into meta values ('last_request', ?)",
                         (time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(now)),))


class Counter:
    """Watches one reply's bytes as they pass and keeps the counts from its final message."""

    def __init__(self, path, model=None):
        self.path, self.model = path, model
        self.buf = b""
        self.found = None   # (model, tokens_in, tokens_out, eval_ns)

    def feed(self, chunk):
        self.buf += chunk
        *lines, self.buf = self.buf.split(b"\n")
        for line in lines:
            self.line(line)

    def close(self):
        if self.buf.strip():
            self.line(self.buf)
        self.buf = b""
        return self.found

    def line(self, line):
        line = line.strip()
        if line.startswith(b"data:"):   # OpenAI-style streaming (server-sent events)
            line = line[5:].strip()
        if not line.startswith(b"{"):
            return
        try:
            j = json.loads(line)
        except ValueError:
            return
        if not isinstance(j, dict):
            return
        model = j.get("model") or self.model
        if isinstance(j.get("usage"), dict):   # /v1/...
            u = j["usage"]
            self.found = (model, int(u.get("prompt_tokens") or 0), int(u.get("completion_tokens") or 0), 0)
        elif j.get("done") is True or "prompt_eval_count" in j and "embeddings" in j:   # /api/..., last message
            self.found = (model, int(j.get("prompt_eval_count") or 0), int(j.get("eval_count") or 0),
                          int(j.get("eval_duration") or 0))
        elif "embeddings" in j or "embedding" in j:   # older /api/embeddings: no counts at all
            self.found = (model, 0, 0, 0)


MODEL_PATHS = ("/api/generate", "/api/chat", "/api/embed", "/api/embeddings", "/v1/")


def make_handler(upstream, store, timeout):
    up = urllib.parse.urlsplit(upstream)

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):   # quiet: one line per request would fill the journal
            pass

        def body(self):
            if self.headers.get("Transfer-Encoding", "").lower() == "chunked":
                out = b""
                while True:
                    size = int(self.rfile.readline().split(b";")[0].strip() or b"0", 16)
                    if not size:
                        self.rfile.readline()
                        return out
                    out += self.rfile.read(size)
                    self.rfile.readline()
            n = int(self.headers.get("Content-Length") or 0)
            return self.rfile.read(n) if n else b""

        def relay(self):
            data = self.body()
            path = self.path
            counted = path.startswith(MODEL_PATHS)
            model = None
            if counted and data:
                try:
                    model = json.loads(data).get("model")
                except (ValueError, AttributeError):
                    pass
            headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP}
            conn = http.client.HTTPConnection(up.hostname, up.port or 80, timeout=timeout)
            try:
                conn.request(self.command, path, body=data or None, headers=headers)
                resp = conn.getresponse()
            except OSError as e:
                msg = json.dumps({"error": f"ollama not reachable: {e}"}).encode()
                self.send_response(502)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(msg)))
                self.end_headers()
                self.wfile.write(msg)
                return
            self.send_response(resp.status, resp.reason)
            for k, v in resp.getheaders():
                if k.lower() not in HOP:
                    self.send_header(k, v)
            length = resp.getheader("Content-Length")
            chunked = length is None and self.command != "HEAD" and resp.status not in (204, 304)
            if chunked:
                self.send_header("Transfer-Encoding", "chunked")
            elif length is not None:
                self.send_header("Content-Length", length)
            self.end_headers()
            counter = Counter(path, model) if counted and resp.status == 200 else None
            try:
                while True:
                    chunk = resp.read1(65536) if self.command != "HEAD" else b""
                    if not chunk:
                        break
                    if counter:
                        counter.feed(chunk)
                    if chunked:
                        self.wfile.write(b"%x\r\n%s\r\n" % (len(chunk), chunk))
                    else:
                        self.wfile.write(chunk)
                    self.wfile.flush()   # streamed tokens reach the client as Ollama makes them
                if chunked:
                    self.wfile.write(b"0\r\n\r\n")
            except (BrokenPipeError, ConnectionResetError):   # client went away mid-reply: still count what ran
                self.close_connection = True
            finally:
                conn.close()
                if counted:
                    found = counter.close() if counter else None
                    try:
                        if found:
                            store.add(*found)
                        else:
                            with store.lock:
                                store.touch()
                    except sqlite3.Error as e:
                        print(f"counter: can't write {e}", file=sys.stderr)

        do_GET = do_POST = do_PUT = do_DELETE = do_HEAD = do_OPTIONS = do_PATCH = relay

    return Handler


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--listen", default="127.0.0.1:11434", help="address:port to listen on (Ollama's usual port)")
    p.add_argument("--upstream", default="http://127.0.0.1:11435", help="where Ollama itself listens")
    p.add_argument("--db", default="~/ollama-tokens.db")
    p.add_argument("--timeout", type=float, default=900, help="seconds to wait for Ollama (loading a model is slow)")
    a = p.parse_args(argv)
    host, _, port = a.listen.rpartition(":")
    store = Store(os.path.expanduser(a.db))
    server = ThreadingHTTPServer((host, int(port)), make_handler(a.upstream, store, a.timeout))
    server.daemon_threads = True
    print(f"ollama counter on {a.listen} -> {a.upstream}, totals in {a.db}", file=sys.stderr)
    server.serve_forever()


if __name__ == "__main__":
    main()
