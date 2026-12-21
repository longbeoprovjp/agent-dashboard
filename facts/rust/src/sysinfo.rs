//! The machine itself: system numbers, disks, temperatures, failed units, pending updates.

use crate::util::*;
use serde_json::{Value, json};
use std::collections::HashSet;
use std::ffi::{CStr, CString};
use std::fs;
use std::path::Path;

const PSEUDO_FS: &[&str] = &[
    "proc", "sysfs", "tmpfs", "devtmpfs", "devpts", "cgroup", "cgroup2", "pstore", "bpf", "securityfs", "debugfs",
    "tracefs", "configfs", "fusectl", "mqueue", "hugetlbfs", "autofs", "overlay", "nsfs", "efivarfs", "ramfs",
    "squashfs", "binfmt_misc", "rpc_pipefs", "fuse.portal", "fuse.gvfsd-fuse",
];
const SKIP_MOUNTS: &[&str] = &["/snap", "/var/lib/docker", "/run", "/boot/efi", "/tmp/.mount_"];

fn read(p: &str) -> Res<String> {
    fs::read_to_string(p).map_err(|e| format!("{}: {}", os_error_type(&e), py_os_error(&e, Some(p))))
}

fn cpu_times() -> Res<(i64, i64)> {
    let text = read("/proc/stat")?;
    let first = text.lines().next().unwrap_or("");
    let v: Vec<i64> = first.split_whitespace().skip(1).map(|x| x.parse().unwrap_or(0)).collect();
    if v.len() < 4 {
        return Err("ValueError: short /proc/stat".into());
    }
    let idle = v[3] + v.get(4).copied().unwrap_or(0); // idle + waiting for the disk
    Ok((v.iter().take(8).sum(), idle))
}

/// Real CPU use over a short sample, like top: the share of time the cores were busy (0-100).
fn cpu_pct() -> Res<Value> {
    let (t1, i1) = cpu_times()?;
    std::thread::sleep(std::time::Duration::from_millis(500));
    let (t2, i2) = cpu_times()?;
    Ok(num(if t2 > t1 { round(100.0 * (1.0 - (i2 - i1) as f64 / (t2 - t1) as f64), 1) } else { 0.0 }))
}

fn hostname() -> String {
    let mut buf = [0u8; 256];
    unsafe { libc::gethostname(buf.as_mut_ptr() as *mut libc::c_char, buf.len()) };
    CStr::from_bytes_until_nul(&buf).map(|c| c.to_string_lossy().into_owned()).unwrap_or_default()
}

fn kernel() -> String {
    unsafe {
        let mut u: libc::utsname = std::mem::zeroed();
        libc::uname(&mut u);
        CStr::from_ptr(u.release.as_ptr()).to_string_lossy().into_owned()
    }
}

pub fn system() -> Res<Value> {
    let up: f64 = read("/proc/uptime")?
        .split_whitespace()
        .next()
        .and_then(|x| x.parse().ok())
        .ok_or("ValueError: bad /proc/uptime")?;
    let mut load = [0f64; 3];
    if unsafe { libc::getloadavg(load.as_mut_ptr(), 3) } != 3 {
        return Err("OSError: Load averages are unobtainable".into());
    }
    let mut mem = std::collections::HashMap::new();
    for line in read("/proc/meminfo")?.lines() {
        if let Some((k, v)) = line.split_once(':') {
            let kb: i64 = v.split_whitespace().next().and_then(|x| x.parse().ok()).unwrap_or(0);
            mem.insert(k.to_string(), kb * 1024);
        }
    }
    let m = |k: &str| *mem.get(k).unwrap_or(&0) as f64;
    let mut os_name = String::new();
    if let Ok(t) = fs::read_to_string("/etc/os-release") {
        for line in t.lines() {
            if let Some(v) = line.strip_prefix("PRETTY_NAME=") {
                os_name = v.trim().trim_matches('"').to_string();
            }
        }
    }
    let gb = 1024f64.powi(3);
    Ok(json!({
        "hostname": hostname(),
        "os": os_name,
        "kernel": kernel(),
        "uptime_hours": round(up / 3600.0, 1),
        "cpus": unsafe { libc::sysconf(libc::_SC_NPROCESSORS_ONLN) },
        "load": load.iter().map(|x| round(*x, 2)).collect::<Vec<_>>(),
        "cpu_pct": section(cpu_pct),
        "mem_total_gb": round(m("MemTotal") / gb, 1),
        "mem_available_gb": round(m("MemAvailable") / gb, 1),
        "swap_used_gb": round((m("SwapTotal") - m("SwapFree")) / gb, 1),
        "reboot_required": Path::new("/var/run/reboot-required").exists(),
    }))
}

fn statvfs(path: &str) -> std::io::Result<libc::statvfs> {
    let c = CString::new(path).map_err(|_| std::io::Error::from_raw_os_error(libc::EINVAL))?;
    unsafe {
        let mut st: libc::statvfs = std::mem::zeroed();
        if libc::statvfs(c.as_ptr(), &mut st) == 0 { Ok(st) } else { Err(std::io::Error::last_os_error()) }
    }
}

pub fn disks() -> Res<Value> {
    disks_from(&read("/proc/mounts")?, |m| statvfs(m).map(|s| (s.f_blocks as u64, s.f_frsize as u64, s.f_bavail as u64)))
}

/// The disk list from /proc/mounts text; `stat` gives (blocks, block size, blocks free to users) for a mount point.
pub fn disks_from(mounts: &str, stat: impl Fn(&str) -> std::io::Result<(u64, u64, u64)>) -> Res<Value> {
    let mut out = Vec::new();
    let mut seen = HashSet::new();
    let gb = 1024f64.powi(3);
    for line in mounts.lines() {
        let f: Vec<&str> = line.split_whitespace().collect();
        if f.len() < 3 {
            return Err(format!("ValueError: not enough values to unpack (expected 3, got {})", f.len()));
        }
        let (dev, fs) = (f[0], f[2]);
        let mnt = f[1].replace("\\040", " ");
        // /tmp/.mount_*: a running AppImage (a game launcher, say), not a disk
        if PSEUDO_FS.contains(&fs) || SKIP_MOUNTS.iter().any(|p| mnt.starts_with(p)) || seen.contains(dev) {
            continue;
        }
        seen.insert(dev.to_string());
        let (blocks, frsize, bavail) = match stat(&mnt) {
            Ok(s) => s,
            Err(e) => {
                out.push(json!({"mount": mnt, "error": py_os_error(&e, Some(&mnt))}));
                continue;
            }
        };
        let total = (blocks * frsize) as f64;
        if total == 0.0 {
            continue;
        }
        let free = (bavail * frsize) as f64;
        out.push(json!({
            "mount": mnt, "device": dev, "fs": fs,
            "size_gb": round(total / gb, 1), "free_gb": round(free / gb, 1),
            "used_pct": round(100.0 * (total - free) / total, 1),
        }));
    }
    Ok(Value::Array(out))
}

pub fn temperatures() -> Res<Value> {
    let mut hws: Vec<_> = match fs::read_dir("/sys/class/hwmon") {
        Ok(rd) => rd
            .flatten()
            .map(|e| e.path())
            .filter(|p| p.file_name().and_then(|n| n.to_str()).is_some_and(|n| n.starts_with("hwmon")))
            .collect(),
        Err(_) => Vec::new(),
    };
    hws.sort();
    let mut out = Vec::new();
    for hw in hws {
        let Ok(name) = fs::read_to_string(hw.join("name")) else { continue };
        let mut temps = Vec::new();
        for e in fs::read_dir(&hw).into_iter().flatten().flatten() {
            let n = e.file_name().to_string_lossy().into_owned();
            if n.starts_with("temp") && n.ends_with("_input") {
                if let Some(v) = fs::read_to_string(e.path()).ok().and_then(|t| t.trim().parse::<i64>().ok()) {
                    temps.push(v as f64 / 1000.0);
                }
            }
        }
        if let Some(max) = temps.iter().cloned().reduce(f64::max) {
            out.push(json!({"sensor": name.trim(), "max_c": round(max, 1)}));
        }
    }
    Ok(Value::Array(out))
}

pub fn failed_units() -> Res<Value> {
    let (_, so, _) = run(&["systemctl", "--failed", "--no-legend", "--plain"], 20)?;
    Ok(json!(splitlines(&so)
        .into_iter()
        .filter(|l| !l.trim().is_empty())
        .filter_map(|l| l.split_whitespace().next())
        .collect::<Vec<_>>()))
}

/// Packages waiting to be installed. Reads the existing package lists; never refreshes them.
pub fn updates() -> Res<Value> {
    updates_with(|p| Path::new(p).exists(), run)
}

pub fn updates_with(
    exists: impl Fn(&str) -> bool,
    run: impl Fn(&[&str], u64) -> Res<(i32, String, String)>,
) -> Res<Value> {
    if !exists("/usr/bin/apt") {
        if exists("/usr/bin/pacman") {
            // Arch/CachyOS: no separate security channel, no unattended updates
            let (code, so, se) = run(&["pacman", "-Qu"], 60)?;
            if code != 0 && code != 1 {
                // 1 = nothing to update
                let msg = if strip(&se).is_empty() { format!("pacman exited {code}") } else { strip(&se).into() };
                return Ok(json!({"error": head(&msg, 200)}));
            }
            let pkgs: Vec<&str> = splitlines(&so)
                .into_iter()
                .filter(|l| !l.trim().is_empty())
                .filter_map(|l| l.split_whitespace().next())
                .collect();
            return Ok(json!({"upgradable": pkgs.len(), "security": 0, "examples": &pkgs[..pkgs.len().min(8)],
                             "auto": null, "last": null}));
        }
        return Ok(Value::Null);
    }
    let (_, so, _) = run(&["apt", "list", "--upgradable"], 60)?;
    let lines = splitlines(&so);
    let pkgs: Vec<&str> = lines
        .iter()
        .filter(|l| l.contains('/') && l.contains("upgradable"))
        .map(|l| l.split('/').next().unwrap_or(""))
        .collect();
    let security = lines.iter().filter(|l| l.contains("-security")).count();
    let (_, auto, _) = run(&["apt-config", "dump", "APT::Periodic::Unattended-Upgrade"], 20)?;
    // the last update started from the dashboard (updates/home-update)
    let last = match fs::read_to_string("/var/lib/home-update/last.json").ok().and_then(|t| serde_json::from_str::<Value>(&t).ok()) {
        Some(Value::Object(o)) => {
            let mut m = Obj::new();
            for k in ["finished", "ok", "exit", "changed"] {
                m.insert(k.into(), o.get(k).cloned().unwrap_or(Value::Null));
            }
            Value::Object(m)
        }
        Some(_) => return Err("AttributeError: last.json is not an object".into()),
        None => Value::Null,
    };
    Ok(json!({"upgradable": pkgs.len(), "security": security, "examples": &pkgs[..pkgs.len().min(8)],
              "auto": auto.contains("\"1\""), "last": last}))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn only(present: &'static [&'static str]) -> impl Fn(&str) -> bool {
        move |p| present.contains(&p)
    }

    #[test]
    fn pacman_updates() {
        let u = updates_with(only(&["/usr/bin/pacman"]), |_, _| {
            Ok((0, "linux 7.3.8-1 -> 7.3.9-1\nmesa 26.0-1 -> 26.0-2\n".into(), String::new()))
        })
        .unwrap();
        assert_eq!(u["upgradable"], 2);
        assert_eq!(u["examples"], json!(["linux", "mesa"]));
        assert_eq!(u["security"], 0);
        assert!(u["auto"].is_null()); // no "automatic security updates are off" warning on Arch
    }

    #[test]
    fn pacman_nothing_to_update() {
        let u = updates_with(only(&["/usr/bin/pacman"]), |_, _| Ok((1, String::new(), String::new()))).unwrap();
        assert_eq!(u["upgradable"], 0);
    }

    #[test]
    fn neither_apt_nor_pacman() {
        assert!(updates_with(only(&[]), |_, _| unreachable!()).unwrap().is_null());
    }

    #[test]
    fn appimage_mount_skipped() {
        let mounts = "/dev/sda2 / btrfs rw 0 0\nEpicGame /tmp/.mount_EpicGankIOoI fuse.EpicGame ro 0 0\n";
        let d = disks_from(mounts, |_| Ok((100, 4096, 50))).unwrap();
        let names: Vec<_> = d.as_array().unwrap().iter().map(|x| x["mount"].clone()).collect();
        assert_eq!(names, vec![json!("/")]);
        assert_eq!(d[0]["used_pct"], json!(50.0));
    }

    #[test]
    fn same_device_once_and_escaped_spaces() {
        let mounts = "/dev/sdb1 /mnt/My\\040Drive ext4 rw 0 0\n/dev/sdb1 /other ext4 rw 0 0\nproc /proc proc rw 0 0\n";
        let d = disks_from(mounts, |_| Ok((10, 4096, 10))).unwrap();
        assert_eq!(d.as_array().unwrap().len(), 1);
        assert_eq!(d[0]["mount"], "/mnt/My Drive");
    }
}
