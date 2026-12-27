//! The connection code omher shows as a QR code (Settings > General > Phone app), read from an `omhmobile://add?…` link.
//! Any page or app can make such a link, so it is read strictly, it only says what to show the person, and
//! `AppState::check_link` holds the computer to the fingerprints in it.
//!
//! `omhmobile://add?v=1&n=<name>&h=<host>&p=<port>&u=<user>&k=<fingerprint>`: `k` is a SHA-256 fingerprint in base64url
//! without padding, up to three times (one per type of host key).

use serde::Serialize;

use crate::config::{validate, Link};
use crate::error::LinkError;

const MAX_BYTES: usize = 1024;
const MAX_NAME: usize = 64;

#[derive(Serialize, Clone, Debug, PartialEq, Eq)]
pub struct Code {
    pub link: Link,
    /// `SHA256:…`, as the setup screen shows them
    pub fingerprints: Vec<String>,
}

pub fn read(text: &str) -> Result<Code, LinkError> {
    let text = text.trim();
    let url = tauri::Url::parse(text).ok().filter(|_| text.len() <= MAX_BYTES).ok_or(LinkError::BadCode)?;
    let plain = url.scheme() == "omhmobile" && url.host_str() == Some("add") && matches!(url.path(), "" | "/")
        && url.port().is_none() && url.username().is_empty() && url.password().is_none() && url.fragment().is_none();
    if !plain {
        return Err(LinkError::BadCode);
    }
    let (mut v, mut n, mut h, mut p, mut u) = (None, None, None, None, None);
    let mut fingerprints = Vec::new();
    for (key, value) in url.query_pairs() {
        let slot = match key.as_ref() {
            "v" => &mut v,
            "n" => &mut n,
            "h" => &mut h,
            "p" => &mut p,
            "u" => &mut u,
            "k" if fingerprints.len() < 3 => {
                fingerprints.push(fingerprint(&value)?);
                continue;
            }
            _ => return Err(LinkError::BadCode),
        };
        if slot.replace(value.into_owned()).is_some() {
            return Err(LinkError::BadCode);
        }
    }
    let (Some(version), Some(label), Some(host), Some(port), Some(user)) = (v, n, h, p, u) else { return Err(LinkError::BadCode) };
    if version != "1" {
        return Err(LinkError::AppOld);
    }
    let port = Some(port).filter(|p| p.bytes().all(|b| b.is_ascii_digit())).and_then(|p| p.parse().ok()).ok_or(LinkError::BadCode)?;
    let host_ok = !host.starts_with('-') && host.len() <= 253 && host.bytes().all(|b| b.is_ascii_alphanumeric() || b".-_:".contains(&b));
    if !host_ok || !shown_as_written(&label) || !shown_as_written(&user) || fingerprints.is_empty() {
        return Err(LinkError::BadCode);
    }
    let link = validate(Link { label, host, port, user }).map_err(|_| LinkError::BadCode)?;
    Ok(Code { link, fingerprints })
}

/// What the person reads is what is meant: no line breaks, and nothing that hides or reorders the letters around it.
fn shown_as_written(s: &str) -> bool {
    s.chars().count() <= MAX_NAME
        && !s.chars().any(|c| c.is_control() || matches!(c, '\u{ad}' | '\u{61c}' | '\u{200b}'..='\u{200f}' | '\u{2028}'..='\u{202e}' | '\u{2060}'..='\u{206f}' | '\u{feff}'))
}

fn fingerprint(value: &str) -> Result<String, LinkError> {
    let ok = value.len() == 43 && value.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_');
    ok.then(|| format!("SHA256:{}", value.replace('-', "+").replace('_', "/"))).ok_or(LinkError::BadCode)
}

#[cfg(test)]
mod tests {
    use super::*;

    const K: &str = "q2V0dGhlbW9ja2ZpbmdlcnByaW50bm90-mVhbDA_abc";

    fn ok() -> String {
        format!("omhmobile://add?v=1&n=Studio%20Mac&h=studio.local&p=22&u=me%40example.com&k={K}")
    }

    #[test]
    fn reads_what_omher_shows() {
        let code = read(&format!(" {}\n", ok())).unwrap();
        assert_eq!(code.link, Link { label: "Studio Mac".into(), host: "studio.local".into(), port: 22, user: "me@example.com".into() });
        assert_eq!(code.fingerprints, ["SHA256:q2V0dGhlbW9ja2ZpbmdlcnByaW50bm90+mVhbDA/abc"]);
        assert_eq!(read(&format!("{}&k={K}&k={K}", ok())).unwrap().fingerprints.len(), 3);
        assert_eq!(read(&ok().replace("studio.local", "fd7a:115c:a1e0::1")).unwrap().link.host, "fd7a:115c:a1e0::1");
    }

    #[test]
    fn takes_nothing_else() {
        let code = ok();
        for (from, to) in [
            ("omhmobile:", "https:"), ("//add", "//other"), ("//add", "//me@add"), ("//add", "//add:1"), ("add?", "add/x?"),
            ("v=1&", ""), ("&h=studio.local", ""), ("&u=me%40example.com", ""), ("&n=Studio%20Mac", ""), ("&p=22", ""),
            ("&p=22", "&p=0"), ("&p=22", "&p=65536"), ("&p=22", "&p=%2B22"), ("&p=22", "&p=22&p=23"), ("&p=22", "&p=22&x=1"),
            ("studio.local", "-oProxyCommand"), ("studio.local", "me@studio"), ("studio.local", "a%20b"), ("studio.local", "st%C3%BCdio"),
            ("Studio%20Mac", "a%0Ab"), ("Studio%20Mac", "a%E2%80%AEb"), ("me%40example.com", "me%E2%80%8B"), ("me%40example.com", "a%20b"),
        ] {
            assert!(code.contains(from), "{from}");
            assert_eq!(read(&code.replacen(from, to, 1)).unwrap_err().kind(), "bad_code", "{from} -> {to}");
        }
        for k in [&K[1..], &format!("{K}a"), &K.replace('-', "%2B"), ""] {
            assert_eq!(read(&code.replace(K, k)).unwrap_err().kind(), "bad_code", "{k}");
        }
        assert!(read(&format!("{code}#x")).is_err() && read(&format!("{code}&k={K}&k={K}&k={K}")).is_err());
        assert!(read(&code.replace("Studio%20Mac", &"a".repeat(65))).is_err() && read(&format!("{code}{}", " ".repeat(2000))).is_ok());
        assert!(read(&code.replace("studio.local", &"a".repeat(1000))).is_err() && read("").is_err());
        assert_eq!(read(&code.replace("v=1", "v=2")).unwrap_err().kind(), "app_old");
    }
}
