#!/usr/bin/env bash
# Lets facts.py read one drive's health (SMART) with sudo, and nothing else: one exact command line, no password.
# Run ON THE WATCHED MACHINE as the user facts.py runs as:   bash install-smart-sudo.sh /dev/disk/by-id/ata-MODEL_SERIAL [sat]
# Then add the drive to ~/.local/share/agent-facts/facts.json:  {"smart": [{"name": "...", "device": "<same path>", "type": "sat"}]}
set -euo pipefail
dev=${1:?drive path under /dev/disk/by-id/}; type=${2:-sat}
[[ $dev == /dev/disk/by-id/* && $dev != *[[:space:]:,=\\]* ]] || { echo "use a /dev/disk/by-id/ path without spaces, colons or commas" >&2; exit 1; }
rule="$(id -un) ALL=(root) NOPASSWD: /usr/sbin/smartctl -n standby -j -H -A -d $type $dev"
tmp=$(mktemp)
echo "$rule" > "$tmp"
sudo visudo -cf "$tmp" >/dev/null
sudo install -m 0440 -o root -g root "$tmp" /etc/sudoers.d/agent-facts-smart
rm -f "$tmp"
echo "added: $rule"
rc=0; sudo -n /usr/sbin/smartctl -n standby -j -H -A -d "$type" "$dev" >/dev/null || rc=$?
echo "test run exit code: $rc (0 = read fine; 2 = drive asleep; other = see smartctl's man page, EXIT STATUS)"
