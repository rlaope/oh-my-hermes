//! The link to the one computer: label, host, port, user, and the host keys pinned on first connection, one per
//! host and port. Kept in `config.json` in the app's data folder (0600).

use std::collections::BTreeMap;
use std::path::Path;

use russh::keys::{HashAlg, PublicKey};
use serde::{Deserialize, Serialize};

use crate::error::LinkError;
use crate::files;

pub const CONFIG_FILE: &str = "config.json";

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq, Eq)]
pub struct Link {
    pub label: String,
    pub host: String,
    #[serde(default = "default_port")]
    pub port: u16,
    pub user: String,
}

fn default_port() -> u16 {
    22
}

/// The computer's host key as first seen, for one host and port. A link to another host or port is another
/// computer, so this pin does not apply to it; pointing the link back at this host and port applies it again.
#[derive(Serialize, Deserialize, Clone, Debug, PartialEq, Eq)]
pub struct PinnedHostKey {
    pub host: String,
    pub port: u16,
    /// OpenSSH public-key line (`ssh-ed25519 AAAA…`)
    pub key: String,
    /// `SHA256:…`
    pub fingerprint: String,
}

impl PinnedHostKey {
    pub fn new(host: &str, port: u16, key: &PublicKey) -> Result<Self, LinkError> {
        Ok(PinnedHostKey {
            host: host.to_string(),
            port,
            key: key.to_openssh().map_err(LinkError::storage)?,
            fingerprint: fingerprint(key),
        })
    }

    pub fn public_key(&self) -> Result<PublicKey, LinkError> {
        PublicKey::from_openssh(&self.key).map_err(|e| LinkError::Storage { detail: format!("pinned host key: {e}") })
    }

    pub fn is_for(&self, link: &Link) -> bool {
        self.host == link.host && self.port == link.port
    }
}

/// The key of a pin in `AppConfig::pins`. The port is the part after the last ':', so an IPv6 host stays unambiguous.
pub fn pin_key(host: &str, port: u16) -> String {
    format!("{host}:{port}")
}

pub fn fingerprint(key: &PublicKey) -> String {
    key.fingerprint(HashAlg::Sha256).to_string()
}

#[derive(Serialize, Deserialize, Clone, Debug, Default, PartialEq, Eq)]
#[serde(from = "StoredConfig")]
pub struct AppConfig {
    pub link: Option<Link>,
    /// Every host key pinned so far, keyed by `pin_key(host, port)`.
    pub pins: BTreeMap<String, PinnedHostKey>,
}

/// `config.json` as read: `pins`, plus the single `pinned` field earlier builds wrote, which joins the map.
#[derive(Deserialize)]
struct StoredConfig {
    link: Option<Link>,
    #[serde(default)]
    pins: BTreeMap<String, PinnedHostKey>,
    #[serde(default)]
    pinned: Option<PinnedHostKey>,
}

impl From<StoredConfig> for AppConfig {
    fn from(s: StoredConfig) -> Self {
        let mut pins = s.pins;
        if let Some(p) = s.pinned {
            pins.entry(pin_key(&p.host, p.port)).or_insert(p);
        }
        AppConfig { link: s.link, pins }
    }
}

impl AppConfig {
    /// The pin that applies to the current link, if any.
    pub fn pin(&self) -> Option<&PinnedHostKey> {
        let link = self.link.as_ref()?;
        self.pins.get(&pin_key(&link.host, link.port)).filter(|p| p.is_for(link))
    }

    /// Set the link. Pins are kept for every host and port, so a link to another computer starts from the
    /// fingerprint check, and a link back to a pinned one is held to its pin again.
    pub fn with_link(&self, link: Link) -> Result<AppConfig, LinkError> {
        let link = validate(link)?;
        Ok(AppConfig { link: Some(link), pins: self.pins.clone() })
    }

    /// Pin `pin` for its host and port, replacing any earlier pin there.
    pub fn with_pin(&self, pin: PinnedHostKey) -> AppConfig {
        let mut pins = self.pins.clone();
        pins.insert(pin_key(&pin.host, pin.port), pin);
        AppConfig { link: self.link.clone(), pins }
    }
}

pub(crate) fn validate(link: Link) -> Result<Link, LinkError> {
    let bad = |detail: &str| Err(LinkError::InvalidLink { detail: detail.to_string() });
    let host = link.host.trim().to_string();
    let user = link.user.trim().to_string();
    let label = link.label.trim().to_string();
    if host.is_empty() {
        return bad("Enter the computer's host name or address.");
    }
    if host.chars().any(|c| c.is_whitespace() || c == '@' || c == '/') {
        return bad("The host is a name or an address only, without a user or a path.");
    }
    if user.is_empty() {
        return bad("Enter the user name on the computer.");
    }
    // '@' is allowed: a macOS account joined to a directory can be named like "me@example.com", and SSH sends the
    // user name as it is.
    if user.chars().any(|c| c.is_whitespace() || c.is_control()) {
        return bad("The user name cannot contain spaces.");
    }
    if link.port == 0 {
        return bad("The port is a number from 1 to 65535.");
    }
    let label = if label.is_empty() { host.clone() } else { label };
    Ok(Link { label, host, port: link.port, user })
}

pub fn load(dir: &Path) -> Result<AppConfig, LinkError> {
    match std::fs::read(dir.join(CONFIG_FILE)) {
        Ok(bytes) => serde_json::from_slice(&bytes).map_err(|e| LinkError::Storage { detail: format!("{CONFIG_FILE}: {e}") }),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(AppConfig::default()),
        Err(e) => Err(LinkError::storage(e)),
    }
}

pub fn save(dir: &Path, cfg: &AppConfig) -> Result<(), LinkError> {
    let bytes = serde_json::to_vec_pretty(cfg).map_err(LinkError::storage)?;
    files::write_atomic(&dir.join(CONFIG_FILE), &bytes, 0o600).map_err(LinkError::storage)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::files::testdir::TestDir;
    use crate::keys;

    fn link(host: &str, port: u16) -> Link {
        Link { label: "studio".into(), host: host.into(), port, user: "me".into() }
    }

    #[test]
    fn missing_file_is_empty_config() {
        let d = TestDir::new("cfg-missing");
        assert_eq!(load(&d.0).unwrap(), AppConfig::default());
    }

    #[test]
    fn round_trip_with_pin() {
        let d = TestDir::new("cfg-rt");
        let key = keys::ensure_key(&d.0).unwrap();
        let cfg = AppConfig::default().with_link(link("studio.local", 22)).unwrap();
        let cfg = cfg.with_pin(PinnedHostKey::new("studio.local", 22, key.public_key()).unwrap());
        save(&d.0, &cfg).unwrap();
        let back = load(&d.0).unwrap();
        assert_eq!(back, cfg);
        assert_eq!(back.pin().unwrap().public_key().unwrap().key_data(), key.public_key().key_data());
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            assert_eq!(std::fs::metadata(d.0.join(CONFIG_FILE)).unwrap().permissions().mode() & 0o777, 0o600);
        }
    }

    #[test]
    fn port_defaults_to_22_in_stored_json() {
        let d = TestDir::new("cfg-port");
        std::fs::write(d.0.join(CONFIG_FILE), br#"{"link":{"label":"a","host":"h","user":"u"},"pins":{}}"#).unwrap();
        assert_eq!(load(&d.0).unwrap().link.unwrap().port, 22);
    }

    #[test]
    fn another_host_or_port_has_no_pin_and_coming_back_restores_it() {
        let d = TestDir::new("cfg-pin");
        let key = keys::ensure_key(&d.0).unwrap();
        let cfg = AppConfig::default().with_link(link("a.local", 22)).unwrap();
        let cfg = cfg.with_pin(PinnedHostKey::new("a.local", 22, key.public_key()).unwrap());
        assert!(cfg.with_link(Link { label: "renamed".into(), ..link("a.local", 22) }).unwrap().pin().is_some());
        let away = cfg.with_link(link("b.local", 22)).unwrap();
        assert!(away.pin().is_none());
        assert!(cfg.with_link(link("a.local", 2222)).unwrap().pin().is_none());
        // edited away and back (and through a save and load): the pin for a.local:22 applies again
        save(&d.0, &away).unwrap();
        let back = load(&d.0).unwrap().with_link(link("a.local", 22)).unwrap();
        assert_eq!(back.pin().unwrap().fingerprint, fingerprint(key.public_key()));
    }

    #[test]
    fn pins_for_two_computers_live_side_by_side() {
        let (da, db) = (TestDir::new("cfg-two-a"), TestDir::new("cfg-two-b"));
        let (ka, kb) = (keys::ensure_key(&da.0).unwrap(), keys::ensure_key(&db.0).unwrap());
        let cfg = AppConfig::default()
            .with_link(link("a.local", 22))
            .unwrap()
            .with_pin(PinnedHostKey::new("a.local", 22, ka.public_key()).unwrap())
            .with_link(link("b.local", 2222))
            .unwrap()
            .with_pin(PinnedHostKey::new("b.local", 2222, kb.public_key()).unwrap());
        assert_eq!(cfg.pins.len(), 2);
        assert_eq!(cfg.pin().unwrap().fingerprint, fingerprint(kb.public_key()));
        let a = cfg.with_link(link("a.local", 22)).unwrap();
        assert_eq!(a.pin().unwrap().fingerprint, fingerprint(ka.public_key()));
        // pinning again for the same host and port replaces that pin only
        let a2 = a.with_pin(PinnedHostKey::new("a.local", 22, kb.public_key()).unwrap());
        assert_eq!((a2.pins.len(), a2.pin().unwrap().fingerprint.clone()), (2, fingerprint(kb.public_key())));
    }

    #[test]
    fn the_single_pin_of_earlier_builds_joins_the_map() {
        let d = TestDir::new("cfg-migrate");
        let key = keys::ensure_key(&d.0).unwrap();
        let old = PinnedHostKey::new("a.local", 22, key.public_key()).unwrap();
        let json = serde_json::json!({ "link": link("b.local", 22), "pinned": old });
        std::fs::write(d.0.join(CONFIG_FILE), serde_json::to_vec(&json).unwrap()).unwrap();
        let cfg = load(&d.0).unwrap();
        assert!(cfg.pin().is_none(), "the link is on b.local; the a.local pin does not apply to it");
        assert_eq!(cfg.pins.get(&pin_key("a.local", 22)), Some(&old));
        // written back, the file holds the map and no `pinned` field
        save(&d.0, &cfg).unwrap();
        let stored: serde_json::Value = serde_json::from_slice(&std::fs::read(d.0.join(CONFIG_FILE)).unwrap()).unwrap();
        assert!(stored.get("pinned").is_none());
        assert_eq!(stored["pins"]["a.local:22"]["fingerprint"], old.fingerprint.as_str());
        assert_eq!(load(&d.0).unwrap(), cfg);
    }

    #[test]
    fn validation() {
        let base = AppConfig::default();
        assert!(base.with_link(link("", 22)).is_err());
        assert!(base.with_link(link("me@host", 22)).is_err());
        assert!(base.with_link(link("host", 0)).is_err());
        assert!(base.with_link(Link { user: " ".into(), ..link("host", 22) }).is_err());
        assert!(base.with_link(Link { user: "me you".into(), ..link("host", 22) }).is_err());
        let at = base.with_link(Link { user: "me@example.com".into(), ..link("host", 22) }).unwrap();
        assert_eq!(at.link.unwrap().user, "me@example.com");
        let ok = base.with_link(Link { label: "  ".into(), host: " 10.0.0.2 ".into(), port: 22, user: " me ".into() }).unwrap();
        let l = ok.link.unwrap();
        assert_eq!((l.label.as_str(), l.host.as_str(), l.user.as_str()), ("10.0.0.2", "10.0.0.2", "me"));
    }
}
