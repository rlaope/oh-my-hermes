//! The app's own SSH key: ed25519, made on first run, kept as `chat_key` (OpenSSH format, sealed by keybox.rs, 0600)
//! with `chat_key.pub` beside it in the app's data folder. The app never uses or stores a password.
//!
//! Earlier test builds kept theirs readable, as `id_ed25519` and `chat_ed25519`: such a key may have been copied, so it
//! is deleted, never used.

use std::path::Path;

use russh::keys::ssh_key::private::{Ed25519Keypair, KeypairData};
use russh::keys::ssh_key::LineEnding;
use russh::keys::PrivateKey;

use crate::error::LinkError;
use crate::files;
use crate::keybox::{Keybox, LOCKED};

pub const KEY_FILE: &str = "chat_key";
const OLD_KEY_FILES: [&str; 2] = ["id_ed25519", "chat_ed25519"];
pub const KEY_COMMENT: &str = "omh-mobile";

/// The app's key: read it, or make it the first time. One that was made and cannot be opened any more is `KeyLost`,
/// never quietly another key.
pub fn open_key(dir: &Path, keybox: &dyn Keybox) -> Result<PrivateKey, LinkError> {
    for old in OLD_KEY_FILES {
        remove_key(dir, old)?;
    }
    let path = dir.join(KEY_FILE);
    match std::fs::read_to_string(&path) {
        Ok(sealed) => {
            #[cfg(unix)]
            {
                use std::os::unix::fs::PermissionsExt;
                let mode = std::fs::metadata(&path).map_err(LinkError::storage)?.permissions().mode() & 0o777;
                if mode != 0o600 {
                    std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o600)).map_err(LinkError::storage)?;
                }
            }
            PrivateKey::from_openssh(keybox.open(&sealed)?).map_err(|_| LinkError::KeyLost)
        }
        Err(e) if e.kind() == std::io::ErrorKind::InvalidData => Err(LinkError::KeyLost),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound && dir.join(format!("{KEY_FILE}.pub")).exists() => Err(LinkError::KeyLost),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => generate(dir, keybox),
        Err(e) => Err(LinkError::storage(e)),
    }
}

/// `open_key` with a file that is not sealed.
#[cfg(not(target_os = "android"))]
pub fn ensure_key(dir: &Path) -> Result<PrivateKey, LinkError> {
    open_key(dir, &crate::keybox::Unsealed)
}

/// Delete the app's key, for "Forget this computer" and in place of a lost one. The next `open_key` makes another.
pub fn forget_key(dir: &Path) -> Result<(), LinkError> {
    remove_key(dir, KEY_FILE)
}

/// Whether the app lock is on: the key's file says so.
pub fn lock_is_on(dir: &Path) -> bool {
    std::fs::read(dir.join(KEY_FILE)).is_ok_and(|b| b.starts_with(LOCKED.as_bytes()))
}

/// Seal the key again with the app lock on or off. The old file and the key that opens it stay until the new one is in place.
pub fn reseal(dir: &Path, keybox: &dyn Keybox, key: &PrivateKey, lock: bool) -> Result<(), LinkError> {
    let pem = key.to_openssh(LineEnding::LF).map_err(LinkError::storage)?;
    files::write_atomic(&dir.join(KEY_FILE), keybox.seal(&pem, lock)?.as_bytes(), 0o600).map_err(LinkError::storage)?;
    let _ = keybox.settled(lock); // the file is in place; what is left over opens nothing, and the next start tries again
    Ok(())
}

fn remove_key(dir: &Path, name: &str) -> Result<(), LinkError> {
    files::remove(&dir.join(name)).map_err(LinkError::storage)?;
    files::remove(&dir.join(format!("{name}.pub"))).map_err(LinkError::storage)
}

fn generate(dir: &Path, keybox: &dyn Keybox) -> Result<PrivateKey, LinkError> {
    let mut seed = [0u8; 32];
    getrandom::fill(&mut seed).map_err(|e| LinkError::Storage { detail: format!("random seed: {e}") })?;
    let pair = Ed25519Keypair::from_seed(&seed);
    seed.fill(0);
    let key = PrivateKey::new(KeypairData::Ed25519(pair), KEY_COMMENT).map_err(LinkError::storage)?;
    reseal(dir, keybox, &key, false)?;
    let line = public_line(&key)?;
    files::write_atomic(&dir.join(format!("{KEY_FILE}.pub")), format!("{line}\n").as_bytes(), 0o644).map_err(LinkError::storage)?;
    Ok(key)
}

/// The line for the computer's `~/.ssh/authorized_keys`.
pub fn public_line(key: &PrivateKey) -> Result<String, LinkError> {
    key.public_key().to_openssh().map_err(LinkError::storage)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::files::testdir::TestDir;

    #[test]
    fn made_once_then_read_back() {
        let d = TestDir::new("keys");
        let a = ensure_key(&d.0).unwrap();
        let b = ensure_key(&d.0).unwrap();
        assert_eq!(a.public_key().key_data(), b.public_key().key_data());
        let line = public_line(&a).unwrap();
        assert!(line.starts_with("ssh-ed25519 ") && line.ends_with(" omh-mobile"), "{line}");
        assert_eq!(std::fs::read_to_string(d.0.join("chat_key.pub")).unwrap().trim_end(), line);
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            assert_eq!(std::fs::metadata(d.0.join(KEY_FILE)).unwrap().permissions().mode() & 0o777, 0o600);
        }
    }

    #[test]
    fn a_key_an_earlier_app_kept_readable_is_deleted_and_never_used() {
        let d = TestDir::new("keys-old");
        let mut new = ensure_key(&d.0).unwrap();
        for old_file in OLD_KEY_FILES {
            let old = new;
            for end in ["", ".pub"] {
                std::fs::rename(d.0.join(format!("{KEY_FILE}{end}")), d.0.join(format!("{old_file}{end}"))).unwrap();
            }
            new = ensure_key(&d.0).unwrap();
            assert_ne!(old.public_key().key_data(), new.public_key().key_data());
            assert!(!d.0.join(old_file).exists() && !d.0.join(format!("{old_file}.pub")).exists());
        }
        // forgetting twice is forgetting once, and the next key is another one
        forget_key(&d.0).unwrap();
        forget_key(&d.0).unwrap();
        assert!(!d.0.join(KEY_FILE).exists());
        assert_ne!(new.public_key().key_data(), ensure_key(&d.0).unwrap().public_key().key_data());
    }

    /// Reverses the text; `Err` stands for what Android's Keystore answers.
    struct Reversed(Option<fn() -> LinkError>);
    impl Keybox for Reversed {
        fn seal(&self, text: &str, _lock: bool) -> Result<String, LinkError> {
            Ok(text.chars().rev().collect())
        }
        fn open(&self, sealed: &str) -> Result<String, LinkError> {
            self.0.map_or_else(|| self.seal(sealed, false), |e| Err(e()))
        }
        fn settled(&self, _lock: bool) -> Result<(), LinkError> {
            Ok(())
        }
        fn confirm(&self, _title: &str) -> Result<(), LinkError> {
            Ok(())
        }
        fn away_too_long(&self) -> Result<bool, LinkError> {
            Ok(false)
        }
    }

    #[test]
    fn the_file_is_sealed_and_a_key_that_does_not_open_is_never_replaced() {
        let d = TestDir::new("keys-sealed");
        let kind = |k: Result<PrivateKey, LinkError>| k.err().map(|e| e.kind());
        let made = open_key(&d.0, &Reversed(None)).unwrap();
        let file = std::fs::read(d.0.join(KEY_FILE)).unwrap();
        assert!(!String::from_utf8_lossy(&file).contains("PRIVATE KEY"));
        assert_eq!(kind(open_key(&d.0, &Reversed(Some(|| LinkError::KeyLost)))), Some("key_lost"));
        assert_eq!(kind(open_key(&d.0, &Reversed(Some(|| LinkError::storage("busy"))))), Some("storage"));
        assert_eq!(std::fs::read(d.0.join(KEY_FILE)).unwrap(), file, "a failed try changes nothing");
        assert_eq!(open_key(&d.0, &Reversed(None)).unwrap().public_key().key_data(), made.public_key().key_data());
        // damaged, not text, and gone while its public half is still there
        for bytes in [&b"other"[..], &[0xff, 0xfe]] {
            std::fs::write(d.0.join(KEY_FILE), bytes).unwrap();
            assert_eq!(kind(open_key(&d.0, &Reversed(None))), Some("key_lost"));
        }
        std::fs::remove_file(d.0.join(KEY_FILE)).unwrap();
        assert_eq!(kind(open_key(&d.0, &Reversed(None))), Some("key_lost"));
    }

    #[test]
    fn two_installs_get_two_keys() {
        let (d1, d2) = (TestDir::new("keys-a"), TestDir::new("keys-b"));
        assert_ne!(ensure_key(&d1.0).unwrap().public_key().key_data(), ensure_key(&d2.0).unwrap().public_key().key_data());
    }

    #[cfg(unix)]
    #[test]
    fn loose_mode_is_tightened_on_read() {
        use std::os::unix::fs::PermissionsExt;
        let d = TestDir::new("keys-mode");
        ensure_key(&d.0).unwrap();
        std::fs::set_permissions(d.0.join(KEY_FILE), std::fs::Permissions::from_mode(0o644)).unwrap();
        ensure_key(&d.0).unwrap();
        assert_eq!(std::fs::metadata(d.0.join(KEY_FILE)).unwrap().permissions().mode() & 0o777, 0o600);
    }
}
