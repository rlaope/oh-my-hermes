//! Trust on first use. The first connection shows the computer's host key fingerprint and the person pins it; every
//! later connection must present that same key, or the app refuses to connect and says so. A pin is never replaced
//! without the person pinning the new key on the setup screen.

use russh::keys::PublicKey;
use serde::Serialize;

use crate::config::{fingerprint, AppConfig};

#[derive(Serialize, Clone, Copy, Debug, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum HostKeyState {
    /// Nothing pinned for this host and port yet.
    New,
    /// The key matches the pin.
    Pinned,
    /// A pin exists and the computer shows another key.
    Mismatch,
}

#[derive(Serialize, Clone, Debug, PartialEq, Eq)]
pub struct Probe {
    pub fingerprint: String,
    pub state: HostKeyState,
    pub pinned_fingerprint: Option<String>,
}

pub fn judge(cfg: &AppConfig, seen: &PublicKey) -> Probe {
    let fp = fingerprint(seen);
    let Some(pin) = cfg.pin() else {
        return Probe { fingerprint: fp, state: HostKeyState::New, pinned_fingerprint: None };
    };
    let state = match pin.public_key() {
        Ok(k) if k.key_data() == seen.key_data() => HostKeyState::Pinned,
        _ => HostKeyState::Mismatch,
    };
    Probe { fingerprint: fp, state, pinned_fingerprint: Some(pin.fingerprint.clone()) }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::config::{Link, PinnedHostKey};
    use crate::files::testdir::TestDir;
    use crate::keys::ensure_key;

    fn cfg_with_pin(host: &str, key: Option<&PublicKey>) -> AppConfig {
        let link = Link { label: "l".into(), host: host.into(), port: 22, user: "u".into() };
        let cfg = AppConfig { link: Some(link), ..AppConfig::default() };
        match key {
            Some(k) => cfg.with_pin(PinnedHostKey::new(host, 22, k).unwrap()),
            None => cfg,
        }
    }

    #[test]
    fn new_pinned_mismatch() {
        let (a, b) = (TestDir::new("hk-a"), TestDir::new("hk-b"));
        let ka = ensure_key(&a.0).unwrap().public_key().clone();
        let kb = ensure_key(&b.0).unwrap().public_key().clone();

        let p = judge(&cfg_with_pin("h", None), &ka);
        assert_eq!((p.state, p.pinned_fingerprint.as_deref()), (HostKeyState::New, None));
        assert!(p.fingerprint.starts_with("SHA256:"));

        let pinned = cfg_with_pin("h", Some(&ka));
        assert_eq!(judge(&pinned, &ka).state, HostKeyState::Pinned);

        let p = judge(&pinned, &kb);
        assert_eq!(p.state, HostKeyState::Mismatch);
        assert_eq!(p.pinned_fingerprint.unwrap(), fingerprint(&ka));
        assert_eq!(p.fingerprint, fingerprint(&kb));
    }

    #[test]
    fn a_pin_for_another_host_does_not_apply_and_coming_back_checks_it() {
        let (a, b) = (TestDir::new("hk-other-a"), TestDir::new("hk-other-b"));
        let k = ensure_key(&a.0).unwrap().public_key().clone();
        let other = ensure_key(&b.0).unwrap().public_key().clone();
        let cfg = cfg_with_pin("h", Some(&k));
        let link = |host: &str| Link { label: "l".into(), host: host.into(), port: 22, user: "u".into() };
        let away = cfg.with_link(link("elsewhere")).unwrap();
        assert_eq!(judge(&away, &other).state, HostKeyState::New);
        // back on "h", another key is a mismatch against the kept pin, not a fresh first use
        let back = away.with_link(link("h")).unwrap();
        let p = judge(&back, &other);
        assert_eq!((p.state, p.pinned_fingerprint), (HostKeyState::Mismatch, Some(fingerprint(&k))));
        assert_eq!(judge(&back, &k).state, HostKeyState::Pinned);
    }

    #[test]
    fn a_comment_change_is_still_the_same_key() {
        let a = TestDir::new("hk-comment");
        let mut k = ensure_key(&a.0).unwrap().public_key().clone();
        let cfg = cfg_with_pin("h", Some(&k));
        k.set_comment("root@studio");
        assert_eq!(judge(&cfg, &k).state, HostKeyState::Pinned);
    }
}
