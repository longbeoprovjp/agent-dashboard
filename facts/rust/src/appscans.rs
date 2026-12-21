//! App security: what this machine's weekly image scan found (appscan/app_scan.py writes the file).

use crate::util::*;
use serde_json::{Value, json};
use std::path::{Path, PathBuf};

pub fn default_file() -> PathBuf {
    home().join(".local/state/app-scan/scans.json")
}

/// The last scan's results, as the scanner wrote them (at most 2 MB).
pub fn app_scans(path: &Path) -> Res<Value> {
    if !path.is_file() {
        return Ok(json!({"error": "no scan yet"}));
    }
    let text = std::fs::read_to_string(path).map_err(|e| py_os_error(&e, path.to_str()))?;
    let raw: Value = serde_json::from_str(&head(&text, 2_000_000)).map_err(|e| format!("ValueError: {e}"))?;
    Ok(if raw.is_object() { raw } else { json!({"error": "not a scan result"}) })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_or_says_why_not() {
        let dir = std::env::temp_dir().join(format!("appscans-test-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let f = dir.join("scans.json");
        assert_eq!(app_scans(&f).unwrap(), json!({"error": "no scan yet"}));
        std::fs::write(&f, r#"{"a:1": {"exploited": 1}}"#).unwrap();
        assert_eq!(app_scans(&f).unwrap()["a:1"]["exploited"], 1);
        std::fs::write(&f, "[1]").unwrap();
        assert_eq!(app_scans(&f).unwrap(), json!({"error": "not a scan result"}));
        std::fs::remove_dir_all(&dir).unwrap();
    }
}
