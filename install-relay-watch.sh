#!/usr/bin/env bash
# Lets facts.py report attacks on this machine (meant for the public relay VPS). Run ON THAT MACHINE after
# install-facts.sh, from this folder:   sudo bash install-relay-watch.sh
# - adds the facts user to systemd-journal (to read SSH logins)
# - loads a count-only nftables table, agent_watch (never drops anything), at boot too
# - a sudo rule for exactly one read-only command: nft -j list counters table inet agent_watch
# - turns on "security" in that user's facts.json
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "Run with sudo." >&2; exit 1; }
user=${SUDO_USER:?run with sudo from the facts user}
home=$(getent passwd "$user" | cut -d: -f6)
dest=$home/.local/share/agent-facts
[[ -f $dest/facts.py ]] || { echo "Run install-facts.sh as $user first." >&2; exit 1; }

usermod -aG systemd-journal "$user"

cat > /etc/agent-watch.nft <<'EOF'
table inet agent_watch
delete table inet agent_watch
table inet agent_watch {
    counter closed_ports { }
    counter ssh_new { }
    chain input {
        type filter hook input priority filter - 20; policy accept;
        iifname { "lo", "tailscale0" } return
        iifname "wg*" return
        ct state != new return
        tcp dport 22 counter name "ssh_new" return
        tcp dport { 80, 443 } return
        tcp flags & (syn | ack) == syn counter name "closed_ports"
    }
}
EOF
nft -c -f /etc/agent-watch.nft
nft -f /etc/agent-watch.nft

cat > /etc/systemd/system/agent-watch.service <<'EOF'
[Unit]
Description=Count-only firewall table for the agent dashboard (agent_watch)
After=network-pre.target

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/sbin/nft -f /etc/agent-watch.nft

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable -q agent-watch.service

rule="$user ALL=(root) NOPASSWD: /usr/sbin/nft -j list counters table inet agent_watch"
tmp=$(mktemp)
echo "$rule" > "$tmp"
visudo -cf "$tmp" >/dev/null
install -m 0440 -o root -g root "$tmp" /etc/sudoers.d/agent-watch
rm -f "$tmp"

sudo -u "$user" python3 -I - "$dest/facts.json" <<'EOF'
import json, sys
from pathlib import Path
p = Path(sys.argv[1])
try:
    cfg = json.loads(p.read_text())
except (OSError, ValueError):
    cfg = {}
cfg["security"] = {**cfg.get("security", {}), "firewall": True}
p.write_text(json.dumps(cfg, indent=2) + "\n")
p.chmod(0o600)
EOF

echo "Test (as $user):"
sudo -u "$user" python3 -I "$dest/facts.py" security | python3 -c '
import json, sys
s = json.load(sys.stdin)["security"]
ssh, fw = s.get("ssh", {}), s.get("firewall", {})
if "error" in ssh:
    print("  SSH:", ssh["error"])
else:
    print("  SSH: %d failed in 24 h from %d addresses, %d logins" % (ssh["failed_24h"], ssh["addresses"], len(ssh["accepted"])))
print("  firewall:", fw.get("error") or fw.get("totals"))'
