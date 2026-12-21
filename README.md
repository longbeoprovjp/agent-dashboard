# Agent Dashboard

[![Tests](https://github.com/longbeoprovjp/agent-dashboard/actions/workflows/tests.yml/badge.svg)](https://github.com/longbeoprovjp/agent-dashboard/actions/workflows/tests.yml)

A small monitoring and control panel for a home lab: one coordinator machine checks every other machine each
morning, sends a phone alert when something new breaks, and gives you one page with the state of everything:
machines, containers, disks, drive health, backups, certificates, updates and security. It runs on Python's standard
library alone (no packages to install), plus an optional Rust build of the per-machine agent.

![The Summary tab: one warning, the board strip, open problems and the machines](docs/dashboard.jpg)

![The Details tab with its section menu](docs/details.jpg)

## Install

On the machine that will watch the others (Linux with systemd, Python 3.11+, OpenSSH client):

```sh
git clone https://github.com/longbeoprovjp/agent-dashboard && cd agent-dashboard && ./install.sh
```

It copies the code to `~/agent-dashboard`, makes two restricted SSH keys, writes a first `config.json`, starts the
dashboard (on the machine's Tailscale address if it has one, else `127.0.0.1`, port 8790) and the 07:00 daily check,
and runs a first check. It never uses sudo. Running it again updates the code and keeps your settings and history.

Then add each machine from the dashboard's **Settings** tab (Add a machine), or on the coordinator:

```sh
python3 ~/agent-dashboard/coordinator/agent.py invite nas --updates
```

prints a `curl ... | bash` line to run on the new machine. The invite works once and expires after 15 minutes; the
files it sends are checked against a SHA-256 sum, and the coordinator checks the machine's SSH host key against what
the machine reported before it trusts it. Phone alerts: `python3 ~/agent-dashboard/coordinator/agent.py setup-telegram`.

To look around without installing, `python3 coordinator/demo.py` starts it on made-up machines at http://127.0.0.1:8799/ (nothing
is reached over the network; the screenshots above are from it).

## What it checks

Every morning (and on **Check again**), for every machine: disks and their trend, drive health (SMART), temperatures,
memory, load, failed systemd units, containers (crashed, restart loops, broken DNS inside a container), pending
security updates, backup logs (too old or failed), and each web service's status, certificate days left and whether
a newer release is out on GitHub. A machine that is switched off on purpose is reported as off, not down, and a
service on a down machine is reported once, with its machine.

Results go into SQLite (`data/agent.db`) and a Markdown report. A Telegram message (or ntfy) goes out only for
critical problems that are new since the last run, and again when they clear, so an ongoing problem doesn't page you
every day.

## How it stays safe

- **Pull, never push.** The coordinator connects to the machines; the machines can't reach the coordinator.
- **Restricted keys.** Each machine allows the coordinator's key for exactly one program
  (`restrict,from=<coordinator>,command=facts.py` in `authorized_keys`), which only reads and prints JSON.
- **Buttons with limits.** Update now / Restart use a second key whose forced command knows a handful of words, and
  sudo rules for exactly those commands (`install-updates.sh`). The page refuses requests from other sites.
- **Read-only page.** The dashboard opens the database read-only and listens only on the address you give it
  (your tailnet, ideally).

## More it can do

- **Power for on-demand machines:** a Power on button that asks a machine's BMC over IPMI or sends Wake-on-LAN
  through an always-on machine on the same LAN, a clean "soft" power off, and `gpu/idle_shutdown.py`, which switches
  a GPU machine off after 30 idle minutes.
- **Local AI models:** `gpu/ollama_counter.py` sits in front of Ollama and counts tokens per model per hour; the
  Models page shows GPU memory, loaded models and tokens per second.
- **Backups you can trust:** `backupcheck/backup_check.py` runs a weekly restore test on the backup machine (reads a
  slice of each restic repository, restores known files and opens them: SQLite `integrity_check`, gzip contents).
- **App security:** `appscan/` scans the images of running containers with Grype each week, in a container with no
  network and a read-only filesystem, and reports images with holes known to be used in attacks.
- **Public relay watch:** a 15-minute check of a VPS for failed SSH logins and port scans, from nftables counters.
- **Housekeeping:** a quarterly list of leftovers (unused images, old copies, big logs); it never deletes anything.
- **Room:** a chat-like page where the checks post their summaries and `@machine` questions go to that machine's model.
- **Shortcuts:** one card per app with the state of the machines it runs on.
- **Settings tab:** a menu of pages with Add and Edit in a side panel: shortcuts (drag to reorder), each machine's
  options and links, rename or remove a machine (refused while other machines depend on it), and adding a machine with
  a one-time invite. Also the check limits, phone alert options (warnings too, quiet hours that hold alerts until
  morning), weekly backup times, the Board's columns, Room models and reports, the dashboard's name and which tabs
  show. The Shortcuts and Summary tabs have an Edit button that opens the same panel from the cards. Each save checks
  that config.json hasn't changed since the page was opened and keeps the previous file in `data/config-backups/`.

## Layout

| Folder | What |
|---|---|
| `coordinator/` | `agent.py` (checks, rules, alerts, power, updates, invite), `dashboard.py` and its `dash_*.py` pages |
| `facts/` | `facts.py`, the read-only agent each machine runs; `rust/` the same as one static binary |
| `updates/` | the update/restart side of the buttons (`update_ctl.py`, `home-update`) |
| `backupcheck/`, `appscan/` | weekly restore test, weekly image scan |
| `gpu/` | idle shutdown and the Ollama token counter |
| `install*.sh` | the coordinator install, and per-machine installs (facts, updates, SMART, relay watch) |

All settings are in `config.json` (see `config.example.json`, whose `_about` explains every option) and, per machine,
`facts/facts.json` (backup logs, drives, power).

## Tests

```sh
python3 -m unittest discover -s tests       # standard library only
cd facts/rust && cargo test
```

## License

MIT
