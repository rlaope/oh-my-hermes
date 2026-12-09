//! The app's own SSH key: ed25519, made on first run, kept as `id_ed25519` (OpenSSH format, 0600) with
//! `id_ed25519.pub` beside it in the app's data folder. The app never uses or stores a password.

use std::path::Path;

use russh::keys::ssh_key::private::{Ed25519Keypair, KeypairData};
use russh::keys::ssh_key::LineEnding;
use russh::keys::PrivateKey;

use crate::error::LinkError;
use crate::files;

pub const KEY_FILE: &str = "id_ed25519";
pub const KEY_COMMENT: &str = "omh-mobile";

/// The app's key: read it, or make it the first time.
pub fn ensure_key(dir: &Path) -> Result<PrivateKey, LinkError> {
    let path = dir.join(KEY_FILE);
    match std::fs::read(&path) {
        Ok(pem) => {
            #[cfg(unix)]
            {
                use std::os::unix::fs::PermissionsExt;
                let mode = std::fs::metadata(&path).map_err(LinkError::storage)?.permissions().mode() & 0o777;
                if mode != 0o600 {
                    std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o600)).map_err(LinkError::storage)?;
                }
            }
            PrivateKey::from_openssh(pem).map_err(|e| LinkError::Storage { detail: format!("{KEY_FILE}: {e}") })
        }
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => generate(dir),
        Err(e) => Err(LinkError::storage(e)),
    }
}

fn generate(dir: &Path) -> Result<PrivateKey, LinkError> {
    let mut seed = [0u8; 32];
    getrandom::fill(&mut seed).map_err(|e| LinkError::Storage { detail: format!("random seed: {e}") })?;
    let pair = Ed25519Keypair::from_seed(&seed);
    seed.fill(0);
    let key = PrivateKey::new(KeypairData::Ed25519(pair), KEY_COMMENT).map_err(LinkError::storage)?;
    let pem = key.to_openssh(LineEnding::LF).map_err(LinkError::storage)?;
    files::write_atomic(&dir.join(KEY_FILE), pem.as_bytes(), 0o600).map_err(LinkError::storage)?;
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
        assert_eq!(std::fs::read_to_string(d.0.join("id_ed25519.pub")).unwrap().trim_end(), line);
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            assert_eq!(std::fs::metadata(d.0.join(KEY_FILE)).unwrap().permissions().mode() & 0o777, 0o600);
        }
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
