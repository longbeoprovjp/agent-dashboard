//! Leftovers: sizes of things that pile up (Docker's build cache, unused images and volumes, old copies, logs), for
//! the quarterly report. Only looks; nothing here deletes.

use crate::util::{Res, head, home, now, num, round, run, section, strip};
use serde_json::{Value, json};
use std::path::Path;

const OLD_COPIES: &[&str] = &["*.before-*", "*-backup-before-*", "*-backup-20[0-9][0-9]*", "*.bak", "*.bak-*"];
const SKIP_DIRS: &[&str] = &[".git", "node_modules", ".cache", ".config", ".venv"];

/// Docker's sizes ("30.3GB", "3.904MB", "0B") in GB.
fn gb(v: &Value) -> f64 {
    let t = v.as_str().unwrap_or("");
    let end = t.find(|c: char| !c.is_ascii_digit() && c != '.').unwrap_or(t.len());
    let unit = match t[end..].trim_start() {
        u if u.starts_with("TB") => 1e3,
        u if u.starts_with("GB") => 1.0,
        u if u.starts_with("MB") => 1e-3,
        u if u.starts_with("kB") => 1e-6,
        u if u.starts_with('B') => 1e-9,
        _ => 0.0,
    };
    t[..end].parse::<f64>().unwrap_or(0.0) * unit
}

/// Disk use of these paths together; null when they don't exist. Folders it may not read are left out.
fn du_gb(paths: &[&str]) -> Res<Value> {
    if paths.is_empty() {
        return Ok(num(0.0));
    }
    let (_, so, _) = run(&[&["du", "-skc", "--"], paths].concat(), 60)?;
    let lines: Vec<&str> = so.lines().collect();
    if lines.len() < 2 {
        return Ok(Value::Null);
    }
    let kb: f64 = lines[lines.len() - 1].split_whitespace().next().and_then(|n| n.parse().ok()).unwrap_or(0.0);
    Ok(num(round(kb * 1024.0 / 1e9, 3)))
}

/// From `docker system df -v`: the build cache no image shares, and images and volumes no container uses. An image's
/// size is what deleting it frees (layers shared with other images stay).
fn docker_leftovers(text: &str) -> Res<Value> {
    let d: Value = serde_json::from_str(text).map_err(|e| format!("JSONDecodeError: {e}"))?;
    let list = |k: &str| d[k].as_array().cloned().unwrap_or_default();
    let s = |v: &Value| v.as_str().unwrap_or("").to_string();
    let mut images: Vec<Value> = list("Images")
        .iter()
        .filter(|i| i["Containers"] == "0")
        .map(|i| json!({"name": format!("{}:{}", s(&i["Repository"]), s(&i["Tag"])), "gb": num(round(gb(&i["UniqueSize"]), 3))}))
        .collect();
    let mut volumes: Vec<Value> = list("Volumes")
        .iter()
        .filter(|v| v["Links"] == "0")
        .map(|v| json!({"name": head(&s(&v["Name"]), 80), "gb": num(round(gb(&v["Size"]), 3))}))
        .collect();
    for rows in [&mut images, &mut volumes] {
        // docker's order varies: biggest first, then by name
        rows.sort_by(|a, b| {
            let size = |v: &Value| v["gb"].as_f64().unwrap_or(0.0);
            size(b).total_cmp(&size(a)).then_with(|| s(&a["name"]).cmp(&s(&b["name"])))
        });
    }
    let cache: f64 = list("BuildCache").iter().filter(|b| b["Shared"] != "true").map(|b| gb(&b["Size"])).sum();
    Ok(json!({"build_cache_gb": num(round(cache, 3)), "unused_images": images, "unused_volumes": volumes}))
}

fn docker_part() -> Res<Value> {
    if !["/usr/bin/docker", "/usr/local/bin/docker"].iter().any(|p| Path::new(p).exists()) {
        return Ok(Value::Null);
    }
    let (code, so, se) = run(&["docker", "system", "df", "-v", "--format", "{{json .}}"], 60)?;
    if code != 0 {
        let msg = head(strip(&se), 200);
        return Ok(json!({"error": if msg.is_empty() { format!("docker exited {code}") } else { msg }}));
    }
    docker_leftovers(&so)
}

fn copies(home: &str) -> Res<Value> {
    let names = |xs: &[&'static str]| -> Vec<&'static str> {
        xs.iter().flat_map(|x| ["-o", "-name", *x]).skip(1).collect()
    };
    let mut cmd = vec!["find", home, "-xdev", "("];
    cmd.extend(names(SKIP_DIRS));
    cmd.extend([")", "-prune", "-o", "("]);
    cmd.extend(names(OLD_COPIES));
    cmd.extend([")", "-prune", "-printf", "%T@\\t%p\\n"]);
    let (_, so, _) = run(&cmd, 60)?;
    let rows: Vec<(f64, &str)> =
        so.lines().filter_map(|l| l.split_once('\t')).map(|(t, p)| (t.parse().unwrap_or(0.0), p)).collect();
    let old = now() - 90.0 * 86400.0;
    let paths: Vec<&str> = rows.iter().map(|r| r.1).take(2000).collect();
    Ok(json!({"count": rows.len(), "older_than_90_days": rows.iter().filter(|r| r.0 < old).count(), "gb": du_gb(&paths)?}))
}

pub fn leftovers() -> Res<Value> {
    let home = home().to_string_lossy().into_owned();
    Ok(json!({
        "docker": section(docker_part),
        "old_copies": section(|| copies(&home)),
        "logs_gb": section(|| du_gb(&["/var/log/journal"])),
        "apt_cache_gb": section(|| du_gb(&["/var/cache/apt"])),
    }))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn docker_counts_only_what_would_be_freed() {
        let text = r#"{"Images":[{"Repository":"a","Tag":"old","Containers":"0","UniqueSize":"2.5GB"},
            {"Repository":"b","Tag":"latest","Containers":"1","UniqueSize":"1GB"}],
            "Volumes":[{"Name":"v","Links":"0","Size":"1.739GB"},{"Name":"used","Links":"1","Size":"5GB"}],
            "BuildCache":[{"Size":"118MB","Shared":"true"},{"Size":"500MB","Shared":"false"},{"Size":"16kB","Shared":"false"}]}"#;
        assert_eq!(
            docker_leftovers(text).unwrap(),
            json!({"build_cache_gb": 0.5, "unused_images": [{"name": "a:old", "gb": 2.5}],
                   "unused_volumes": [{"name": "v", "gb": 1.739}]})
        );
    }

    #[test]
    fn old_copies_are_found_and_code_folders_skipped() {
        let d = std::env::temp_dir().join(format!("agent-facts-left-{}", std::process::id()));
        std::fs::create_dir_all(d.join("node_modules")).unwrap();
        for f in ["a.py.before-x", "b.bak", "keep.py", "node_modules/c.bak"] {
            std::fs::write(d.join(f), "x").unwrap();
        }
        let r = copies(d.to_str().unwrap()).unwrap();
        std::fs::remove_dir_all(&d).unwrap();
        assert_eq!((&r["count"], &r["older_than_90_days"]), (&json!(2), &json!(0)));
    }
}
