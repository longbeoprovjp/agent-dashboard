//! Backups: their log files (last line, recent runs, running now?) and destination folders on this machine.

use crate::util::*;
use regex::Regex;
use serde_json::{Value, json};
use std::fs;
use std::os::fd::AsRawFd;
use std::path::Path;
use std::sync::LazyLock;

/// Backup destinations kept on this machine: do they exist (the drive is there and mounted) and hold anything?
pub fn backup_dirs(cfg: &Value) -> Res<Value> {
    let mut out = Vec::new();
    for b in cfg.get("backup_dirs").and_then(|v| v.as_array()).cloned().unwrap_or_default() {
        let name = b.get("name").cloned().ok_or("KeyError: 'name'")?;
        let raw = b.get("path").and_then(|v| v.as_str()).ok_or("KeyError: 'path'")?;
        let p = norm_path(&expanduser(raw));
        let path = Path::new(&p);
        let res = if path.is_dir() { fs::read_dir(path).map(|mut rd| rd.next().is_some()) } else { Ok(false) };
        out.push(match res {
            Ok(ok) => json!({"name": name, "path": p, "ok": ok}),
            Err(e) => json!({"name": name, "path": p, "ok": false, "error": head(&py_os_error(&e, Some(&p)), 200)}),
        });
    }
    Ok(Value::Array(out))
}

pub fn backup_logs(cfg: &Value) -> Res<Value> {
    let mut out = Vec::new();
    for b in cfg.get("backup_logs").and_then(|v| v.as_array()).cloned().unwrap_or_default() {
        let name = b.get("name").cloned().ok_or("KeyError: 'name'")?;
        let raw = b.get("path").and_then(|v| v.as_str()).ok_or("KeyError: 'path'")?;
        let p = norm_path(&expanduser(raw));
        let lock = b.get("lock").and_then(|v| v.as_str()).filter(|s| !s.is_empty());
        let read = fs::read(&p).and_then(|bytes| mtime(Path::new(&p)).map(|m| (bytes, m)));
        match read {
            Ok((bytes, m)) => {
                let text = String::from_utf8_lossy(&bytes);
                let lines = splitlines(strip(&text));
                let age_h = (now() - m) / 3600.0;
                let last = lines.last().copied().unwrap_or("");
                let up = last.to_uppercase();
                out.push(json!({
                    "name": name, "age_hours": round(age_h, 1),
                    "max_age_hours": b.get("max_age_hours").cloned().unwrap_or(json!(192)),
                    "last_line": tail(last, 300), "failed": up.contains("FAIL") || up.contains("ERROR"),
                    "running": lock_held(lock), "history": log_history(&lines, 8), "dest": get(&b, "dest"),
                }));
            }
            Err(e) => out.push(json!({"name": name, "error": py_os_error(&e, Some(&p)), "running": lock_held(lock)})),
        }
    }
    Ok(Value::Array(out))
}

static STAMP: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})").unwrap());

/// The last runs in a backup log, newest last: the log's timestamped lines grouped by day (a run can write more than
/// one line, e.g. "backup done" then "offsite"). Each run: date, time of its last line, failed, that line.
pub fn log_history(lines: &[&str], keep: usize) -> Value {
    let mut runs: Vec<Obj> = Vec::new();
    for line in lines {
        let Some(m) = STAMP.captures(line) else {
            continue; // output of the tools the backup runs (docker, restic), not one of its own lines
        };
        let date = &m[1];
        if runs.last().and_then(|r| r.get("date")).and_then(|d| d.as_str()) != Some(date) {
            let mut r = Obj::new();
            r.insert("date".into(), json!(date));
            r.insert("failed".into(), json!(false));
            runs.push(r);
        }
        let run = runs.last_mut().expect("just pushed");
        let text = line.split_once(' ').map(|(_, rest)| rest).unwrap_or("");
        run.insert("time".into(), json!(&m[2]));
        run.insert("text".into(), json!(strip(&head(text, 160))));
        let up = line.to_uppercase();
        let failed = run["failed"].as_bool().unwrap_or(false) || up.contains("FAIL") || up.contains("ERROR");
        run.insert("failed".into(), json!(failed));
        // only the install line: not a run
        let setup = run.get("setup").and_then(|v| v.as_bool()).unwrap_or(true) && line.contains(" installed");
        run.insert("setup".into(), json!(setup));
    }
    let skip = runs.len().saturating_sub(keep);
    Value::Array(runs.into_iter().skip(skip).map(Value::Object).collect())
}

/// True while the backup holds its flock on this file (it is running now); null if not configured/readable.
pub fn lock_held(path: Option<&str>) -> Value {
    let Some(path) = path else { return Value::Null };
    let Ok(f) = fs::File::open(expanduser(path)) else { return Value::Null };
    if unsafe { libc::flock(f.as_raw_fd(), libc::LOCK_SH | libc::LOCK_NB) } == 0 {
        return json!(false); // released when f is closed
    }
    match std::io::Error::last_os_error().raw_os_error() {
        Some(libc::EWOULDBLOCK) => json!(true),
        _ => Value::Null,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn history_groups_by_day() {
        let lines = [
            "2026-12-12T02:00:01 backup started",
            "restic: 12 files",
            "2026-12-12T02:14:09 backup done",
            "2026-12-13T02:00:00 ERROR: repository locked",
            "2026-12-14T01:00:00 apps installed",
        ];
        let h = log_history(&lines, 8);
        assert_eq!(h, json!([
            {"date": "2026-12-12", "failed": false, "time": "02:14", "text": "backup done", "setup": false},
            {"date": "2026-12-13", "failed": true, "time": "02:00", "text": "ERROR: repository locked", "setup": false},
            {"date": "2026-12-14", "failed": false, "time": "01:00", "text": "apps installed", "setup": true},
        ]));
        assert_eq!(log_history(&lines, 1).as_array().unwrap().len(), 1);
    }

    #[test]
    fn lock_held_states() {
        let p = std::env::temp_dir().join(format!("agent-facts-lock-{}", std::process::id()));
        fs::write(&p, "").unwrap();
        let ps = p.to_str().unwrap();
        assert_eq!(lock_held(Some(ps)), json!(false));
        let f = fs::File::open(&p).unwrap();
        assert_eq!(unsafe { libc::flock(f.as_raw_fd(), libc::LOCK_EX) }, 0);
        assert_eq!(lock_held(Some(ps)), json!(true));
        drop(f);
        assert_eq!(lock_held(Some("/nonexistent/lock")), Value::Null);
        assert_eq!(lock_held(None), Value::Null);
        fs::remove_file(p).unwrap();
    }

    #[test]
    fn missing_log_reports_error() {
        let cfg = json!({"backup_logs": [{"name": "x", "path": "/nonexistent/x.log"}]});
        let r = &backup_logs(&cfg).unwrap()[0];
        assert_eq!(r["error"], "[Errno 2] No such file or directory: '/nonexistent/x.log'");
        assert!(r["running"].is_null());
    }
}
