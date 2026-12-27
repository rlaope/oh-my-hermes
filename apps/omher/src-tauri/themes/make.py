"""Draws the themes that come with omher and writes their folders beside this file.

    uv run --no-project --with pillow --with numpy python apps/omher/src-tauri/themes/make.py

Every picture is computed here, from numbers alone: no photo, no font, nothing of anybody else. A picture is kept dark
(or light) enough for the text to read over most of it, so that little of the background colour has to cover it; see
`omher theme check <id>`.

`made.json` records the pictures and this file as they were when the pictures were drawn. A change here is followed by a
run, or `tests/test_omher_themes.py` fails; another numpy or JPEG encoder may give other bytes, and that is no fault.
The table and `theme_json` need the standard library only, as the test reads them where numpy is not installed.
"""

import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
W, H = 2560, 1600

COLOURS = (
    "foreground background cursor cursorAccent selectionBackground selectionForeground "
    "black red green yellow blue magenta cyan white "
    "brightBlack brightRed brightGreen brightYellow brightBlue brightMagenta brightCyan brightWhite"
).split()

# id, name, kind, veil, the background (a gradient, or the drawing and the height its strip is cut from), the colours
THEMES = (
    ("moonlit-ridge", "Moonlit Ridge", "dark", 0.35, ("moonlit_ridge", 0.47),
     "d9e2ec 0c1522 e9d9a6 0c1522 2c4562 f3f7fb 1c2b3d ee8f8a 8fcaa3 e2c480 86b4ea c6a2e2 7cc8d4 c6d1dd"
     " 8c9db2 ffb0aa b0e0bf f3dba4 aecdf7 dcc1f0 a6e0e8 f1f5fa"),
    ("harbour-lights", "Harbour Lights", "dark", 0.3, ("harbour_lights", 0.53),
     "e4ded5 10151b f0a45c 10151b 3d3a38 faf5ee 232a31 ee8a78 a2c48b e6bd74 8db6cd cf9fbd 86c2bd d2cbc0"
     " a39d96 ffab9b bfdba9 f6d69b aed0e4 e6bfd6 aaddd8 f7f2ea"),
    ("northern-lights", "Northern Lights", "dark", 0.5, ("northern_lights", 0.42),
     "d8e8e4 0a161c 7fe6b8 0a161c 1f4a4c f0faf6 1a2b32 f0908c 84d6a4 dccb86 82b8e6 c3a3e6 74d0cc c3d6d2"
     " 7f9a9a ffb1ac abe9c1 eee0a9 abd1f5 dac2f4 a0e6e1 eefaf6"),
    ("paper-hills", "Paper Hills", "light", 0.55, ("paper_hills", 0.57),
     "2b3437 f5f0e6 b4472a f5f0e6 cfdcd6 1d2527 2b3437 a8321f 2f6a3f 7a5500 23598c 83407f 0f6670 dcd6c9"
     " 5f686a 8e2412 1f5630 654600 174a7a 6d2f6b 08545d ece6d9"),
    ("ember", "Ember", "dark", 0.35, ("#1a1216", "#6a2f22", 170),
     "ecdfd8 171114 ff9a62 171114 503029 fbf2ec 2a2024 f58f7c a9c48a ebbd70 93b3dc d59dc0 86c3bb d8cac2"
     " 9b8a86 ffb09f c5dca8 f9d699 b6cef0 eabbd8 abded6 fbf2ec"),
    ("deep-tide", "Deep Tide", "dark", 0.35, ("#0b1a2e", "#12525c", 175),
     "d7e6ea 0b1722 ffc27a 0b1722 1f4a5a f0f8fa 182936 f2918b 88cfa6 e2c57f 82b7ec c2a5e6 6fcfd3 c2d3d9"
     " 7f98a4 ffb2ac ade4c2 f3dca4 abd0f8 d9c4f3 9fe6e8 eef7f9"),
    ("apricot-dawn", "Apricot Dawn", "light", 0.3, ("#fdf3e7", "#f3b99b", 170),
     "3a2c2a fcf4ea b0402a fcf4ea ecbd9d 2a1e1c 3a2c2a a62c22 3a6630 7c5000 2b5590 85396f 1a636a e6d8ca"
     " 6e5c57 8c1f16 2b5322 664100 1e457a 6f2b5b 0f5158 f3e7da"),
    ("sea-glass", "Sea Glass", "light", 0.3, ("#f1f8f5", "#a9d5cd", 170),
     "22343a f2f8f5 0d6b6a f2f8f5 a3d2c8 16262b 22343a a8312f 23683f 725400 1f5891 7b3f86 086568 d3e0db"
     " 56686c 8d2322 185431 5d4400 16487a 66306f 045255 e4eeea"),
)


def drawing(background):
    """The name of the picture's drawing, None for a gradient."""
    return None if background[0].startswith("#") else background[0]


def theme_json(row) -> str:
    id_, name, kind, veil, background, colours = row
    if drawing(background):
        behind = {"type": "image", "file": "scene.jpg", "fit": "cover", "soften": "none", "veil": veil}
    else:
        behind = {"type": "gradient", "from": background[0], "to": background[1], "angle": background[2], "veil": veil}
    colors = dict(zip(COLOURS, ("#" + c for c in colours.split()), strict=True))
    theme = {"version": 1, "id": id_, "name": name, "author": "omher", "license": "MIT", "kind": kind, "colors": colors, "background": behind}
    return json.dumps(theme, indent=2) + "\n"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Pen:
    """What the drawings share: a canvas of W x H, where x and y run from 0 to 1."""

    def __init__(self, seed: int):
        import numpy as np

        self.np, self.rng = np, np.random.default_rng(seed)
        y, x = np.mgrid[0:H, 0:W].astype(np.float32)
        self.x, self.y = x / W, y / H

    def colour(self, hex_: str):
        return self.np.array([int(hex_[i : i + 2], 16) for i in (1, 3, 5)], self.np.float32)

    def flat(self, hex_: str):
        return self.np.broadcast_to(self.colour(hex_), (H, W, 3))

    def sky(self, *stops):
        """Colours from the top down, each at its height."""
        at = [p for p, _ in stops]
        return self.np.stack([self.np.interp(self.y, at, [self.colour(h)[c] for _, h in stops]) for c in range(3)], axis=2).astype(self.np.float32)

    def mix(self, below, above, much):
        return below * (1 - much[..., None]) + above * much[..., None]

    def away(self, x: float, y: float):
        """How far each point is from (x, y), in heights of the picture."""
        return self.np.hypot((self.x - x) * W / H, self.y - y)

    def line(self, n: int, octaves, fall=0.5):
        """A line of n points that wanders about 0: a wave for each number in `octaves`, the finer the lower."""
        np = self.np
        x, out = np.arange(n) / n, np.zeros(n)
        for waves in octaves:
            knots, xs = self.rng.normal(size=waves + 2), np.linspace(0, 1, waves + 2)
            i = np.clip(np.searchsorted(xs, x, "right") - 1, 0, waves)
            f = (x - xs[i]) / (xs[1] - xs[0])
            f = f * f * (3 - 2 * f)
            out += (knots[i] * (1 - f) + knots[i + 1] * f) * fall ** np.log2(waves)
        return out.astype(np.float32)

    def stars(self, img, count: int, down_to: float, gather: float, light):
        for _ in range(count):
            x, y = self.rng.integers(0, W), int(self.rng.random() ** gather * H * down_to)
            img[y : y + 2, x : x + 2] += self.rng.uniform(*light)

    def ridges(self, img, *layers):
        """Hills one before the other: how low the line is, how far it moves, its colour, the haze at its foot, its waves."""
        np = self.np
        for low, sway, colour, haze, octaves in layers:
            below = self.y - (low - sway * self.line(W, octaves))[None, :]
            body = self.mix(self.flat(colour), self.flat(haze), np.clip(below / 0.32, 0, 1) ** 0.8)
            img = self.mix(img, body, np.clip(below * H / 1.6, 0, 1))
        return img

    def blur(self, img, radius: float):
        from PIL import Image, ImageFilter

        whole = Image.fromarray(self.np.clip(img, 0, 255).astype(self.np.uint8))
        return self.np.asarray(whole.filter(ImageFilter.GaussianBlur(radius))).astype(self.np.float32)


def moonlit_ridge():
    pen = Pen(21)
    np = pen.np
    img = pen.sky((0, "#070d17"), (0.22, "#13233a"), (0.46, "#2f4a66"), (1, "#2f4a66"))
    img += (np.exp(-pen.away(0.74, 0.30) * 3.2) * 22)[..., None] * np.array([0.78, 0.9, 1.0], np.float32)
    pen.stars(img, 170, 0.30, 1.4, (12, 48))
    return pen.ridges(
        img,
        (0.44, 0.075, "#22384f", "#2b445e", (3, 6, 12, 24, 48)),
        (0.57, 0.070, "#172a3e", "#203850", (3, 7, 14, 30, 70)),
        (0.70, 0.060, "#0e1c2c", "#16293c", (4, 9, 20, 45, 100)),
        (0.85, 0.050, "#060c14", "#0a131f", (5, 12, 30, 70, 160)),
    )


def harbour_lights():
    pen = Pen(8)
    np, rng, x, y = pen.np, pen.rng, pen.x, pen.y
    img = pen.sky((0, "#090d12"), (0.5, "#131a22"), (0.60, "#1a2028"), (1, "#0b1015"))
    glow = np.exp(-(((y - 0.55) / 0.085) ** 2))[..., None] * pen.colour("#c9824a") * 0.20
    lamps, count = ("#f0a45c", "#dd7d46", "#86b3c8", "#ecc98f", "#c0503f"), 104
    for i in range(count):
        at, near = (i + rng.random()) / count, rng.random() < 0.24  # one in each part of the width
        size = rng.uniform(0.030, 0.060) if near else rng.uniform(0.008, 0.024)
        height = 0.52 + rng.normal() * (0.095 if near else 0.045)
        light = pen.colour(lamps[rng.choice(5, p=[0.36, 0.2, 0.18, 0.18, 0.08])]) * (rng.uniform(0.10, 0.18) if near else rng.uniform(0.22, 0.55))
        away = pen.away(at, height)
        glow += (np.clip((size - away) / (size * 0.22), 0, 1) * (0.8 + 0.2 * np.clip(away / size, 0, 1)))[..., None] * light
        if not near and i % 3 == 0:  # a third of the far ones reach over the water
            ripple, bend = np.clip(0.55 + 0.6 * pen.line(H, (40, 90, 180)), 0, 1.4)[:, None], 0.006 * pen.line(H, (30, 70))[:, None]
            wide = size * (0.8 + 1.2 * np.clip(y - 0.6, 0, 1))
            path = np.exp(-(((x - at + bend) * W / H / wide) ** 2)) * np.clip((y - 0.58) / 0.09, 0, 1) * np.exp(-np.clip(y - 0.66, 0, 1) / 0.13)
            glow += (path * ripple)[..., None] * light * 0.85
    # where lights meet they stay below what the text reads on, each in its own colour
    top = glow.max(axis=2, keepdims=True) + 1e-3
    glow *= 96 * (1 - np.exp(-top / 96)) / top
    return pen.blur(255 - (255 - img) * (255 - glow) / 255, 4)


def northern_lights():
    pen = Pen(4)
    np, y = pen.np, pen.y
    x = np.arange(W) / W
    img = pen.sky((0, "#060f18"), (0.6, "#0b1c26"), (0.86, "#12303a"))
    curtains = (
        (0.56, 0.085, 0.40, "#4fdc9e", "#2f7fa0", 0.62, 0.4),
        (0.44, 0.060, 0.34, "#46c6a6", "#6a62b8", 0.42, 2.3),
        (0.64, 0.040, 0.24, "#5fe0b0", "#2b6f86", 0.30, 4.0),
    )
    for low, sway, tall, foot, head, light, phase in curtains:
        hem = low + sway * np.sin(x * 6.0 + phase) * (0.6 + 0.4 * np.sin(x * 2.3 + phase)) + 0.02 * pen.line(W, (6, 13)) - 0.12 * (x - 0.5)
        rays = np.clip(0.50 + 0.34 * pen.line(W, (36, 80), 0.8) + 0.16 * pen.line(W, (170, 330), 0.9), 0.05, 1.5)
        much = np.clip(0.65 + 0.55 * pen.line(W, (3, 6)), 0.08, 1.3) * (0.25 + 0.75 * x)
        up = hem[None, :] - y
        fade = np.exp(-np.clip(up, 0, 9) / (tall * (0.6 + 0.5 * rays)[None, :] * 0.42))
        curtain = np.where(up > 0, fade, np.exp(np.clip(up, -9, 0) / 0.012))
        to_head = np.clip(up / tall, 0, 1)[..., None]
        img += (curtain * (rays * much)[None, :])[..., None] * (pen.colour(foot) * (1 - to_head) + pen.colour(head) * to_head) * light
    pen.stars(img, 170, 0.6, 1, (15, 70))
    return pen.ridges(
        pen.blur(img, 1.4),
        (0.83, 0.035, "#0a1b22", "#0b1c23", (4, 9, 20, 50, 120)),
        (0.93, 0.030, "#050d12", "#060f14", (6, 14, 40, 90, 200)),
    )


def paper_hills():
    from PIL import Image

    pen = Pen(33)
    np = pen.np
    img = pen.sky((0, "#f7f3ea"), (0.5, "#f3ece0"), (1, "#ece4d6"))
    away = pen.away(0.72, 0.60)
    img = pen.mix(img, pen.flat("#f2c3a4"), np.exp(-((away / 0.24) ** 2)) * 0.55)  # the light around the sun
    img = pen.mix(img, pen.flat("#eba88a"), 0.75 / (1 + np.exp(np.clip((away - 0.125) / 0.006, -60, 60))))
    img = pen.ridges(
        img,
        (0.60, 0.050, "#d3d9d2", "#efe9dd", (2, 4, 9, 20)),
        (0.70, 0.050, "#b9c7c2", "#e6e4d9", (3, 6, 12, 28)),
        (0.80, 0.045, "#9db3b0", "#d6dbd2", (3, 7, 16, 36)),
        (0.91, 0.040, "#7f9b9b", "#b9c8c3", (4, 9, 22, 50)),
    )
    grain = Image.fromarray(pen.rng.random((400, 640)).astype(np.float32)).resize((W, H), Image.BICUBIC)
    return img + ((np.asarray(grain) - 0.5) * 5)[..., None]


def draw(name: str, strip_at: float, folder: Path) -> None:
    import numpy as np
    from PIL import Image

    img = globals()[name]()
    img = img + np.random.default_rng(9).triangular(-1.1, 0, 1.1, (H, W))[..., None]  # no bands in a slow gradient
    whole = Image.fromarray(np.clip(img, 0, 255).round().astype(np.uint8))
    whole.save(folder / "scene.jpg", quality=84, optimize=True, progressive=True)
    # the part of it that a row in Settings shows
    small = whole.resize((320, 200), Image.LANCZOS)
    top = round(strip_at * 200) - 25
    small.crop((0, top, 320, top + 50)).save(folder / "strip.jpg", quality=82, optimize=True)


def main() -> None:
    pictures = {}
    for row in THEMES:
        folder = HERE / row[0]
        folder.mkdir(exist_ok=True)
        (folder / "theme.json").write_text(theme_json(row), encoding="utf-8", newline="\n")
        if name := drawing(row[4]):
            draw(name, row[4][1], folder)
            pictures |= {f"{row[0]}/{file}": sha256(folder / file) for file in ("scene.jpg", "strip.jpg")}
    made = {"make.py": sha256(Path(__file__)), **pictures}
    (HERE / "made.json").write_text(json.dumps(made, indent=2) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
