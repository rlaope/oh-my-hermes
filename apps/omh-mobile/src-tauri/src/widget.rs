//! The widget snapshot: the last good status payload and when the app saved it, in `widget-snapshot.json` in the
//! app's data folder. A home-screen widget cannot hold an SSH connection open, so it reads this file instead.
//! Shape documented in apps/omh-mobile/README.md.

use std::path::Path;
use std::time::SystemTime;

use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::config::Link;
use crate::error::LinkError;
use crate::files;

pub const SNAPSHOT_FILE: &str = "widget-snapshot.json";
pub const SNAPSHOT_SCHEMA: &str = "omh_mobile_widget_snapshot/v1";

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq)]
pub struct SnapshotLink {
    pub label: String,
    pub host: String,
}

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq)]
pub struct Snapshot {
    pub schema_version: String,
    pub saved_at: String,
    pub link: Option<SnapshotLink>,
    /// The payload exactly as `omh mobile status --json` printed it: every field kept, the unknown ones too.
    pub status: Value,
}

/// `status` is the raw payload (check it with `status::read_payload` first).
pub fn save(dir: &Path, link: Option<&Link>, status: Value, now: SystemTime) -> Result<Snapshot, LinkError> {
    let snap = Snapshot {
        schema_version: SNAPSHOT_SCHEMA.to_string(),
        saved_at: files::rfc3339_utc(now),
        link: link.map(|l| SnapshotLink { label: l.label.clone(), host: l.host.clone() }),
        status,
    };
    let bytes = serde_json::to_vec_pretty(&snap).map_err(LinkError::storage)?;
    files::write_atomic(&dir.join(SNAPSHOT_FILE), &bytes, 0o600).map_err(LinkError::storage)?;
    Ok(snap)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::files::testdir::TestDir;
    use crate::status::parse_status;
    use std::time::{Duration, UNIX_EPOCH};

    #[test]
    fn writes_shape_with_nulls_kept() {
        let d = TestDir::new("widget");
        let status = parse_status(r#"{"schema_version":"omh_mobile_status/v1","system":{"battery":null},"runs":{"headline":"OMH ready","later_field":[1,2]}}"#).unwrap().raw;
        let link = Link { label: "studio".into(), host: "studio.local".into(), port: 22, user: "me".into() };
        save(&d.0, Some(&link), status, UNIX_EPOCH + Duration::from_secs(1_796_785_200)).unwrap();
        let v: serde_json::Value = serde_json::from_slice(&std::fs::read(d.0.join(SNAPSHOT_FILE)).unwrap()).unwrap();
        assert_eq!(v["schema_version"], SNAPSHOT_SCHEMA);
        assert_eq!(v["saved_at"], "2026-12-09T03:00:00Z");
        assert_eq!(v["link"]["label"], "studio");
        assert!(v["link"].get("user").is_none(), "the widget file carries no user name");
        assert_eq!(v["status"]["schema_version"], "omh_mobile_status/v1");
        assert!(v["status"]["system"]["battery"].is_null());
        assert_eq!(v["status"]["runs"]["later_field"], serde_json::json!([1, 2]), "fields the app does not read are kept");
        assert!(v["status"].get("host").is_none(), "nothing is added to the payload as printed");
    }
}
