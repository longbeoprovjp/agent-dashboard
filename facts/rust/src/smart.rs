//! Drive health (SMART). Reading it needs root, so it runs `sudo -n` with one exact command line that a sudoers rule
//! allows (install-smart-sudo.sh). Where sudo is blocked (the Precision's tailcat service has NoNewPrivileges), a drive
//! entry has "cache": a file a root timer fills with the same smartctl output. It never wakes a sleeping drive
//! (-n standby) and reports a drive that is unplugged or switched off as "not connected" instead of an error.

use crate::util::*;
use serde_json::{Value, json};
use std::path::Path;

const SMART_CACHE_MAX_H: f64 = 3.0; // the timer runs every 30 minutes
const SMART_ATTRS: &[(i64, &str)] =
    &[(5, "reallocated"), (197, "pending"), (198, "uncorrectable"), (187, "reported_uncorrect"), (9, "power_on_hours")];

/// The exact command the sudoers rule allows (it must match word for word).
fn smart_cmd<'a>(kind: &'a str, device: &'a str) -> Vec<&'a str> {
    vec!["/usr/sbin/smartctl", "-n", "standby", "-j", "-H", "-A", "-d", kind, device]
}

pub fn smart(cfg: &Value) -> Res<Value> {
    let mut out = Vec::new();
    for d in cfg.get("smart").and_then(|v| v.as_array()).cloned().unwrap_or_default() {
        let device = d.get("device").and_then(|v| v.as_str()).ok_or("KeyError: 'device'")?.to_string();
        let mut row = Obj::new();
        row.insert("name".into(), d.get("name").cloned().unwrap_or_else(|| json!(device)));
        row.insert("device".into(), json!(device));
        read_drive(&d, &device, &mut row);
        out.push(Value::Object(row));
    }
    Ok(Value::Array(out))
}

fn set_error(row: &mut Obj, msg: String) {
    row.insert("state".into(), json!("error"));
    row.insert("error".into(), json!(msg));
}

fn read_drive(d: &Value, device: &str, row: &mut Obj) {
    if !Path::new(device).exists() {
        row.insert("state".into(), json!("not connected"));
        return;
    }
    let (stdout, stderr, rc) = if let Some(cache) = d.get("cache").filter(|v| truthy(Some(v))) {
        // written by a root timer (agent-smart-dump), for when sudo is blocked (NoNewPrivileges)
        let cache = Path::new(cache.as_str().unwrap_or(""));
        let read = mtime(cache).and_then(|m| std::fs::read_to_string(cache).map(|t| (m, t)));
        let (m, text) = match read {
            Ok(x) => x,
            Err(e) => return set_error(row, format!("no reading yet from the drive-health timer ({})", strerror(&e))),
        };
        let age_h = (now() - m) / 3600.0;
        if age_h > SMART_CACHE_MAX_H {
            return set_error(row, format!("the drive-health timer last ran {age_h:.0} hours ago"));
        }
        (text, String::new(), 0)
    } else {
        let kind = d.get("type").and_then(|v| v.as_str()).unwrap_or("sat");
        let mut cmd = vec!["sudo", "-n"];
        cmd.extend(smart_cmd(kind, device));
        match run(&cmd, 60) {
            Ok((rc, so, se)) => (so, se, rc),
            Err(e) => return set_error(row, e),
        }
    };
    let j: Value = match serde_json::from_str(&stdout) {
        Ok(j) => j,
        Err(_) => {
            let msg = [strip(&stderr), strip(&stdout)].into_iter().find(|s| !s.is_empty()).map(String::from);
            return set_error(row, tail(&msg.unwrap_or_else(|| format!("exit {rc}")), 200));
        }
    };
    let msgs: Vec<String> = obj_or_empty(&j, "smartctl")
        .get("messages")
        .and_then(|v| v.as_array())
        .map(|a| a.iter().map(|m| m.get("string").and_then(|s| s.as_str()).unwrap_or("").to_string()).collect())
        .unwrap_or_default();
    let msgs = msgs.join(" ");
    if msgs.to_uppercase().contains("STANDBY") || msgs.to_uppercase().contains("SLEEP") {
        row.insert("state".into(), json!("asleep"));
        return;
    }
    let Some(status) = j.get("smart_status") else {
        let msg = [msgs.as_str(), strip(&stderr)].into_iter().find(|s| !s.is_empty()).map(String::from);
        return set_error(row, tail(&msg.unwrap_or_else(|| format!("exit {rc}")), 200));
    };
    row.insert("state".into(), json!("ok"));
    row.insert("passed".into(), json!(truthy(status.get("passed"))));
    row.insert("temp_c".into(), get(obj_or_empty(&j, "temperature"), "current"));
    if let Some(table) = obj_or_empty(&j, "ata_smart_attributes").get("table").and_then(|v| v.as_array()) {
        for a in table {
            let id = a.get("id").and_then(|v| v.as_i64());
            if let Some((_, name)) = SMART_ATTRS.iter().find(|(k, _)| Some(*k) == id) {
                row.insert((*name).into(), get(obj_or_empty(a, "raw"), "value"));
            }
        }
    }
    let nv = obj_or_empty(&j, "nvme_smart_health_information_log");
    if truthy(Some(nv)) {
        // NVMe has no attribute table: media errors stand in for bad sectors, plus how worn it is
        row.insert("media_errors".into(), get(nv, "media_errors"));
        row.insert("wear_pct".into(), get(nv, "percentage_used"));
        row.insert("spare_pct".into(), get(nv, "available_spare"));
    }
    let hours = get(obj_or_empty(&j, "power_on_time"), "hours");
    if !hours.is_null() {
        // Seagate packs more into attribute 9's raw value
        row.insert("power_on_hours".into(), hours);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;

    fn tmpdir(tag: &str) -> std::path::PathBuf {
        let d = std::env::temp_dir().join(format!("agent-facts-test-{tag}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&d);
        fs::create_dir_all(&d).unwrap();
        d
    }

    #[test]
    fn smart_from_cache() {
        let t = tmpdir("smart");
        let (dev, cache) = (t.join("dev"), t.join("c.json"));
        fs::write(&dev, "").unwrap();
        let cfg = json!({"smart": [{"name": "HDD", "device": dev, "cache": cache}]});
        assert!(smart(&cfg).unwrap()[0]["error"].as_str().unwrap().contains("no reading yet"));
        fs::write(&cache, r#"{"smart_status": {"passed": true}, "temperature": {"current": 41},
            "ata_smart_attributes": {"table": [{"id": 5, "raw": {"value": 0}}, {"id": 9, "raw": {"value": 99999}}]},
            "power_on_time": {"hours": 1234}}"#).unwrap();
        let r = &smart(&cfg).unwrap()[0];
        assert_eq!((&r["state"], &r["passed"], &r["temp_c"], &r["reallocated"]), (&json!("ok"), &json!(true), &json!(41), &json!(0)));
        assert_eq!(r["power_on_hours"], 1234);
        // key order as facts.py: power_on_hours stays where attribute 9 put it
        let keys: Vec<_> = r.as_object().unwrap().keys().cloned().collect();
        assert_eq!(keys, ["name", "device", "state", "passed", "temp_c", "reallocated", "power_on_hours"]);
        let old = std::time::SystemTime::now() - std::time::Duration::from_secs(5 * 3600);
        fs::File::options().write(true).open(&cache).unwrap().set_modified(old).unwrap();
        assert!(smart(&cfg).unwrap()[0]["error"].as_str().unwrap().contains("hours ago"));
        fs::remove_dir_all(t).unwrap();
    }

    #[test]
    fn unplugged_and_asleep() {
        let cfg = json!({"smart": [{"device": "/dev/disk/by-id/not-here"}]});
        let r = &smart(&cfg).unwrap()[0];
        assert_eq!((&r["name"], &r["state"]), (&json!("/dev/disk/by-id/not-here"), &json!("not connected")));
        let t = tmpdir("sleep");
        let (dev, cache) = (t.join("dev"), t.join("c.json"));
        fs::write(&dev, "").unwrap();
        fs::write(&cache, r#"{"smartctl": {"messages": [{"string": "Device is in STANDBY mode, exit(2)"}]}}"#).unwrap();
        let cfg = json!({"smart": [{"device": dev, "cache": cache}]});
        assert_eq!(smart(&cfg).unwrap()[0]["state"], "asleep");
        fs::remove_dir_all(t).unwrap();
    }

    #[test]
    fn missing_device_key_fails_the_section() {
        assert!(smart(&json!({"smart": [{"name": "x"}]})).is_err());
    }
}
