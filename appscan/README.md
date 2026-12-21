# App security scan

`app_scan.py` looks for known security holes in the images of this machine's running containers with
[Grype](https://github.com/anchore/grype), and writes what it found to `~/.local/state/app-scan/scans.json`. The
coordinator collects that file on Saturday (`agent.py run app-security`, facts word `app-scans`), shows it on the
Details page under App security and posts one Room message.

It only reads. Each image is copied into a private folder under `~/.cache/app-scan` and scanned in a container with
no network, no privileges, a read-only filesystem, 2 CPUs and 2 GB at most. Only the weekly download of Grype's list
of known holes uses the network. Nothing is updated, pulled or restarted. The way of running it and the "urgent" rule
come from Coolify's image scanning (Apache-2.0); no code is copied.

Urgent means used in attacks (on CISA's KEV list) or likely to be: at least a 10% chance of attacks in the next 30
days (EPSS) and serious (CVSS 7 or more). Everything else is only counted. A hole matters only if the app uses the
part it is in.

## Install on a Docker machine

Needs python3, Docker, the user in the `docker` group, and 5 GB free in the home folder while a scan runs.

    mkdir -p ~/app-scan && cp app_scan.py ~/app-scan/
    python3 -I ~/app-scan/app_scan.py --running --out ~/.local/state/app-scan/scans.json   # first run, by hand
    (crontab -l; echo '30 3 * * 6 nice -n 19 /usr/bin/python3 -I $HOME/app-scan/app_scan.py --running --out $HOME/.local/state/app-scan/scans.json >/dev/null 2>&1') | crontab -

The facts program needs the `app-scans` word (facts.py and agent-facts from this commit or later).
