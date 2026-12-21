#!/usr/bin/env python3
"""Run facts.py and the Rust agent-facts side by side on this machine and compare their JSON.

    python3 facts/rust/compare.py [--bin facts/rust/target/x86_64-unknown-linux-musl/release/agent-facts]
                                  [--config facts.json] [words...]

Both run from one temporary folder with the same facts.json, once for each word set ("", "live", "security", or the
words given). Reports keys only one side has, type differences, and values that differ, skipping numbers that move
between two runs a second apart (load, CPU, free memory, ages, temperatures...). Exit 1 if anything else differs.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
FACTS_PY = HERE.parent / "facts.py"
MOVING = {"collected_at", "cpu_pct", "load", "mem_available_gb", "swap_used_gb", "uptime_hours", "age_hours", "age_s",
          "max_c", "free_gb", "used_pct", "status", "failed_last_hour", "last_hour_covers_h", "last_24h_covers_h",
          "use_pct", "temp_c", "power_w", "mem_used_mb", "until"}


def kind(v):
    return "number" if isinstance(v, (int, float)) and not isinstance(v, bool) else type(v).__name__


def diff(a, b, path, out):
    key = path.rsplit(".", 1)[-1].split("[")[0]
    if key in MOVING:
        return
    if kind(a) != kind(b):
        out.append(f"{path}: python {kind(a)} {json.dumps(a)[:80]} / rust {kind(b)} {json.dumps(b)[:80]}")
    elif isinstance(a, dict):
        if list(a) != list(b):
            only_a, only_b = [k for k in a if k not in b], [k for k in b if k not in a]
            if only_a or only_b:
                out.append(f"{path}: keys only in python {only_a}, only in rust {only_b}")
            else:
                out.append(f"{path}: key order python {list(a)} / rust {list(b)}")
        for k in a:
            if k in b:
                diff(a[k], b[k], f"{path}.{k}", out)
    elif isinstance(a, list):
        if len(a) != len(b):
            out.append(f"{path}: {len(a)} items in python, {len(b)} in rust")
        for i, (x, y) in enumerate(zip(a, b)):
            diff(x, y, f"{path}[{i}]", out)
    elif a != b:
        out.append(f"{path}: python {json.dumps(a)[:80]} / rust {json.dumps(b)[:80]}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bin", default=str(HERE / "target/x86_64-unknown-linux-musl/release/agent-facts"))
    ap.add_argument("--config", help="a facts.json to use (default: none)")
    ap.add_argument("words", nargs="*")
    a = ap.parse_args()
    sets = [a.words] if a.words else [[], ["live"], ["security"]]
    bad = 0
    with tempfile.TemporaryDirectory() as t:
        d = Path(t)
        shutil.copy(FACTS_PY, d / "facts.py")
        shutil.copy(a.bin, d / "agent-facts")
        if a.config:
            shutil.copy(a.config, d / "facts.json")
        env = {k: v for k, v in os.environ.items() if k != "SSH_ORIGINAL_COMMAND"}
        for words in sets:
            py = subprocess.run([sys.executable, "-I", str(d / "facts.py"), *words], capture_output=True, text=True,
                                timeout=300, env=env)
            rs = subprocess.run([str(d / "agent-facts"), *words], capture_output=True, text=True, timeout=300, env=env)
            label = " ".join(words) or "(everything)"
            try:
                pj, rj = json.loads(py.stdout), json.loads(rs.stdout)
            except ValueError as e:
                print(f"== {label}: not JSON ({e})\npython: {py.stdout[:300]}{py.stderr[-300:]}\n"
                      f"rust: {rs.stdout[:300]}{rs.stderr[-300:]}")
                bad += 1
                continue
            out = []
            diff(pj, rj, "$", out)
            print(f"== {label}: {'same' if not out else f'{len(out)} differences'}")
            for line in out:
                print("   " + line)
            bad += bool(out)
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
