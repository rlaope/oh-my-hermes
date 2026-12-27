//! `omher theme` (rules 80 and 120): what an agent that makes a terminal theme asks of omher. It lists and checks the
//! theme folders, draws one as a picture, and chooses a valid theme by its id or takes that back. The folders and what
//! is in them are the caller's own work: nothing here writes a `theme.json` or a theme's picture, only the drawing
//! [`PREVIEW`] beside them. `check` measures as the app draws (theme_check.rs).
use crate::cli::{OK, READ_ERROR, USAGE};
use crate::term_choice::{self, Slot, Step};
use crate::term_share::one_line;
use crate::layout;
use crate::run_mark;
use crate::term_themes::{self, Entry, Theme, Wrong};
use crate::theme_check::{self, Finding, Report};
use crate::theme_picture::{under, Unread};
use crate::theme_preview;
use serde_json::{json, Value};
use std::io::Write;
use std::path::Path;

/// The theme is not valid, or `check` found something to change.
pub const FINDINGS: i32 = 3;
/// The theme is valid, but its picture was not measured: this is not a pass.
pub const NOT_MEASURED: i32 = 4;
/// `apply` changed nothing: the theme is valid, but `check` does not pass it, and [`ALLOW`] was not given.
pub const REFUSED: i32 = 5;
/// Apply a theme that `check` does not pass all the same: the person heard what is hard to read, and wants it so.
const ALLOW: &str = "--allow-findings";

/// The drawing of `preview` in the theme's folder. A dot-file is no theme picture, and no change omher looks for.
const PREVIEW: &str = ".preview.png";

pub const HELP: &str = "\
usage: omher theme list [--json] | omher theme check <id> [--json]
       omher theme preview <id> [--json]
       omher theme apply <id> [--allow-findings] [--json]
       omher theme undo [--json]
A theme is the folder ~/.omher/term-themes/<id>/ with its theme.json. The ones
that come with omher are listed too; they have no folder and are not changed,
and a folder with the same id is used instead of one.
check measures text as omher draws it with Settings > Terminal > Minimum
contrast at High, the default: moved to 4.5:1 on its cell. The cursor is not.
apply changes the look omher is in, dark or light, whatever the theme's kind,
or the one it was in last when it is closed, and says which. It refuses a theme
that check does not pass, --allow-findings applies it all the same: only for a
person who knows what is hard to read and wants it so.
Exit codes: 0 ok, 1 cannot read or write, or nothing to undo, 2 usage error,
3 the theme has something to change, 4 its picture was not measured (a WebP,
or colours other than sRGB: convert it to PNG or JPEG), 5 apply refused a theme
that check does not pass, and changed nothing.
";

fn slot_name(slot: Slot) -> &'static str {
    match slot {
        Slot::Dark => "dark",
        Slot::Light => "light",
    }
}

/// `args`: what follows `theme`.
pub fn run(args: &[&str], home: Option<&Path>, out: &mut dyn Write, err: &mut dyn Write) -> i32 {
    let as_json = args.last() == Some(&"--json");
    let words = if as_json { &args[..args.len() - 1] } else { args };
    let Some(home) = home else {
        let _ = writeln!(err, "omher: no home folder");
        return READ_ERROR;
    };
    let (code, said, text) = match words {
        ["list"] => list(home),
        ["check", id] => check(home, id),
        ["preview", id] => preview(home, id),
        ["apply", id] if *id != ALLOW => apply(home, id, false, run_mark::held(home)),
        ["apply", id, flag] if *flag == ALLOW => apply(home, id, true, run_mark::held(home)),
        ["undo"] => undo(home, run_mark::held(home)),
        ["help"] | ["--help"] => {
            let _ = out.write_all(HELP.as_bytes());
            return OK;
        }
        _ => {
            let _ = err.write_all(HELP.as_bytes());
            return USAGE;
        }
    };
    if as_json {
        let _ = writeln!(out, "{said}");
    } else {
        let _ = if code == READ_ERROR { write!(err, "{text}") } else { write!(out, "{text}") };
    }
    code
}

/// An exit code, the answer as JSON, and as text.
type Answer = (i32, Value, String);

fn failed(why: &str) -> Answer {
    (READ_ERROR, json!({"ok": false, "error": why}), format!("omher: {why}\n"))
}

fn list(home: &Path) -> Answer {
    let choice = term_choice::read(home);
    let used = |id: &str| -> Vec<&str> {
        let file = Some(format!("file:{id}"));
        let looks = if choice.mode.is_some() { ["dark", "light"] } else { ["the look omher is in"; 2] };
        [&choice.dark, &choice.light].into_iter().zip(looks).filter(|(c, _)| **c == file).map(|(_, look)| look).collect()
    };
    let mut text = String::new();
    let items: Vec<Value> = term_themes::read_all(home)
        .iter()
        .map(|e| {
            let used = used(&e.id);
            let (name, kind) = e.theme.as_ref().map_or((None, None), |t| (Some(&t.name), Some(&t.kind)));
            let state = if e.theme.is_some() { "valid" } else { "not valid" };
            let in_use = if used.is_empty() { String::new() } else { format!("in use ({})", used.join(", ")) };
            let ours = if e.bundled { "comes with omher" } else { "" };
            text += &format!("{}\t{state}\t{}\t{}\t{in_use}\t{ours}\n", one_line(&e.id, 80), kind.map_or("", |k| k), one_line(name.map_or("", |n| n), 80));
            json!({"id": e.id, "valid": e.theme.is_some(), "name": name, "kind": kind, "in_use": used, "bundled": e.bundled})
        })
        .collect();
    (OK, Value::Array(items), text)
}

/// What the file says now at a field of a problem (`background.veil`). A name that is no id is no way to a file.
fn found(home: &Path, id: &str, field: &str) -> Value {
    if !term_themes::valid_id(id) {
        return Value::Null;
    }
    let file = term_themes::root(home).join(id).join("theme.json");
    let whole: Option<Value> = term_themes::read_plain(&file, term_themes::MAX_FILE).and_then(|b| serde_json::from_slice(&b).ok());
    whole.and_then(|v| v.pointer(&format!("/{}", field.replace('.', "/"))).cloned()).unwrap_or(Value::Null)
}

/// Why the format refuses it, as `check` says everything: the field, what is there and what passes.
fn problems(home: &Path, e: &Entry) -> Vec<Finding> {
    e.problems
        .iter()
        .map(|p| {
            let need = match p.wrong {
                Wrong::Missing => format!("add {}", p.accepted),
                Wrong::Unknown => format!("not a field here; use {}", p.accepted),
                Wrong::Refused => format!("use {}", p.accepted),
            };
            Finding { field: p.field.clone(), found: found(home, &e.id, &p.field), need, try_: None }
        })
        .collect()
}

fn to_change(findings: &[Finding]) -> String {
    let mut text = String::new();
    for f in findings {
        let is = if f.found.is_null() { String::new() } else { format!(" is {}:", one_line(&f.found.to_string(), 80)) };
        text += &format!("  {}{is} {}{}\n", one_line(&f.field, 80), f.need, f.try_.as_ref().map_or(String::new(), |v| format!("; try {v}")));
    }
    text
}

fn told(id: &str, theme: &Theme, r: &Report, measured: bool) -> String {
    let mut text = format!("{id}: {} ({})\n", one_line(&theme.name, 80), theme.kind);
    let on = if measured { "the background's worst spot" } else { "colors.background alone, WITHOUT the picture" };
    text += &format!("  text {:.2}:1 on {on} (needs {}), dim text {:.2}:1 (needs {})\n", r.text.contrast, r.text.need, r.dim.contrast, r.dim.need);
    let colours: Vec<String> = r.ansi.iter().map(|(k, c)| format!("{k} {:.2}", c.contrast)).collect();
    text += &format!("  colours: {}\n", colours.join(", "));
    text += &format!("  selected text {:.2}:1 (needs {}), cursor {:.2}:1 (needs {}), the letter under it {:.2}:1 (needs {})\n", r.selection.contrast, r.selection.need, r.cursor.contrast, r.cursor.need, r.cursor_letter.contrast, r.cursor_letter.need);
    if let Some(v) = &r.visible {
        text += &format!("  background shows {}% (the file says {}%, at most {}%{})\n", v.shown, v.asked, v.most, v.every_colour.map_or(String::new(), |n| format!("; every colour reads up to {n}%")));
    }
    text += &format!("  text as omher draws it, lifted to {}:1 on its cell (assumes {}); the cursor is not lifted\n", r.lift.to, r.lift.assumes);
    if !r.assumed.is_empty() {
        text += &format!("  left out, measured as omher's own: {}\n", r.assumed.join(", "));
    }
    text
}

fn check(home: &Path, id: &str) -> Answer {
    let e = term_themes::check(home, id);
    let id = one_line(id, 80);
    let Some(theme) = &e.theme else { return not_valid(home, &e, "") };
    let (under, unread) = match under(home, theme) {
        Ok(under) => (under, None),
        Err(Unread::Broken(why)) => return broken(&id, why),
        Err(Unread::NotMeasured(why)) => (None, Some(why)),
    };
    let r = theme_check::measure(theme, under.as_ref().map(|u| &u.tones));
    let ok = r.findings.is_empty() && unread.is_none();
    let mut text = told(&id, theme, &r, unread.is_none());
    if !r.findings.is_empty() {
        text += &format!("to change:\n{}", to_change(&r.findings));
    }
    text += &match &unread {
        Some(why) => format!("NOT MEASURED: {why}, then check again\n"),
        None if ok => "ok: nothing to change\n".to_string(),
        None => String::new(),
    };
    let mut said = serde_json::to_value(&r).unwrap_or_default();
    said["ansi"] = r.ansi.iter().map(|(k, c)| (k.clone(), json!(c))).collect::<serde_json::Map<_, _>>().into();
    for (k, v) in [("ok", json!(ok)), ("id", json!(id)), ("valid", json!(true)), ("name", json!(theme.name)), ("kind", json!(theme.kind)), ("measured", json!(unread.is_none())), ("not_measured", json!(unread))] {
        said[k] = v;
    }
    let code = match unread {
        Some(_) => NOT_MEASURED,
        None if ok => OK,
        None => FINDINGS,
    };
    (code, said, text)
}

/// The format is right, but the picture is damaged.
fn broken(id: &str, need: String) -> Answer {
    let findings = [Finding { field: "background.file".into(), found: Value::Null, need, try_: None }];
    (FINDINGS, json!({"ok": false, "id": id, "valid": true, "measured": false, "findings": findings}), format!("{id}: its picture is damaged\nto change:\n{}", to_change(&findings)))
}

fn not_valid(home: &Path, e: &Entry, so: &str) -> Answer {
    let (id, findings) = (one_line(&e.id, 80), problems(home, e));
    (FINDINGS, json!({"ok": false, "id": id, "valid": false, "findings": findings}), format!("{id}: not a valid theme{so}\nto change:\n{}", to_change(&findings)))
}

fn preview(home: &Path, id: &str) -> Answer {
    let e = term_themes::check(home, id);
    let Some(theme) = &e.theme else { return not_valid(home, &e, ", nothing was drawn") };
    let under = match under(home, theme) {
        Ok(under) => under,
        Err(Unread::Broken(why)) => return broken(id, why),
        Err(Unread::NotMeasured(why)) => return (NOT_MEASURED, json!({"ok": false, "id": id, "measured": false, "not_measured": why}), format!("{id}: nothing was drawn: {why}\n")),
    };
    // one that comes with omher has no folder
    let path = if e.bundled { layout::config_dir(home).join(format!(".theme-preview-{id}.png")) } else { term_themes::root(home).join(id).join(PREVIEW) };
    if let Err(why) = theme_preview::draw(theme, under.as_ref()).and_then(|png| layout::atomic_write_owner_only(home, &path, &png)) {
        return failed(&why);
    }
    let note = "the letters are JetBrains Mono, not the theme's own font or size; text is lifted as with Minimum contrast at High, omher's default";
    let (w, h) = theme_preview::SIZE;
    (OK, json!({"ok": true, "id": id, "path": path, "width": w, "height": h, "note": note}), format!("{}\n{w} x {h}; {note}.\n", path.display()))
}

/// When a change is seen, in the words of `apply` and `undo`. `running`: an omher of this home; None when nobody can tell.
fn when(running: Option<bool>) -> &'static str {
    match running {
        Some(true) => "omher shows it in about a second",
        Some(false) => "omher is not running and shows it at its next start",
        None => "omher shows it in about a second, or at its next start",
    }
}

/// `allow`: also a theme `check` does not pass.
/// Why `check` ended with `code`, for the person who applies it; nothing when it passed.
fn left_open(code: i32, checked: &Value, said: &str) -> String {
    let mut open = String::new();
    if code == OK {
        return open;
    }
    if let Some(why) = checked["not_measured"].as_str() {
        open += &format!("Its picture was not measured, so nobody knows whether it reads: {why}.\n");
    }
    let findings: Vec<Finding> = serde_json::from_value(checked["findings"].clone()).unwrap_or_default();
    if !findings.is_empty() {
        open += &format!("Hard to read or damaged, to change:\n{}", to_change(&findings));
    }
    if open.is_empty() {
        open += &format!("check ended with {code}: {}\n", one_line(said, 400));
    }
    open
}

fn apply(home: &Path, id: &str, allow: bool, running: Option<bool>) -> Answer {
    let e = term_themes::check(home, id);
    let Some(theme) = &e.theme else { return not_valid(home, &e, ", nothing was changed") };
    let (code, checked, said) = check(home, id);
    let open = left_open(code, &checked, &said);
    let known = |mut said: Value| {
        for key in ["valid", "measured", "not_measured", "findings"] {
            said[key] = checked[key].clone();
        }
        said
    };
    if code != OK && !allow {
        let text = format!("{id} was NOT applied, nothing was changed.\n{open}Change that and check again. Only when the person heard this and wants it so all the same: omher theme apply {id} {ALLOW}\n");
        return (REFUSED, known(json!({"ok": false, "id": id, "override": ALLOW})), text);
    }
    match term_choice::apply(home, theme) {
        Ok(look) => {
            let look = look.map(slot_name);
            let place = match (look, running) {
                (Some(look), _) => format!("omher's {look} look now"),
                (None, Some(false)) => "the look omher is in at its next start, dark or light".to_string(),
                (None, _) => "the look omher is in, dark or light".to_string(),
            };
            let mut text = format!("{id} is the terminal theme for {place}; {}.\n", when(running));
            if let Some(look) = look {
                if running != Some(true) {
                    text += &format!("The {look} look is the look omher was in last; if it starts in the other one, this theme shows after a switch to {look}.\n");
                }
                text += &format!("The {} look keeps its own theme.\n", if look == "dark" { "light" } else { "dark" });
            }
            if code != OK {
                text += &format!("Applied as you said, though check does not pass it. {}", open.replace("Hard to read or damaged, to change", "It stays hard to read or damaged"));
            }
            text += "To go back: omher theme undo, or Undo in omher's Settings > Terminal.\n";
            (OK, known(json!({"ok": true, "id": id, "kind": theme.kind, "look": look, "visible": running, "running": running, "undo": "omher theme undo"})), text)
        }
        Err(why) => failed(&why),
    }
}

fn undo(home: &Path, running: Option<bool>) -> Answer {
    let look_said = term_choice::read(home).mode.is_some();
    match term_choice::undo(home) {
        Ok(Some(Step { slot, id, was })) => {
            let look = look_said.then(|| slot_name(slot));
            let place = look.map_or("omher".to_string(), |look| format!("the {look} look"));
            let back = was.as_deref().map_or("the theme before it".to_string(), |w| one_line(w.trim_start_matches("file:"), 80));
            let gone = one_line(id.trim_start_matches("file:"), 80);
            // its folder may be gone or broken since: the page then shows omher's own
            let lost = was.as_deref().and_then(|w| w.strip_prefix("file:")).is_some_and(|w| term_themes::check(home, w).theme.is_none());
            let (shows, text) = if lost {
                ("omher's own theme".to_string(), format!("{place} is set to {back} again, but {back} is not there any more or not valid, so omher shows its own theme"))
            } else {
                (back.clone(), format!("{place} uses {back} again"))
            };
            (OK, json!({"ok": true, "undone": gone, "look": look, "now": was, "shows": was.as_ref().map(|_| shows), "running": running}), format!("{gone} is taken back; {text}; {}.\n", when(running)))
        }
        Ok(None) => failed("nothing to undo: no theme was applied from outside, or the person picked or kept one since"),
        Err(why) => failed(&why),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;
    use std::path::PathBuf;

    fn home(tag: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!("omher-theme-cli-{tag}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        dir
    }
    fn put(home: &Path, id: &str, theme: &Value) {
        let dir = term_themes::root(home).join(id);
        fs::create_dir_all(&dir).unwrap();
        fs::write(dir.join("theme.json"), theme.to_string()).unwrap();
    }
    fn night(id: &str) -> Value {
        json!({"version": 1, "id": id, "name": "Night", "kind": "dark", "background": {"type": "gradient", "from": "#101a3a", "to": "#2a1840", "veil": 0.6}})
    }
    fn call(home: &Path, args: &[&str]) -> (i32, String, String) {
        let (mut out, mut err) = (Vec::new(), Vec::new());
        let code = run(args, Some(home), &mut out, &mut err);
        (code, String::from_utf8(out).unwrap(), String::from_utf8(err).unwrap())
    }
    fn json_of(home: &Path, args: &[&str]) -> (i32, Value) {
        let (code, out, _) = call(home, &[args, &["--json"]].concat());
        assert_eq!(out.lines().count(), 1, "one line: {out}");
        (code, serde_json::from_str(&out).unwrap())
    }

    #[test]
    fn a_theme_is_listed_checked_applied_and_undone() {
        let h = home("whole");
        put(&h, "night", &night("night"));
        assert_eq!(json_of(&h, &["list"]).1[0], json!({"id": "night", "valid": true, "name": "Night", "kind": "dark", "in_use": [], "bundled": false}));
        let (code, v) = json_of(&h, &["check", "night"]);
        assert_eq!((code, &v["ok"], &v["valid"]), (OK, &json!(true), &json!(true)), "{v}");
        assert!(v["text"]["contrast"].as_f64().unwrap() >= 4.5 && v["ansi"]["red"]["need"] == 3.0 && v["visible"]["shown"] == 40);
        let theme = fs::read(term_themes::root(&h).join("night/theme.json")).unwrap();
        let (code, v) = json_of(&h, &["apply", "night"]);
        assert_eq!((code, &v["look"], &v["visible"], &v["running"]), (OK, &Value::Null, &json!(false), &json!(false)));
        assert_eq!(json_of(&h, &["list"]).1[0]["in_use"], json!(["the look omher is in"]));
        let (code, v) = json_of(&h, &["undo"]);
        assert_eq!((code, &v["look"], &v["now"]), (OK, &Value::Null, &Value::Null));
        assert_eq!(json_of(&h, &["list"]).1[0]["in_use"], json!([]));
        let (code, v) = json_of(&h, &["undo"]);
        assert_eq!((code, &v["ok"]), (READ_ERROR, &json!(false)));
        // the person's files are as they were
        assert_eq!(fs::read(term_themes::root(&h).join("night/theme.json")).unwrap(), theme);
        assert_eq!(fs::read_dir(term_themes::root(&h).join("night")).unwrap().count(), 1);
        let _ = fs::remove_dir_all(&h);
    }

    #[test]
    fn a_theme_that_comes_with_omher_passes_and_is_applied_with_no_folder() {
        let h = home("bundled");
        for b in &crate::bundled_themes::ALL {
            let (code, v) = json_of(&h, &["check", b.id]);
            assert_eq!((code, &v["ok"], &v["measured"], &v["findings"]), (OK, &json!(true), &json!(true), &json!([])), "{v}");
            // as much of it as every colour still reads on, and no more
            assert!(v["visible"]["shown"].as_u64() == v["visible"]["asked"].as_u64() && v["visible"]["shown"].as_u64() <= v["visible"]["every_colour"].as_u64(), "{v}");
        }
        let (code, v) = json_of(&h, &["preview", "harbour-lights"]);
        assert_eq!(code, OK, "{v}");
        assert!(Path::new(v["path"].as_str().unwrap()).starts_with(&h) && Path::new(v["path"].as_str().unwrap()).is_file());
        assert_eq!(json_of(&h, &["apply", "ember"]).0, OK);
        let all = json_of(&h, &["list"]).1;
        let ember = all.as_array().unwrap().iter().find(|t| t["id"] == "ember").unwrap();
        assert_eq!((&ember["bundled"], &ember["in_use"]), (&json!(true), &json!(["the look omher is in"])));
        assert!(call(&h, &["list"]).1.contains("ember\tvalid\tdark\tEmber\tin use (the look omher is in)\tcomes with omher\n"));
        assert!(!term_themes::root(&h).exists());
        let _ = fs::remove_dir_all(&h);
    }

    #[test]
    fn an_apply_says_which_look_it_changed() {
        let h = home("look");
        put(&h, "night", &night("night"));
        let said = |running| apply(&h, "night", false, running);
        // omher never said its look: it takes the theme for the one it is in
        let (_, v, text) = said(Some(false));
        assert_eq!((&v["look"], &v["visible"]), (&Value::Null, &json!(false)));
        assert!(text.contains("the look omher is in at its next start"), "{text}");
        let (_, v, text) = said(Some(true));
        assert_eq!((&v["look"], &v["visible"]), (&Value::Null, &json!(true)));
        assert!(text.contains("the look omher is in,"), "{text}");
        term_choice::act(&h, term_choice::Act::Read { dark: "nord".into(), light: "omher-light".into(), mode: Slot::Light }).unwrap();
        let (_, v, text) = said(Some(true));
        assert_eq!((&v["look"], &v["kind"], &v["visible"]), (&json!("light"), &json!("dark"), &json!(true)));
        assert_eq!(json_of(&h, &["list"]).1[0]["in_use"], json!(["light"]));
        assert!(text.contains("omher's light look now; omher shows it in about a second") && text.contains("The dark look keeps its own theme"), "{text}");
        // closed: the look it was in last, which is not sure to be the one it starts in
        let (_, v, text) = said(Some(false));
        assert_eq!((&v["look"], &v["visible"]), (&json!("light"), &json!(false)));
        assert!(text.contains("the look omher was in last"), "{text}");
        assert_eq!(said(None).1["visible"], Value::Null);
        let (_, v, text) = undo(&h, Some(true));
        assert_eq!((&v["look"], &v["now"]), (&json!("light"), &json!("omher-light")));
        assert!(text.contains("the light look uses omher-light again"), "{text}");
        let _ = fs::remove_dir_all(&h);
    }

    #[test]
    fn only_an_omher_of_this_home_counts_as_running() {
        let (h, other) = (home("running"), home("running-other"));
        put(&h, "night", &night("night"));
        // open with another home, as for a second user: this home's omher is closed
        fs::create_dir_all(other.join(".omher")).unwrap();
        let _elsewhere = run_mark::take_lock(&other).unwrap();
        let (_, v) = json_of(&h, &["apply", "night"]);
        assert_eq!((&v["running"], &v["visible"]), (&json!(false), &json!(false)));
        let (_, out, _) = call(&h, &["undo"]);
        assert!(out.contains("not running and shows it at its next start"), "{out}");
        let _here = run_mark::take_lock(&h).unwrap();
        assert_eq!(json_of(&h, &["apply", "night"]).1["visible"], json!(true));
        let (_, out, _) = call(&h, &["undo"]);
        assert!(out.contains("in about a second") && !out.contains("next start"), "{out}");
        // when nobody can tell, the words hold for an open omher and a closed one
        let (_, v, text) = apply(&h, "night", false, None);
        assert_eq!(v["running"], Value::Null);
        assert!(text.contains("for the look omher is in, dark or light; omher shows it in about a second, or at its next start"), "{text}");
        for dir in [h, other] {
            let _ = fs::remove_dir_all(&dir);
        }
    }

    #[test]
    fn what_is_wrong_names_the_field_what_is_there_and_what_passes() {
        let h = home("wrong");
        let mut bad = night("bad");
        bad["background"]["veil"] = json!(3);
        bad["colour"] = json!("#000000");
        put(&h, "bad", &bad);
        let (code, v) = json_of(&h, &["check", "bad"]);
        assert_eq!((code, &v["valid"]), (FINDINGS, &json!(false)));
        let of = |field: &str| v["findings"].as_array().unwrap().iter().find(|f| f["field"] == field).unwrap_or_else(|| panic!("{field}: {v}")).clone();
        assert_eq!(of("background.veil")["found"], json!(3));
        assert!(of("background.veil")["need"].as_str().unwrap().contains("0.95"));
        assert_eq!(of("colour")["found"], json!("#000000"));
        // valid, but hard to read
        let mut dull = night("dull");
        dull["colors"] = json!({"cursor": "#1a2a6a", "cursorAccent": "#ffffff"});
        put(&h, "dull", &dull);
        let (code, out, _) = call(&h, &["check", "dull"]);
        assert_eq!(code, FINDINGS);
        assert!(out.contains("colors.cursor is \"#1a2a6a\": shows at 1.") && out.contains("needs 3:1; try \"#"), "{out}");
        let _ = fs::remove_dir_all(&h);
    }

    fn fixture(name: &str) -> Vec<u8> {
        fs::read(Path::new(env!("CARGO_MANIFEST_DIR")).join("../e2e/fixtures/term-pictures").join(name)).unwrap()
    }
    fn picture(h: &Path, id: &str, file: &str, bytes: &[u8]) {
        let mut v = night(id);
        v["background"] = json!({"type": "image", "file": file, "soften": "strong", "veil": 0.5});
        put(h, id, &v);
        fs::write(term_themes::root(h).join(id).join(file), bytes).unwrap();
    }

    #[test]
    fn a_picture_that_is_not_measured_is_never_a_pass() {
        let h = home("pictures");
        picture(&h, "jpeg", "a.jpg", &fixture("night.jpg"));
        let (code, v) = json_of(&h, &["check", "jpeg"]);
        assert_eq!((code, &v["ok"], &v["measured"], &v["visible"]["shown"]), (OK, &json!(true), &json!(true), &json!(50)), "{v}");
        for (id, file, bytes) in [("webp", "a.webp", fixture("night.webp")), ("wide", "a.jpg", fixture("night-wide.jpg"))] {
            picture(&h, id, file, &bytes);
            let (code, v) = json_of(&h, &["check", id]);
            assert_eq!((code, &v["ok"], &v["valid"], &v["measured"], &v["visible"]), (NOT_MEASURED, &json!(false), &json!(true), &json!(false), &Value::Null));
            assert!(v["not_measured"].as_str().unwrap().contains("PNG or JPEG") && v["text"]["contrast"].is_number());
            assert_eq!(v["findings"], json!([]), "no field is wrong");
            let (_, out, _) = call(&h, &["check", id]);
            assert!(out.contains("NOT MEASURED") && out.contains("WITHOUT the picture") && !out.contains("ok:"), "{out}");
            assert_eq!(call(&h, &["preview", id]).0, NOT_MEASURED);
        }
        let whole = fixture("night.jpg");
        picture(&h, "cut", "a.jpg", &whole[..whole.len() / 2]);
        let (code, v) = json_of(&h, &["check", "cut"]);
        assert_eq!((code, &v["findings"][0]["field"]), (FINDINGS, &json!("background.file")), "{v}");
        let _ = fs::remove_dir_all(&h);
    }

    #[test]
    fn apply_refuses_what_check_did_not_pass_unless_told() {
        let h = home("refuse");
        put(&h, "night", &night("night"));
        let mut dull = night("dull");
        dull["colors"] = json!({"cursor": "#1a2a6a", "cursorAccent": "#ffffff"});
        put(&h, "dull", &dull);
        picture(&h, "webp", "a.webp", &fixture("night.webp"));
        let (code, v) = json_of(&h, &["apply", "night"]);
        assert_eq!((code, &v["ok"], &v["findings"], &v["measured"]), (OK, &json!(true), &json!([]), &json!(true)));
        undo(&h, None);
        let before = fs::read(term_choice::path(&h)).unwrap();
        for (id, measured, say) in [("dull", true, "colors.cursor is \"#1a2a6a\""), ("webp", false, "WebP")] {
            let (code, v) = json_of(&h, &["apply", id]);
            assert_eq!((code, &v["ok"], &v["valid"], &v["measured"], &v["override"]), (REFUSED, &json!(false), &json!(true), &json!(measured), &json!("--allow-findings")), "{v}");
            assert_eq!(v["findings"][0]["field"], if measured { json!("colors.cursor") } else { Value::Null });
            assert_eq!(v["not_measured"].is_string(), !measured);
            let (code, out, _) = call(&h, &["apply", id]);
            assert!(code == REFUSED && out.contains("NOT applied") && out.contains(say) && out.contains("--allow-findings"), "{out}");
            assert_eq!(out.contains("nobody knows whether it reads"), !measured, "{out}");
            assert_eq!(fs::read(term_choice::path(&h)).unwrap(), before, "nothing changed");
            // told to: applied, and still said
            let (code, v) = json_of(&h, &["apply", id, "--allow-findings"]);
            assert_eq!((code, &v["ok"], &v["measured"], v["findings"].as_array().unwrap().len()), (OK, &json!(true), &json!(measured), usize::from(measured)), "{v}");
            assert_eq!(term_choice::read(&h).dark, Some(format!("file:{id}")));
            undo(&h, None);
            let (_, out, _) = call(&h, &["apply", id, "--allow-findings"]);
            assert!(out.contains("Applied as you said") && out.contains(if measured { "stays hard to read" } else { "was not measured" }), "{out}");
            undo(&h, None);
        }
        // whatever made check end with another code, and nothing to list of it
        let why = left_open(1, &json!({"findings": []}), "cannot be read\n");
        assert_eq!((why.as_str(), left_open(OK, &json!({}), "fine").as_str()), ("check ended with 1: cannot be read\n", ""));
        // the flag makes no theme of what is none
        put(&h, "bad", &json!({"version": 1}));
        assert_eq!(call(&h, &["apply", "bad", "--allow-findings"]).0, FINDINGS);
        let _ = fs::remove_dir_all(&h);
    }

    #[test]
    fn a_selection_or_a_cursor_nobody_can_see_is_no_pass() {
        let h = home("marks");
        let mut v = night("blind");
        v["background"] = json!({"type": "none"});
        v["colors"] = json!({"background": "#000000", "foreground": "#ffffff", "cursor": "#000000", "cursorAccent": "#000000", "selectionBackground": "#ffffff", "selectionForeground": "#ffffff"});
        for turn in 0..5 {
            put(&h, "blind", &v);
            let (code, said) = json_of(&h, &["check", "blind"]);
            let list = said["findings"].as_array().unwrap();
            if turn == 0 {
                let fields: Vec<_> = list.iter().map(|f| f["field"].as_str().unwrap()).collect();
                assert_eq!((code, fields), (FINDINGS, vec!["colors.cursor", "colors.cursorAccent"]));
                // white on white, when selected: the terminal makes the text grey by itself, which this counts
                assert!(said["selection"]["contrast"].as_f64().unwrap() >= 4.5 && said["cursor"]["contrast"] == json!(1.0), "{said}");
            }
            let Some(f) = list.first() else {
                assert!(code == OK && turn > 0);
                break;
            };
            v["colors"][f["field"].as_str().unwrap().trim_start_matches("colors.")] = f["try"].clone();
            assert!(turn < 4, "never done: {said}");
        }
        // left out: text keeps its colour in omher's own selection, which lets the background through
        put(&h, "own", &night("own"));
        let v = json_of(&h, &["check", "own"]).1;
        assert!(v["selection"]["contrast"].as_f64().unwrap() >= 4.5);
        // what the numbers take for granted is said
        assert_eq!(v["lift"], json!({"to": 4.5, "assumes": "Settings > Terminal > Minimum contrast: High, omher's default"}));
        assert!(call(&h, &["check", "own"]).1.contains("assumes Settings > Terminal > Minimum contrast: High"));
        let _ = fs::remove_dir_all(&h);
    }

    #[test]
    fn an_id_reads_nothing_outside_the_themes() {
        let h = home("outside");
        put(&h, "night", &night("night"));
        fs::create_dir_all(h.join("secret")).unwrap();
        fs::write(h.join("secret/theme.json"), r#"{"folder": "S3CRET", "id": "S3CRET"}"#).unwrap();
        for id in ["../../secret".to_string(), h.join("secret").display().to_string()] {
            for command in ["check", "preview", "apply"] {
                let (code, out, err) = call(&h, &[command, &id, "--json"]);
                assert!(code == FINDINGS && !out.contains("S3CRET") && !err.contains("S3CRET"), "{command} {id}: {out}");
                assert!(out.contains("a name of a-z"), "{out}");
            }
        }
        let _ = fs::remove_dir_all(&h);
    }

    #[test]
    fn an_undo_to_a_theme_that_is_gone_says_what_shows() {
        let h = home("gone");
        for id in ["a", "b"] {
            put(&h, id, &night(id));
        }
        for (id, how) in [("a", "gone"), ("b", "")] {
            assert_eq!(apply(&h, id, false, None).0, OK, "{how}");
        }
        fs::remove_dir_all(term_themes::root(&h).join("a")).unwrap();
        let (code, v, text) = undo(&h, Some(true));
        assert_eq!((code, &v["now"], &v["shows"]), (OK, &json!("file:a"), &json!("omher's own theme")));
        assert!(text.contains("a is not there any more") && text.contains("shows its own theme") && !text.contains("uses a again"), "{text}");
        // one that is there is what shows
        put(&h, "a", &night("a"));
        apply(&h, "b", false, None);
        let (_, v, text) = undo(&h, Some(true));
        assert_eq!(v["shows"], json!("a"));
        assert!(text.contains("uses a again"), "{text}");
        let _ = fs::remove_dir_all(&h);
    }

    #[test]
    fn a_preview_is_one_file_the_theme_does_not_see() {
        let h = home("preview");
        picture(&h, "night", "a.jpg", &fixture("night.jpg"));
        let before = term_themes::check(&h, "night");
        let (code, v) = json_of(&h, &["preview", "night"]);
        let dir = term_themes::root(&h).join("night");
        assert_eq!((code, &v["path"]), (OK, &json!(dir.join(PREVIEW))));
        assert!(v["note"].as_str().unwrap().contains("not the theme's own font"));
        let (kind, w, height) = term_themes::probe(&fs::read(dir.join(PREVIEW)).unwrap()).unwrap();
        assert!(kind == term_themes::Kind::Png && (w as usize, height as usize) == theme_preview::SIZE);
        assert_eq!(fs::read_dir(&dir).unwrap().count(), 3);
        let after = term_themes::check(&h, "night");
        assert_eq!((before.stamp, before.picture), (after.stamp, after.picture));
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            assert_eq!(fs::metadata(dir.join(PREVIEW)).unwrap().permissions().mode() & 0o777, 0o600);
            // a link by that name is replaced, what it led to stays
            fs::write(h.join("mine"), "mine").unwrap();
            fs::remove_file(dir.join(PREVIEW)).unwrap();
            std::os::unix::fs::symlink(h.join("mine"), dir.join(PREVIEW)).unwrap();
            let _ = call(&h, &["preview", "night"]);
            assert_eq!(fs::read(h.join("mine")).unwrap(), b"mine");
        }
        let _ = fs::remove_dir_all(&h);
    }

    #[test]
    fn only_a_valid_theme_of_the_folder_is_applied() {
        let h = home("only");
        put(&h, "bad", &json!({"version": 1}));
        for id in ["bad", "gone", "dracula", "../night", "/etc", "", "file:night", "a\x1b[31mb"] {
            let (code, out, err) = call(&h, &["apply", id]);
            assert_eq!(code, FINDINGS, "{id}");
            assert!(!out.contains('\x1b') && !err.contains('\x1b'));
        }
        assert!(!term_choice::path(&h).exists());
        for args in [&["apply"][..], &["apply", "a", "b"], &["check", "a", "--allow-findings"], &["undo", "--allow-findings"], &["apply", "--allow-findings"], &["check"], &["undo", "x"], &["remove", "a"], &[]] {
            assert_eq!(call(&h, args).0, USAGE, "{args:?}");
        }
        let _ = fs::remove_dir_all(&h);
    }
}
