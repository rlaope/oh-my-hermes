//! `omher theme preview`: a picture of a terminal in a theme, for an agent that can look at pictures and has no omher
//! window. It draws the sample screen of Settings > Terminal over the theme's background as the page does (backdrop.ts),
//! at two pixels to one, with letters kept as a picture (scripts/theme-preview-letters.mjs): no font is read here, so
//! the letters are JetBrains Mono whatever font the theme names. A program's colours are the theme's own, before omher
//! lifts the ones that are hard to read (Settings > Terminal > Contrast).
use crate::term_themes::{Background, Theme};
use crate::theme_check::{as_drawn, cell_colour, colour, selected_cell, veil_in_force, ANSI, LIFT};
use crate::theme_picture::Under;
use crate::veil::{blend, rgb, Rgb};
use std::io::Cursor;

const SAMPLE: &str = include_str!("../theme-preview/sample.txt");
const LETTERS: &str = include_str!("../theme-preview/letters.txt");
const SHEET: &[u8] = include_bytes!("../theme-preview/letters.png");

const COLS: usize = 100;
const ROWS: usize = 24;
/// One cell, and the space around them all.
const CELL: (usize, usize) = (16, 42);
const PAD: usize = 24;
pub const SIZE: (usize, usize) = (COLS * CELL.0 + 2 * PAD, ROWS * CELL.1 + 2 * PAD);
/// The rows the sample takes. It is drawn twice, so there is text on the upper and the lower part of a picture.
const SAMPLE_ROWS: usize = 10;
/// The selected cells: row, first column, count (look-sample.ts `SAMPLE_SELECT`).
const SELECTED: (usize, usize, usize) = (3, 3, 12);

#[derive(Clone, Copy, Default, PartialEq)]
struct Pen {
    fg: Option<usize>,
    bg: Option<usize>,
    bold: bool,
    dim: bool,
}
struct Cell {
    col: usize,
    row: usize,
    letter: char,
    pen: Pen,
}

/// The sample's cells, and where its cursor ends. It uses colours, one column move and save/restore, nothing else.
fn cells() -> (Vec<Cell>, (usize, usize)) {
    let (mut col, mut row, mut kept, mut pen) = (0, 0, (0, 0), Pen::default());
    let mut out = Vec::new();
    let mut it = SAMPLE.chars();
    while let Some(c) = it.next() {
        match c {
            '\r' => {}
            '\n' => (col, row) = (0, row + 1),
            '\x1b' => match it.next() {
                Some('7') => kept = (col, row),
                Some('8') => (col, row) = kept,
                _ => {
                    let mut code = String::new();
                    let end = loop {
                        match it.next() {
                            Some(c) if !c.is_ascii_alphabetic() => code.push(c),
                            end => break end,
                        }
                    };
                    let numbers = code.split(';').map(|n| n.parse::<usize>().unwrap_or(0));
                    if end == Some('G') {
                        numbers.for_each(|n| col = n - 1);
                    } else {
                        numbers.for_each(|n| match n {
                            0 => pen = Pen::default(),
                            1 => pen.bold = true,
                            2 => pen.dim = true,
                            30..=37 => pen.fg = Some(n - 30),
                            40..=47 => pen.bg = Some(n - 40),
                            100..=107 => pen.bg = Some(n - 92),
                            _ => {}
                        });
                    }
                }
            },
            letter => {
                out.push(Cell { col, row, letter, pen });
                col += 1;
            }
        }
    }
    (out, (col, row))
}

/// The theme's background without its veil, three bytes a pixel.
fn behind(theme: &Theme, under: Option<&Under>) -> Vec<Rgb> {
    let ((w, h), own) = (SIZE, colour(theme, "background"));
    let mut px = vec![own; w * h];
    match (&theme.background, under.and_then(|u| u.picture.as_ref())) {
        (Background::Gradient { from, to, angle, .. }, _) => {
            let (from, to, (sin, cos)) = (rgb(from), rgb(to), (*angle as f64).to_radians().sin_cos());
            let long = w as f64 * sin.abs() + h as f64 * cos.abs();
            for (i, v) in px.iter_mut().enumerate() {
                let (x, y) = ((i % w) as f64 + 0.5 - w as f64 / 2.0, (i / w) as f64 + 0.5 - h as f64 / 2.0);
                *v = blend(from, to, ((x * sin - y * cos) / long + 0.5).clamp(0.0, 1.0));
            }
        }
        (Background::Image { fit, .. }, Some((p, tile))) => {
            let (pw, ph) = (p.w as f64, p.h as f64);
            // pixels here to one of the picture's, and where its corner is
            let k = match fit.as_str() {
                "tile" => 2.0 * *tile as f64 / pw,
                "contain" => (w as f64 / pw).min(h as f64 / ph),
                _ => (w as f64 / pw).max(h as f64 / ph),
            };
            let (left, top) = if fit == "tile" { (0.0, 0.0) } else { ((w as f64 - pw * k) / 2.0, (h as f64 - ph * k) / 2.0) };
            // the means of what each pixel covers, a few looks each way when the picture is larger than here
            let looks = (1.0 / k).ceil().clamp(1.0, 8.0) as usize;
            for (i, v) in px.iter_mut().enumerate() {
                let mut sum = [0.0; 3];
                for look in 0..looks * looks {
                    let part = |n: usize| (n as f64 + 0.5) / looks as f64;
                    let (mut x, mut y) = (((i % w) as f64 + part(look % looks) - left) / k, ((i / w) as f64 + part(look / looks) - top) / k);
                    if fit == "tile" {
                        (x, y) = (x % pw, y % ph);
                    }
                    let c = if x < 0.0 || y < 0.0 || x >= pw || y >= ph { own } else { p.at(x as usize, y as usize) };
                    (0..3).for_each(|n| sum[n] += c[n]);
                }
                *v = sum.map(|n| n / (looks * looks) as f64);
            }
        }
        _ => {}
    }
    px
}

/// The preview as a PNG file. `under`: what theme_picture.rs read behind the text; None: nothing.
pub fn draw(theme: &Theme, under: Option<&Under>) -> Result<Vec<u8>, String> {
    let (w, h) = SIZE;
    let (own, text, veil) = (colour(theme, "background"), colour(theme, "foreground"), veil_in_force(theme, under.map(|u| &u.tones)));
    let mut px: Vec<Rgb> = behind(theme, under).into_iter().map(|c| blend(c, own, veil)).collect();
    let mut fill = |x: usize, y: usize, (w, h): (usize, usize), paint: &dyn Fn(Rgb) -> Rgb| {
        for row in px[y * SIZE.0..].chunks_mut(SIZE.0).take(h) {
            row[x..x + w].iter_mut().for_each(|c| *c = paint(*c));
        }
    };
    let sheet = crate::theme_picture::read(SHEET, [0.0; 3]).map_err(|_| "the letters cannot be read")?;
    let letters: Vec<char> = LETTERS.chars().collect();
    let given = |key: &str| theme.colors.get(key).map(|c| rgb(c));
    // as xterm: a selected cell is opaque, and text is lifted against the one colour it knows behind the cell
    let plain = cell_colour(own, under.map(|u| &u.tones), veil);
    let marked = selected_cell(theme, plain);
    let spot = |col: usize, row: usize| (PAD + col * CELL.0, PAD + row * CELL.1);
    let (cells, cursor) = cells();
    let last = SAMPLE_ROWS;
    for first in [0, last] {
        for c in &cells {
            let (x, y) = spot(c.col, first + c.row);
            let selected = c.row == SELECTED.0 && (SELECTED.1..SELECTED.1 + SELECTED.2).contains(&c.col);
            if let Some(bg) = c.pen.bg {
                fill(x, y, CELL, &|_| colour(theme, ANSI[bg]));
            }
            if selected {
                fill(x, y, CELL, &|_| marked);
            }
            let mut ink = c.pen.fg.map_or(text, |n| colour(theme, ANSI[n + if c.pen.bold { 8 } else { 0 }]));
            if selected {
                ink = given("selectionForeground").unwrap_or(ink);
            }
            let cell = if selected { marked } else { c.pen.bg.map_or(plain, |n| colour(theme, ANSI[n])) };
            ink = as_drawn(cell, ink, if c.pen.dim { LIFT / 2.0 } else { LIFT });
            let strength = if c.pen.dim { 0.5 } else { 1.0 };
            let at = letters.iter().position(|l| *l == c.letter).unwrap_or(0);
            for gy in 0..CELL.1 {
                for gx in 0..CELL.0 {
                    let cover = sheet.at(at * CELL.0 + gx, gy + if c.pen.bold { CELL.1 } else { 0 })[0] / 255.0;
                    if cover > 0.0 {
                        fill(x + gx, y + gy, (1, 1), &|under| blend(under, ink, cover * strength));
                    }
                }
            }
        }
    }
    let (x, y) = spot(cursor.0, last + cursor.1);
    let shape = match theme.cursor_style.as_deref() {
        Some("bar") => (0, (2, CELL.1)),
        Some("underline") => (CELL.1 - 2, (CELL.0, 2)),
        _ => (0, CELL),
    };
    fill(x, y + shape.0, shape.1, &|_| colour(theme, "cursor"));

    let mut file = Cursor::new(Vec::new());
    let mut encoder = png::Encoder::new(&mut file, w as u32, h as u32);
    encoder.set_color(png::ColorType::Rgb);
    let bytes: Vec<u8> = px.iter().flat_map(|c| c.map(|v| v.round() as u8)).collect();
    encoder.write_header().and_then(|mut out| out.write_image_data(&bytes)).map_err(|e| e.to_string())?;
    Ok(file.into_inner())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::term_themes::validate;
    use crate::theme_picture::{read, Picture};
    use serde_json::{json, Value};

    fn theme(background: Value) -> Theme {
        validate(&json!({"version": 1, "id": "t", "name": "T", "kind": "dark", "background": background,
            "colors": {"foreground": "#ffffff", "background": "#000000", "cursor": "#ff0000", "red": "#aa0000", "selectionBackground": "#00ff00"}}), "t").unwrap()
    }
    fn drawn(t: &Theme, under: Option<&Under>) -> Picture {
        read(&draw(t, under).unwrap(), [0.0; 3]).unwrap()
    }
    fn at(p: &Picture, col: usize, row: usize) -> Rgb {
        p.at(PAD + col * CELL.0, PAD + row * CELL.1)
    }

    #[test]
    fn the_sample_is_all_drawn() {
        let (cells, cursor) = cells();
        assert_eq!(cursor, (2, SAMPLE_ROWS - 1));
        assert!(cells.iter().all(|c| c.col < COLS && c.row < SAMPLE_ROWS && LETTERS.contains(c.letter)));
        let chosen: String = cells.iter().filter(|c| c.row == SELECTED.0 && (SELECTED.1..SELECTED.1 + SELECTED.2).contains(&c.col)).map(|c| c.letter).collect();
        assert_eq!(chosen, "src/theme.ts");
        let p = drawn(&theme(json!({"type": "none"})), None);
        assert_eq!((p.w, p.h), SIZE);
        assert_eq!(at(&p, 3, 3), rgb("#00ff00"), "the selection");
        assert_eq!(at(&p, 3, 7), rgb("#aa0000"), "a colour block");
        assert_eq!(at(&p, 2, 19), rgb("#ff0000"), "the cursor");
        assert!(p.px.chunks_exact(3).filter(|c| *c == [255, 255, 255]).count() > 1000, "the text");
    }

    #[test]
    fn the_background_is_the_page_s() {
        let gradient = |angle: u32| {
            let t = theme(json!({"type": "gradient", "from": "#000000", "to": "#404040", "angle": angle, "veil": 0.0}));
            let tones = crate::veil::gradient_tones(rgb("#000000"), rgb("#404040"));
            drawn(&t, Some(&Under { tones, picture: None }))
        };
        let (right, down) = (gradient(90), gradient(180));
        assert!(right.at(0, 500)[0] < 2.0 && right.at(SIZE.0 - 1, 500)[0] > 62.0);
        assert!(down.at(5, 0)[0] < 2.0 && down.at(5, SIZE.1 - 1)[0] > 62.0);
        // left half dark blue, right half dark red, far wider than the screen
        let px = (0..400 * 50).flat_map(|i| if i % 400 < 200 { [0, 0, 60] } else { [60, 0, 0] }).collect();
        let picture = Picture::new(400, 50, px);
        let image = |fit: &str| {
            let t = theme(json!({"type": "image", "file": "a.png", "fit": fit, "veil": 0.0}));
            drawn(&t, Some(&Under { tones: picture.tones(), picture: Some((picture.clone(), 400)) }))
        };
        let (cover, contain, tile) = (image("cover"), image("contain"), image("tile"));
        assert_eq!((cover.at(2, 2), cover.at(SIZE.0 - 3, 2)), ([0.0, 0.0, 60.0], [60.0, 0.0, 0.0]));
        assert_eq!((contain.at(2, 2), contain.at(2, SIZE.1 / 2)), ([0.0; 3], [0.0, 0.0, 60.0]));
        assert_eq!((tile.at(2, 2), tile.at(402, 2), tile.at(802, 2)), ([0.0, 0.0, 60.0], [60.0, 0.0, 0.0], [0.0, 0.0, 60.0]));
    }
}
