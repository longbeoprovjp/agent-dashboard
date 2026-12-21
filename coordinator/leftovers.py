"""The quarterly leftover report: turns each machine's `leftovers` facts into one Room message.

It only lists; nothing is ever deleted from here. An image no container uses can still be needed (the Sunday backups
start restic/restic by name), so those are named in KEEP_IMAGES, or in config.json's "keep_images".
"""

KEEP_IMAGES = ("restic/restic",)
SHOW_GB = 0.5     # smaller things aren't worth a line
KEEP_LOGS_GB = 0.5   # what trimming the system log would leave
MANY_COPIES = 50


def size(gb):
    return f"{gb:.0f} GB" if gb >= 10 else f"{gb:.1f} GB"


def machine_lines(left, keep=KEEP_IMAGES):
    """What one machine could free: ([(text, GB)], [parts that couldn't be read])."""
    rows, unread = [], []

    def part(key, what):
        v = left.get(key)
        if isinstance(v, dict) and "error" in v:
            unread.append(what)
            return None
        return v

    d = part("docker", "Docker") or {}
    if d.get("build_cache_gb", 0) >= SHOW_GB:
        rows.append(("Docker build cache", d["build_cache_gb"]))
    images = [i for i in d.get("unused_images", []) if i["name"].rsplit(":", 1)[0] not in keep]
    total = sum(i["gb"] for i in images)
    if total >= SHOW_GB:
        big = sorted(images, key=lambda i: -i["gb"])
        rows.append((f"{len(images)} unused Docker image{'s' * (len(images) != 1)} ("
                     + ", ".join(i["name"] for i in big[:3]) + (", ..." if len(big) > 3 else "") + ")", total))
    rows += [(f"Docker volume {v['name'][:40]}, unused (may hold data: look first)", v["gb"])
             for v in d.get("unused_volumes", []) if v["gb"] >= SHOW_GB]
    logs = (part("logs_gb", "logs") or 0) - KEEP_LOGS_GB
    if logs >= SHOW_GB:
        rows.append(("system logs beyond the newest 0.5 GB", logs))
    apt = part("apt_cache_gb", "update packages") or 0
    if apt >= SHOW_GB:
        rows.append(("downloaded update packages", apt))
    c = part("old_copies", "old copies") or {}
    if c.get("count", 0) >= MANY_COPIES or (c.get("gb") or 0) >= SHOW_GB:
        rows.append((f"{c['count']} old copies (.before-*, .bak), {c['older_than_90_days']} older than 90 days", c.get("gb") or 0))
    return rows, unread


def report(machines, keep=KEEP_IMAGES):
    """machines: {name: leftovers facts, or an error text}. Returns (headline, whole message)."""
    lines, skipped, total = [], [], 0.0
    for name, left in machines.items():
        if not isinstance(left, dict) or "error" in left:
            skipped.append(f"{name} ({left.get('error') if isinstance(left, dict) else left})")
            continue
        rows, unread = machine_lines(left, keep)
        total += sum(g for _, g in rows)
        text = "; ".join(f"{t}: {size(g)}" if g >= 0.05 else t for t, g in rows) or "nothing worth deleting"
        lines.append(f"{name}: {text}" + (f" (couldn't read: {', '.join(unread)})" if unread else ""))
    head = f"About {size(total)} of leftovers" if total >= 1 else "No leftovers worth deleting"
    text = f"{head} (quarterly report; nothing was deleted).\n" + "\n".join(lines)
    return head, text + (f"\nNot checked: {', '.join(skipped)}" if skipped else "")
