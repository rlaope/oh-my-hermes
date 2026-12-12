//! `omh_mobile_status/v1`, as `omh mobile status --json` prints it (docs/OMH-MOBILE.md). Every field the computer
//! cannot observe is `null`; here every such field is an `Option`, so a `null` stays `null` on its way to the page
//! (which draws "—") and is never turned into `0` or `false`. A missing field reads as `null` too.

use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::error::LinkError;

pub const SCHEMA: &str = "omh_mobile_status/v1";

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq)]
pub struct MobileStatus {
    pub schema_version: String,
    #[serde(default)]
    pub generated_at: Option<String>,
    #[serde(default)]
    pub host: Option<Host>,
    #[serde(default)]
    pub system: Option<System>,
    #[serde(default)]
    pub omh: Option<Omh>,
    #[serde(default)]
    pub runs: Option<Runs>,
    #[serde(default)]
    pub session: Option<Session>,
}

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq, Default)]
#[serde(default)]
pub struct Host {
    pub name: Option<String>,
    pub os: Option<String>,
    pub os_version: Option<String>,
    pub arch: Option<String>,
    pub uptime_seconds: Option<u64>,
}

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq, Default)]
#[serde(default)]
pub struct System {
    pub cpu: Option<Cpu>,
    pub memory: Option<Bytes>,
    pub disk: Option<Disk>,
    pub battery: Option<Battery>,
}

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq, Default)]
#[serde(default)]
pub struct Cpu {
    pub cores: Option<u32>,
    pub load_1m: Option<f64>,
    pub load_5m: Option<f64>,
    pub load_15m: Option<f64>,
}

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq, Default)]
#[serde(default)]
pub struct Bytes {
    pub total_bytes: Option<u64>,
    pub used_bytes: Option<u64>,
}

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq, Default)]
#[serde(default)]
pub struct Disk {
    pub path: Option<String>,
    pub total_bytes: Option<u64>,
    pub used_bytes: Option<u64>,
}

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq, Default)]
#[serde(default)]
pub struct Battery {
    pub percent: Option<f64>,
    pub charging: Option<bool>,
    pub source: Option<String>,
}

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq, Default)]
#[serde(default)]
pub struct Omh {
    pub version: Option<String>,
    pub plugin: Option<String>,
    pub active: Option<bool>,
    pub live: Option<bool>,
    pub open_call_count: Option<u32>,
    pub todo: Option<Todo>,
    pub hud_line: Option<String>,
    pub hud_schema: Option<String>,
    pub evidence_boundary: Option<String>,
}

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq, Default)]
#[serde(default)]
pub struct Todo {
    pub title: Option<String>,
    pub done: Option<u32>,
    pub total: Option<u32>,
    pub status: Option<String>,
}

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq, Default)]
#[serde(default)]
pub struct Runs {
    pub menubar_schema: Option<String>,
    pub headline: Option<String>,
    pub summary: Option<String>,
    pub hermes_sessions: Option<HermesSessions>,
    pub coding_run: Option<CodingRun>,
    pub evidence_boundary: Option<String>,
}

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq, Default)]
#[serde(default)]
pub struct HermesSessions {
    pub live: Option<u32>,
    pub open: Option<u32>,
    pub total: Option<u32>,
}

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq, Default)]
#[serde(default)]
pub struct CodingRun {
    pub run_id: Option<String>,
    pub name: Option<String>,
    pub status: Option<String>,
    pub status_label: Option<String>,
}

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq, Default)]
#[serde(default)]
pub struct Session {
    pub name: Option<String>,
    pub tmux_available: Option<bool>,
    pub exists: Option<bool>,
    pub attached_clients: Option<u32>,
    pub created_at: Option<String>,
}

/// The payload as the computer printed it (`raw`, every field kept, for the widget snapshot) and its typed reading.
#[derive(Clone, Debug, PartialEq)]
pub struct Payload {
    pub raw: Value,
    pub status: MobileStatus,
}

/// Check a payload: an object with this schema_version whose known fields have their types.
pub fn read_payload(raw: Value) -> Result<Payload, LinkError> {
    match raw.get("schema_version").and_then(Value::as_str) {
        Some(SCHEMA) => {}
        other => return Err(LinkError::BadPayload { detail: format!("schema_version is {other:?}, the app reads {SCHEMA:?}") }),
    }
    let status = serde_json::from_value(raw.clone()).map_err(|e| LinkError::BadPayload { detail: e.to_string() })?;
    Ok(Payload { raw, status })
}

/// Read the command's stdout. A login shell may print around the payload (a banner before it, a logout line after
/// it), and the payload may be pretty-printed over many lines: the payload is the first JSON object, read from a
/// `{` onwards, whose schema_version is `omh_mobile_status/v1`.
pub fn parse_status(stdout: &str) -> Result<Payload, LinkError> {
    let mut from = 0;
    let mut other_schema: Option<Value> = None;
    let mut last_error: Option<String> = None;
    while let Some(off) = stdout[from..].find('{') {
        let start = from + off;
        let mut stream = serde_json::Deserializer::from_str(&stdout[start..]).into_iter::<Value>();
        match stream.next() {
            Some(Ok(v)) if v.get("schema_version").and_then(Value::as_str) == Some(SCHEMA) => return read_payload(v),
            Some(Ok(v)) => {
                if v.get("schema_version").is_some() {
                    other_schema = v.get("schema_version").cloned();
                }
                from = start + stream.byte_offset().max(1);
            }
            Some(Err(e)) => {
                last_error = Some(e.to_string());
                from = start + 1;
            }
            None => break,
        }
    }
    let detail = match (other_schema, last_error) {
        (Some(v), _) => format!("schema_version is {v}, the app reads {SCHEMA:?}"),
        (None, Some(e)) => e,
        (None, None) => "the command printed no JSON object".to_string(),
    };
    Err(LinkError::BadPayload { detail })
}

#[cfg(test)]
mod tests {
    use super::*;

    pub const SAMPLE: &str = r#"{
      "schema_version": "omh_mobile_status/v1",
      "generated_at": "2026-12-09T03:00:00Z",
      "host": {"name": "studio", "os": "darwin", "os_version": "25.6.0", "arch": "arm64", "uptime_seconds": 86400},
      "system": {
        "cpu": {"cores": 12, "load_1m": 2.1, "load_5m": 1.8, "load_15m": 1.5},
        "memory": {"total_bytes": 34359738368, "used_bytes": 20000000000},
        "disk": {"path": "/", "total_bytes": 994662584320, "used_bytes": 500000000000},
        "battery": {"percent": 87, "charging": true, "source": "ac"}
      },
      "omh": {"version": "5.0.4", "plugin": "ready", "active": false, "live": false, "open_call_count": 0,
              "todo": {"title": "dh-cli QA hardening", "done": 7, "total": 7, "status": "stale"},
              "hud_line": "[omh] v5.0.4 | plugin:ready", "hud_schema": "omh_hud/v1", "evidence_boundary": "HUD is metadata-only."},
      "runs": {"menubar_schema": "menubar_status/v2", "headline": "OMH ready", "summary": "sessions live 0 / total 197",
               "hermes_sessions": {"live": 0, "open": 2, "total": 197},
               "coding_run": {"run_id": "fanout-1", "name": "Generic coding agent", "status": "not_observed", "status_label": "Not observed"},
               "evidence_boundary": "menubar_status/v2 is read-only."},
      "session": {"name": "omh-mobile", "tmux_available": true, "exists": true, "attached_clients": 1, "created_at": "2026-12-09T02:40:00Z"}
    }"#;

    #[test]
    fn full_sample() {
        let s = parse_status(SAMPLE).unwrap().status;
        assert_eq!(s.host.as_ref().unwrap().name.as_deref(), Some("studio"));
        let sys = s.system.as_ref().unwrap();
        assert_eq!(sys.cpu.as_ref().unwrap().cores, Some(12));
        assert_eq!(sys.memory.as_ref().unwrap().total_bytes, Some(34_359_738_368));
        assert_eq!(sys.battery.as_ref().unwrap().percent, Some(87.0));
        assert_eq!(s.omh.as_ref().unwrap().todo.as_ref().unwrap().done, Some(7));
        assert_eq!(s.session.as_ref().unwrap().attached_clients, Some(1));
        let omh = s.omh.as_ref().unwrap();
        assert_eq!(omh.hud_schema.as_deref(), Some("omh_hud/v1"));
        assert!(omh.evidence_boundary.is_some());
        let runs = s.runs.as_ref().unwrap();
        assert_eq!(runs.headline.as_deref(), Some("OMH ready"));
        assert_eq!(runs.hermes_sessions.as_ref().unwrap().total, Some(197));
        assert_eq!(runs.coding_run.as_ref().unwrap().status_label.as_deref(), Some("Not observed"));
        assert!(runs.evidence_boundary.is_some());
    }

    #[test]
    fn raw_keeps_every_field_as_printed() {
        let printed = r#"{"schema_version":"omh_mobile_status/v1","future_field":{"a":1},"omh":{"hud_line":null,"new_thing":true}}"#;
        let p = parse_status(printed).unwrap();
        assert_eq!(p.raw, serde_json::from_str::<Value>(printed).unwrap());
        assert_eq!(p.raw["future_field"]["a"], 1);
        assert_eq!(p.raw["omh"]["new_thing"], true);
    }

    #[test]
    fn nulls_stay_null_and_are_not_zero() {
        let s = parse_status(
            r#"{"schema_version":"omh_mobile_status/v1","generated_at":null,
                "host":{"name":"box","os":"linux","os_version":null,"arch":null,"uptime_seconds":null},
                "system":{"cpu":{"cores":null,"load_1m":null,"load_5m":null,"load_15m":null},
                          "memory":{"total_bytes":null,"used_bytes":null},"disk":null,"battery":null},
                "omh":{"version":null,"plugin":null,"active":null,"live":null,"open_call_count":null,"todo":null,"hud_line":null},
                "runs":null,
                "session":{"name":"omh-mobile","tmux_available":false,"exists":null,"attached_clients":null,"created_at":null}}"#,
        )
        .unwrap();
        let v = serde_json::to_value(&s.status).unwrap();
        assert!(v["system"]["battery"].is_null());
        assert!(v["system"]["disk"].is_null());
        assert!(v["system"]["cpu"]["load_1m"].is_null());
        assert!(v["host"]["uptime_seconds"].is_null());
        assert!(v["omh"]["open_call_count"].is_null());
        assert!(v["session"]["attached_clients"].is_null());
        assert_eq!(v["session"]["tmux_available"], false);
    }

    #[test]
    fn missing_sections_read_as_null() {
        let v = serde_json::to_value(parse_status(r#"{"schema_version":"omh_mobile_status/v1","host":{}}"#).unwrap().status).unwrap();
        assert!(v["system"].is_null() && v["omh"].is_null() && v["host"]["name"].is_null());
    }

    #[test]
    fn login_shell_noise_before_the_payload() {
        let s = parse_status(&format!("Welcome to studio\nlast login: today\n{}\n", SAMPLE.replace('\n', " "))).unwrap();
        assert_eq!(s.status.schema_version, SCHEMA);
    }

    #[test]
    fn banner_with_braces_before_the_payload() {
        let out = format!("motd: {{maintenance}} tonight\n{{\"note\": \"not the payload\"}}\n{SAMPLE}\n");
        assert_eq!(parse_status(&out).unwrap().status.host.unwrap().name.as_deref(), Some("studio"));
    }

    #[test]
    fn pretty_printed_payload_over_many_lines() {
        let pretty = serde_json::to_string_pretty(&serde_json::from_str::<Value>(SAMPLE).unwrap()).unwrap();
        assert!(pretty.lines().count() > 20);
        assert_eq!(parse_status(&pretty).unwrap().status.omh.unwrap().todo.unwrap().total, Some(7));
    }

    #[test]
    fn trailing_logout_lines_after_the_payload() {
        let out = format!("{SAMPLE}\nlogout\n[Process completed] {{bye}}\n");
        assert_eq!(parse_status(&out).unwrap().status.schema_version, SCHEMA);
    }

    #[test]
    fn wrong_schema_or_junk_is_bad_payload() {
        let e = parse_status(r#"{"schema_version":"omh_mobile_status/v2"}"#).unwrap_err();
        assert_eq!(e.kind(), "bad_payload");
        assert!(e.to_string().contains("omh_mobile_status/v2"), "{e}");
        assert_eq!(parse_status(r#"{"schema_version":"omh_mobile_status/v1","host":{"uptime_seconds":"long"}}"#).unwrap_err().kind(), "bad_payload");
        assert_eq!(parse_status("command not found").unwrap_err().kind(), "bad_payload");
        assert_eq!(parse_status("").unwrap_err().kind(), "bad_payload");
    }
}
