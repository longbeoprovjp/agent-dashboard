//! GPU machines: Ollama's loaded and installed models, the GPU (nvidia-smi), token totals from
//! gpu/ollama_counter.py's database.

use crate::util::*;
use rusqlite::types::ValueRef;
use serde_json::{Value, json};
use std::io::{Read, Write};
use std::net::{TcpStream, ToSocketAddrs};
use std::path::Path;
use std::time::Duration;

/// facts.json: {"ollama": {"url": "http://127.0.0.1:11435", "db": "~/ollama-tokens.db"}}
pub fn ollama(cfg: &Value) -> Res<Value> {
    let o = obj_or_empty(cfg, "ollama");
    let url = o.get("url").and_then(|v| v.as_str()).unwrap_or("http://127.0.0.1:11435").trim_end_matches('/');
    let mut out = Obj::new();
    if let Err(e) = models(url, &mut out) {
        out.insert("up".into(), json!(false));
        out.insert("error".into(), json!(head(&e, 200)));
    }
    let (code, so, _) = run(
        &["nvidia-smi", "--query-gpu=name,utilization.gpu,temperature.gpu,power.draw,memory.used,memory.total",
          "--format=csv,noheader,nounits"],
        10,
    )?;
    if code == 0 && !strip(&so).is_empty() {
        out.insert("gpu".into(), parse_gpu(splitlines(&so)[0])?);
    }
    let db = expanduser(o.get("db").and_then(|v| v.as_str()).unwrap_or("~/ollama-tokens.db"));
    out.insert("tokens".into(), ollama_tokens(&db, None)?);
    Ok(Value::Object(out))
}

fn gb(v: Option<&Value>) -> f64 {
    round(v.and_then(|x| x.as_f64()).unwrap_or(0.0) / 1e9, 1)
}

fn models(url: &str, out: &mut Obj) -> Res<()> {
    let ps = http_get_json(&format!("{url}/api/ps"))?;
    out.insert("up".into(), json!(true));
    let list = |v: &Value| v.get("models").and_then(|m| m.as_array()).cloned().unwrap_or_default();
    out.insert("models".into(), json!(list(&ps).iter().map(|m| json!({
        "name": get(m, "name"), "vram_gb": gb(m.get("size_vram")), "size_gb": gb(m.get("size")),
        "until": get(m, "expires_at"),
    })).collect::<Vec<_>>()));
    let tags = http_get_json(&format!("{url}/api/tags"))?;
    out.insert("installed".into(), json!(list(&tags).iter().map(|m| {
        let d = obj_or_empty(m, "details");
        json!({"name": get(m, "name"), "size_gb": gb(m.get("size")), "params": get(d, "parameter_size"),
               "quant": get(d, "quantization_level"), "family": get(d, "family"), "modified": get(m, "modified_at")})
    }).collect::<Vec<_>>()));
    Ok(())
}

/// One nvidia-smi CSV line; "[N/A]" (some cards) becomes null.
fn parse_gpu(line: &str) -> Res<Value> {
    let f: Vec<&str> = line.split(',').map(|x| x.trim()).collect();
    if f.len() < 6 {
        return Err("IndexError: list index out of range".into());
    }
    let num = |x: &str| -> Res<Value> {
        if x.is_empty() || x.starts_with('[') {
            Ok(Value::Null)
        } else {
            x.parse::<f64>().map(crate::util::num).map_err(|_| format!("ValueError: could not convert string to float: '{x}'"))
        }
    };
    Ok(json!({"name": f[0], "use_pct": num(f[1])?, "temp_c": num(f[2])?, "power_w": num(f[3])?,
              "mem_used_mb": num(f[4])?, "mem_total_mb": num(f[5])?}))
}

/// A plain-HTTP GET of a JSON document (Ollama on this machine), 3 seconds per step like urlopen(timeout=3).
fn http_get_json(url: &str) -> Res<Value> {
    let rest = url.strip_prefix("http://").ok_or_else(|| format!("<urlopen error unsupported URL: {url}>"))?;
    let (hostport, path) = match rest.find('/') {
        Some(i) => (&rest[..i], &rest[i..]),
        None => (rest, "/"),
    };
    let addr_text = if hostport.contains(':') { hostport.to_string() } else { format!("{hostport}:80") };
    let t = Duration::from_secs(3);
    let err = |e: std::io::Error| format!("<urlopen error {}>", py_os_error(&e, None));
    let addr = addr_text.to_socket_addrs().map_err(err)?.next().ok_or("<urlopen error no address>")?;
    let mut s = TcpStream::connect_timeout(&addr, t).map_err(err)?;
    s.set_read_timeout(Some(t)).map_err(err)?;
    s.set_write_timeout(Some(t)).map_err(err)?;
    write!(s, "GET {path} HTTP/1.1\r\nHost: {hostport}\r\nAccept: application/json\r\nConnection: close\r\n\r\n")
        .map_err(err)?;
    let mut buf = Vec::new();
    if let Err(e) = s.read_to_end(&mut buf) {
        if buf.is_empty() {
            return Err(format!("<urlopen error {}>", py_os_error(&e, None)));
        } // else: the reply came, then the connection dropped; use what arrived
    }
    let split = buf.windows(4).position(|w| w == b"\r\n\r\n").ok_or("RemoteDisconnected: no HTTP headers")?;
    let head_text = String::from_utf8_lossy(&buf[..split]).into_owned();
    let mut body = buf[split + 4..].to_vec();
    let status_line = head_text.lines().next().unwrap_or("");
    let code: u16 = status_line.split_whitespace().nth(1).and_then(|c| c.parse().ok()).unwrap_or(0);
    if !(200..300).contains(&code) {
        let reason = status_line.splitn(3, ' ').nth(2).unwrap_or("");
        return Err(format!("HTTP Error {code}: {reason}"));
    }
    let chunked = head_text
        .lines()
        .any(|l| l.to_ascii_lowercase().starts_with("transfer-encoding:") && l.to_ascii_lowercase().contains("chunked"));
    if chunked {
        body = dechunk(&body)?;
    }
    serde_json::from_slice(&body).map_err(|e| format!("JSONDecodeError: {e}"))
}

fn dechunk(b: &[u8]) -> Res<Vec<u8>> {
    let mut out = Vec::new();
    let mut i = 0;
    loop {
        let eol = b[i..].windows(2).position(|w| w == b"\r\n").ok_or("IncompleteRead: bad chunk")? + i;
        let size_txt = String::from_utf8_lossy(&b[i..eol]);
        let size = usize::from_str_radix(size_txt.split(';').next().unwrap_or("").trim(), 16)
            .map_err(|_| "IncompleteRead: bad chunk size")?;
        if size == 0 {
            return Ok(out);
        }
        let start = eol + 2;
        let end = start + size;
        if end > b.len() {
            return Err("IncompleteRead: short chunk".into());
        }
        out.extend_from_slice(&b[start..end]);
        i = end + 2;
    }
}

fn sql_json(v: ValueRef) -> Value {
    match v {
        ValueRef::Null => Value::Null,
        ValueRef::Integer(i) => json!(i),
        ValueRef::Real(f) => num(f),
        ValueRef::Text(t) => json!(String::from_utf8_lossy(t)),
        ValueRef::Blob(_) => Value::Null,
    }
}

fn as_f(v: &Value) -> f64 {
    v.as_f64().unwrap_or(0.0)
}

/// Today's totals, per model today, per hour for the last 24 h, and when Ollama was last used.
pub fn ollama_tokens(path: &str, now: Option<f64>) -> Res<Value> {
    if !Path::new(path).exists() {
        return Ok(json!({"error": "no counter database yet"}));
    }
    let now = now.unwrap_or_else(crate::util::now);
    let today = strftime("%Y-%m-%d", now);
    let since = strftime("%Y-%m-%dT%H:00", mktime_local(now) - 23.0 * 3600.0);
    let flags = rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY | rusqlite::OpenFlags::SQLITE_OPEN_URI;
    let con = rusqlite::Connection::open_with_flags(path, flags).map_err(|e| format!("OperationalError: {e}"))?;
    con.busy_timeout(Duration::from_secs(5)).map_err(|e| format!("OperationalError: {e}"))?;
    let q = |sql: &str, arg: Option<&str>| -> Res<Vec<Vec<Value>>> {
        let mut st = con.prepare(sql).map_err(|e| format!("OperationalError: {e}"))?;
        let cols = st.column_count();
        let params: Vec<&dyn rusqlite::ToSql> = arg.iter().map(|a| a as &dyn rusqlite::ToSql).collect();
        let rows = st
            .query_map(params.as_slice(), |r| (0..cols).map(|i| r.get_ref(i).map(sql_json)).collect())
            .map_err(|e| format!("OperationalError: {e}"))?;
        rows.collect::<Result<Vec<Vec<Value>>, _>>().map_err(|e| format!("OperationalError: {e}"))
    };
    let like = format!("{today}%");
    let or0 = |v: &Value| if truthy(Some(v)) { v.clone() } else { json!(0) };
    let speed = |o: &Value, ns: &Value| if truthy(Some(ns)) { num(round(as_f(o) / (as_f(ns) / 1e9), 1)) } else { Value::Null };
    let tot = q("select sum(requests), sum(tokens_in), sum(tokens_out), sum(eval_ns) from tokens where hour like ?",
                Some(&like))?.remove(0);
    let last = q("select value from meta where key = 'last_request'", None)?;
    let models = q("select model, sum(requests), sum(tokens_in), sum(tokens_out), sum(eval_ns) \
                    from tokens where hour like ? group by model order by sum(tokens_out) desc", Some(&like))?;
    let hours = q("select hour, sum(tokens_in), sum(tokens_out) from tokens where hour >= ? group by hour order by hour",
                  Some(&since))?;
    Ok(json!({
        "today": {"requests": or0(&tot[0]), "in": or0(&tot[1]), "out": or0(&tot[2]),
                  "tokens_per_s": speed(&or0(&tot[2]), &or0(&tot[3]))},
        "models_today": models.iter().map(|r| json!({"model": r[0], "requests": r[1], "in": r[2], "out": r[3],
                                                     "tokens_per_s": speed(&r[3], &r[4])})).collect::<Vec<_>>(),
        "hours": hours.iter().map(|r| json!({"hour": r[0], "in": r[1], "out": r[2]})).collect::<Vec<_>>(),
        "last_request": last.first().map(|r| r[0].clone()).unwrap_or(Value::Null),
    }))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::net::TcpListener;

    fn serve_once(response: &'static str) -> String {
        let l = TcpListener::bind("127.0.0.1:0").unwrap();
        let port = l.local_addr().unwrap().port();
        std::thread::spawn(move || {
            for _ in 0..2 {
                let Ok((mut s, _)) = l.accept() else { return };
                let mut got = Vec::new();
                let mut b = [0u8; 1024];
                while !got.windows(4).any(|w| w == b"\r\n\r\n") {
                    match s.read(&mut b) {
                        Ok(0) | Err(_) => break,
                        Ok(n) => got.extend_from_slice(&b[..n]),
                    }
                }
                let _ = s.write_all(response.as_bytes());
            }
        });
        format!("http://127.0.0.1:{port}")
    }

    #[test]
    fn ollama_up_and_down() {
        let url = serve_once("HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\r\n{\"models\": [{\"name\": \"qwen2.5:7b\", \"size\": 5400000000, \"size_vram\": 5400000000, \"expires_at\": \"2026-12-06T17:00:00-06:00\"}]}");
        let mut out = Obj::new();
        models(&url, &mut out).unwrap();
        assert_eq!(out["up"], true);
        assert_eq!(out["models"][0], json!({"name": "qwen2.5:7b", "vram_gb": 5.4, "size_gb": 5.4,
                                            "until": "2026-12-06T17:00:00-06:00"}));
        let mut down = Obj::new();
        assert!(models("http://127.0.0.1:9", &mut down).is_err());
    }

    #[test]
    fn chunked_and_errors() {
        let url = serve_once("HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n5\r\n{\"a\":\r\n2\r\n1}\r\n0\r\n\r\n");
        assert_eq!(http_get_json(&format!("{url}/x")).unwrap(), json!({"a": 1}));
        let url = serve_once("HTTP/1.1 404 Not Found\r\n\r\n");
        assert_eq!(http_get_json(&url).unwrap_err(), "HTTP Error 404: Not Found");
    }

    #[test]
    fn gpu_line() {
        assert_eq!(parse_gpu("NVIDIA GeForce GTX 1080 Ti, 3, 41, [N/A], 512, 11264").unwrap(),
                   json!({"name": "NVIDIA GeForce GTX 1080 Ti", "use_pct": 3.0, "temp_c": 41.0, "power_w": null,
                          "mem_used_mb": 512.0, "mem_total_mb": 11264.0}));
        assert!(parse_gpu("x, 1").is_err());
    }

    #[test]
    fn token_totals() {
        let p = std::env::temp_dir().join(format!("agent-facts-tok-{}.db", std::process::id()));
        let _ = std::fs::remove_file(&p);
        let c = rusqlite::Connection::open(&p).unwrap();
        let now = crate::util::now();
        let hour = strftime("%Y-%m-%dT%H:00", now);
        let old = strftime("%Y-%m-%dT%H:00", now - 3.0 * 86400.0);
        c.execute_batch(&format!(
            "create table tokens (hour text, model text, requests int, tokens_in int, tokens_out int, eval_ns int);
             create table meta (key text primary key, value text);
             insert into tokens values ('{hour}', 'qwen2.5:7b', 2, 150, 60, 3000000000);
             insert into tokens values ('{hour}', 'llama3.1:8b', 1, 10, 30, 1000000000);
             insert into tokens values ('{old}', 'old', 1, 1, 1, 1);
             insert into meta values ('last_request', '2026-12-15T22:00:00');")).unwrap();
        drop(c);
        let t = ollama_tokens(p.to_str().unwrap(), Some(now)).unwrap();
        assert_eq!(t["today"], json!({"requests": 3, "in": 160, "out": 90, "tokens_per_s": 22.5}));
        let names: Vec<_> = t["models_today"].as_array().unwrap().iter().map(|m| m["model"].clone()).collect();
        assert_eq!(names, [json!("qwen2.5:7b"), json!("llama3.1:8b")]);
        assert_eq!(t["models_today"][0]["tokens_per_s"], 20.0);
        assert_eq!(t["hours"].as_array().unwrap().len(), 1);
        assert_eq!(t["last_request"], "2026-12-15T22:00:00");
        std::fs::remove_file(&p).unwrap();
        assert!(ollama_tokens(p.to_str().unwrap(), None).unwrap().get("error").is_some());
    }
}
