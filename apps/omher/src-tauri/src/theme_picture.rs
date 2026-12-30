//! The pixels of a theme's picture, for `omher theme check` and `preview`, where no page runs. PNG and JPEG are read;
//! a WebP, or a picture whose colours mean something else than sRGB (a colour profile), is not, and that is said, as a
//! guess would call a theme readable that is not. The page draws them all and holds the veil itself.
//!
//! The picture is made smaller and softened as the page does it (src/sessions/term/picture.ts). One drawn as it is
//! has the page's pixels to the last bit; browsers resize, soften, convert colours and blend what is partly clear
//! each in their own way, so the tones of any other are widened by [`SLACK`]: what reads here reads there.
use crate::srgb_profile::is_srgb;
use crate::term_themes::{self, probe, Background, Kind, Theme, MAX_PICTURE_PIXELS, MAX_SIDE};
use crate::theme_check;
use crate::veil::{self, Rgb, Tones};
use std::io::Cursor;
use std::path::Path;

/// The longest side of a softened picture (picture.ts `SOFT_SIDE`).
const SOFT_SIDE: usize = 1280;

/// Enough that no changed picture asked for a thinner veil here than in Chromium or WebKit
/// (e2e/fixtures/term-pictures/page.json, held by `what_reads_here_reads_in_both_browsers`).
const SLACK: f64 = 8.0;

/// Why a picture was not read.
#[derive(Clone, Debug, PartialEq)]
pub enum Unread {
    /// a format or colours this does not read, though omher may draw it
    NotMeasured(String),
    /// damaged
    Broken(String),
}

/// 8-bit sRGB, three bytes a pixel, whatever was clear in it filled with what is behind.
#[derive(Clone, Debug, PartialEq)]
pub struct Picture {
    pub w: usize,
    pub h: usize,
    pub px: Vec<u8>,
    /// the page has the same pixels, not only nearly
    exact: bool,
}

/// What is behind a theme's text: its tones, and the picture as it is drawn with how wide one repeat of it is.
pub struct Under {
    pub tones: Tones,
    pub picture: Option<(Picture, usize)>,
}

/// None: a theme without a background.
pub fn under(home: &Path, theme: &Theme) -> Result<Option<Under>, Unread> {
    match &theme.background {
        Background::None => Ok(None),
        Background::Gradient { from, to, .. } => Ok(Some(Under { tones: veil::gradient_tones(veil::rgb(from), veil::rgb(to)), picture: None })),
        Background::Image { soften, .. } => {
            let bytes = term_themes::picture(home, &theme.id).map_err(broken)?;
            let picture = read(&bytes, theme_check::colour(theme, "background"))?;
            let tile = picture.fitted(MAX_SIDE as usize).0;
            let picture = picture.drawn(soften);
            Ok(Some(Under { tones: picture.tones(), picture: Some((picture, tile)) }))
        }
    }
}

fn broken(why: impl std::fmt::Display) -> Unread {
    Unread::Broken(format!("the picture cannot be read ({why}); save it again as PNG or JPEG"))
}
fn other_colours() -> Unread {
    Unread::NotMeasured("the picture has colours other than sRGB; convert it to an sRGB PNG or JPEG".into())
}

/// The file's colours are sRGB as far as its profile goes, None when it has none. A profile wins over anything else the
/// file says, as in Chromium (WebKit believes an sRGB chunk first). `mark`: what a profile starts with in the file, as
/// one that is there and cannot be read is not the same as none.
fn by_profile(icc: Option<&[u8]>, bytes: &[u8], mark: &[u8]) -> Result<Option<()>, Unread> {
    match icc {
        Some(icc) if is_srgb(icc) => Ok(Some(())),
        None if !bytes.windows(mark.len()).any(|w| w == mark) => Ok(None),
        _ => Err(other_colours()),
    }
}

/// The pixels of a whole PNG or JPEG file. `behind`: what shows through a clear one. The size is looked at first, so a
/// small file cannot ask for more memory than the largest picture a theme may have.
pub fn read(bytes: &[u8], behind: Rgb) -> Result<Picture, Unread> {
    let (kind, w, h) = probe(bytes).ok_or_else(|| broken("not a picture"))?;
    if w == 0 || h == 0 || u64::from(w) * u64::from(h) > MAX_PICTURE_PIXELS {
        return Err(broken("its size"));
    }
    match kind {
        Kind::Png => read_png(bytes, behind),
        Kind::Jpeg => read_jpeg(bytes, w, h),
        Kind::Webp => Err(Unread::NotMeasured("the picture is a WebP; convert it to PNG or JPEG".into())),
    }
}

fn read_jpeg(bytes: &[u8], w: u32, h: u32) -> Result<Picture, Unread> {
    use zune_core::{bytestream::ZCursor, colorspace::ColorSpace, options::DecoderOptions};
    let options = DecoderOptions::default().set_strict_mode(true).set_max_width(w as usize).set_max_height(h as usize).jpeg_set_out_colorspace(ColorSpace::RGB);
    let mut d = zune_jpeg::JpegDecoder::new_with_options(ZCursor::new(bytes), options);
    d.decode_headers().map_err(|e| broken(format!("{e:?}")))?;
    let exact = by_profile(d.icc_profile().as_deref(), bytes, b"ICC_PROFILE\0")?.is_none();
    if !matches!(d.input_colorspace(), Some(ColorSpace::YCbCr | ColorSpace::RGB | ColorSpace::Luma)) {
        return Err(other_colours());
    }
    let turned = d.exif().map_or(1, |e| orientation(e));
    let px = d.decode().map_err(|e| broken(format!("{e:?}")))?;
    let (w, h) = d.dimensions().ok_or_else(|| broken("its size"))?;
    if px.len() != w * h * 3 {
        return Err(broken("its size"));
    }
    Ok(turn(Picture { w, h, px, exact }, turned))
}

fn read_png(bytes: &[u8], behind: Rgb) -> Result<Picture, Unread> {
    let mut d = png::Decoder::new_with_limits(Cursor::new(bytes), png::Limits { bytes: MAX_PICTURE_PIXELS as usize * 4 });
    d.set_transformations(png::Transformations::normalize_to_color8());
    let mut r = d.read_info().map_err(broken)?;
    let info = r.info();
    let near = |v: png::ScaledFloat, to: f32| (v.into_value() - to).abs() < 0.002;
    let exact = by_profile(info.icc_profile.as_deref(), &bytes[..bytes.windows(4).position(|w| w == b"IDAT").unwrap_or(0)], b"iCCP")?.is_none();
    let plain = !exact
        || info.srgb.is_some()
        || info.gama_chunk.is_none_or(|g| near(g, 0.45455))
            && info.chrm_chunk.is_none_or(|c| [(c.red, (0.64, 0.33)), (c.green, (0.3, 0.6)), (c.blue, (0.15, 0.06))].iter().all(|(v, to)| near(v.0, to.0) && near(v.1, to.1)));
    if !plain || info.coding_independent_code_points.is_some() {
        return Err(other_colours());
    }
    let mut out = vec![0; r.output_buffer_size().ok_or_else(|| broken("its size"))?];
    let frame = r.next_frame(&mut out).map_err(broken)?;
    out.truncate(frame.buffer_size());
    r.finish().map_err(broken)?;
    let back = behind.map(|v| v as u32);
    // a browser blends a partly clear pixel up to a step away from the sum below
    let every = match frame.color_type {
        png::ColorType::Rgba => 4,
        png::ColorType::GrayscaleAlpha => 2,
        _ => 0,
    };
    let exact = exact && (every == 0 || out.iter().skip(every - 1).step_by(every).all(|a| matches!(a, 0 | 255)));
    let over = |v: u8, a: u8, i: usize| ((u32::from(v) * u32::from(a) + back[i] * (255 - u32::from(a)) + 127) / 255) as u8;
    let px = match frame.color_type {
        png::ColorType::Rgb => out,
        png::ColorType::Rgba => out.chunks_exact(4).flat_map(|p| [0, 1, 2].map(|i| over(p[i], p[3], i))).collect(),
        png::ColorType::Grayscale => out.iter().flat_map(|v| [*v; 3]).collect(),
        png::ColorType::GrayscaleAlpha => out.chunks_exact(2).flat_map(|p| [0, 1, 2].map(|i| over(p[0], p[1], i))).collect(),
        png::ColorType::Indexed => return Err(broken("its colours")),
    };
    Ok(Picture { w: frame.width as usize, h: frame.height as usize, px, exact })
}

/// EXIF's orientation, 1 to 8: a phone's photo is stored as the sensor saw it, and drawn turned.
fn orientation(exif: &[u8]) -> u8 {
    let big = exif.starts_with(b"MM");
    let number = |at: usize, n: usize| -> Option<usize> {
        let b = exif.get(at..at.checked_add(n)?)?;
        let add = |sum: usize, v: &u8| sum << 8 | usize::from(*v);
        Some(if big { b.iter().fold(0, add) } else { b.iter().rev().fold(0, add) })
    };
    let find = || {
        let list = number(4, 4)?;
        let at = (0..number(list, 2)?).map(|i| list + 2 + i * 12).find(|at| number(*at, 2) == Some(0x0112))?;
        number(at + 8, 2).filter(|v| (1..=8).contains(v))
    };
    find().unwrap_or(1) as u8
}

fn turn(p: Picture, how: u8) -> Picture {
    if how == 1 {
        return p;
    }
    let (w, h) = if how > 4 { (p.h, p.w) } else { (p.w, p.h) };
    let (right, low) = (p.w - 1, p.h - 1);
    let mut px = Vec::with_capacity(p.px.len());
    for y in 0..h {
        for x in 0..w {
            let (sx, sy) = match how {
                2 => (right - x, y),
                3 => (right - x, low - y),
                4 => (x, low - y),
                5 => (y, x),
                6 => (y, low - x),
                7 => (right - y, low - x),
                _ => (right - y, x),
            };
            let at = (sy * p.w + sx) * 3;
            px.extend_from_slice(&p.px[at..at + 3]);
        }
    }
    Picture { w, h, px, ..p }
}

/// The source pixels that make each of `to` out of `n`, with their share: all it covers when smaller, else the two
/// nearest.
fn parts(n: usize, to: usize) -> Vec<Vec<(usize, f32)>> {
    let k = n as f64 / to as f64;
    let part = |i: usize| {
        if k <= 1.0 {
            let at = ((i as f64 + 0.5) * k - 0.5).clamp(0.0, (n - 1) as f64);
            let a = at as usize;
            return vec![(a, (1.0 - at.fract()) as f32), ((a + 1).min(n - 1), at.fract() as f32)];
        }
        let (from, end) = (i as f64 * k, ((i + 1) as f64 * k).min(n as f64));
        (from as usize..(end.ceil() as usize).min(n)).map(|s| (s, ((end.min((s + 1) as f64) - from.max(s as f64)) / k) as f32)).collect()
    };
    (0..to).map(part).collect()
}

impl Picture {
    #[cfg(test)]
    pub fn new(w: usize, h: usize, px: Vec<u8>) -> Picture {
        Picture { w, h, px, exact: true }
    }

    pub fn at(&self, x: usize, y: usize) -> Rgb {
        let at = (y * self.w + x) * 3;
        [self.px[at], self.px[at + 1], self.px[at + 2]].map(f64::from)
    }

    fn resized(self, w: usize, h: usize) -> Picture {
        if (w, h) == (self.w, self.h) {
            return self;
        }
        let (across, down) = (parts(self.w, w), parts(self.h, h));
        let mut px = Vec::with_capacity(w * h * 3);
        for rows in &down {
            let mut row = vec![0f32; self.w * 3];
            for (y, k) in rows {
                for (sum, v) in row.iter_mut().zip(&self.px[y * self.w * 3..(y + 1) * self.w * 3]) {
                    *sum += f32::from(*v) * k;
                }
            }
            for cols in &across {
                for c in 0..3 {
                    px.push(cols.iter().map(|(x, k)| row[x * 3 + c] * k).sum::<f32>().round().clamp(0.0, 255.0) as u8);
                }
            }
        }
        Picture { w, h, px, exact: false }
    }

    /// Its size when no larger than `side` on its longest side (picture.ts `fitWithin`).
    fn fitted(&self, side: usize) -> (usize, usize) {
        let k = (side as f64 / self.w.max(self.h) as f64).min(1.0);
        let to = |n: usize| ((n as f64 * k).round() as usize).max(1);
        (to(self.w), to(self.h))
    }
    fn within(self, side: usize) -> Picture {
        let (w, h) = self.fitted(side);
        self.resized(w, h)
    }

    /// The picture as the page draws it: made smaller, and softened.
    pub fn drawn(self, soften: &str) -> Picture {
        let reach = match soften {
            "light" => 5,
            "strong" => 18,
            _ => return self.within(MAX_SIDE as usize),
        };
        let mut p = self.within(SOFT_SIDE);
        p.blur(reach);
        p.exact = false;
        p
    }

    /// picture.ts `blur`: three box blurs, the edge repeated outward.
    fn blur(&mut self, reach: isize) {
        let (w, h) = (self.w, self.h);
        let mut out = vec![0u8; w.max(h)];
        let mut line = |px: &mut [u8], start: usize, step: usize, n: usize| {
            let at = |i: isize| start + i.clamp(0, n as isize - 1) as usize * step;
            for c in 0..3 {
                let mut sum: i64 = (-reach..=reach).map(|i| i64::from(px[at(i) + c])).sum();
                for (i, v) in out[..n].iter_mut().enumerate() {
                    // a Uint8ClampedArray rounds a half to the even one
                    *v = (sum as f64 / (2 * reach + 1) as f64).round_ties_even() as u8;
                    sum += i64::from(px[at(i as isize + reach + 1) + c]) - i64::from(px[at(i as isize - reach) + c]);
                }
                for (i, v) in out[..n].iter().enumerate() {
                    px[start + i * step + c] = *v;
                }
            }
        };
        for _ in 0..3 {
            (0..h).for_each(|y| line(&mut self.px, y * w * 3, 3, w));
            (0..w).for_each(|x| line(&mut self.px, x * 3, w * 3, h));
        }
    }

    pub fn tones(&self) -> Tones {
        let t = veil::tones_of(self.px.chunks_exact(3).map(|p| [p[0], p[1], p[2]])).expect("a picture has pixels");
        if self.exact {
            return t;
        }
        let by = |list: [Rgb; 2], d: f64| list.map(|c| c.map(|v| (v + d).clamp(0.0, 255.0)));
        Tones { bright: by(t.bright, SLACK), dark: by(t.dark, -SLACK), ..t }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::Value;

    const BG: &str = "#0d0e11";

    fn file(name: &str) -> Vec<u8> {
        std::fs::read(std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../e2e/fixtures/term-pictures").join(name)).unwrap()
    }
    fn page() -> Vec<Value> {
        serde_json::from_slice(&file("page.json")).unwrap()
    }
    fn tones(v: &Value) -> Tones {
        let spots = |k: &str| std::array::from_fn(|i| std::array::from_fn(|c| v[k][i][c].as_f64().unwrap()));
        Tones { mean: [0.0; 3], bright: spots("bright"), dark: spots("dark") }
    }

    #[test]
    fn what_reads_here_reads_in_both_browsers() {
        let mut measured = 0;
        for row in page() {
            let (name, soften) = (row["file"].as_str().unwrap(), row["soften"].as_str().unwrap());
            let Ok(p) = read(&file(name), veil::rgb(BG)) else { continue };
            measured += 1;
            let p = p.drawn(soften);
            for browser in ["chromium", "chromium-x64", "webkit"] {
                // on x64 only where it differs: a picture that is partly clear
                let Some(theirs) = row.get(browser) else { continue };
                assert_eq!(serde_json::json!([p.w, p.h]), theirs["size"], "{name} {soften}");
                if p.exact {
                    assert_eq!((p.tones().bright, p.tones().dark), (tones(theirs).bright, tones(theirs).dark), "{name} {soften} {browser}");
                }
                for (bg, fg) in [(BG, "#d6d9e0"), ("#101820", "#ffffff"), ("#ffffff", "#272b35"), ("#fdf6e3", "#073642")] {
                    let floor = |t: &Tones| veil::floor(t, veil::rgb(bg), veil::rgb(fg));
                    let (ours, page) = (floor(&p.tones()), floor(&tones(theirs)));
                    assert!(ours >= page && ours <= page + 0.12, "{name} {soften} {browser} on {bg}: {ours} here, {page} there");
                }
            }
        }
        assert_eq!(measured, 30);
        assert_eq!(page().iter().filter(|r| r.get("chromium-x64").is_some()).count(), 5);
    }

    #[test]
    fn what_is_not_read_is_said_never_guessed() {
        // a profile's own name and the sRGB chunk beside it say nothing: Chromium draws all four by the profile
        for name in ["night.webp", "night-wide.jpg", "says-linear.png", "says-gamma.png", "chunk-linear.png", "chunk-wide.png"] {
            assert!(matches!(read(&file(name), veil::rgb(BG)), Err(Unread::NotMeasured(_))), "{name}");
        }
        // one that is there but cannot be read is not taken for none
        for (name, mark, at) in [("is-srgb.png", &b"iCCP"[..], 12), ("night-srgb.jpg", b"ICC_PROFILE\0", 12)] {
            let mut bad = file(name);
            let from = bad.windows(mark.len()).position(|w| w == mark).unwrap() + at;
            bad[from] = 9;
            assert!(read(&bad, veil::rgb(BG)).is_err(), "{name}");
        }
    }

    #[test]
    fn a_phone_s_photo_is_turned() {
        let (as_stored, turned) = (read(&file("night.jpg"), [0.0; 3]).unwrap(), read(&file("night-turned.jpg"), [0.0; 3]).unwrap());
        assert_eq!((turned.w, turned.h), (as_stored.h, as_stored.w));
        // orientation 6: the top right corner is the stored top left one
        let at = |p: &Picture, x: usize, y: usize| p.px[(y * p.w + x) * 3..][..3].to_vec();
        assert_eq!(at(&turned, turned.w - 1, 0), at(&as_stored, 0, 0));
        assert_eq!(at(&turned, 0, 10), at(&as_stored, 10, as_stored.h - 1));
        for how in 2..=8 {
            // turned and turned back
            let back = [2, 3, 4, 5, 8, 7, 6][how - 2];
            assert_eq!(turn(turn(as_stored.clone(), how as u8), back), as_stored, "{how}");
        }
    }

    #[test]
    fn a_damaged_file_is_said_and_nothing_panics() {
        for name in ["night.jpg", "night-progressive.jpg", "night-grey.jpg", "night-turned.jpg", "clear.png"] {
            let whole = file(name);
            for cut in (0..whole.len() - 4).step_by(whole.len() / 60) {
                assert!(matches!(read(&whole[..cut], [0.0; 3]), Err(Unread::Broken(_))), "{name} cut at {cut}");
            }
            // one byte changed, all over the file: read or refused, never a crash
            for i in 0..400 {
                let mut bad = whole.clone();
                let at = (i * 7919) % bad.len();
                bad[at] ^= (i % 255 + 1) as u8;
                let _ = read(&bad, [0.0; 3]);
            }
        }
        // a small file that says it is huge asks for no memory
        let mut huge = file("clear.png");
        huge[16..24].copy_from_slice(&[0, 0, 0x7f, 0xff, 0, 0, 0x7f, 0xff]);
        assert!(matches!(read(&huge, [0.0; 3]), Err(Unread::Broken(_))));
    }
}
