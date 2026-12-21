#!/usr/bin/env bash
# Lets the coordinator read facts from one machine, and nothing else.
# Run ON THE WATCHED MACHINE, from this folder:   bash install-facts.sh "<coordinator's agent_facts.pub line>" <coordinator IP>[,<IP>...]
# - copies facts/facts.py (and facts/facts.json if present) to ~/.local/share/agent-facts/
# - adds the key to ~/.ssh/authorized_keys with restrict (no shell, no forwarding), from= (only the coordinator's
#   addresses) and command= (it can only run facts.py, whatever it asks for). Safe to run again.
# - FACTS_BIN=<path to the Rust agent-facts binary> (facts/rust/README.md): installs it next to facts.py and points
#   command= at it instead; no Python needed. Run again without FACTS_BIN to go back to facts.py.
set -euo pipefail
cd "$(dirname "$0")"
key=${1:?public key line}; from=${2:?coordinator address(es)}
dest=$HOME/.local/share/agent-facts
install -d -m 700 "$dest"
install -m 644 facts/facts.py "$dest/facts.py"
if [[ -n ${FACTS_BIN:-} ]]; then
  install -m 755 "$FACTS_BIN" "$dest/agent-facts"; run="$dest/agent-facts"
else
  run="/usr/bin/python3 -I $dest/facts.py"
fi
[[ -f facts/facts.json ]] && install -m 600 facts/facts.json "$dest/facts.json"
install -d -m 700 "$HOME/.ssh"
ak=$HOME/.ssh/authorized_keys
touch "$ak"; chmod 600 "$ak"
body=$(awk '{print $2}' <<<"$key")
line="restrict,from=\"$from\",command=\"$run\" $key"
if grep -qF "$body" "$ak"; then
  { grep -vF "$body" "$ak" || true; } > "$ak.new"; echo "$line" >> "$ak.new"; mv "$ak.new" "$ak"; echo "updated the agent key"
else
  cp "$ak" "$ak.before-agent-facts"; echo "$line" >> "$ak"; echo "added the agent key (old file: $ak.before-agent-facts)"
fi
$run >/dev/null && echo "facts run here ($run)"
