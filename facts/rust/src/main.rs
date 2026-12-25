//! Read-only facts about this machine, printed as one JSON object: the Rust version of facts/facts.py, with the same
//! words, settings file and output, as one static binary (no Python needed on the watched machine).
//!
//! The coordinator reaches it over SSH with a key that may run only this program (`restrict,command=...` in
//! authorized_keys), so the agent can look but not touch. Every outside command has a timeout; a section that fails
//! reports its error instead of stopping the rest.
//!
//!   agent-facts            everything
//!   agent-facts live       only the quick numbers (the home dashboard's live tiles)
//!   agent-facts security   SSH logins and firewall counters, when facts.json has "security"
//!   agent-facts leftovers  sizes of things that pile up (the quarterly report)
//!   agent-facts app-scans  what this machine's weekly image scan found (appscan/app_scan.py)
//!   agent-facts wake NAME  Wake-on-LAN for a machine in facts.json's "wake"
//!   agent-facts wake-add NAME MAC BROADCAST   adds one there (the only write; a machine joining with Wake-on-LAN)
//!   agent-facts power NAME status|on|soft   IPMI for a machine in facts.json's "ipmi"
//!   agent-facts disk scan|clean|restore|empty ...   the Disks tab: runs facts.py's disk words (needs python3)
//!   agent-facts changes   the break-in check's list (accounts, keys, logins, services...): runs facts.py changes
//!
//! The words come from SSH_ORIGINAL_COMMAND when set (a forced-command SSH key), else from the arguments.
//! Settings: facts.json next to the binary, the same file facts.py reads.

mod appscans;
mod backups;
mod docker;
mod labjobs;
mod leftovers;
mod ollama;
mod power;
mod security;
mod smart;
mod sysinfo;
mod util;

use serde_json::{Map, Value, json};
use std::io::Write;
use std::path::PathBuf;
use util::{now, section, strftime};

fn here() -> PathBuf {
    std::env::current_exe()
        .ok()
        .and_then(|p| p.canonicalize().ok())
        .and_then(|p| p.parent().map(|d| d.to_path_buf()))
        .unwrap_or_else(|| PathBuf::from("."))
}

fn print(v: &Value) {
    let mut out = std::io::stdout().lock();
    let _ = writeln!(out, "{}", serde_json::to_string(v).unwrap_or_else(|_| "{}".into()));
    let _ = out.flush();
}

fn main() {
    std::panic::set_hook(Box::new(|_| {})); // a panicking section becomes {"error": ...}; keep stderr quiet
    let dir = here();
    let cfg: Value = std::fs::read_to_string(dir.join("facts.json"))
        .ok()
        .and_then(|t| serde_json::from_str(&t).ok())
        .filter(|v: &Value| v.is_object())
        .unwrap_or_else(|| json!({}));
    let line = std::env::var("SSH_ORIGINAL_COMMAND")
        .ok()
        .filter(|s| !s.is_empty())
        .unwrap_or_else(|| std::env::args().skip(1).collect::<Vec<_>>().join(" "));
    let words: Vec<&str> = line.split_whitespace().collect();
    let word = |i: usize| words.get(i).copied().unwrap_or("");

    if word(0) == "wake" {
        return print(&power::wake(&cfg, word(1)));
    }
    if word(0) == "wake-add" {
        return print(&power::wake_add(&dir.join("facts.json"), word(1), word(2), word(3)));
    }
    if word(0) == "power" {
        return print(&power::power(&cfg, word(1), word(2)));
    }
    if word(0) == "disk" || word(0) == "changes" {
        // The Disks tab's scan and clean-up run facts.py's disk_* (next to this binary), so the rules about what may
        // be deleted exist once, not in two languages that could drift apart. The break-in check's "changes" word
        // (accounts, keys, logins, services...) is the same: one copy of the rules, in facts.py.
        let key = if word(0) == "disk" { "disk" } else { "changes" };
        let py = dir.join("facts.py");
        if !py.is_file() {
            return print(&json!({key: {"error": "facts.py isn't next to agent-facts (install-facts.sh puts it there)"}}));
        }
        let ran = std::process::Command::new("/usr/bin/python3")
            .arg("-I")
            .arg(&py)
            .args(&words)
            .env_remove("SSH_ORIGINAL_COMMAND")
            .status();
        if !matches!(ran, Ok(ref s) if s.success()) {
            return print(&json!({key: {"error": format!("python3 couldn't run facts.py {key}")}}));
        }
        return;
    }
    let mut facts = Map::new();
    facts.insert("collected_at".into(), json!(strftime("%Y-%m-%dT%H:%M:%S%z", now())));
    if words.contains(&"security") {
        let sec = if cfg.get("security").is_some() {
            security::security(&cfg, &dir.join("security-history.json"))
        } else {
            json!({"error": "security is off in facts.json"})
        };
        facts.insert("security".into(), sec);
        return print(&Value::Object(facts));
    }
    if word(0) == "app-scans" {
        facts.insert("app_scans".into(), section(|| appscans::app_scans(&appscans::default_file())));
        return print(&Value::Object(facts));
    }
    if word(0) == "leftovers" {
        facts.insert("leftovers".into(), section(leftovers::leftovers));
        return print(&Value::Object(facts));
    }
    let live = words.contains(&"live");
    let lab = labjobs::default_folder();
    facts.insert("system".into(), section(sysinfo::system));
    facts.insert("disks".into(), section(sysinfo::disks));
    facts.insert("temperatures".into(), section(sysinfo::temperatures));
    facts.insert("docker".into(), section(|| docker::docker(&cfg, !live)));
    if !live {
        facts.insert("failed_units".into(), section(sysinfo::failed_units));
        facts.insert("updates".into(), section(sysinfo::updates));
    }
    facts.insert("backups".into(), section(|| backups::backup_logs(&cfg)));
    if !live {
        facts.insert("smart".into(), section(|| smart::smart(&cfg)));
        facts.insert("backup_dirs".into(), section(|| backups::backup_dirs(&cfg)));
    }
    facts.insert("lab_jobs".into(), section(|| labjobs::lab_jobs(&lab, None)));
    if cfg.get("ollama").is_some() {
        facts.insert("ollama".into(), section(|| ollama::ollama(&cfg)));
    }
    print(&Value::Object(facts));
}
