#!/usr/bin/env bash
# Drive health for a machine whose facts.py runs under NoNewPrivileges (inspiron's dashboard units): a root timer
# saves the SMART reading every 30 minutes, facts.py reads the file. Run ON THE MACHINE from the agent-dashboard folder:
#   bash install-smart-cache.sh nvme /dev/disk/by-id/nvme-MODEL_SERIAL
# Then add to facts.json: {"name": "...", "device": "<path>", "type": "nvme", "cache": "/var/lib/agent-smart/<name>.json"}
set -euo pipefail
type=${1:?type: nvme or sat}; dev=${2:?drive path under /dev/disk/by-id/}
[[ $type =~ ^[a-z]+$ && $dev == /dev/disk/by-id/* && $dev != *[[:space:]:,=\\]* ]] || { echo "bad type or path" >&2; exit 1; }
here=$(cd "$(dirname "$0")" && pwd)
sudo install -m 0755 -o root -g root "$here/facts/agent-smart-dump" /usr/local/sbin/agent-smart-dump
sudo tee /etc/systemd/system/agent-smart.service >/dev/null <<UNIT
[Unit]
Description=Save drive health (SMART) for the agent dashboard's facts.py

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/agent-smart-dump $type:$dev
UNIT
sudo tee /etc/systemd/system/agent-smart.timer >/dev/null <<UNIT
[Unit]
Description=Save drive health every 30 minutes

[Timer]
OnBootSec=2min
OnUnitActiveSec=30min

[Install]
WantedBy=timers.target
UNIT
sudo systemctl daemon-reload
sudo systemctl enable --now agent-smart.timer
sudo systemctl start agent-smart.service
ls -l /var/lib/agent-smart/
