# agent-facts: facts.py in Rust

The same program as `facts/facts.py`, as one static binary (2.7 MB, musl): same words (`live`, `security`,
`wake NAME`, `power NAME status|on|soft`), same `facts.json` next to it, same JSON out. A watched machine then needs
no Python for the agent. `facts.py` stays the reference: change both, or change facts.py and port it.

## Build and test

```
cd facts/rust
cargo test --release
cargo build --release --target x86_64-unknown-linux-musl     # -> target/x86_64-unknown-linux-musl/release/agent-facts
python3 compare.py --config <some facts.json>                # facts.py and the binary side by side on this machine
python3 compare.py --config <some facts.json> wake precision # one word set only
```

`.cargo/config.toml` builds the bundled SQLite (the Ollama token counter) with gcc, since no musl C compiler is
installed; `SQLITE_DISABLE_LFS` is what makes that link.

`compare.py` runs both from one temporary folder and reports keys, types and values that differ, skipping numbers that
move between two runs (load, CPU, free memory, ages, temperatures). With a facts.json that turns on every section
(backup logs and folders, SMART, Ollama with a token database, security with the firewall, wake, power), every word
(`live`, `security`, `wake`, `power`) comes out the same. Run time is about the same as facts.py (~1.3 s: the 0.5 s
CPU sample, docker and the other outside commands are most of it); the program's own memory is 14 MB against
Python's 30 MB.

## Switching one machine (when you decide to)

On the watched machine, from this repo with the binary built (or copied in):

```
FACTS_BIN=facts/rust/target/x86_64-unknown-linux-musl/release/agent-facts bash install-facts.sh "<agent_facts.pub line>" <coordinator IP>
```

It installs `~/.local/share/agent-facts/agent-facts` next to facts.py and points the key's `command=` at it. To go back,
run install-facts.sh again without `FACTS_BIN`. Nothing changes on the coordinator: it reads the same JSON.
Not covered by install-facts.sh: a machine that runs facts.py through another forced command (such as the power key
of the machine in "power_via"); change those by hand if wanted. Try a quiet machine first, then press Refresh on the
dashboard.

## Where it differs from facts.py on purpose

- SMART: if `sudo`/`smartctl` can't start or times out, the error goes on that drive's row; facts.py drops the whole
  `smart` section to one error.
- `power`: missing `host`/`user`/`password_file` or no `ipmitool` gives a JSON error; facts.py stopped with a traceback.
- Non-ASCII text is written as UTF-8 instead of `\uXXXX` escapes (same JSON once parsed).
- The Ollama URL must be `http://` (it is always this machine).
- Error texts for exceptions use Python's wording where it matters to people (`[Errno 2] No such file or directory:
  '/path'`); rarer ones are worded differently.

Kept as facts.py does it (worth fixing in both later): with `"ollama"` in facts.json but no `nvidia-smi`, the whole
`ollama` section becomes one error.
