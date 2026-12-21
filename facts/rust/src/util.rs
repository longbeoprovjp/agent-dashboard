#![allow(deprecated)] // libc::time_t on musl: 64-bit on x86_64 either way
//! Small helpers shared by the sections: running outside commands with a timeout, Python-like text and number
//! handling (so the JSON matches facts.py's), local time, and "report, don't crash".

use serde_json::{Map, Value, json};
use std::ffi::{CStr, CString};
use std::io::Read;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::thread;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

pub type Obj = Map<String, Value>;
pub type Res<T> = Result<T, String>;

/// An outside command's exit code, stdout and stderr (as text). Err when it can't start or runs past `timeout`
/// seconds (then it is killed), like facts.py's run() raising FileNotFoundError / TimeoutExpired.
pub fn run(cmd: &[&str], timeout: u64) -> Res<(i32, String, String)> {
    let (code, out, err) = run_bytes(cmd, timeout)?;
    Ok((code, String::from_utf8_lossy(&out).into_owned(), String::from_utf8_lossy(&err).into_owned()))
}

pub fn run_bytes(cmd: &[&str], timeout: u64) -> Res<(i32, Vec<u8>, Vec<u8>)> {
    let mut child = Command::new(cmd[0])
        .args(&cmd[1..])
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|e| format!("{}: {}", os_error_type(&e), py_os_error(&e, Some(cmd[0]))))?;
    let mut so = child.stdout.take().expect("piped stdout");
    let mut se = child.stderr.take().expect("piped stderr");
    let t_out = thread::spawn(move || {
        let mut b = Vec::new();
        let _ = so.read_to_end(&mut b);
        b
    });
    let t_err = thread::spawn(move || {
        let mut b = Vec::new();
        let _ = se.read_to_end(&mut b);
        b
    });
    let deadline = Instant::now() + Duration::from_secs(timeout);
    let status = loop {
        match child.try_wait() {
            Ok(Some(s)) => break s,
            Ok(None) if Instant::now() >= deadline => {
                let _ = child.kill();
                let _ = child.wait();
                return Err(format!("TimeoutExpired: Command {:?} timed out after {timeout} seconds", cmd));
            }
            Ok(None) => thread::sleep(Duration::from_millis(10)),
            Err(e) => return Err(format!("OSError: {e}")),
        }
    };
    let out = t_out.join().unwrap_or_default();
    let err = t_err.join().unwrap_or_default();
    // Killed by a signal: Python reports -signal as the return code.
    let code = status.code().unwrap_or_else(|| {
        use std::os::unix::process::ExitStatusExt;
        -status.signal().unwrap_or(0)
    });
    Ok((code, out, err))
}

/// Python's exception class name for an OSError, for "Type: message" errors.
pub fn os_error_type(e: &std::io::Error) -> &'static str {
    match e.raw_os_error() {
        Some(libc::ENOENT) => "FileNotFoundError",
        Some(libc::EACCES) | Some(libc::EPERM) => "PermissionError",
        Some(libc::ENOTDIR) => "NotADirectoryError",
        Some(libc::EISDIR) => "IsADirectoryError",
        Some(libc::ETIMEDOUT) => "TimeoutError",
        Some(libc::ECONNREFUSED) => "ConnectionRefusedError",
        _ => "OSError",
    }
}

/// The C library's text for an error number ("No such file or directory"), Python's e.strerror.
pub fn strerror(e: &std::io::Error) -> String {
    match e.raw_os_error() {
        Some(n) => unsafe { CStr::from_ptr(libc::strerror(n)) }.to_string_lossy().into_owned(),
        None => e.to_string(),
    }
}

/// str(OSError) as Python writes it: "[Errno 2] No such file or directory: '/path'".
pub fn py_os_error(e: &std::io::Error, path: Option<&str>) -> String {
    match (e.raw_os_error(), path) {
        (Some(n), Some(p)) => format!("[Errno {n}] {}: '{p}'", strerror(e)),
        (Some(n), None) => format!("[Errno {n}] {}", strerror(e)),
        _ => e.to_string(),
    }
}

/// Run one section; an error (or a bug that panics) becomes {"error": "..."} and the other sections still count.
pub fn section<F: FnOnce() -> Res<Value> + std::panic::UnwindSafe>(f: F) -> Value {
    match std::panic::catch_unwind(f) {
        Ok(Ok(v)) => v,
        Ok(Err(e)) => json!({ "error": e }),
        Err(p) => {
            let msg = p
                .downcast_ref::<&str>()
                .map(|s| s.to_string())
                .or_else(|| p.downcast_ref::<String>().cloned())
                .unwrap_or_else(|| "unknown".into());
            json!({ "error": format!("panic: {msg}") })
        }
    }
}

/// Python's round(x, n): to n decimals, ties to even (close enough to Python's exact decimal rounding).
pub fn round(x: f64, n: i32) -> f64 {
    let m = 10f64.powi(n);
    let r = (x * m).round_ties_even() / m;
    if r == 0.0 { 0.0 } else { r } // no "-0.0"
}

/// Python's round(x) with no digits: an int.
pub fn round_int(x: f64) -> i64 {
    x.round_ties_even() as i64
}

pub fn num(x: f64) -> Value {
    serde_json::Number::from_f64(x).map(Value::Number).unwrap_or(Value::Null)
}

/// s[:n] in characters.
pub fn head(s: &str, n: usize) -> String {
    s.chars().take(n).collect()
}

/// s[-n:] in characters.
pub fn tail(s: &str, n: usize) -> String {
    let count = s.chars().count();
    s.chars().skip(count.saturating_sub(n)).collect()
}

/// Python's str.strip() (Unicode whitespace).
pub fn strip(s: &str) -> &str {
    s.trim()
}

/// Python's str.splitlines(): every line boundary Python knows, \r\n counted once.
pub fn splitlines(s: &str) -> Vec<&str> {
    let mut out = Vec::new();
    let mut start = 0;
    let mut it = s.char_indices().peekable();
    while let Some((i, c)) = it.next() {
        let brk = matches!(
            c,
            '\n' | '\r' | '\x0b' | '\x0c' | '\x1c' | '\x1d' | '\x1e' | '\u{85}' | '\u{2028}' | '\u{2029}'
        );
        if brk {
            out.push(&s[start..i]);
            let mut end = i + c.len_utf8();
            if c == '\r' {
                if let Some(&(j, '\n')) = it.peek() {
                    it.next();
                    end = j + 1;
                }
            }
            start = end;
        }
    }
    if start < s.len() {
        out.push(&s[start..]);
    }
    out
}

/// Python truthiness of a JSON value.
pub fn truthy(v: Option<&Value>) -> bool {
    match v {
        None | Some(Value::Null) => false,
        Some(Value::Bool(b)) => *b,
        Some(Value::Number(n)) => n.as_f64().map(|x| x != 0.0).unwrap_or(true),
        Some(Value::String(s)) => !s.is_empty(),
        Some(Value::Array(a)) => !a.is_empty(),
        Some(Value::Object(o)) => !o.is_empty(),
    }
}

/// `(d.get(key) or {})`: an object, or an empty one when missing, null or empty.
pub fn obj_or_empty<'a>(d: &'a Value, key: &str) -> &'a Value {
    static EMPTY: std::sync::OnceLock<Value> = std::sync::OnceLock::new();
    match d.get(key) {
        Some(v) if truthy(Some(v)) => v,
        _ => EMPTY.get_or_init(|| Value::Object(Map::new())),
    }
}

/// `d.get(key)` as a JSON value (null when missing).
pub fn get(d: &Value, key: &str) -> Value {
    d.get(key).cloned().unwrap_or(Value::Null)
}

/// os.path.expanduser for "~" and "~/...".
pub fn expanduser(p: &str) -> String {
    if p == "~" || p.starts_with("~/") {
        if let Ok(home) = std::env::var("HOME") {
            return format!("{home}{}", &p[1..]);
        }
    }
    p.to_string()
}

/// str(Path(p)): no trailing slash, no doubled slashes, no "/./".
pub fn norm_path(p: &str) -> String {
    let abs = p.starts_with('/');
    let parts: Vec<&str> = p.split('/').filter(|x| !x.is_empty() && *x != ".").collect();
    let joined = parts.join("/");
    match (abs, joined.is_empty()) {
        (true, _) => format!("/{joined}"),
        (false, true) => ".".into(),
        (false, false) => joined,
    }
}

pub fn home() -> PathBuf {
    PathBuf::from(std::env::var("HOME").unwrap_or_else(|_| "/".into()))
}

pub fn now() -> f64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs_f64()).unwrap_or(0.0)
}

pub fn mtime(p: &Path) -> std::io::Result<f64> {
    let m = std::fs::metadata(p)?.modified()?;
    Ok(m.duration_since(UNIX_EPOCH).map(|d| d.as_secs_f64()).unwrap_or(0.0))
}

unsafe extern "C" {
    fn tzset();
}

/// time.strftime(fmt, time.localtime(t)), local time zone.
pub fn strftime(fmt: &str, t: f64) -> String {
    unsafe {
        let secs = t.floor() as libc::time_t;
        let mut tm: libc::tm = std::mem::zeroed();
        tzset();
        libc::localtime_r(&secs, &mut tm);
        let cfmt = CString::new(fmt).unwrap_or_default();
        let mut buf = [0u8; 128];
        let n = libc::strftime(buf.as_mut_ptr() as *mut libc::c_char, buf.len(), cfmt.as_ptr(), &tm);
        String::from_utf8_lossy(&buf[..n]).into_owned()
    }
}

/// time.mktime(time.localtime(t)): t without its fraction, through the local calendar and back.
pub fn mktime_local(t: f64) -> f64 {
    unsafe {
        let secs = t.floor() as libc::time_t;
        let mut tm: libc::tm = std::mem::zeroed();
        libc::localtime_r(&secs, &mut tm);
        libc::mktime(&mut tm) as f64
    }
}

/// Counter.most_common(n): highest counts first, ties in first-seen order.
pub fn most_common(counts: &[(String, i64)], n: usize) -> Vec<(String, i64)> {
    let mut v = counts.to_vec();
    v.sort_by(|a, b| b.1.cmp(&a.1)); // stable: keeps first-seen order among ties
    v.truncate(n);
    v
}

/// Count into a first-seen-ordered list.
pub fn count(counts: &mut Vec<(String, i64)>, key: &str) {
    match counts.iter_mut().find(|(k, _)| k == key) {
        Some((_, n)) => *n += 1,
        None => counts.push((key.to_string(), 1)),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn splitlines_like_python() {
        assert_eq!(splitlines("a\nb\r\nc\rd"), vec!["a", "b", "c", "d"]);
        assert_eq!(splitlines("a\n"), vec!["a"]);
        assert_eq!(splitlines(""), Vec::<&str>::new());
        assert_eq!(splitlines("a\n\nb"), vec!["a", "", "b"]);
    }

    #[test]
    fn head_tail_in_chars() {
        assert_eq!(head("héllo", 2), "hé");
        assert_eq!(tail("héllo", 4), "éllo");
        assert_eq!(tail("ab", 5), "ab");
    }

    #[test]
    fn rounding() {
        assert_eq!(round(2.25, 1), 2.2);
        assert_eq!(round(1.26, 1), 1.3);
        assert_eq!(round_int(2.5), 2);
        assert_eq!(round(-0.01, 1), 0.0);
    }

    #[test]
    fn paths() {
        assert_eq!(norm_path("/a//b/./c/"), "/a/b/c");
        assert_eq!(norm_path("/"), "/");
    }

    #[test]
    fn most_common_keeps_first_seen_order_on_ties() {
        let mut c = Vec::new();
        for k in ["b", "a", "b", "c", "a"] {
            count(&mut c, k);
        }
        assert_eq!(most_common(&c, 2), vec![("b".into(), 2), ("a".into(), 2)]);
    }

    #[test]
    fn run_reports_missing_and_timeout() {
        assert!(run(&["/nonexistent-cmd"], 5).unwrap_err().starts_with("FileNotFoundError"));
        assert!(run(&["sleep", "5"], 1).unwrap_err().starts_with("TimeoutExpired"));
        assert_eq!(run(&["sh", "-c", "echo hi; exit 3"], 5).unwrap(), (3, "hi\n".into(), "".into()));
    }
}
