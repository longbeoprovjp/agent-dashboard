#!/usr/bin/env bash
# Automatic security updates + the agent dashboard's "Update now" / "Restart" buttons for one machine.
# Run ON THE MACHINE, from this folder, as the user the coordinator logs in as (asks your sudo password once):
#   bash install-updates.sh "<coordinator's agent_update.pub line>" <coordinator address(es)>
# - unattended-upgrades: Debian security updates install by themselves every day; it never restarts the machine
# - /usr/local/sbin/home-update + home-update.service: installs every waiting update as root when started
# - /etc/sudoers.d/agent-update: lets this user start that service, plan or cancel a restart and suspend the machine
#   (the Sleep button, shown only for machines with "sleep": true in config.json), nothing else
# - updates/update_ctl.py to ~/.local/share/agent-update/, and the key in ~/.ssh/authorized_keys with restrict,
#   from= and command= (it can only run update_ctl.py, whatever it asks for). Safe to run again.
set -euo pipefail
cd "$(dirname "$0")"
key=${1:?public key line}; from=${2:?coordinator address(es)}
me=$(id -un)

sudo apt-get update -q >/dev/null
sudo apt-get install -y -q unattended-upgrades
printf 'APT::Periodic::Update-Package-Lists "1";\nAPT::Periodic::Unattended-Upgrade "1";\nAPT::Periodic::AutocleanInterval "7";\n' \
  | sudo tee /etc/apt/apt.conf.d/20auto-upgrades >/dev/null
printf '// Restarts are started from the agent dashboard, never by themselves.\nUnattended-Upgrade::Automatic-Reboot "false";\n' \
  | sudo tee /etc/apt/apt.conf.d/52home-update >/dev/null

sudo install -m 755 -o root -g root updates/home-update /usr/local/sbin/home-update
sudo install -m 644 -o root -g root updates/home-update.service /etc/systemd/system/home-update.service
sudo systemctl daemon-reload

tmp=$(mktemp)
cat > "$tmp" <<EOF
$me ALL=(root) NOPASSWD: /usr/bin/systemctl start --no-block home-update.service
$me ALL=(root) NOPASSWD: /usr/sbin/shutdown -r +1
$me ALL=(root) NOPASSWD: /usr/sbin/shutdown -c
$me ALL=(root) NOPASSWD: /usr/bin/systemctl --no-block suspend
EOF
sudo visudo -cf "$tmp" >/dev/null
sudo install -m 0440 -o root -g root "$tmp" /etc/sudoers.d/agent-update
rm -f "$tmp"

dest=$HOME/.local/share/agent-update
install -d -m 700 "$dest"
install -m 644 updates/update_ctl.py "$dest/update_ctl.py"
ak=$HOME/.ssh/authorized_keys
install -d -m 700 "$HOME/.ssh"; touch "$ak"; chmod 600 "$ak"
body=$(awk '{print $2}' <<<"$key")
line="restrict,from=\"$from\",command=\"/usr/bin/python3 -I $dest/update_ctl.py\" $key"
if grep -qF "$body" "$ak"; then
  { grep -vF "$body" "$ak" || true; } > "$ak.new"; echo "$line" >> "$ak.new"; mv "$ak.new" "$ak"; echo "updated the update key"
else
  cp "$ak" "$ak.before-agent-update"; echo "$line" >> "$ak"; echo "added the update key (old file: $ak.before-agent-update)"
fi

sudo -k   # forget the password just typed, so the test below proves the rules work without one
/usr/bin/python3 -I "$dest/update_ctl.py" status >/dev/null && echo "update_ctl.py runs here"
sudo -n -l /usr/bin/systemctl start --no-block home-update.service >/dev/null && echo "sudo rules work without a password"
apt-config dump APT::Periodic::Unattended-Upgrade
