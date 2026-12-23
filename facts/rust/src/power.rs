//! Waking and powering on-demand machines: a Wake-on-LAN packet, or IPMI through the BMC with an operator-only
//! account. Only machines named in this machine's facts.json.

use crate::util::*;
use regex::Regex;
use serde_json::{Value, json};
use std::net::UdpSocket;

/// {"wake": {"precision": {"mac": "aa:bb:cc:dd:ee:ff", "broadcast": "192.168.1.255"}}}
pub fn wake(cfg: &Value, name: &str) -> Value {
    let Some(w) = obj_or_empty(cfg, "wake").get(name).filter(|w| truthy(Some(w))) else {
        return json!({"error": format!("'{name}' is not in facts.json's wake list")});
    };
    let mac = w.get("mac").map(|m| m.as_str().map(String::from).unwrap_or_else(|| m.to_string())).unwrap_or_default();
    let mac = mac.to_lowercase().replace('-', ":");
    let Some(packet) = magic_packet(&mac) else {
        return json!({"error": format!("bad MAC address for {name}")});
    };
    let host = w.get("broadcast").and_then(|v| v.as_str()).unwrap_or("255.255.255.255");
    let port = match w.get("port") {
        None => 9,
        Some(p) => match p.as_u64().or_else(|| p.as_str().and_then(|s| s.trim().parse().ok())) {
            Some(n) if n <= 65535 => n as u16,
            _ => return json!({"error": format!("bad port for {name}")}),
        },
    };
    let sent = UdpSocket::bind("0.0.0.0:0").and_then(|s| {
        s.set_broadcast(true)?;
        for _ in 0..3 {
            // UDP can drop one; waking twice is harmless
            s.send_to(&packet, (host, port))?;
        }
        Ok(())
    });
    match sent {
        Ok(()) => json!({"sent": name, "mac": mac}),
        Err(e) => json!({"error": format!("{}: {}", os_error_type(&e), py_os_error(&e, None))}),
    }
}

fn wake_name_ok(name: &str) -> bool {
    let b = name.as_bytes();
    !b.is_empty() && b.len() <= 31 && b[0].is_ascii_alphanumeric() && b.iter().all(|c| c.is_ascii_alphanumeric() || *c == b'-')
}

/// A LAN broadcast address (or 255.255.255.255): the only places wake-add may point packets at.
fn wake_broadcast_ok(addr: &str) -> bool {
    match addr.parse::<std::net::Ipv4Addr>() {
        Ok(ip) => ip.to_string() == addr && !ip.is_loopback() && (ip.is_broadcast() || ip.is_private()),
        Err(_) => false,
    }
}

/// Adds (or updates) one machine in facts.json's wake list, so `wake NAME` works for it: how a machine that joins
/// with "Power on via Wake-on-LAN" gets listed on the always-on machine that sends the packet. Keeps the old file as
/// facts.json.before-wake-NAME; changes nothing else in the file. The same as facts.py's wake_add.
pub fn wake_add(path: &std::path::Path, name: &str, mac: &str, broadcast: &str) -> Value {
    let mac = mac.to_lowercase().replace('-', ":");
    if !wake_name_ok(name) {
        return json!({"error": "bad machine name"});
    }
    if magic_packet(&mac).is_none() {
        return json!({"error": "bad MAC address"});
    }
    if !wake_broadcast_ok(broadcast) {
        return json!({"error": "the broadcast address must be a LAN (private) IPv4 address"});
    }
    let (text, mut cfg) = match std::fs::read_to_string(path) {
        Ok(t) => match serde_json::from_str::<Value>(&t) {
            Ok(v) => (Some(t), v),
            Err(_) => return json!({"error": "facts.json is not valid JSON; not changed"}),
        },
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => (None, json!({})),
        Err(e) => return json!({"error": format!("{}: {}", os_error_type(&e), py_os_error(&e, None))}),
    };
    let Some(obj) = cfg.as_object_mut() else {
        return json!({"error": "facts.json's wake list is not an object; not changed"});
    };
    let wake = obj.entry("wake").or_insert_with(|| json!({}));
    let Some(wake) = wake.as_object_mut() else {
        return json!({"error": "facts.json's wake list is not an object; not changed"});
    };
    let old = wake.get(name).and_then(|v| v.as_object()).cloned();
    if let Some(o) = &old {
        if o.get("mac").and_then(|v| v.as_str()) == Some(mac.as_str())
            && o.get("broadcast").and_then(|v| v.as_str()) == Some(broadcast)
        {
            return json!({"added": name, "mac": mac, "broadcast": broadcast, "changed": false});
        }
    }
    let mut entry = old.unwrap_or_default();
    entry.insert("mac".into(), json!(mac));
    entry.insert("broadcast".into(), json!(broadcast));
    wake.insert(name.into(), Value::Object(entry));
    let write = || -> std::io::Result<()> {
        use std::os::unix::fs::PermissionsExt;
        let mode = match &text {
            Some(t) => {
                std::fs::write(path.with_file_name(format!("facts.json.before-wake-{name}")), t)?;
                std::fs::metadata(path)?.permissions().mode() & 0o777
            }
            None => 0o600,
        };
        let tmp = path.with_file_name("facts.json.new");
        std::fs::write(&tmp, serde_json::to_string_pretty(&cfg).unwrap_or_default() + "\n")?;
        std::fs::set_permissions(&tmp, std::fs::Permissions::from_mode(mode))?;
        std::fs::rename(&tmp, path)
    };
    match write() {
        Ok(()) => json!({"added": name, "mac": mac, "broadcast": broadcast, "changed": true}),
        Err(e) => json!({"error": format!("{}: {}", os_error_type(&e), py_os_error(&e, None))}),
    }
}

fn magic_packet(mac: &str) -> Option<Vec<u8>> {
    let parts: Vec<&str> = mac.split(':').collect();
    let ok = parts.len() == 6
        && parts.iter().all(|p| p.len() == 2 && p.bytes().all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b)));
    if !ok {
        return None;
    }
    let bytes: Vec<u8> = parts.iter().map(|p| u8::from_str_radix(p, 16).unwrap_or(0)).collect();
    let mut packet = vec![0xffu8; 6];
    for _ in 0..16 {
        packet.extend_from_slice(&bytes);
    }
    Some(packet)
}

/// "status", "on", or "soft" (a press of the power button: the OS shuts down cleanly; the dashboard's Power off).
/// Never a hard "off", which cuts power like pulling the plug.
/// {"ipmi": {"supermicro": {"host": "192.168.1.120", "user": "poweron",
///                          "password_file": "~/.config/supermicro-ipmi/password", "cipher": 3}}}
pub fn power(cfg: &Value, name: &str, action: &str) -> Value {
    power_with(cfg, name, action, "ipmitool")
}

pub fn power_with(cfg: &Value, name: &str, action: &str, ipmitool: &str) -> Value {
    let Some(p) = obj_or_empty(cfg, "ipmi").get(name).filter(|p| truthy(Some(p))) else {
        return json!({"error": format!("'{name}' is not in facts.json's ipmi list")});
    };
    if !["status", "on", "soft"].contains(&action) {
        return json!({"error": format!("unknown power action '{action}' (status, on or soft)")});
    }
    let field = |k: &str| p.get(k).and_then(|v| v.as_str()).map(String::from);
    let (Some(host), Some(user), Some(pwf)) = (field("host"), field("user"), field("password_file")) else {
        return json!({"error": format!("{name}: ipmi needs host, user and password_file")});
    };
    let pwf = expanduser(&pwf);
    // BMC firmware 1.74: cipher 3 only
    let cipher = p.get("cipher").filter(|c| !c.is_null()).map(|c| {
        c.as_i64().or_else(|| c.as_f64().map(|f| f as i64)).or_else(|| c.as_str().and_then(|s| s.trim().parse().ok()))
    });
    let cipher = match cipher {
        None => None,
        Some(Some(c)) => Some(c.to_string()),
        Some(None) => return json!({"error": format!("{name}: bad cipher")}),
    };
    let mut base = vec![ipmitool, "-I", "lanplus"];
    if let Some(c) = &cipher {
        base.extend(["-C", c.as_str()]);
    }
    base.extend(["-H", &host, "-U", &user, "-f", &pwf, "-L", "OPERATOR", "chassis", "power"]);
    let call = |word: &str| {
        let mut cmd = base.clone();
        cmd.push(word);
        run(&cmd, 20)
    };
    let msg = |so: &str, se: &str| tail(strip(if se.is_empty() { so } else { se }), 200);
    let (code, so, se) = match call("status") {
        Ok(r) => r,
        Err(e) => return json!({"error": format!("BMC didn't answer: {e}")}),
    };
    let re = Regex::new(r"Chassis Power is (on|off)").expect("valid regex");
    let Some(state) = re.captures(&so).map(|m| m[1].to_string()).filter(|_| code == 0) else {
        let m = msg(&so, &se);
        return json!({"error": format!("BMC didn't answer: {}", if m.is_empty() { format!("exit {code}") } else { m })});
    };
    let mut out = json!({"machine": name, "power": state});
    let send = match (action, state.as_str()) {
        ("on", "off") => Some(("on", "power on failed")),
        ("soft", "on") => Some(("soft", "power off failed")),
        _ => None,
    };
    if let Some((word, fail)) = send {
        match call(word) {
            Ok((0, _, _)) => out["sent"] = json!(word),
            Ok((_, so, se)) => out["error"] = json!(format!("{fail}: {}", msg(&so, &se))),
            Err(e) => out["error"] = json!(format!("{fail}: {e}")),
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;
    use std::os::unix::fs::PermissionsExt;

    const FAKE: &str = r#"#!/bin/sh
# fake ipmitool: remembers the power state in a file next to it; logs every call
state="$(dirname "$0")/state"; echo "$*" >> "$(dirname "$0")/calls"
case "$*" in
  *"power status"*) echo "Chassis Power is $(cat "$state")" ;;
  *"power on"*) echo on > "$state"; echo "Chassis Power Control: Up/On" ;;
  *"power soft"*) echo off > "$state"; echo "Chassis Power Control: Soft" ;;
  *) exit 1 ;;
esac
"#;

    #[test]
    fn status_on_soft() {
        let d = std::env::temp_dir().join(format!("agent-facts-ipmi-{}", std::process::id()));
        let _ = fs::remove_dir_all(&d);
        fs::create_dir_all(&d).unwrap();
        let tool = d.join("ipmitool");
        fs::write(&tool, FAKE).unwrap();
        fs::set_permissions(&tool, fs::Permissions::from_mode(0o700)).unwrap();
        fs::write(d.join("state"), "off\n").unwrap();
        let t = tool.to_str().unwrap();
        let cfg = json!({"ipmi": {"supermicro": {"host": "192.0.2.1", "user": "poweron", "password_file": d.join("pw"), "cipher": 3}}});
        assert_eq!(power_with(&cfg, "supermicro", "status", t), json!({"machine": "supermicro", "power": "off"}));
        assert_eq!(power_with(&cfg, "supermicro", "on", t), json!({"machine": "supermicro", "power": "off", "sent": "on"}));
        assert_eq!(power_with(&cfg, "supermicro", "on", t), json!({"machine": "supermicro", "power": "on"}));
        assert_eq!(power_with(&cfg, "supermicro", "soft", t), json!({"machine": "supermicro", "power": "on", "sent": "soft"}));
        assert_eq!(power_with(&cfg, "supermicro", "soft", t), json!({"machine": "supermicro", "power": "off"}));
        assert!(fs::read_to_string(d.join("calls")).unwrap().contains("-C 3 -H 192.0.2.1 -U poweron"));
        assert!(power_with(&cfg, "optiplex", "on", t).get("error").is_some());
        assert!(power_with(&cfg, "supermicro", "off", t).get("error").is_some()); // never a hard off
        assert!(power_with(&cfg, "supermicro", "cycle", t).get("error").is_some());
        fs::remove_dir_all(d).unwrap();
    }

    #[test]
    fn wake_add_lists_a_machine_and_keeps_the_rest() {
        let d = std::env::temp_dir().join(format!("wake-add-{}", std::process::id()));
        fs::create_dir_all(&d).unwrap();
        let p = d.join("facts.json");
        fs::write(&p, r#"{"smart": [1], "wake": {"precision": {"mac": "aa:bb:cc:dd:ee:01", "broadcast": "192.168.1.255"}}}"#).unwrap();
        assert_eq!(wake_add(&p, "office-pc", "AA-BB-CC-DD-EE-02", "192.168.1.255")["changed"], json!(true));
        let v: Value = serde_json::from_str(&fs::read_to_string(&p).unwrap()).unwrap();
        assert_eq!(v["smart"], json!([1]));
        assert_eq!(v["wake"]["precision"]["mac"], json!("aa:bb:cc:dd:ee:01"));
        assert_eq!(v["wake"]["office-pc"], json!({"mac": "aa:bb:cc:dd:ee:02", "broadcast": "192.168.1.255"}));
        assert!(d.join("facts.json.before-wake-office-pc").exists());
        assert_eq!(wake_add(&p, "office-pc", "aa:bb:cc:dd:ee:02", "192.168.1.255")["changed"], json!(false));
        assert!(wake_add(&p, "x", "aa:bb:cc:dd:ee:02", "8.8.8.8").get("error").is_some());
        assert!(wake_add(&p, "x", "nope", "192.168.1.255").get("error").is_some());
        assert!(wake_add(&p, "../x", "aa:bb:cc:dd:ee:02", "192.168.1.255").get("error").is_some());
        fs::remove_dir_all(&d).unwrap();
    }

    #[test]
    fn wake_packet() {
        let p = magic_packet("aa:bb:cc:dd:ee:01").unwrap();
        assert_eq!(p.len(), 6 + 16 * 6);
        assert_eq!(&p[6..12], &[0xaa, 0xbb, 0xcc, 0xdd, 0xee, 0x01]);
        let cfg = json!({"wake": {"precision": {"mac": "AA-BB-CC-DD-EE-01", "broadcast": "127.0.0.1", "port": 9}}});
        assert_eq!(wake(&cfg, "precision"), json!({"sent": "precision", "mac": "aa:bb:cc:dd:ee:01"}));
        assert!(wake(&cfg, "optiplex").get("error").is_some());
        assert!(wake(&json!({"wake": {"x": {"mac": "nope"}}}), "x").get("error").is_some());
    }
}
