//! Long jobs on this machine (training, ranking...): what they say about themselves in their own progress files.

use crate::util::*;
use serde_json::{Value, json};
use std::fs;
use std::path::Path;

#[derive(Clone, Copy)]
enum Kind {
    Str,
    Num,
    Int,
}
const LAB_KEYS: &[(&str, Kind)] = &[
    ("name", Kind::Str), ("state", Kind::Str), ("started", Kind::Str), ("updated", Kind::Str),
    ("done", Kind::Num), ("total", Kind::Num), ("unit", Kind::Str), ("detail", Kind::Str), ("pid", Kind::Int),
];

pub fn default_folder() -> std::path::PathBuf {
    home().join(".local/state/lab-jobs")
}

/// Each job writes <folder>/<id>.json (see the README's "Running now"). A "running" job whose process is gone shows
/// as "stopped"; finished ones are listed for a day. Only known keys, as short text: the files are written by other
/// programs.
pub fn lab_jobs(folder: &Path, now: Option<f64>) -> Res<Value> {
    let now = now.unwrap_or_else(crate::util::now);
    let mut files: Vec<_> = match fs::read_dir(folder) {
        Ok(rd) => rd
            .flatten()
            .map(|e| e.path())
            .filter(|p| p.extension().is_some_and(|x| x == "json") && p.file_stem().is_some_and(|s| !s.is_empty()))
            .collect(),
        Err(_) => return Ok(json!([])),
    };
    files.sort();
    files.truncate(50);
    let mut out = Vec::new();
    for f in files {
        let Ok(text) = fs::read_to_string(&f) else { continue };
        let Ok(raw) = serde_json::from_str::<Value>(&head(&text, 20000)) else { continue };
        let Ok(m) = mtime(&f) else { continue };
        let Value::Object(raw) = raw else { continue };
        let mut j = Obj::new();
        for (k, kind) in LAB_KEYS {
            let Some(v) = raw.get(*k) else { continue };
            let v = match (kind, v) {
                (Kind::Str, Value::String(s)) => json!(head(s, 200)),
                (Kind::Num, Value::Number(_)) => v.clone(),
                (Kind::Int, Value::Number(n)) if n.is_i64() || n.is_u64() => v.clone(),
                _ => continue,
            };
            j.insert((*k).into(), v);
        }
        let stem = f.file_stem().map(|s| s.to_string_lossy().into_owned()).unwrap_or_default();
        j.insert("id".into(), json!(head(&stem, 80)));
        let age = round_int(now - m);
        j.insert("age_s".into(), json!(age));
        let running = j.get("state").and_then(|v| v.as_str()) == Some("running");
        let pid = j.get("pid").map(|p| p.as_i64().unwrap_or(i64::MAX));
        if running && pid.is_some_and(|p| p != 0) {
            let pid = pid.unwrap_or(0);
            let pid = i32::try_from(pid).map_err(|_| "OverflowError: signed integer is greater than maximum")?;
            if unsafe { libc::kill(pid, 0) } != 0 && std::io::Error::last_os_error().raw_os_error() == Some(libc::ESRCH) {
                j.insert("state".into(), json!("stopped"));
            }
        }
        if j.get("state").and_then(|v| v.as_str()) != Some("running") && age > 86400 {
            continue;
        }
        out.push(Value::Object(j));
    }
    Ok(Value::Array(out))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_and_cleans() {
        let d = std::env::temp_dir().join(format!("agent-facts-lab-{}", std::process::id()));
        let _ = fs::remove_dir_all(&d);
        fs::create_dir_all(&d).unwrap();
        let put = |name: &str, data: &str, age: u64| {
            let p = d.join(format!("{name}.json"));
            fs::write(&p, data).unwrap();
            let t = std::time::SystemTime::now() - std::time::Duration::from_secs(age);
            fs::File::options().write(true).open(&p).unwrap().set_modified(t).unwrap();
        };
        let me = std::process::id();
        put("rank", &json!({"name": "scoring", "state": "running", "pid": me, "done": 5, "total": 10.5,
                            "unit": "jobs", "evil": "<script>", "detail": "x".repeat(500)}).to_string(), 0);
        put("gone", r#"{"name": "old run", "state": "running", "pid": 999999999}"#, 0);
        put("finished", r#"{"name": "yesterday", "state": "done"}"#, 2 * 86400);
        put("broken", "{not json", 0);
        put("list", "[1, 2]", 0);
        put("badtypes", r#"{"name": 5, "pid": true, "done": "3", "state": "done"}"#, 0);
        let jobs = lab_jobs(&d, None).unwrap();
        let ids: Vec<_> = jobs.as_array().unwrap().iter().map(|j| j["id"].as_str().unwrap().to_string()).collect();
        assert_eq!(ids, ["badtypes", "gone", "rank"]);
        let rank = &jobs[2];
        assert_eq!(rank["state"], "running");
        assert!(rank.get("evil").is_none());
        assert_eq!(rank["detail"].as_str().unwrap().len(), 200);
        assert_eq!(rank["total"], 10.5);
        assert_eq!(jobs[1]["state"], "stopped");
        assert_eq!(jobs[0].as_object().unwrap().keys().collect::<Vec<_>>(), ["state", "id", "age_s"]);
        assert_eq!(lab_jobs(&d.join("missing"), None).unwrap(), json!([]));
        fs::remove_dir_all(d).unwrap();
    }
}
