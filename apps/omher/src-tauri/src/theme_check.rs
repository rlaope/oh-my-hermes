//! What `omher theme check` says of a theme the format accepts (term_themes.rs): how its text, its dim text and its
//! sixteen colours read on the background's worst spot, how much of the background may show, and for each thing to
//! change the field, what it is now and a value that passes. The numbers are the page's own (veil.rs).
use crate::term_themes::{Background, Theme};
use crate::veil::{self, blend, contrast, luminance, rgb, to_hex, worst, Rgb, Tones};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};

const BLACK: Rgb = [0.0; 3];
const WHITE: Rgb = [255.0; 3];

/// The sixteen, in their order.
pub const ANSI: [&str; 16] = [
    "black", "red", "green", "yellow", "blue", "magenta", "cyan", "white",
    "brightBlack", "brightRed", "brightGreen", "brightYellow", "brightBlue", "brightMagenta", "brightCyan", "brightWhite",
];
/// omher's own colours, which a theme that leaves one out is drawn with (themes.ts; veil-vectors.test.ts holds them equal).
const OWN: [(&str, &str, &str); 20] = [
    ("foreground", "#d6d9e0", "#272b35"),
    ("background", "#0d0e11", "#ffffff"),
    ("cursor", "#f3f4f6", "#111318"),
    ("cursorAccent", "#0d0e11", "#ffffff"),
    ("black", "#191b20", "#111318"),
    ("red", "#f28286", "#b52b22"),
    ("green", "#5ed49b", "#126d3e"),
    ("yellow", "#e6bc5c", "#705200"),
    ("blue", "#7eaaf8", "#1d52bd"),
    ("magenta", "#d28ce8", "#8d2c8d"),
    ("cyan", "#67cfd8", "#096772"),
    ("white", "#d6d9e0", "#e4e7ec"),
    ("brightBlack", "#767b87", "#656b78"),
    ("brightRed", "#ff9d9f", "#cf3f36"),
    ("brightGreen", "#8ee6b7", "#1d8a52"),
    ("brightYellow", "#f2d27d", "#916b08"),
    ("brightBlue", "#9ec2ff", "#3468d6"),
    ("brightMagenta", "#e4aaf5", "#b32872"),
    ("brightCyan", "#8ce2e8", "#15828e"),
    ("brightWhite", "#f3f4f6", "#ffffff"),
];

/// omher's own selection, with how much of it covers what is behind; one a theme gives covers it whole.
const OWN_SELECTION: [(&str, &str); 2] = [("dark", "#3e424e66"), ("light", "#c0c5d088")];

/// What a program's coloured text needs on the worst spot, WCAG's for large text and signs. Over the background's mean
/// colour omher lifts it further by itself (Settings › Terminal › Contrast).
const COLOUR_CONTRAST: f64 = 3.0;
/// Dim text is drawn at half strength and held to half (xterm's own rule for it).
const DIM_CONTRAST: f64 = veil::BODY_CONTRAST / 2.0;
/// The most a file may say (term_themes.rs).
const MAX_VEIL: u32 = 95;

/// How something reads on the background's worst spot, in hundredths rounded down, and what it needs.
#[derive(Clone, Debug, Serialize)]
pub struct Reading {
    pub contrast: f64,
    pub need: f64,
}
/// How much of the background shows, in percent.
#[derive(Clone, Debug, Serialize)]
pub struct Visible {
    /// by the file
    pub asked: u32,
    /// in omher, which never shows more than `most`
    pub shown: u32,
    pub most: u32,
    /// the most at which every colour reads as it is; None: at no value
    pub every_colour: Option<u32>,
}
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Finding {
    pub field: String,
    pub found: Value,
    pub need: String,
    /// a value that passes; None: none does, and `need` says what else to change
    #[serde(rename = "try")]
    pub try_: Option<Value>,
}
#[derive(Clone, Debug, Serialize)]
pub struct Report {
    pub text: Reading,
    pub dim: Reading,
    pub ansi: Vec<(String, Reading)>,
    /// selected text on the selection
    pub selection: Reading,
    pub cursor: Reading,
    /// the letter under a block cursor
    pub cursor_letter: Reading,
    pub visible: Option<Visible>,
    pub findings: Vec<Finding>,
    /// colours the theme leaves out: omher's own, which follow the person's colour set
    pub assumed: Vec<String>,
}

/// Colour `key` of the theme as it is drawn.
pub fn colour(theme: &Theme, key: &str) -> Rgb {
    let own = OWN.iter().find(|(k, ..)| *k == key).map(|(_, dark, light)| if theme.kind == "light" { *light } else { *dark });
    rgb(theme.colors.get(key).map(String::as_str).or(own).unwrap_or("#000000"))
}

/// The selection's colour, and how much of it covers what is behind.
pub fn selection(theme: &Theme) -> (Rgb, f64) {
    if let Some(given) = theme.colors.get("selectionBackground") {
        return (rgb(given), 1.0);
    }
    let own = OWN_SELECTION.iter().find(|(kind, _)| *kind == theme.kind).map_or("#00000000", |(_, c)| c);
    (rgb(&own[..7]), f64::from(u8::from_str_radix(&own[7..], 16).unwrap_or(0)) / 255.0)
}

/// Dim text on the worst spot: the text at half strength over what is under it.
fn worst_dim(tones: &Tones, bg: Rgb, text: Rgb, veil: f64) -> f64 {
    let spots = if luminance(text) >= luminance(bg) { &tones.bright } else { &tones.dark };
    let read = spots.map(|p| blend(p, bg, veil)).map(|under| contrast(blend(under, text, 0.5), under));
    read[0].min(read[1])
}

/// The veil in force: the file's, or the least the app allows.
pub fn veil_in_force(theme: &Theme, tones: Option<&Tones>) -> f64 {
    let asked = match theme.background {
        Background::Gradient { veil, .. } | Background::Image { veil, .. } => veil,
        Background::None => 1.0,
    };
    tones.map_or(1.0, |t| asked.max(veil::floor(t, colour(theme, "background"), colour(theme, "foreground"))))
}

/// `tones`: the background's. None: there is none, or its picture was not read, and everything is measured on the
/// theme's own colour alone.
pub fn measure(theme: &Theme, tones: Option<&Tones>) -> Report {
    let (bg, fg) = (colour(theme, "background"), colour(theme, "foreground"));
    let is_dark = luminance(fg) >= luminance(bg);
    let plain = Tones { mean: bg, bright: [bg; 2], dark: [bg; 2] };
    let under = tones.unwrap_or(&plain);
    let veil = veil_in_force(theme, tones);
    let asked = tones.and(match theme.background {
        Background::Gradient { veil, .. } | Background::Image { veil, .. } => Some(veil),
        Background::None => None,
    });
    // text on the other side of what is under it (black over a bright spot) reads below 1: that is no contrast at all
    let reading = |contrast: f64, need| Reading { contrast: (contrast.max(1.0) * 100.0).floor() / 100.0, need };
    let away = if is_dark { WHITE } else { BLACK };
    // the nearest colour toward white (black on a light theme) that passes
    let lifted = |c: Rgb, passes: &dyn Fn(Rgb) -> bool| (1..=100).map(|i| to_hex(blend(c, away, f64::from(i) / 100.0))).find(|hex| passes(rgb(hex))).map(Value::from);
    // a little more veil than now, when there is a background
    let covered = |passes: &dyn Fn(f64) -> bool| asked.and_then(|_| (0..=MAX_VEIL).map(|i| f64::from(i) / 100.0).find(|v| *v >= veil && passes(*v)));
    let mut findings = Vec::new();
    let mut say = |field: &str, found: Value, need: String, try_: Option<Value>| findings.push(Finding { field: field.into(), found, need, try_ });

    if is_dark != (theme.kind == "dark") {
        say("kind", json!(theme.kind), "the kind its colours are".into(), Some(json!(if is_dark { "dark" } else { "light" })));
    }
    let (text, dim) = (worst(under, bg, fg, veil), worst_dim(under, bg, fg, veil));
    // a text colour that reads, dim too, under the veil it would get
    let text_passes = |c: Rgb| {
        let v = asked.unwrap_or(1.0).max(tones.map_or(1.0, |t| veil::floor(t, bg, c)));
        worst(under, bg, c, v) >= veil::BODY_CONTRAST && worst_dim(under, bg, c, v) >= DIM_CONTRAST
    };
    if text < veil::BODY_CONTRAST {
        let to = lifted(fg, &text_passes);
        let need = if to.is_some() { "4.5:1".into() } else { format!("4.5:1, which needs a {} colors.background", if is_dark { "darker" } else { "lighter" }) };
        say("colors.foreground", json!(to_hex(fg)), format!("text reads at {:.2}:1 on the worst spot, needs {need}", reading(text, 0.0).contrast), to);
    }
    if let Some(asked) = asked.filter(|a| *a < veil) {
        say("background.veil", json!(asked), format!("shows {}%, but the text reads only up to {}%", percent(asked), percent(veil)), Some(json!(veil)));
    }
    if dim < DIM_CONTRAST && text >= veil::BODY_CONTRAST {
        let need = format!("dim text reads at {:.2}:1 on the worst spot, needs {DIM_CONTRAST}:1", reading(dim, 0.0).contrast);
        match (asked, covered(&|v| worst_dim(under, bg, fg, v) >= DIM_CONTRAST)) {
            (Some(asked), Some(v)) => say("background.veil", json!(asked), need, Some(json!(v))),
            _ => say("colors.foreground", json!(to_hex(fg)), need, lifted(fg, &text_passes)),
        }
    }
    // on a dark theme black stands for the background, on a light one the whites do
    let held = |key: &str| !matches!((is_dark, key), (true, "black") | (false, "white" | "brightWhite"));
    let mut ansi = Vec::new();
    for key in ANSI {
        let c = colour(theme, key);
        let reads = worst(under, bg, c, veil);
        ansi.push((key.to_string(), reading(reads, if held(key) { COLOUR_CONTRAST } else { 0.0 })));
        if held(key) && reads < COLOUR_CONTRAST {
            say(&format!("colors.{key}"), json!(to_hex(c)), format!("reads at {:.2}:1 on the worst spot, needs {COLOUR_CONTRAST}:1", reading(reads, 0.0).contrast), lifted(c, &|c| worst(under, bg, c, veil) >= COLOUR_CONTRAST));
        }
    }
    // what marks a place: selected text, the cursor, and the letter under it
    let (mark, covers) = selection(theme);
    let selected = |c: Rgb, veil: f64| [under.bright, under.dark].concat().iter().map(|p| contrast(c, blend(blend(*p, bg, veil), mark, covers))).fold(f64::INFINITY, f64::min);
    // toward white or black, whichever passes with less
    let either = |c: Rgb, passes: &dyn Fn(Rgb) -> bool| (0..=100).flat_map(|i| [WHITE, BLACK].map(|to| to_hex(blend(c, to, f64::from(i) / 100.0)))).find(|hex| passes(rgb(hex))).map(Value::from);
    let letters = theme.colors.get("selectionForeground").map_or(fg, |c| rgb(c));
    let reads = selected(letters, veil);
    if reads < veil::BODY_CONTRAST {
        say("colors.selectionForeground", json!(to_hex(letters)), format!("selected text reads at {:.2}:1 on the selection, needs 4.5:1", reading(reads, 0.0).contrast), either(letters, &|c| selected(c, veil) >= veil::BODY_CONTRAST));
    }
    let selection = reading(reads, veil::BODY_CONTRAST);
    let (block, letter) = (colour(theme, "cursor"), colour(theme, "cursorAccent"));
    let seen = worst(under, bg, block, veil);
    let shows = |c: Rgb| worst(under, bg, c, veil) >= COLOUR_CONTRAST;
    if seen < COLOUR_CONTRAST {
        say("colors.cursor", json!(to_hex(block)), format!("shows at {:.2}:1 on the worst spot, needs {COLOUR_CONTRAST}:1", reading(seen, 0.0).contrast), lifted(block, &shows));
    }
    if contrast(letter, block) < COLOUR_CONTRAST {
        say("colors.cursorAccent", json!(to_hex(letter)), format!("the letter under the cursor reads at {:.2}:1, needs {COLOUR_CONTRAST}:1", reading(contrast(letter, block), 0.0).contrast), either(letter, &|c| contrast(c, block) >= COLOUR_CONTRAST));
    }
    let every = |v: f64| worst(under, bg, block, v) >= COLOUR_CONTRAST && worst_dim(under, bg, fg, v) >= DIM_CONTRAST && ANSI.iter().filter(|k| held(k)).all(|k| worst(under, bg, colour(theme, k), v) >= COLOUR_CONTRAST);
    let visible = tones.zip(asked).map(|(t, asked)| {
        let floor = veil::floor(t, bg, fg);
        let clear = (0..=MAX_VEIL).map(|i| f64::from(i) / 100.0).find(|v| *v >= floor && every(*v));
        Visible { asked: percent(asked), shown: percent(veil), most: percent(floor), every_colour: clear.map(percent) }
    });
    let assumed = OWN.iter().map(|(k, ..)| *k).filter(|k| !theme.colors.contains_key(*k)).map(str::to_string).collect();
    let (cursor, cursor_letter) = (reading(seen, COLOUR_CONTRAST), reading(contrast(letter, block), COLOUR_CONTRAST));
    Report { text: reading(text, veil::BODY_CONTRAST), dim: reading(dim, DIM_CONTRAST), ansi, selection, cursor, cursor_letter, visible, findings, assumed }
}

fn percent(veil: f64) -> u32 {
    ((1.0 - veil) * 100.0).round() as u32
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::term_themes::validate;

    /// Every colour set, none of them near the background.
    fn full(background: Value) -> Value {
        let mut v = json!({"version": 1, "id": "t", "name": "T", "kind": "dark", "background": background, "colors": {
            "foreground": "#e6edf7", "background": "#0b1020", "cursor": "#ffffff", "cursorAccent": "#0b1020", "selectionBackground": "#2a3a66", "black": "#1a2238", "white": "#d5deea", "brightWhite": "#ffffff"}});
        for (i, k) in ANSI.iter().enumerate().filter(|(i, _)| ![0, 7, 15].contains(i)) {
            v["colors"][k] = json!(["#ffb3b3", "#b3ffcc", "#ffe9a8", "#b8d0ff", "#f0c0ff", "#b0f4ff"][i % 6]);
        }
        v
    }
    fn theme(v: &Value) -> Theme {
        validate(v, "t").unwrap()
    }
    fn look(v: &Value) -> Report {
        let t = theme(v);
        let tones = match &t.background {
            Background::Gradient { from, to, .. } => Some(veil::gradient_tones(rgb(from), rgb(to))),
            _ => None,
        };
        measure(&t, tones.as_ref())
    }
    fn fields(r: &Report) -> Vec<&str> {
        r.findings.iter().map(|f| f.field.as_str()).collect()
    }
    fn set(v: &mut Value, field: &str, to: Value) {
        let (at, key) = field.rsplit_once('.').unwrap_or(("", field));
        let of = if at.is_empty() { v } else { &mut v[at] };
        of[key] = to;
    }

    #[test]
    fn a_readable_theme_has_nothing_to_change() {
        let r = look(&full(json!({"type": "gradient", "from": "#101a3a", "to": "#2a1840", "veil": 0.5})));
        assert_eq!(fields(&r), Vec::<&str>::new());
        assert!(r.text.contrast >= 4.5 && r.ansi.len() == 16);
        assert_eq!(r.visible.as_ref().map(|v| (v.asked, v.shown)), Some((50, 50)));
        assert!(r.assumed.is_empty());
        // without a background there is nothing to show, and the theme's own colour is what the text stands on
        let r = look(&full(json!({"type": "none"})));
        assert!(r.visible.is_none() && r.findings.is_empty());
        assert_eq!(r.text.contrast, (contrast(rgb("#e6edf7"), rgb("#0b1020")) * 100.0).floor() / 100.0);
    }

    #[test]
    fn every_value_it_offers_passes() {
        for (background, change) in [
            (json!({"type": "none"}), ("colors.foreground", json!("#30374a"))),
            (json!({"type": "none"}), ("colors.blue", json!("#1a2a6a"))),
            (json!({"type": "gradient", "from": "#ffffff", "to": "#ff9900", "veil": 0.1}), ("name", json!("Bright"))),
            (json!({"type": "gradient", "from": "#6c48b5", "to": "#a84e73", "veil": 0.2}), ("colors.red", json!("#802020"))),
        ] {
            let mut v = full(background);
            set(&mut v, change.0, change.1);
            let mut turns = 0;
            loop {
                let r = look(&v);
                let Some(f) = r.findings.first() else { break };
                assert!(!f.found.is_null() && !f.need.is_empty(), "{f:?}");
                set(&mut v, &f.field, f.try_.clone().expect("a value"));
                turns += 1;
                assert!(turns < 20, "never done: {:?}", r.findings);
                // what was offered for this field is accepted for it
                assert!(!fields(&look(&v)).contains(&f.field.as_str()) || f.field == "background.veil", "{f:?}");
            }
            assert!(turns > 0);
        }
    }

    #[test]
    fn a_veil_the_app_would_raise_is_said_with_the_most_that_may_show() {
        let r = look(&full(json!({"type": "gradient", "from": "#ffffff", "to": "#ffffff", "veil": 0.1})));
        let v = r.visible.as_ref().unwrap();
        assert_eq!(v.asked, 90);
        assert!(v.shown == v.most && v.most < 60, "{v:?}");
        let f = r.findings.iter().find(|f| f.field == "background.veil").unwrap();
        assert_eq!(f.found, json!(0.1));
        assert!(f.try_.as_ref().unwrap().as_f64().unwrap() * 100.0 >= f64::from(100 - v.most));
        assert!(v.every_colour.is_some_and(|n| n <= v.most));
    }

    #[test]
    fn the_colour_that_stands_for_the_background_is_not_held_to_it() {
        // black on a dark theme, the two whites on a light one
        assert!(look(&full(json!({"type": "none"}))).findings.is_empty());
        let light = json!({"version": 1, "id": "t", "name": "T", "kind": "light"});
        let r = look(&light);
        assert!(!fields(&r).iter().any(|f| f.ends_with("hite")), "{:?}", r.findings);
        // left out: measured as omher's own, and said
        assert!(r.assumed.contains(&"foreground".to_string()) && r.assumed.contains(&"red".to_string()));
    }

    #[test]
    fn omher_s_own_colours_are_the_page_s() {
        let v: Value = serde_json::from_str(include_str!("../../src/sessions/term/veil.vectors.json")).unwrap();
        for (key, dark, light) in OWN {
            assert_eq!((&v["own"]["dark"][key], &v["own"]["light"][key]), (&json!(dark), &json!(light)), "{key}");
        }
        for (kind, c) in OWN_SELECTION {
            assert_eq!(v["own"][kind]["selectionBackground"], json!(c));
        }
    }

    #[test]
    fn a_dark_theme_that_is_light_is_said() {
        let mut v = full(json!({"type": "none"}));
        set(&mut v, "colors.background", json!("#ffffff"));
        set(&mut v, "colors.foreground", json!("#101010"));
        let r = look(&v);
        assert_eq!(r.findings[0].field, "kind");
        assert_eq!(r.findings[0].try_, Some(json!("light")));
    }
}
