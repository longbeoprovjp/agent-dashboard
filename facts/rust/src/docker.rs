//! Containers: state, health, restart loops, and whether each running one can look up names.

use crate::util::*;
use serde_json::{Value, json};

pub fn docker(cfg: &Value, dns: bool) -> Res<Value> {
    let probe = cfg.get("dns_probe").and_then(|v| v.as_str()).unwrap_or("github.com").to_string();
    let (code, so, se) = run(&["docker", "ps", "-a", "--format", "{{json .}}"], 20)?;
    if code != 0 {
        let msg = head(strip(&se), 200);
        return Ok(json!({"error": if msg.is_empty() { format!("docker exited {code}") } else { msg }}));
    }
    let mut rows = Vec::new();
    for line in splitlines(&so) {
        let c: Value = serde_json::from_str(line).map_err(|e| format!("JSONDecodeError: {e}"))?;
        let status = c.get("Status").and_then(|v| v.as_str()).unwrap_or("").to_string();
        let name = get(&c, "Names");
        let running = c.get("State").and_then(|v| v.as_str()) == Some("running");
        let health = if status.contains("(unhealthy)") {
            json!("unhealthy")
        } else if status.contains("(healthy)") {
            json!("healthy")
        } else {
            Value::Null
        };
        let dns_v = if dns && running {
            let n = name.as_str().unwrap_or("").to_string();
            let p = probe.clone();
            section(move || container_dns(&n, &p).map(Value::from))
        } else {
            Value::Null
        };
        rows.push(json!({
            "name": name, "image": get(&c, "Image"), "state": get(&c, "State"), "status": status,
            "health": health, "restart_loop": status.contains("Restarting"), "dns": dns_v,
        }));
    }
    Ok(Value::Array(rows))
}

/// Can this container look up names? Containers started before the machine's DNS settings existed (early in boot)
/// keep an empty or useless copy until restarted. Reads /etc/resolv.conf with `docker cp` (works even with no shell
/// in the container); with Docker's own DNS (127.0.0.11) it also tries one lookup with getent, if present.
fn container_dns(name: &str, probe: &str) -> Res<&'static str> {
    let src = format!("{name}:/etc/resolv.conf");
    let (code, tar, _) = run_bytes(&["docker", "cp", &src, "-"], 10)?;
    if code != 0 {
        return Ok("unknown");
    }
    let text = first_file_in_tar(&tar)?;
    Ok(match judge_resolv(&text) {
        Some(v) => v,
        None => {
            let (code, _, se) = run(&["docker", "exec", name, "getent", "hosts", probe], 10)?;
            if code == 0 {
                "ok"
            } else if code == 126 || code == 127 || se.contains("executable file not found") {
                "unknown"
            } else {
                "failed"
            }
        }
    })
}

/// "none" with no nameserver, "ok" with real ones, None when it is only Docker's own DNS (then try a lookup).
fn judge_resolv(text: &str) -> Option<&'static str> {
    let servers: Vec<&str> = splitlines(text)
        .into_iter()
        .filter(|l| l.starts_with("nameserver"))
        .filter_map(|l| l.split_whitespace().nth(1))
        .collect();
    if servers.is_empty() {
        Some("none")
    } else if servers != ["127.0.0.11"] {
        Some("ok")
    } else {
        None
    }
}

/// The text of the first regular file in a tar stream ("" if the first entry isn't a file). Skips the extra headers
/// tar writers put before an entry (PAX 'x'/'g', GNU long names 'L'/'K').
fn first_file_in_tar(b: &[u8]) -> Res<String> {
    let mut off = 0;
    while off + 512 <= b.len() {
        let h = &b[off..off + 512];
        if h.iter().all(|&x| x == 0) {
            return Ok(String::new());
        }
        let size_txt = String::from_utf8_lossy(&h[124..136]);
        let size = u64::from_str_radix(size_txt.trim_matches(|c: char| c == '\0' || c == ' '), 8)
            .map_err(|_| "ReadError: bad tar header".to_string())? as usize;
        let data = off + 512;
        let next = data + size.div_ceil(512) * 512;
        match h[156] {
            b'x' | b'g' | b'L' | b'K' => off = next,
            b'0' | 0 | b'7' => {
                let end = (data + size).min(b.len());
                return Ok(String::from_utf8_lossy(&b[data..end]).into_owned());
            }
            _ => return Ok(String::new()),
        }
    }
    Err("ReadError: empty tar".into())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn tar_with(name: &str, body: &[u8], typeflag: u8) -> Vec<u8> {
        let mut h = vec![0u8; 512];
        h[..name.len()].copy_from_slice(name.as_bytes());
        let size = format!("{:011o}\0", body.len());
        h[124..136].copy_from_slice(size.as_bytes());
        h[156] = typeflag;
        let mut out = h;
        out.extend_from_slice(body);
        out.resize(out.len().div_ceil(512) * 512 + 1024, 0);
        out
    }

    #[test]
    fn reads_resolv_conf_from_tar() {
        let t = tar_with("resolv.conf", b"nameserver 1.1.1.1\n", b'0');
        assert_eq!(first_file_in_tar(&t).unwrap(), "nameserver 1.1.1.1\n");
        let mut pax = tar_with("pax", b"20 path=resolv.conf\n", b'x');
        pax.truncate(1024);
        pax.extend(tar_with("resolv.conf", b"nameserver 9.9.9.9\n", b'0'));
        assert_eq!(first_file_in_tar(&pax).unwrap(), "nameserver 9.9.9.9\n");
        assert_eq!(first_file_in_tar(&tar_with("resolv.conf", b"", b'2')).unwrap(), "");
    }

    #[test]
    fn judges_nameservers() {
        assert_eq!(judge_resolv(""), Some("none"));
        assert_eq!(judge_resolv("# x\nsearch lan\n"), Some("none"));
        assert_eq!(judge_resolv("nameserver 192.168.1.1\n"), Some("ok"));
        assert_eq!(judge_resolv("nameserver 127.0.0.11\noptions ndots:0\n"), None);
    }
}
