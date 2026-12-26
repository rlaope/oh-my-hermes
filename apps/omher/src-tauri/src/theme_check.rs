//! What `omher theme check` says of a theme the format accepts (term_themes.rs): how its text, its dim text and its
//! sixteen colours read on the background's worst spot, how much of the background may show, and for each thing to
//! change the field, what it is now and a value that passes. The numbers are the page's own (veil.rs).
use crate::term_themes::{Background, Theme};
use crate::veil::{self, blend, contrast, luminance, rgb, to_hex, Rgb, Tones};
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

/// xterm moves text that reads worse than this on its cell until it does: the page asks for that by itself (look.ts;
/// Settings › Terminal › Minimum contrast, `High`). What a person sees is the text after it, so that is measured. It
/// knows one colour behind the cell, a picture's mean, and does nothing for the cursor, nor for the letter under it
/// where the page draws without the GPU. themes.vectors.json has what both ways of drawing show.
pub const LIFT: f64 = 4.5;
/// What a program's coloured text and the cursor need on the worst spot, WCAG's for large text and signs.
const COLOUR_CONTRAST: f64 = 3.0;
/// Dim text is drawn at half strength, where text that just passes (4.5:1) reads at 1.8 to 2:1. It is faint on purpose:
/// what is under this is fainter than the text's own colour explains.
const DIM_CONTRAST: f64 = 1.8;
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
/// What the numbers take for granted, as the setting is in the page and cannot be read from here.
#[derive(Clone, Debug, Serialize)]
pub struct Lift {
    pub to: f64,
    pub assumes: &'static str,
}
#[derive(Clone, Debug, Serialize)]
pub struct Report {
    pub lift: Lift,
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
    // as the page: the letter under the cursor is the background, unless the theme says another colour
    let given = theme.colors.get(key).or_else(|| if key == "cursorAccent" { theme.colors.get("background") } else { None });
    rgb(given.map(String::as_str).or(own).unwrap_or("#000000"))
}

/// Text `c` as xterm draws it on `cell`: its own steps, a tenth of the way to black or white at a time.
pub fn as_drawn(cell: Rgb, c: Rgb, need: f64) -> Rgb {
    let moved = |darker: bool| {
        let mut c = c;
        while contrast(cell, c) < need && c.iter().any(|v| if darker { *v > 0.0 } else { *v < 255.0 }) {
            c = c.map(|v| if darker { v - (v * 0.1).ceil() } else { (v + ((255.0 - v) * 0.1).ceil()).min(255.0) });
        }
        c
    };
    if contrast(cell, c) >= need {
        return c;
    }
    let darker = luminance(c) < luminance(cell);
    let first = moved(darker);
    if contrast(cell, first) >= need {
        return first;
    }
    let other = moved(!darker);
    if contrast(cell, first) > contrast(cell, other) { first } else { other }
}

/// The colour xterm knows behind plain text: the theme's own, or the background's mean under the veil.
pub fn cell_colour(bg: Rgb, tones: Option<&Tones>, veil: f64) -> Rgb {
    tones.map_or(bg, |t| rgb(&to_hex(blend(t.mean, bg, veil))))
}
/// What fills a selected cell: always opaque, over the colour xterm knows.
pub fn selected_cell(theme: &Theme, cell: Rgb) -> Rgb {
    let (mark, covers) = selection(theme);
    blend(cell, mark, covers).map(f64::round)
}

/// The selection's colour, and how much of it covers what is behind.
fn selection(theme: &Theme) -> (Rgb, f64) {
    if let Some(given) = theme.colors.get("selectionBackground") {
        return (rgb(given), 1.0);
    }
    let own = OWN_SELECTION.iter().find(|(kind, _)| *kind == theme.kind).map_or("#00000000", |(_, c)| c);
    (rgb(&own[..7]), f64::from(u8::from_str_radix(&own[7..], 16).unwrap_or(0)) / 255.0)
}

/// Text on the worst spot, as it is drawn.
fn worst(tones: &Tones, bg: Rgb, text: Rgb, veil: f64) -> f64 {
    veil::worst(tones, bg, as_drawn(cell_colour(bg, Some(tones), veil), text, LIFT), veil)
}
/// Dim text on the worst spot, as it is drawn: at half strength over what is under it.
fn worst_dim(tones: &Tones, bg: Rgb, text: Rgb, veil: f64) -> f64 {
    let text = as_drawn(cell_colour(bg, Some(tones), veil), text, LIFT / 2.0);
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
    // what marks a place: selected text, which the lift always makes readable, the cursor, and the letter under it
    let marked = selected_cell(theme, cell_colour(bg, tones, veil));
    let letters = as_drawn(marked, theme.colors.get("selectionForeground").map_or(fg, |c| rgb(c)), LIFT);
    let selection = reading(contrast(letters, marked), veil::BODY_CONTRAST);
    // toward white or black, whichever passes with less
    let either = |c: Rgb, passes: &dyn Fn(Rgb) -> bool| (0..=100).flat_map(|i| [WHITE, BLACK].map(|to| to_hex(blend(c, to, f64::from(i) / 100.0)))).find(|hex| passes(rgb(hex))).map(Value::from);
    let (block, letter) = (colour(theme, "cursor"), colour(theme, "cursorAccent"));
    let seen = veil::worst(under, bg, block, veil);
    let shows = |c: Rgb| veil::worst(under, bg, c, veil) >= COLOUR_CONTRAST;
    if seen < COLOUR_CONTRAST {
        say("colors.cursor", json!(to_hex(block)), format!("shows at {:.2}:1 on the worst spot, needs {COLOUR_CONTRAST}:1", reading(seen, 0.0).contrast), lifted(block, &shows));
    }
    if contrast(letter, block) < COLOUR_CONTRAST {
        say("colors.cursorAccent", json!(to_hex(letter)), format!("the letter under the cursor reads at {:.2}:1, needs {COLOUR_CONTRAST}:1", reading(contrast(letter, block), 0.0).contrast), either(letter, &|c| contrast(c, block) >= COLOUR_CONTRAST));
    }
    let every = |v: f64| veil::worst(under, bg, block, v) >= COLOUR_CONTRAST && worst_dim(under, bg, fg, v) >= DIM_CONTRAST && ANSI.iter().filter(|k| held(k)).all(|k| worst(under, bg, colour(theme, k), v) >= COLOUR_CONTRAST);
    let visible = tones.zip(asked).map(|(t, asked)| {
        let floor = veil::floor(t, bg, fg);
        let clear = (0..=MAX_VEIL).map(|i| f64::from(i) / 100.0).find(|v| *v >= floor && every(*v));
        Visible { asked: percent(asked), shown: percent(veil), most: percent(floor), every_colour: clear.map(percent) }
    });
    let assumed = OWN.iter().map(|(k, ..)| *k).filter(|k| !theme.colors.contains_key(*k) && !(*k == "cursorAccent" && theme.colors.contains_key("background"))).map(str::to_string).collect();
    let (cursor, cursor_letter) = (reading(seen, COLOUR_CONTRAST), reading(contrast(letter, block), COLOUR_CONTRAST));
    let lift = Lift { to: LIFT, assumes: "Settings > Terminal > Minimum contrast: High, omher's default" };
    Report { lift, text: reading(text, veil::BODY_CONTRAST), dim: reading(dim, DIM_CONTRAST), ansi, selection, cursor, cursor_letter, visible, findings, assumed }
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
            (json!({"type": "none"}), ("colors.cursor", json!("#30374a"))),
            (json!({"type": "none"}), ("colors.cursorAccent", json!("#f0f4ff"))),
            (json!({"type": "gradient", "from": "#000000", "to": "#5a78b0", "veil": 0.1}), ("colors.blue", json!("#1a2a6a"))),
            (json!({"type": "gradient", "from": "#ffffff", "to": "#ff9900", "veil": 0.1}), ("name", json!("Bright"))),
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
    fn what_the_lift_makes_readable_is_no_finding_and_what_it_cannot_reach_is() {
        let dull = |background: Value| {
            let mut v = full(background);
            set(&mut v, "colors.blue", json!("#1a2a6a"));
            look(&v)
        };
        // on one colour the terminal draws the dull blue as a lighter one
        let r = dull(json!({"type": "none"}));
        assert!(r.findings.is_empty() && r.ansi.iter().all(|(k, c)| k == "black" || c.contrast >= 4.4), "{r:?}");
        // it knows a gradient's mean alone: at the bright end the lighter one is lost all the same
        let r = dull(json!({"type": "gradient", "from": "#000000", "to": "#5a78b0", "veil": 0.1}));
        assert!(fields(&r).contains(&"colors.blue"), "{r:?}");
    }

    /// themes.vectors.json: every theme omher ships, a gradient on each side, and what the terminal drew of them
    /// (e2e/term-lift.spec.ts reads it from the screen).
    fn drawn() -> Vec<(Value, Value)> {
        let rows: Vec<Value> = serde_json::from_str(include_str!("../../src/sessions/term/themes.vectors.json")).unwrap();
        let file = |r: &Value| json!({"version": 1, "id": "t", "name": "T", "kind": r["kind"], "colors": r["colors"], "background": r.get("background").cloned().unwrap_or(json!({"type": "none"}))});
        rows.into_iter().map(|r| (file(&r), r)).collect()
    }

    #[test]
    fn text_is_judged_as_the_terminal_draws_it() {
        for (v, row) in drawn() {
            let (t, id) = (theme(&v), row["id"].as_str().unwrap());
            let tones = match &t.background {
                Background::Gradient { from, to, .. } => Some(veil::gradient_tones(rgb(from), rgb(to))),
                _ => None,
            };
            let (text, cell) = (colour(&t, "foreground"), cell_colour(colour(&t, "background"), tones.as_ref(), veil_in_force(&t, tones.as_ref())));
            let marked = selected_cell(&t, cell);
            let same = |what: &str, c: Rgb| {
                let seen = rgb(row["drawn"][what].as_str().unwrap());
                assert!((0..3).all(|i| (seen[i] - c[i]).abs() <= 3.0), "{id}: {what} {c:?}, on the screen {seen:?}");
            };
            // a gradient is another colour under each letter, so what lets it through is compared without one
            if tones.is_none() {
                same("dim", blend(cell, as_drawn(cell, text, LIFT / 2.0), 0.5));
            }
            same("foreground", as_drawn(cell, text, LIFT));
            ANSI.iter().for_each(|k| same(k, as_drawn(cell, colour(&t, k), LIFT)));
            same("selection", marked);
            same("selected", as_drawn(marked, t.colors.get("selectionForeground").map_or(text, |c| rgb(c)), LIFT));
            same("cursor", colour(&t, "cursor"));
            same("cursorLetter", colour(&t, "cursorAccent"));
        }
    }

    #[test]
    fn the_themes_omher_ships_pass_but_for_three_faint_cursors() {
        let shipped: Vec<_> = drawn().into_iter().filter(|(v, r)| v["background"]["type"] == "none" && r["id"] != "all-white").collect();
        assert!(shipped.len() > 30);
        let found: Vec<_> = shipped.iter().flat_map(|(v, r)| look(v).findings.into_iter().map(|f| (r["id"].as_str().unwrap(), f.field))).collect();
        // the cursor itself is drawn as the theme says, and these three stand out less than 3:1 on their background
        let faint = ["rose-pine", "catppuccin-latte", "rose-pine-dawn"].map(|id| (id, "colors.cursor".to_string()));
        assert_eq!(found.iter().filter(|(_, f)| f != "colors.cursorAccent").cloned().collect::<Vec<_>>(), faint);
        // and so does the letter on it, where that is the background's colour
        assert!(found.iter().all(|(id, _)| faint.iter().any(|(f, _)| f == id)), "{found:?}");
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
