//! How a terminal theme's text reads over its background: the page's own maths (src/sessions/term/veil.ts, which says
//! why it is done this way), for the command line, where no page runs. Both are held to veil.vectors.json there.

pub type Rgb = [f64; 3];

/// WCAG's 4.5:1 for body text.
pub const BODY_CONTRAST: f64 = 4.5;

/// A background's mean colour and its brightest and darkest pixels, each by luminance and by luma.
#[derive(Clone, Debug, PartialEq)]
pub struct Tones {
    pub mean: Rgb,
    pub bright: [Rgb; 2],
    pub dark: [Rgb; 2],
}

pub fn channel(v: f64) -> f64 {
    let c = v / 255.0;
    if c <= 0.03928 { c / 12.92 } else { ((c + 0.055) / 1.055).powf(2.4) }
}
pub fn luminance([r, g, b]: Rgb) -> f64 {
    0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)
}

/// WCAG's contrast of two colours.
pub fn contrast(a: Rgb, b: Rgb) -> f64 {
    let (a, b) = (luminance(a), luminance(b));
    (a.max(b) + 0.05) / (a.min(b) + 0.05)
}

/// `#rrggbb` as channels; the caller has checked that it is one.
pub fn rgb(hex: &str) -> Rgb {
    let n = u32::from_str_radix(hex.trim_start_matches('#'), 16).unwrap_or(0);
    [16, 8, 0].map(|shift| f64::from((n >> shift) & 255))
}
pub fn to_hex(c: Rgb) -> String {
    c.iter().fold("#".into(), |s, v| s + &format!("{:02x}", v.round() as u8))
}

/// `over` at `veil` on top of `under`.
pub fn blend(under: Rgb, over: Rgb, veil: f64) -> Rgb {
    std::array::from_fn(|i| under[i] + (over[i] - under[i]) * veil)
}

/// The tones of a picture's pixels; None when there are none.
pub fn tones_of(pixels: impl Iterator<Item = [u8; 3]>) -> Option<Tones> {
    let linear: [f64; 256] = std::array::from_fn(|i| channel(i as f64));
    let mut n = 0u64;
    let mut sum = [0u64; 3];
    // the brightest and the darkest pixel, by luminance and by luma
    let mut best = [-1.0, -1.0, 1e9, 1e9];
    let mut found = [[0u8; 3]; 4];
    for p in pixels {
        n += 1;
        for i in 0..3 {
            sum[i] += u64::from(p[i]);
        }
        let weigh = |of: &dyn Fn(u8) -> f64| 0.2126 * of(p[0]) + 0.7152 * of(p[1]) + 0.0722 * of(p[2]);
        let (lum, luma) = (weigh(&|v| linear[usize::from(v)]), weigh(&f64::from));
        for (i, (v, better)) in [(lum, lum > best[0]), (luma, luma > best[1]), (lum, lum < best[2]), (luma, luma < best[3])].into_iter().enumerate() {
            if better {
                (best[i], found[i]) = (v, p);
            }
        }
    }
    let [a, b, c, d] = found.map(|p| p.map(f64::from));
    (n > 0).then(|| Tones { mean: sum.map(|s| s as f64 / n as f64), bright: [a, b], dark: [c, d] })
}

/// Enough steps to find the darkest point between two colours, which need not be either of them.
const STEPS: u32 = 32;
pub fn gradient_tones(from: Rgb, to: Rgb) -> Tones {
    let at = |i: u32| std::array::from_fn(|k| (from[k] + (to[k] - from[k]) * f64::from(i) / f64::from(STEPS)).round() as u8);
    tones_of((0..=STEPS).map(at)).expect("some steps")
}

/// How well `text` reads on the background's worst spot under the veil. Below 1 it is lost somewhere.
pub fn worst(tones: &Tones, background: Rgb, text: Rgb, veil: f64) -> f64 {
    let light = |c: Rgb| luminance(c) + 0.05;
    let spots = |list: &[Rgb; 2]| list.map(|p| light(blend(p, background, veil)));
    if light(text) >= light(background) {
        let [a, b] = spots(&tones.bright);
        light(text) / a.max(b)
    } else {
        let [a, b] = spots(&tones.dark);
        a.min(b) / light(text)
    }
}

/// The least veil that keeps the theme's text at 4.5:1 everywhere, or a little under its own contrast when that is
/// less, in hundredths. The page raises a theme's veil to it whatever the file says.
pub fn floor(tones: &Tones, background: Rgb, foreground: Rgb) -> f64 {
    let target = (contrast(foreground, background) - 0.6).clamp(1.0, BODY_CONTRAST);
    (0..100).map(|i| f64::from(i) / 100.0).find(|veil| worst(tones, background, foreground, *veil) >= target).unwrap_or(1.0)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::Value;

    fn vectors() -> Value {
        serde_json::from_str(include_str!("../../src/sessions/term/veil.vectors.json")).unwrap()
    }
    fn near(a: f64, b: &Value) {
        assert!((a - b.as_f64().unwrap()).abs() < 1e-9, "{a} and {b}");
    }
    fn hex(v: &Value) -> Rgb {
        rgb(v.as_str().unwrap())
    }

    #[test]
    fn a_contrast_is_the_page_s() {
        for c in vectors()["contrast"].as_array().unwrap() {
            near(contrast(hex(&c["a"]), hex(&c["b"])), &c["ratio"]);
        }
    }

    #[test]
    fn a_background_under_the_veil_is_the_page_s() {
        for c in vectors()["under"].as_array().unwrap() {
            let (bg, fg) = (hex(&c["background"]), hex(&c["foreground"]));
            let tones = match c["gradient"].as_array() {
                Some(g) => gradient_tones(hex(&g[0]), hex(&g[1])),
                None => {
                    let px = c["pixels"].as_array().unwrap().iter().map(|p| std::array::from_fn(|i| p[i].as_u64().unwrap() as u8));
                    tones_of(px).unwrap()
                }
            };
            assert_eq!(floor(&tones, bg, fg), c["floor"].as_f64().unwrap(), "{c}");
            for at in c["at"].as_array().unwrap() {
                let veil = at["veil"].as_f64().unwrap();
                assert_eq!(to_hex(blend(tones.mean, bg, veil)), at["solid"].as_str().unwrap());
                near(worst(&tones, bg, fg, veil), &at["worst"]);
            }
        }
    }

    #[test]
    fn no_pixels_have_no_tones() {
        assert_eq!(tones_of(std::iter::empty()), None);
    }
}
