//! Reading positions survive a native quit even when WebKit hasn't flushed localStorage.
//! Only hashed lookup keys and scroll geometry cross this boundary (rule 104).
use crate::layout;
use serde::{Deserialize, Serialize};
use std::collections::HashSet;
use std::fs;
use std::io::{ErrorKind, Read};
use std::path::Path;

const FILE: &str = "reading-positions.json";
const MAX_BYTES: u64 = 16 * 1024;
const MAX_ROWS: usize = 100;
const INVALID: &str = "invalid reading positions";
const UNAVAILABLE: &str = "reading positions unavailable";

pub(crate) type Row = (String, f64, Option<String>, Option<f64>);

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Snapshot {
    version: u8,
    rows: Vec<Row>,
}

fn lookup_id(id: &str) -> bool {
    id.len() == 16
        && id
            .bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}

impl Snapshot {
    fn validate(&self) -> Result<(), String> {
        if self.version != 1 || self.rows.len() > MAX_ROWS {
            return Err(INVALID.into());
        }
        let mut seen = HashSet::new();
        for (id, top, anchor, offset) in &self.rows {
            let valid_anchor = match (anchor, offset) {
                (None, None) => true,
                (Some(key), Some(y)) => lookup_id(key) && y.is_finite(),
                _ => false,
            };
            if !lookup_id(id) || !seen.insert(id) || !top.is_finite() || *top < 0.0 || !valid_anchor
            {
                return Err(INVALID.into());
            }
        }
        Ok(())
    }
}

fn load(home: &Path) -> Result<Option<Vec<Row>>, String> {
    let path = layout::config_dir(home).join(FILE);
    layout::ensure_safe_target(home, &path).map_err(|_| UNAVAILABLE)?;
    match fs::symlink_metadata(&path) {
        Err(e) if e.kind() == ErrorKind::NotFound => return Ok(None),
        Err(_) => return Err(UNAVAILABLE.into()),
        Ok(_) => {}
    }
    let file = layout::open_regular_no_follow(&path).map_err(|_| UNAVAILABLE)?;
    let meta = file.metadata().map_err(|_| UNAVAILABLE)?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        if meta.uid() != unsafe { libc::geteuid() } || meta.mode() & 0o077 != 0 || meta.nlink() != 1
        {
            return Err(UNAVAILABLE.into());
        }
    }
    if meta.len() > MAX_BYTES {
        return Err(INVALID.into());
    }
    let mut bytes = Vec::new();
    file.take(MAX_BYTES + 1)
        .read_to_end(&mut bytes)
        .map_err(|_| UNAVAILABLE)?;
    if bytes.len() as u64 > MAX_BYTES {
        return Err(INVALID.into());
    }
    let snapshot: Snapshot = serde_json::from_slice(&bytes).map_err(|_| INVALID)?;
    snapshot.validate()?;
    Ok(Some(snapshot.rows))
}

fn save(home: &Path, rows: Vec<Row>) -> Result<(), String> {
    let snapshot = Snapshot { version: 1, rows };
    snapshot.validate()?;
    let body = serde_json::to_vec(&snapshot).map_err(|_| INVALID)?;
    if body.len() as u64 > MAX_BYTES {
        return Err(INVALID.into());
    }
    let path = layout::config_dir(home).join(FILE);
    layout::atomic_write_owner_only(home, &path, &body).map_err(|_| UNAVAILABLE.into())
}

/// Null means no native snapshot yet. An empty array authoritatively clears every bookmark.
#[tauri::command]
pub fn reading_positions_load() -> Result<Option<Vec<Row>>, String> {
    load(&crate::user_home()?)
}

/// The page coalesces writes. Complete this bounded write and rename before acknowledging
/// the command, so a native quit cannot overtake a queued background write.
#[tauri::command]
pub fn reading_positions_save(rows: Vec<Row>) -> Result<(), String> {
    save(&crate::user_home()?, rows)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::path::PathBuf;

    const ID: &str = "ab0123456789cdef";
    const ANCHOR: &str = "1122334455667788";

    fn home(tag: &str) -> PathBuf {
        let suffix = getrandom::u64().unwrap();
        let home = std::env::temp_dir().join(format!("omher-reading-{tag}-{suffix}"));
        fs::create_dir(&home).unwrap();
        home
    }

    #[test]
    fn round_trip_distinguishes_absence_from_an_explicit_clear() {
        let home = home("roundtrip");
        assert_eq!(load(&home).unwrap(), None);
        let rows = vec![
            (ID.into(), 10.5, Some(ANCHOR.into()), Some(-3.25)),
            (ANCHOR.into(), 0.0, None, None),
        ];
        save(&home, rows.clone()).unwrap();
        assert_eq!(load(&home).unwrap(), Some(rows));
        let dir = layout::config_dir(&home);
        let path = dir.join(FILE);
        #[cfg(unix)]
        {
            use std::os::unix::fs::MetadataExt;
            assert_eq!(fs::metadata(&path).unwrap().mode() & 0o777, 0o600);
        }
        save(&home, vec![]).unwrap();
        assert_eq!(load(&home).unwrap(), Some(vec![]));
        assert_eq!(
            fs::read_to_string(&path).unwrap(),
            r#"{"version":1,"rows":[]}"#
        );
        assert_eq!(fs::read_dir(dir).unwrap().count(), 1);
        fs::remove_dir_all(home).unwrap();
    }

    #[test]
    fn invalid_rows_never_replace_the_last_good_snapshot() {
        let home = home("input");
        let valid = (ID.to_owned(), 0.0, None, None);
        let mut rows: Vec<Row> = (0..MAX_ROWS)
            .map(|n| {
                (
                    format!("{n:016x}"),
                    f64::MAX,
                    Some(ANCHOR.into()),
                    Some(-1.5),
                )
            })
            .collect();
        save(&home, rows.clone()).unwrap();
        assert_eq!(load(&home).unwrap().unwrap().len(), MAX_ROWS);
        rows.push(valid.clone());
        assert!(save(&home, rows).is_err());
        assert!(save(&home, vec![valid.clone(), valid]).is_err());
        for bad in [
            ("raw chat name".into(), 0.0, None, None),
            (ID.to_uppercase(), 0.0, None, None),
            (ID.into(), -0.1, None, None),
            (ID.into(), f64::NAN, None, None),
            (ID.into(), f64::INFINITY, None, None),
            (ID.into(), 1.0, Some("../source".into()), Some(0.0)),
            (ID.into(), 1.0, Some(ANCHOR.into()), None),
            (ID.into(), 1.0, None, Some(5.0)),
            (ID.into(), 1.0, Some(ANCHOR.into()), Some(f64::NEG_INFINITY)),
        ] {
            assert!(save(&home, vec![bad]).is_err());
        }
        assert_eq!(load(&home).unwrap().unwrap().len(), MAX_ROWS);
        fs::remove_dir_all(home).unwrap();
    }

    #[test]
    fn corrupt_foreign_or_oversized_files_are_not_bookmarks() {
        let home = home("file");
        save(&home, vec![]).unwrap();
        let path = layout::config_dir(&home).join(FILE);
        for bad in [
            "{",
            r#"{"version":2,"rows":[]}"#,
            r#"{"version":1,"rows":[],"message":"text"}"#,
            r#"{"version":1,"rows":[["not a hash",0,null,null]]}"#,
            r#"{"version":1,"rows":[["ab0123456789cdef",0,null,1]]}"#,
        ] {
            fs::write(&path, bad).unwrap();
            assert!(load(&home).is_err());
        }
        let mut padded = String::from(r#"{"version":1,"rows":[]}"#);
        padded.push_str(&" ".repeat(MAX_BYTES as usize));
        fs::write(&path, padded).unwrap();
        assert!(load(&home).is_err());
        fs::remove_file(&path).unwrap();
        fs::create_dir(&path).unwrap();
        assert!(load(&home).is_err());
        assert!(save(&home, vec![]).is_err());
        fs::remove_dir_all(home).unwrap();
    }

    #[cfg(unix)]
    #[test]
    fn refuses_public_files_and_links_in_the_file_or_config_directory() {
        use std::os::unix::fs::{symlink, PermissionsExt};
        let home = home("links");
        save(&home, vec![]).unwrap();
        let dir = layout::config_dir(&home);
        let path = dir.join(FILE);
        fs::set_permissions(&path, fs::Permissions::from_mode(0o644)).unwrap();
        assert!(load(&home).is_err());
        fs::set_permissions(&path, fs::Permissions::from_mode(0o600)).unwrap();
        let other = home.join(FILE);
        fs::hard_link(&path, &other).unwrap();
        assert!(load(&home).is_err());
        fs::remove_file(&path).unwrap();
        symlink(&other, &path).unwrap();
        assert!(load(&home).is_err());
        assert!(save(&home, vec![(ID.into(), 10.0, None, None)]).is_err());
        fs::remove_file(&path).unwrap();
        fs::remove_dir(&dir).unwrap();
        symlink(&home, &dir).unwrap();
        assert!(load(&home).is_err());
        assert!(save(&home, vec![(ID.into(), 10.0, None, None)]).is_err());
        assert_eq!(
            fs::read_to_string(other).unwrap(),
            r#"{"version":1,"rows":[]}"#
        );
        fs::remove_dir_all(home).unwrap();
    }
}
