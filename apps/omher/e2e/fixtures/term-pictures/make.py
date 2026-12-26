"""Makes the pictures beside it, which hold `omher theme check` (Rust) to what the page draws (term-pictures.spec.ts).
All drawn here, no one else's work. Needs macOS's sips, and jpegtran and cwebp: python3 make.py <this folder> <a temporary folder>"""
import struct, subprocess, sys, zlib, random, os
D, T = sys.argv[1], sys.argv[2]
def chunk(t, b): return struct.pack(">I", len(b)) + t + b + struct.pack(">I", zlib.crc32(t + b))
def png(path, w, h, at, alpha=False):
    n = 4 if alpha else 3
    raw = b"".join(b"\0" + b"".join(bytes(at(x, y)) for x in range(w)) for y in range(h))
    open(path, "wb").write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6 if alpha else 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))
random.seed(4)
W, H = 640, 400
lamps = [(random.randrange(20, W - 20), random.randrange(H // 2, H - 10), random.choice([(255, 214, 120), (230, 240, 255), (255, 90, 160)])) for _ in range(40)]
grid = {}
for x, y, c in lamps:
    for dx in range(-2, 3):
        for dy in range(-2, 3): grid[(x + dx, y + dy)] = c
def night(x, y):
    return grid.get((x, y)) or (8 + 30 * y // H, 10 + 18 * y // H, 34 + 50 * y // H)
png(f"{T}/night.png", W, H, night)
# thin lines on dark, wider than what the page draws: the browser makes it smaller
def lines(x, y): return (205, 215, 225) if x % 90 < 3 else (20, 28, 48)
png(f"{D}/lines-3000.png", 3000, 300, lines)
png(f"{D}/clear.png", 320, 200, lambda x, y: (255, 240, 200, 255 * x // 319), alpha=True)
def sips(*a): subprocess.run(["sips", *a], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

def profile(name, primaries, gamma):
    """A small ICC v2 display profile: three primaries (D50) and one gamma."""
    text = name.encode() + b"\0"
    tags = {b"desc": b"desc" + bytes(4) + struct.pack(">I", len(text)) + text + bytes(78 + 8), b"cprt": b"text" + bytes(4) + b"No copyright\0", b"wtpt": (0.9642, 1.0, 0.8249)}
    tags.update({t: v for t, v in zip((b"rXYZ", b"gXYZ", b"bXYZ"), primaries)})
    tags.update({t: b"curv" + bytes(4) + struct.pack(">IH", 1, round(gamma * 256)) for t in (b"rTRC", b"gTRC", b"bTRC")})
    tags = {t: v if isinstance(v, bytes) else b"XYZ " + bytes(4) + b"".join(struct.pack(">i", round(x * 65536)) for x in v) for t, v in tags.items()}
    at, table, body = 128 + 4 + 12 * len(tags), b"", b""
    for t, v in tags.items():
        v += bytes(-len(v) % 4)
        table += t + struct.pack(">II", at + len(body), len(v)); body += v
    head = bytes(4) + bytes(4) + struct.pack(">I", 0x02100000) + b"mntrRGB XYZ " + struct.pack(">6H", 2026, 1, 1, 0, 0, 0) + b"acsp" + bytes(28) + struct.pack(">3i", 63190, 65536, 54061) + bytes(48)
    whole = head + struct.pack(">I", len(tags)) + table + body
    return struct.pack(">I", len(whole)) + whole[4:]
SRGB = ((0.4361, 0.2225, 0.0139), (0.3851, 0.7169, 0.0971), (0.1431, 0.0606, 0.7141))
WIDE = ((0.6097, 0.3111, 0.0195), (0.2053, 0.6257, 0.0609), (0.1492, 0.0632, 0.7446))
sips("-s", "format", "jpeg", "-s", "formatOptions", "85", f"{T}/night.png", "--out", f"{T}/night.jpg")
sips("-s", "format", "jpeg", "-s", "formatOptions", "85", f"{D}/lines-3000.png", "--out", f"{T}/lines-3000.jpg")
def segments(b):
    out, i = [], 2
    while b[i + 1] != 0xDA:
        n = struct.unpack(">H", b[i + 2:i + 4])[0]; out.append((b[i + 1], b[i:i + 2 + n])); i += 2 + n
    return out, b[i:]
def bare(src, dst, add=b""):
    segs, rest = segments(open(src, "rb").read())
    open(dst, "wb").write(b"\xff\xd8" + add + b"".join(s for m, s in segs if not 0xE1 <= m <= 0xEF) + rest)
def app2(p): b = b"ICC_PROFILE\0\1\1" + p; return b"\xff\xe2" + struct.pack(">H", len(b) + 2) + b
exif = b"Exif\0\0MM\0*\0\0\0\x08\0\x01\x01\x12\0\x03\0\0\0\x01\0\x06\0\0\0\0\0\0"
bare(f"{T}/night.jpg", f"{D}/night.jpg")
bare(f"{T}/lines-3000.jpg", f"{D}/lines-3000.jpg")
bare(f"{T}/night.jpg", f"{D}/night-srgb.jpg", app2(profile("sRGB for a test", SRGB, 2.2)))
bare(f"{T}/night.jpg", f"{D}/night-wide.jpg", app2(profile("Wide for a test", WIDE, 1.2)))
bare(f"{T}/night.jpg", f"{D}/night-turned.jpg", b"\xff\xe1" + struct.pack(">H", len(exif) + 2) + exif)
with open(f"{D}/night-progressive.jpg", "wb") as f: subprocess.run(["jpegtran", "-progressive", f"{D}/night.jpg"], check=True, stdout=f)
with open(f"{D}/night-grey.jpg", "wb") as f: subprocess.run(["jpegtran", "-grayscale", f"{D}/night.jpg"], check=True, stdout=f)
subprocess.run(["cwebp", "-quiet", "-q", "80", f"{T}/night.png", "-o", f"{D}/night.webp"], check=True)
