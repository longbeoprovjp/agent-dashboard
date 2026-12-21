//! Security (the relay): SSH logins from the journal, and packet counts from the agent_watch nftables table.

use crate::util::*;
use regex::Regex;
use serde_json::{Value, json};
use std::collections::HashMap;
use std::path::Path;
use std::sync::LazyLock;

static SSH_FAIL: LazyLock<Vec<Regex>> = LazyLock::new(|| {
    [
        r"Invalid user (?P<user>\S*) from (?P<ip>[0-9a-fA-F.:]+)",
        r"Failed \S+ for (?:invalid user )?(?P<user>\S+) from (?P<ip>[0-9a-fA-F.:]+)",
        r"Connection closed by (?:invalid|authenticating) user (?P<user>\S*) (?P<ip>[0-9a-fA-F.:]+)",
        r"Disconnected from (?:invalid|authenticating) user (?P<user>\S*) (?P<ip>[0-9a-fA-F.:]+)",
        r"(?:Connection closed|Disconnected) by (?P<ip>[0-9a-fA-F.:]+) port \d+ \[preauth\]",
    ]
    .iter()
    .map(|p| Regex::new(p).unwrap())
    .collect()
});
static SSH_OK: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"Accepted (?P<method>\S+) for (?P<user>\S+) from (?P<ip>[0-9a-fA-F.:]+)").unwrap());
const NFT_COUNTERS: &[&str] = &["/usr/sbin/nft", "-j", "list", "counters", "table", "inet", "agent_watch"];

pub fn security(cfg: &Value, history: &Path) -> Value {
    let now = now();
    let fw = truthy(obj_or_empty(cfg, "security").get("firewall"));
    let mut out = Obj::new();
    out.insert("ssh".into(), section(|| ssh_logins(now)));
    if fw {
        let h = history.to_path_buf();
        out.insert("firewall".into(), section(move || firewall_counts(now, &h)));
    }
    Value::Object(out)
}

/// Failed SSH connections (one per sshd process) and accepted logins in the last 24 h, from the journal.
/// Needs the systemd-journal group.
fn ssh_logins(now: f64) -> Res<Value> {
    let (code, so, se) = run(
        &["journalctl", "SYSLOG_IDENTIFIER=sshd", "+", "SYSLOG_IDENTIFIER=sshd-session", "--since", "24 hours ago",
          "-o", "json", "--output-fields=MESSAGE,_PID", "--no-pager", "-q"],
        60,
    )?;
    if code != 0 && so.is_empty() {
        let msg = head(strip(&se), 200);
        return Err(format!("RuntimeError: {}", if msg.is_empty() { format!("journalctl exited {code}") } else { msg }));
    }
    Ok(ssh_summary(&so, now, 10))
}

/// The summary of journalctl's JSON lines (split out for tests).
pub fn ssh_summary(journal: &str, now: f64, top: usize) -> Value {
    // fails: per sshd process (pid), in first-seen order like a Python dict (a removed pid goes to the end if it
    // comes back)
    let mut fails: Vec<Option<(f64, String, String)>> = Vec::new();
    let mut index: HashMap<String, usize> = HashMap::new();
    let mut accepted = Vec::new();
    for line in splitlines(journal) {
        let Ok(e) = serde_json::from_str::<Value>(line) else { continue };
        let Some(msg) = e.get("MESSAGE").and_then(|m| m.as_str()) else { continue };
        let ts = e.get("__REALTIME_TIMESTAMP").and_then(|v| v.as_str()).unwrap_or("0").parse::<f64>().unwrap_or(0.0)
            / 1e6;
        let pid = e.get("_PID").and_then(|v| v.as_str()).unwrap_or("").to_string();
        if let Some(m) = SSH_OK.captures(msg) {
            accepted.push(json!({"ts": round_int(ts), "user": &m["user"], "ip": &m["ip"], "method": &m["method"]}));
            if let Some(i) = index.remove(&pid) {
                fails[i] = None;
            }
            continue;
        }
        for pat in SSH_FAIL.iter() {
            if let Some(m) = pat.captures(msg) {
                let prev_user = index.get(&pid).and_then(|&i| fails[i].as_ref()).map(|f| f.2.clone());
                let user = m.name("user").map(|u| u.as_str()).filter(|u| !u.is_empty()).map(String::from);
                let entry = (ts, m["ip"].to_string(), user.or(prev_user).unwrap_or_default());
                match index.get(&pid) {
                    Some(&i) => fails[i] = Some(entry),
                    None => {
                        index.insert(pid.clone(), fails.len());
                        fails.push(Some(entry));
                    }
                }
                break;
            }
        }
    }
    let fails: Vec<_> = fails.into_iter().flatten().collect();
    let (mut ips, mut users, mut last) = (Vec::new(), Vec::new(), HashMap::<String, f64>::new());
    for (ts, ip, user) in &fails {
        count(&mut ips, ip);
        let l = last.entry(ip.clone()).or_insert(0.0);
        *l = l.max(*ts);
        if !user.is_empty() {
            count(&mut users, user);
        }
    }
    let skip = accepted.len().saturating_sub(50);
    json!({
        "failed_24h": fails.len(),
        "failed_last_hour": fails.iter().filter(|f| now - f.0 < 3600.0).count(),
        "addresses": ips.len(),
        "top_addresses": most_common(&ips, top).iter()
            .map(|(ip, n)| json!({"ip": ip, "count": n, "last": round_int(last[ip])})).collect::<Vec<_>>(),
        "top_usernames": most_common(&users, top).iter()
            .map(|(u, n)| json!({"username": u, "count": n})).collect::<Vec<_>>(),
        "accepted": accepted.into_iter().skip(skip).collect::<Vec<_>>(),
    })
}

/// Packets counted by the agent_watch table (install-relay-watch.sh): totals since it was loaded, plus how many
/// arrived in the last hour and day, from samples this program keeps between calls.
fn firewall_counts(now: f64, history: &Path) -> Res<Value> {
    let mut cmd = vec!["sudo", "-n"];
    cmd.extend_from_slice(NFT_COUNTERS);
    let (code, so, se) = run(&cmd, 20)?;
    if code != 0 {
        let msg = head(strip(&se), 200);
        return Err(format!("RuntimeError: {}", if msg.is_empty() { format!("nft exited {code}") } else { msg }));
    }
    let j: Value = serde_json::from_str(&so).map_err(|e| format!("JSONDecodeError: {e}"))?;
    let mut totals = Obj::new();
    for item in j.get("nftables").and_then(|v| v.as_array()).cloned().unwrap_or_default() {
        if let Some(c) = item.get("counter").filter(|c| truthy(Some(c))) {
            let name = c.get("name").and_then(|v| v.as_str()).ok_or("KeyError: 'name'")?;
            totals.insert(name.into(), c.get("packets").cloned().unwrap_or(json!(0)));
        }
    }
    let hist: Vec<Value> = std::fs::read_to_string(history)
        .ok()
        .and_then(|t| serde_json::from_str::<Value>(&t).ok())
        .and_then(|v| v.as_array().cloned())
        .unwrap_or_default();
    let hist = update_history(hist, &totals, now);
    let tmp = history.with_extension("tmp");
    std::fs::write(&tmp, serde_json::to_string(&hist).unwrap_or_default())
        .and_then(|_| std::fs::rename(&tmp, history))
        .map_err(|e| format!("{}: {}", os_error_type(&e), py_os_error(&e, tmp.to_str())))?;
    Ok(firewall_summary(&hist, &totals, now))
}

fn n(v: Option<&Value>) -> i64 {
    v.and_then(|x| x.as_i64().or_else(|| x.as_f64().map(|f| f as i64))).unwrap_or(0)
}

fn ts_of(h: &Value) -> f64 {
    h.get("ts").and_then(|v| v.as_f64()).unwrap_or(0.0)
}

/// Add a sample at most every 5 minutes, keep 25 hours, start over when the counters went down (reboot or reload).
pub fn update_history(mut hist: Vec<Value>, totals: &Obj, now: f64) -> Vec<Value> {
    if let Some(last) = hist.last() {
        let restarted = last
            .get("totals")
            .and_then(|t| t.as_object())
            .is_some_and(|t| t.iter().any(|(k, v)| n(totals.get(k)) < n(Some(v))));
        if restarted {
            hist.clear();
        }
    }
    if hist.last().is_none_or(|h| now - ts_of(h) >= 300.0) {
        hist.push(json!({"ts": round_int(now), "totals": totals}));
    }
    hist.retain(|h| now - ts_of(h) <= 25.0 * 3600.0);
    hist
}

pub fn firewall_summary(hist: &[Value], totals: &Obj, now: f64) -> Value {
    let since = |seconds: f64| {
        let base = hist.iter().find(|h| now - ts_of(h) <= seconds).or(hist.last());
        let empty = Obj::new();
        let bt = base.and_then(|b| b.get("totals")).and_then(|t| t.as_object()).unwrap_or(&empty);
        let diff: Obj = totals.iter().map(|(k, v)| (k.clone(), json!(n(Some(v)) - n(bt.get(k))))).collect();
        let span = base.map(|b| round((now - ts_of(b)).max(0.0) / 3600.0, 1)).unwrap_or(0.0);
        (diff, span)
    };
    let (hour, hour_span) = since(3600.0);
    let (day, day_span) = since(24.0 * 3600.0);
    json!({"totals": totals, "last_hour": hour, "last_hour_covers_h": hour_span, "last_24h": day,
           "last_24h_covers_h": day_span})
}

#[cfg(test)]
mod tests {
    use super::*;

    fn line(ts: f64, pid: &str, msg: &str) -> String {
        json!({"__REALTIME_TIMESTAMP": format!("{}", (ts * 1e6) as i64), "_PID": pid, "MESSAGE": msg}).to_string()
    }

    #[test]
    fn counts_failures_per_process() {
        let now = 1_000_000.0;
        let j = [
            line(now - 7200.0, "10", "Invalid user admin from 1.2.3.4 port 5"),
            line(now - 7199.0, "10", "Connection closed by 1.2.3.4 port 5 [preauth]"),
            line(now - 60.0, "11", "Failed password for root from 5.6.7.8 port 22 ssh2"),
            line(now - 50.0, "12", "Accepted publickey for alice from 100.64.0.5 port 1 ssh2"),
            line(now - 40.0, "13", "Disconnected from authenticating user root 1.2.3.4 port 9 [preauth]"),
            r#"{"MESSAGE": [1, 2, 3]}"#.to_string(),
            "not json".to_string(),
        ]
        .join("\n");
        let s = ssh_summary(&j, now, 10);
        assert_eq!(s["failed_24h"], 3);
        assert_eq!(s["failed_last_hour"], 2);
        assert_eq!(s["addresses"], 2);
        assert_eq!(s["top_addresses"][0], json!({"ip": "1.2.3.4", "count": 2, "last": 999960}));
        // pid 10's second line has no user: it keeps "admin"
        assert_eq!(s["top_usernames"], json!([{"username": "root", "count": 2}, {"username": "admin", "count": 1}]));
        assert_eq!(s["accepted"][0]["user"], "alice");
    }

    #[test]
    fn accepted_login_clears_that_process() {
        let j = [line(1.0, "7", "Failed password for long from 9.9.9.9 port 1 ssh2"),
                 line(2.0, "7", "Accepted password for long from 9.9.9.9 port 1 ssh2")].join("\n");
        assert_eq!(ssh_summary(&j, 10.0, 10)["failed_24h"], 0);
    }

    #[test]
    fn firewall_history() {
        let t = |a: i64| json!({"in": a}).as_object().unwrap().clone();
        let h = update_history(vec![], &t(10), 10_000.0);
        assert_eq!(h.len(), 1);
        let h = update_history(h, &t(20), 10_100.0); // under 5 minutes: no new sample
        assert_eq!(h.len(), 1);
        let h = update_history(h, &t(30), 10_400.0);
        assert_eq!(h.len(), 2);
        let s = firewall_summary(&h, &t(30), 10_400.0);
        assert_eq!(s["last_hour"]["in"], 20);
        assert_eq!(s["last_hour_covers_h"], json!(0.1));
        let h = update_history(h, &t(5), 10_800.0); // counters went down: start over
        assert_eq!(h.len(), 1);
        assert_eq!(firewall_summary(&h, &t(5), 10_800.0)["last_24h"]["in"], 0);
    }
}
