#!/usr/bin/env bash
# One-command install of the dashboard (the coordinator) on the machine that watches the others.
#
#   git clone <this repo> && cd <repo> && ./install.sh
#   or: curl -fsSL <raw url of this file> | bash      (downloads the repo's tarball from $AGENT_TARBALL first)
#
# What it does (as your user; it never uses sudo):
#   1. copies the code to ~/agent-dashboard (AGENT_DIR to change it); a second run updates the code and keeps
#      config.json and data/
#   2. makes the restricted SSH keys ~/.ssh/agent_facts and ~/.ssh/agent_update if they don't exist yet
#   3. writes a first config.json if there is none: this machine only, the dashboard on its Tailscale address
#      (127.0.0.1 without Tailscale), port 8790
#   4. installs and starts the systemd user units: the dashboard and the 07:00 daily check
#      (AGENT_NO_SYSTEMD=1 skips this, e.g. in a container)
#   5. runs the first check, checks the page answers, and prints how to add a machine (agent.py invite)
set -euo pipefail
DEST=${AGENT_DIR:-$HOME/agent-dashboard}
TARBALL=${AGENT_TARBALL:-}
say() { printf '\033[1m==>\033[0m %s\n' "$*"; }
die() { printf 'install.sh: %s\n' "$*" >&2; exit 1; }

# ---- requirements
command -v python3 >/dev/null || die "python3 is needed (3.11 or newer)"
python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' || die "python3 is too old: 3.11 or newer is needed"
for c in ssh ssh-keygen ssh-keyscan; do command -v $c >/dev/null || die "$c is needed (package openssh-client)"; done

# ---- where the code comes from: this folder, or a downloaded tarball when piped from curl
SRC=$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" 2>/dev/null && pwd || true)
if [[ -z $SRC || ! -f $SRC/coordinator/agent.py ]]; then
  [[ -n $TARBALL ]] || die "run it from a clone of the repo, or set AGENT_TARBALL to the repo's .tar.gz url"
  command -v curl >/dev/null || die "curl is needed to download $TARBALL"
  tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
  say "downloading $TARBALL"
  curl -fsSL "$TARBALL" | tar -xz -C "$tmp" --strip-components=1 || die "download failed"
  SRC=$tmp
  [[ -f $SRC/coordinator/agent.py ]] || die "the download doesn't look like this repo"
fi

# ---- 1. code
fresh=1; [[ -f $DEST/config.json ]] && fresh=0
say "$([[ $fresh = 1 ]] && echo installing || echo updating) in $DEST"
mkdir -p "$DEST/data"
for d in coordinator facts updates backupcheck appscan; do
  [[ -d $SRC/$d ]] || continue
  mkdir -p "$DEST/$d"
  (cd "$SRC/$d" && find . -type f ! -path '*/__pycache__/*' ! -path './rust/target/*' -print0) |
    while IFS= read -r -d '' f; do install -D -m "$( [[ -x $SRC/$d/$f ]] && echo 755 || echo 644)" "$SRC/$d/$f" "$DEST/$d/$f"; done
done
for f in "$SRC"/install-*.sh "$SRC"/*.service "$SRC"/*.timer "$SRC"/config.example.json "$SRC"/install.sh; do
  if [[ -f $f ]]; then install -m "$( [[ -x $f ]] && echo 755 || echo 644)" "$f" "$DEST/"; fi
done

# ---- 2. keys
mkdir -p -m 700 "$HOME/.ssh"
for k in agent_facts agent_update; do
  if [[ ! -f $HOME/.ssh/$k ]]; then
    ssh-keygen -q -t ed25519 -N '' -C "agent-dashboard $k on $(hostname -s)" -f "$HOME/.ssh/$k"
    say "made the key ~/.ssh/$k (machines allow it only for one command)"
  fi
done

# ---- 3. config.json
if [[ $fresh = 1 ]]; then
  listen=127.0.0.1
  if command -v tailscale >/dev/null && ts=$(tailscale ip -4 2>/dev/null | head -1) && [[ -n $ts ]]; then listen=$ts; fi
  python3 -I - "$DEST/config.example.json" "$DEST/config.json" "$(hostname -s)" "$listen" <<'P'
import json, re, sys
example, out, host, listen = sys.argv[1:]
c = json.load(open(example))
name = re.sub(r"[^a-z0-9-]", "-", host.lower()).strip("-")[:31] or "coordinator"
cfg = {
    "machines": [{"name": name, "local": True}],
    "urls": [],
    "ssh": c["ssh"],
    "limits": c["limits"],
    "model": None,
    "dashboard": {"listen": listen, "port": 8790, "allow_origins": []},
    "alerts": {"telegram": None, "ntfy_url": None, "dashboard_url": f"http://{listen}:8790"},
}
with open(out, "x") as f:
    json.dump(cfg, f, indent=2); f.write("\n")
P
  chmod 600 "$DEST/config.json"
  say "wrote config.json (this machine as \"$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["machines"][0]["name"])' "$DEST/config.json")\", dashboard on $listen:8790)"
  if [[ $listen = 127.0.0.1 ]]; then say "no Tailscale address found: the page listens on 127.0.0.1 only (change dashboard.listen in config.json)"; fi
fi

# ---- 4. systemd user units
url=$(python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1]))["dashboard"]; print("http://%s:%s/" % (d["listen"], d.get("port", 8790)))' "$DEST/config.json")
if [[ ${AGENT_NO_SYSTEMD:-0} != 1 ]]; then
  command -v systemctl >/dev/null && systemctl --user show-environment >/dev/null 2>&1 \
    || die "no systemd user session here (set AGENT_NO_SYSTEMD=1 to skip the services)"
  units=$HOME/.config/systemd/user; mkdir -p "$units"
  for u in agent-dashboard.service agent-server-check.service agent-server-check.timer; do
    sed "s#%h/agent-dashboard#$DEST#g" "$DEST/$u" > "$units/$u"
  done
  systemctl --user daemon-reload
  systemctl --user enable --now agent-server-check.timer >/dev/null 2>&1
  systemctl --user enable agent-dashboard.service >/dev/null 2>&1
  systemctl --user restart agent-dashboard.service
  if [[ $(loginctl show-user "$USER" -p Linger --value 2>/dev/null) != yes ]]; then
    say "to keep it running while you're logged out (and start it at boot), run once:  sudo loginctl enable-linger $USER"
  fi
fi

# ---- 5. first check and the page
say "first check of this machine..."
(cd "$DEST" && python3 -I coordinator/agent.py run server-check >/dev/null 2>&1) && say "check ok" \
  || say "the first check reported a problem: see the page"
if [[ ${AGENT_NO_SYSTEMD:-0} != 1 ]]; then
  up=0
  for _ in $(seq 1 20); do
    if python3 -I -c 'import sys, urllib.request; urllib.request.urlopen(sys.argv[1], timeout=2)' "$url" 2>/dev/null; then up=1; break; fi
    sleep 0.5
  done
  [[ $up = 1 ]] || die "the page doesn't answer at $url: journalctl --user -u agent-dashboard"
fi
cat <<EOF

Done. The dashboard: $url
Add a machine (prints one line to run there):  python3 $DEST/coordinator/agent.py invite <name> [--updates]
Phone alerts through a Telegram bot:            python3 $DEST/coordinator/agent.py setup-telegram
Settings: $DEST/config.json (see config.example.json for every option).
EOF
