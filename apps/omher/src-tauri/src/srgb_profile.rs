//! Whether an ICC colour profile is sRGB, for the pictures of theme_picture.rs. Its name says nothing: only its three
//! primaries and its curves do. One of any other make, tables and rarer kinds included, is not: the picture is then said
//! to be not measured, which is never wrong.
use crate::veil;

/// sRGB's red, green and blue as a profile holds them (XYZ under D50).
const PRIMARIES: [(&[u8; 4], [f64; 3]); 3] = [(b"rXYZ", [0.4361, 0.2225, 0.0139]), (b"gXYZ", [0.3851, 0.7169, 0.0971]), (b"bXYZ", [0.1431, 0.0606, 0.7141])];
/// Rounding between makers of the same profile.
const NEAR: f64 = 0.0005;
/// Of 255: how far a curve may take a tone from sRGB's.
const TONE: f64 = 1.0;

fn u16_at(b: &[u8], at: usize) -> Option<f64> {
    Some(f64::from(u16::from_be_bytes(b.get(at..at.checked_add(2)?)?.try_into().ok()?)))
}
fn u32_at(b: &[u8], at: usize) -> Option<usize> {
    Some(u32::from_be_bytes(b.get(at..at.checked_add(4)?)?.try_into().ok()?) as usize)
}
/// A number with 16 bits behind the point.
fn fixed(b: &[u8], at: usize) -> Option<f64> {
    Some(f64::from(u32_at(b, at)? as u32 as i32) / 65536.0)
}

/// What the curve makes of `x` (0 to 1): light, 0 to 1.
fn light(curve: &[u8], x: f64) -> Option<f64> {
    match curve.get(..4)? {
        b"curv" => match u32_at(curve, 8)? {
            0 => Some(x),
            1 => Some(x.powf(u16_at(curve, 12)? / 256.0)),
            n => {
                let at = x * (n - 1) as f64;
                let value = |i: usize| u16_at(curve, 12usize.checked_add(i.min(n - 1).checked_mul(2)?)?);
                let (low, high) = (value(at as usize)?, value(at as usize + 1)?);
                Some((low + (high - low) * at.fract()) / 65535.0)
            }
        },
        b"para" => {
            let v = |i: usize| fixed(curve, 12 + i * 4);
            // y = (ax + b)^g + e, and below d: y = cx + f; a kind with fewer numbers leaves the later ones out
            let (g, a, b, c, d, e, f) = match u16_at(curve, 8)? as u16 {
                0 => (v(0)?, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0),
                3 => (v(0)?, v(1)?, v(2)?, v(3)?, v(4)?, 0.0, 0.0),
                4 => (v(0)?, v(1)?, v(2)?, v(3)?, v(4)?, v(5)?, v(6)?),
                _ => return None,
            };
            Some(if x >= d { (a * x + b).powf(g) + e } else { c * x + f })
        }
        _ => None,
    }
}

pub fn is_srgb(icc: &[u8]) -> bool {
    matches(icc).unwrap_or(false)
}
fn matches(icc: &[u8]) -> Option<bool> {
    let n = u32_at(icc, 128)?;
    let tag = |name: &[u8]| {
        let at = (0..n.min(100)).map(|i| 132 + i * 12).find(|at| icc.get(*at..at + 4) == Some(name))?;
        let from = u32_at(icc, at + 4)?;
        icc.get(from..from.checked_add(u32_at(icc, at + 8)?)?)
    };
    // colours by a table, or by a number of their own, win over the primaries
    let other = [b"A2B0", b"A2B1", b"A2B2", b"D2B0", b"D2B1", b"D2B2", b"D2B3", b"cicp"].iter().any(|name| tag(*name).is_some());
    if other || icc.get(16..24)? != b"RGB XYZ " {
        return Some(false);
    }
    for (name, want) in PRIMARIES {
        let is = tag(name)?;
        for (i, want) in want.iter().enumerate() {
            if (fixed(is, 8 + i * 4)? - want).abs() > NEAR {
                return Some(false);
            }
        }
    }
    for name in [b"rTRC", b"gTRC", b"bTRC"] {
        let curve = tag(name)?;
        for i in 0..=255 {
            let tone = f64::from(i);
            // in tones around it, as a tone is no even step of light
            let [low, high] = [-TONE, TONE].map(|d| veil::channel((tone + d).clamp(0.0, 255.0)));
            let is = light(curve, tone / 255.0)?;
            if !(low - 1e-4..=high + 1e-4).contains(&is) {
                return Some(false);
            }
        }
    }
    Some(true)
}
