#!/usr/bin/env python3
"""Builds public/her/nous.vrm and public/her/kami.vrm from VRoid Studio CC0 sample models.

Nous is built from "千駄ヶ谷篠" (Sendagaya Shino) by the VRoid Project (pixiv), released for anyone to use, change and
redistribute with no credit needed (conditions in the file's own VRM meta; copy at
https://opengameart.org/content/vroid-studio-cc0-models). This script reshapes her into a Japanese anime VTuber
bishoujo in pure monochrome ink:
  - gentle bishoujo eye enlargement + soft V-taper jawline + spherical anime face normal transfer
  - smooth arc-length remapped shoulder bob with soft outward-curled ends, clean bangs, and stray wisps removed
  - beveled 3D MToon white headband with bow and ink outline
  - 2x-supersampled Pillow textures: jewel monochrome irises, dual specular catchlights, crisp tapered lashes,
    porcelain skin with soft airbrushed blush, petite nose, delicate lips with gloss dot, mole, and silky angel-ring
    hair highlights
  - anti-aliased monochrome sailor top and tuned MToon outlines/rim lighting

    python3 scripts/her-model.py "/path/to/Sendagaya Shino.vrm" public/her/nous.vrm
    python3 scripts/her-model.py "/path/to/Sakurada Fumiriya.vrm" public/her/kami.vrm kami

With `kami` it builds Kami from Sakurada Fumiriya in monochrome with green eyes, spiked hair, and a black coat.

Needs numpy and Pillow (and ffmpeg for the Kami curve filters). Run again only to change a character.
"""
from __future__ import annotations

import copy
import json
import math
import struct
import subprocess
import sys
import tempfile
from io import BytesIO
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

MAX_TEXTURE = 1024
# Nous hair: sleek cohesive shoulder bob with smooth outward C-curl ends
BOB_ENDS = 0.100
FLIP_OUT, FLIP_UP = 0.018, 0.006
SIDE_ENDS = 0.090
SIDE_FLIP_OUT, SIDE_FLIP_UP = 0.007, 0.0025
FRINGE_WIDER = 1.12
# Angel-ring hair texture vertical span (metres from crown down)
HAIR_SPAN_Y, HAIR_TOP = 0.44, 0.235
# Nous poised anime bishoujo proportions: harmonious head, almond-poised expressive eyes, slender soft V-taper jaw
HEAD_LARGER = 1.05
EYE_BIGGER, EYE_TALLER, EYE_REACH = 0.13, 1.18, 0.036
IRIS_BIGGER = 1.07
CHIN_UP, FACE_LOW = 0.0045, 0.088
JAW_HIGH = 0.068
CHIN_SHADOW = 1.352
COLLAR = {
    "point": 1.178,
    "shoulder": 1.33,
    "wide": 0.122,
    "back": 1.21,
    "open": 1.262,
    "throat": 0.036,
    "neck": (1.345, 0.012),
    "cuff": 0.222,
    "hem": 0.915,
}
BAND_LEAN = math.radians(20)
BAND_HALF_WIDTH = 0.0085

COMPONENT = {5120: ("b", 1), 5121: ("B", 1), 5122: ("h", 2), 5123: ("H", 2), 5125: ("I", 4), 5126: ("f", 4)}
WIDTH = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}


class Glb:
    def __init__(self, path: Path) -> None:
        raw = path.read_bytes()
        n = struct.unpack("<I", raw[12:16])[0]
        self.json = json.loads(raw[20 : 20 + n])
        start = 20 + n + 8
        size = struct.unpack("<I", raw[20 + n : 24 + n])[0]
        self.bin = raw[start : start + size]
        self.views = [self.bin[v.get("byteOffset", 0) : v.get("byteOffset", 0) + v["byteLength"]] for v in self.json["bufferViews"]]

    def read(self, accessor: int) -> np.ndarray:
        a = self.json["accessors"][accessor]
        code, size = COMPONENT[a["componentType"]]
        width = WIDTH[a["type"]]
        view = self.json["bufferViews"][a["bufferView"]]
        data = self.views[a["bufferView"]]
        stride = view.get("byteStride") or size * width
        off = a.get("byteOffset", 0)
        if stride == size * width:
            out = np.frombuffer(data, dtype="<" + code, count=a["count"] * width, offset=off)
        else:
            rows = [np.frombuffer(data, dtype="<" + code, count=width, offset=off + i * stride) for i in range(a["count"])]
            out = np.concatenate(rows)
        return out.reshape(a["count"], width) if width > 1 else out.copy()

    def add_view(self, data: bytes, target: int | None = None) -> int:
        self.views.append(data)
        view: dict = {"buffer": 0, "byteLength": len(data)}
        if target:
            view["target"] = target
        self.json["bufferViews"].append(view)
        return len(self.views) - 1

    def add_accessor(self, array: np.ndarray, kind: str, component: int, target: int | None = None, bounds: bool = False) -> int:
        code, _ = COMPONENT[component]
        data = np.ascontiguousarray(array, dtype="<" + code).tobytes()
        acc: dict = {"bufferView": self.add_view(data, target), "componentType": component, "count": len(array), "type": kind}
        if bounds:
            acc["min"] = [float(x) for x in array.min(axis=0)]
            acc["max"] = [float(x) for x in array.max(axis=0)]
        self.json["accessors"].append(acc)
        return len(self.json["accessors"]) - 1

    def save(self, path: Path) -> None:
        blob = bytearray()
        for view, data in zip(self.json["bufferViews"], self.views):
            while len(blob) % 4:
                blob.append(0)
            view["byteOffset"] = len(blob)
            view["byteLength"] = len(data)
            blob += data
        while len(blob) % 4:
            blob.append(0)
        self.json["buffers"] = [{"byteLength": len(blob)}]
        text = json.dumps(self.json, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        text += b" " * (-len(text) % 4)
        total = 12 + 8 + len(text) + 8 + len(blob)
        path.write_bytes(b"glTF" + struct.pack("<II", 2, total) + struct.pack("<I", len(text)) + b"JSON" + text + struct.pack("<I", len(blob)) + b"BIN\x00" + bytes(blob))


def world_position(g: Glb, node: int) -> np.ndarray:
    parent = {c: i for i, n in enumerate(g.json["nodes"]) for c in n.get("children", [])}
    at = np.zeros(3)
    while node is not None:
        at += np.array(g.json["nodes"][node].get("translation", [0, 0, 0]))
        node = parent.get(node)
    return at


def put(g: Glb, accessor: int, array: np.ndarray) -> None:
    """Writes float vectors back where an accessor keeps them (in place when tightly packed)."""
    a = g.json["accessors"][accessor]
    data = np.ascontiguousarray(array, dtype="<f4").tobytes()
    off = a.get("byteOffset", 0)
    if a["componentType"] == 5126 and not g.json["bufferViews"][a["bufferView"]].get("byteStride"):
        g.views[a["bufferView"]] = g.views[a["bufferView"]][:off] + data + g.views[a["bufferView"]][off + len(data) :]
    else:
        a["bufferView"] = g.add_view(data, 34962)
        a["byteOffset"] = 0
    a["min"] = [float(x) for x in array.min(axis=0)]
    a["max"] = [float(x) for x in array.max(axis=0)]


def png_size(png: bytes) -> tuple[int, int]:
    return struct.unpack(">II", png[16:24])


def open_rgba(png: bytes) -> Image.Image:
    return Image.open(BytesIO(png)).convert("RGBA")


def save_png(im: Image.Image) -> bytes:
    buf = BytesIO()
    im.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def pixels(png: bytes) -> np.ndarray:
    return np.array(open_rgba(png), dtype=np.uint8)


def to_png(rgba: np.ndarray) -> bytes:
    return save_png(Image.fromarray(rgba))


def grey(rgba: list[float], gain: float = 1.0) -> list[float]:
    y = (0.2126 * rgba[0] + 0.7152 * rgba[1] + 0.0722 * rgba[2]) * gain
    return [y, y, y, *rgba[3:]]


def ffmpeg(png: bytes, filters: str) -> bytes:
    with tempfile.TemporaryDirectory() as d:
        src, dst = Path(d) / "in.png", Path(d) / "out.png"
        src.write_bytes(png)
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(src), "-vf", filters, str(dst)], check=True)
        return dst.read_bytes()


def thicker(times: int, ink: int) -> str:
    grow = ",".join(["dilation=threshold0=0:threshold1=0:threshold2=0"] * times)
    return f"format=gbrap,{grow},gblur=sigma=1.3,lutrgb=r={ink}:g={ink}:b={min(255, ink + 4)},format=rgba"


def smoothstep(t: np.ndarray) -> np.ndarray:
    t = np.clip(t, 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


# ---------------------------------------------------------------------------
# 1. Nous Face Sculpting + Spherical Anime Normal Transfer
# ---------------------------------------------------------------------------


def sculpt_face_nous(g: Glb, head_at: np.ndarray) -> None:
    """Reshapes Shino's face to Japanese VTuber bishoujo proportions:
    - gentle vertical-biased eye enlargement with wide smooth falloff (blink/expressions stay aligned)
    - slender soft V-taper anime jawline (removes angular jaw corner without bloating the chin)
    - petite nose tip softening
    - spherical anime normal transfer on Face_00_SKIN for clean 2D-illustration face shading
    """
    j = g.json
    face = next(m for m in j["meshes"] if m["name"].startswith("Face"))
    iris = next(p for p in face["primitives"] if "EyeIris" in j["materials"][p["material"]]["name"])
    at = g.read(iris["attributes"]["POSITION"])[np.unique(g.read(iris["indices"]))].astype(np.float64)
    eyes = [at[at[:, 0] < 0].mean(axis=0)[:2], at[at[:, 0] > 0].mean(axis=0)[:2]]
    eye_y = float(np.mean([e[1] for e in eyes]))

    grown: dict[int, np.ndarray] = {}
    moved: set[int] = set()
    for prim in face["primitives"]:
        base = prim["attributes"]["POSITION"]
        if base not in grown:
            pos = g.read(base).astype(np.float64)
            grow = np.ones(len(pos))
            # Harmonious anime eye enlargement
            for eye in eyes:
                w = np.clip(1.0 - np.linalg.norm(pos[:, :2] - eye, axis=1) / EYE_REACH, 0.0, 1.0)
                k = EYE_BIGGER * smoothstep(w)
                pos[:, 0] = eye[0] + (pos[:, 0] - eye[0]) * (1.0 + k)
                pos[:, 1] = eye[1] + (pos[:, 1] - eye[1]) * (1.0 + EYE_TALLER * k)
                grow += k
            # Enlarge iris & highlight subtly inside the eye socket
            for other in face["primitives"]:
                if other["attributes"]["POSITION"] == base and any(part in j["materials"][other["material"]]["name"] for part in ("EyeIris", "EyeHighlight")):
                    used = np.unique(g.read(other["indices"]))
                    for eye in eyes:
                        mine = used[(pos[used, 0] < 0) == (eye[0] < 0)]
                        pos[mine, :2] = eye + (pos[mine, :2] - eye) * IRIS_BIGGER

            # Gentle youthful lower-face lift
            low = smoothstep((eye_y - pos[:, 1]) / FACE_LOW)
            pos[:, 1] += CHIN_UP * low

            # Soft V-taper anime jawline: smooth teardrop curve from petite rounded chin (16.8mm) to cheek,
            # gently smoothing out the angular jaw corner around +45mm without widening the lower chin
            front = pos[:, 2] < -0.02
            chin_y = float(pos[front & (np.abs(pos[:, 0]) < 0.01), 1].min())
            h = pos[:, 1] - chin_y
            bins = np.arange(0.001, JAW_HIGH, 0.002)
            now = np.maximum.accumulate([np.abs(pos[front & (np.abs(h - b) < 0.003), 0]).max(initial=1e-4) for b in bins])
            u = np.clip(bins / JAW_HIGH, 0.0, 1.0)
            w0 = 0.0174
            w_top = float(now[-1]) * 0.985
            target = w0 + (w_top - w0) * (1.0 - (1.0 - u) ** 1.62)
            ratio = np.clip(target / np.maximum(now, 1e-4), 0.86, 1.15)
            # Smooth ratio along height to guarantee C1 jawline contour
            ratio = np.convolve(np.pad(ratio, 2, mode="edge"), np.ones(5) / 5.0, mode="valid")
            scale = np.interp(h, bins, ratio, left=ratio[0], right=1.0)
            # Apply mainly along the jaw contour so mouth & nose keep exact proportions
            ref_w = np.interp(h, bins, now, left=now[0], right=now[-1])
            edge = np.clip(np.abs(pos[:, 0]) / np.maximum(ref_w, 1e-4), 0.0, 1.0)
            scale = 1.0 + (scale - 1.0) * (edge**1.4)
            depth = smoothstep((-0.005 - pos[:, 2]) / 0.032)
            pos[:, 0] *= np.where((h >= -0.005) & (h < JAW_HIGH), 1.0 + (scale - 1.0) * depth, 1.0)

            # Petite anime nose tip softening (gentle 1.5mm tuck for clean 3/4 profile)
            nose_y = eye_y - 0.037
            nw = np.exp(-((pos[:, 0] / 0.009) ** 2 + ((pos[:, 1] - nose_y) / 0.013) ** 2))
            nw *= smoothstep((-0.092 - pos[:, 2]) / 0.016)
            pos[:, 2] += 0.0015 * nw

            # Tuck the ear mesh cleanly behind the sleek black bob so no jagged white triangle pokes out
            ear = smoothstep((np.abs(pos[:, 0]) - 0.086) / 0.012) * smoothstep((pos[:, 2] + 0.012) / 0.020)
            pos[:, 0] *= 1.0 - 0.22 * ear
            pos[:, 2] += 0.012 * ear

            put(g, base, pos)
            grown[base] = grow

        # Keep blendshape position deltas proportional to the eye enlargement
        for target in prim.get("targets", []):
            delta_at = target.get("POSITION")
            if delta_at is None or delta_at in moved or "sparse" in j["accessors"][delta_at]:
                continue
            moved.add(delta_at)
            delta = g.read(delta_at).astype(np.float64)
            delta[:, 0] *= grown[base]
            delta[:, 1] *= 1.0 + EYE_TALLER * (grown[base] - 1.0)
            put(g, delta_at, delta)

    # Anime spherical normal transfer on Face_00_SKIN (eliminates harsh 3D nose/cheek shadows)
    skin_prims = [p for p in face["primitives"] if "Face_00_SKIN" in j["materials"][p["material"]]["name"]]
    main_skin = max(skin_prims, key=lambda p: j["accessors"][p["indices"]]["count"])
    pos_acc = main_skin["attributes"]["POSITION"]
    nrm_acc = main_skin["attributes"]["NORMAL"]
    pos = g.read(pos_acc).astype(np.float64)
    nrm = g.read(nrm_acc).astype(np.float64)
    used = np.unique(g.read(main_skin["indices"]))
    center = np.array([head_at[0], head_at[1] + 0.056, head_at[2] + 0.004])
    radii = np.array([0.088, 0.106, 0.095])
    rel = (pos[used] - center) / radii
    sp_nrm = rel / np.maximum(np.linalg.norm(rel, axis=1, keepdims=True), 1e-6)
    # Blend strongly on the front face, fading smoothly toward ears/neck/back of skull
    w_front = smoothstep((0.015 - pos[used, 2]) / 0.035) * smoothstep((pos[used, 1] - (head_at[1] - 0.042)) / 0.025)
    blend = 0.78 * w_front[:, None]
    mixed = (1.0 - blend) * nrm[used] + blend * sp_nrm
    mixed /= np.maximum(np.linalg.norm(mixed, axis=1, keepdims=True), 1e-6)
    nrm[used] = mixed
    put(g, nrm_acc, nrm)


# ---------------------------------------------------------------------------
# 2. Clean Salon Bob Hair + Seamless Azimuthal UV + Beveled MToon Headband
# ---------------------------------------------------------------------------


def style_bob_hair(g: Glb, head_at: np.ndarray) -> np.ndarray:
    """Rebuilds Shino's long hair into a sleek Japanese anime shoulder bob:
    - removes stray flyaway side wisps (p43-p45) and unrelated side hairclip (HAIR_02)
    - smoothly remaps hanging strands along vertical span (zero accordion folding or self-intersection)
    - adds graceful outward C/J-curl bob tips and smooth face-framing bangs & side locks
    - projects seamless per-strand azimuthal cylindrical UV so the Angel-Ring highlight wraps 360° cleanly
    """
    j = g.json
    rng = np.random.default_rng(11)
    hair_mesh = next(m for m in j["meshes"] if m["name"].startswith("Hair"))

    # Filter out unrelated side hairclip (HAIR_02) and wild flyaway strands sticking > 13.5cm out at ear height
    kept = []
    for prim in hair_mesh["primitives"]:
        mat_name = j["materials"][prim["material"]]["name"]
        if not mat_name.endswith("HAIR_01"):
            continue
        pos = g.read(prim["attributes"]["POSITION"])
        used = np.unique(g.read(prim["indices"]))
        u = pos[used]
        if np.abs(u[:, 0]).max() > 0.135 and u[:, 1].min() > head_at[1] - 0.12:
            continue
        kept.append(prim)
    hair_mesh["primitives"] = kept

    # Group primitives by shared POSITION buffer (in Shino each buffer can hold multiple strand primitives)
    by_pos: dict[int, list[dict]] = {}
    for prim in kept:
        by_pos.setdefault(prim["attributes"]["POSITION"], []).append(prim)

    points = []
    for pos_acc, prims in by_pos.items():
        pos = g.read(pos_acc).astype(np.float64)
        uv_out = np.zeros((len(pos), 2), dtype=np.float64)
        nrm_acc = prims[0]["attributes"].get("NORMAL")
        nrm = g.read(nrm_acc).astype(np.float64) if nrm_acc is not None else None

        for prim in prims:
            used = np.unique(g.read(prim["indices"]))
            lock = pos[used].copy()
            y_min, y_max = float(lock[:, 1].min()), float(lock[:, 1].max())
            z_min = float(lock[:, 2].min())

            if y_min > head_at[1] + 0.02:
                # Bangs
                if y_min > head_at[1] + 0.072:
                    # Center straight anime bangs: subtly wider, cleanly ending right above upper lashes, gentle forehead curve
                    cx = float(lock[:, 0].mean())
                    lock[:, 0] = cx + (lock[:, 0] - cx) * FRINGE_WIDER
                    frac = np.clip((y_max - lock[:, 1]) / max(y_max - y_min, 1e-4), 0.0, 1.0)
                    # Gently lower tips ~3mm so bangs meet just above lashes without covering eyes
                    lock[:, 1] -= 0.003 * (frac**1.3)
                    # Subtle convex anime bang curve over forehead (clean, no layer intersection)
                    lock[:, 2] -= 0.0012 * np.sin(math.pi * frac)
                else:
                    # Outer temple framing bangs: keep clean and gently hugging
                    frac = np.clip((y_max - lock[:, 1]) / max(y_max - y_min, 1e-4), 0.0, 1.0)
                    lock[:, 2] -= 0.0008 * np.sin(math.pi * frac)
            elif z_min < -0.055:
                # Face-framing hime / side locks: smooth monotonic remap to chin/collarbone bob length
                y_piv = head_at[1] + 0.05
                y_tgt = head_at[1] - SIDE_ENDS + float(rng.uniform(-0.008, 0.010))
                if y_min < y_piv:
                    below = lock[:, 1] < y_piv
                    frac = np.clip((y_piv - lock[:, 1]) / max(y_piv - y_min, 1e-4), 0.0, 1.0)
                    new_y = y_piv - frac * (y_piv - y_tgt)
                    lock[:, 1] = np.where(below, new_y, lock[:, 1])
                    # Gentle outward flick near tip
                    tip = smoothstep((frac - 0.65) / 0.35)
                    out = lock[:, [0, 2]] - head_at[[0, 2]]
                    out /= np.maximum(np.linalg.norm(out, axis=1, keepdims=True), 1e-6)
                    lock[:, [0, 2]] += out * (SIDE_FLIP_OUT * tip)[:, None]
                    lock[:, 1] += SIDE_FLIP_UP * (tip**1.5)
            else:
                # Back hair: cohesive smooth salon bob hem (no random jagged scatter, sleek continuous azimuth contour)
                y_piv = head_at[1] + 0.08
                dx_m = float(lock[:, 0].mean() - head_at[0])
                dz_m = float(lock[:, 2].mean() - head_at[2])
                side_factor = abs(math.sin(math.atan2(dx_m, -dz_m)))
                # Slightly sleeker curve toward sides, uniform clean hem across the back
                y_tgt = head_at[1] - BOB_ENDS + 0.008 * side_factor
                below = lock[:, 1] < y_piv
                frac = np.clip((y_piv - lock[:, 1]) / max(y_piv - y_min, 1e-4), 0.0, 1.0)
                lock[:, 1] = np.where(below, y_piv - frac * (y_piv - y_tgt), lock[:, 1])

                # Sleek salon bob volume + tuck overly flared outer strands + graceful unified outward C-curl at bottom
                out = lock[:, [0, 2]] - head_at[[0, 2]]
                rad = np.linalg.norm(out, axis=1, keepdims=True)
                out_dir = out / np.maximum(rad, 1e-6)
                # Keep back hair cohesive around the head/neck instead of fanning out into separated spiky needles
                max_mid_r = 0.124
                excess = np.maximum(rad[:, 0] - max_mid_r, 0.0) * smoothstep(frac / 0.40) * (1.0 - 0.55 * smoothstep((frac - 0.68) / 0.32))
                lock[:, [0, 2]] -= out_dir * (0.72 * excess)[:, None]
                # Soft bob roundness around ear/cheek height
                lock[:, [0, 2]] += out_dir * (0.008 * np.sin(math.pi * frac))[:, None]
                # Graceful unified outward flick at bob ends (matching Nous reference)
                tip = smoothstep((frac - 0.64) / 0.36)
                lock[:, [0, 2]] += out_dir * (FLIP_OUT * (tip**1.3))[:, None]
                lock[:, 1] += FLIP_UP * (tip**1.8)

            pos[used] = lock
            points.append(lock)

            # Seamless per-strand azimuthal cylindrical UV so the angel ring wraps smoothly 360° with zero seam
            dx = lock[:, 0] - head_at[0]
            dz = lock[:, 2] - head_at[2]
            az = np.arctan2(dx, -dz)
            mean_az = math.atan2(float(np.sin(az).mean()), float(np.cos(az).mean()))
            az_unwrap = mean_az + np.arctan2(np.sin(az - mean_az), np.cos(az - mean_az))
            u = 0.5 + az_unwrap / math.tau
            v = np.clip((head_at[1] + HAIR_TOP - lock[:, 1]) / HAIR_SPAN_Y, 0.0, 1.0)
            uv_out[used, 0] = u
            uv_out[used, 1] = v

            # Smooth outward hair normal blend so cel-shading flows silky over the curved bob
            if nrm is not None:
                c = head_at + np.array([0.0, 0.06, 0.0])
                h_nrm = lock - c
                h_nrm /= np.maximum(np.linalg.norm(h_nrm, axis=1, keepdims=True), 1e-6)
                blended = 0.55 * nrm[used] + 0.45 * h_nrm
                blended /= np.maximum(np.linalg.norm(blended, axis=1, keepdims=True), 1e-6)
                nrm[used] = blended

        put(g, pos_acc, pos)
        if nrm is not None and nrm_acc is not None:
            put(g, nrm_acc, nrm)
        uv_acc = g.add_accessor(uv_out.astype(np.float32), "VEC2", 5126, 34962)
        for prim in prims:
            prim["attributes"]["TEXCOORD_0"] = uv_acc

    # Ensure hair texture sampler uses REPEAT wrapS so azimuthal UV wraps seamlessly
    for tex in j.get("textures", []):
        im_idx = tex.get("source")
        if im_idx is not None and j["images"][im_idx].get("name", "").endswith("Hair_00_01"):
            samplers = j.setdefault("samplers", [])
            samplers.append({"magFilter": 9729, "minFilter": 9987, "wrapS": 10497, "wrapT": 33071})
            tex["sampler"] = len(samplers) - 1

    # Tune hair SpringBones for the shorter shoulder bob: higher stiffness & drag + smaller hitRadius so back strands
    # never collide with chest/shoulder colliders and splay sideways when turning her head
    for bg in j["extensions"]["VRM"].get("secondaryAnimation", {}).get("boneGroups", []):
        bones = bg.get("bones", [])
        if any("HairJoint" in j["nodes"][b].get("name", "") for b in bones):
            bg["stiffiness"] = 1.65
            bg["dragForce"] = 0.72
            bg["gravityPower"] = 0.0
            bg["hitRadius"] = 0.008
            bg["colliderGroups"] = []

    return np.concatenate(points)


def _make_mtoon_material(g: Glb, name: str, color: list[float], shade: list[float], outline: list[float], outline_width: float = 0.11, rim: list[float] | None = None) -> int:
    """Adds a real VRM MToon material with an 8x8 white base texture so custom 3D accessories render with cel shading + ink outline."""
    j = g.json
    vrm = j["extensions"]["VRM"]
    white_png = save_png(Image.new("RGBA", (8, 8), (255, 255, 255, 255)))
    white_view = g.add_view(white_png)
    j["images"].append({"name": f"{name}_Tex", "bufferView": white_view, "mimeType": "image/png"})
    j["textures"].append({"source": len(j["images"]) - 1})
    tex_idx = len(j["textures"]) - 1

    j["materials"].append({
        "name": name,
        "doubleSided": True,
        "pbrMetallicRoughness": {
            "baseColorFactor": color,
            "baseColorTexture": {"index": tex_idx},
            "metallicFactor": 0.0,
            "roughnessFactor": 1.0,
        },
    })
    tpl = copy.deepcopy(next(p for p in vrm["materialProperties"] if "Tops" in p["name"]))
    tpl["name"] = name
    tpl["vectorProperties"]["_Color"] = color
    tpl["vectorProperties"]["_ShadeColor"] = shade
    tpl["vectorProperties"]["_OutlineColor"] = outline
    tpl["vectorProperties"]["_RimColor"] = rim if rim is not None else [0.0, 0.0, 0.0, 1.0]
    tpl["vectorProperties"]["_EmissionColor"] = [0.0, 0.0, 0.0, 1.0]
    tpl["floatProperties"]["_ShadeToony"] = 0.92
    tpl["floatProperties"]["_ShadeShift"] = -0.05
    tpl["floatProperties"]["_RimFresnelPower"] = 4.5
    tpl["floatProperties"]["_RimLift"] = 0.0
    tpl["floatProperties"]["_OutlineWidthMode"] = 1.0
    tpl["floatProperties"]["_OutlineWidth"] = outline_width
    tpl["floatProperties"]["_OutlineLightingMix"] = 0.0
    tpl["floatProperties"]["_CullMode"] = 0.0
    tpl["textureProperties"]["_MainTex"] = tex_idx
    tpl["textureProperties"]["_ShadeTexture"] = tex_idx
    black = next(i for i, im in enumerate(j["images"]) if im.get("name") == "Shader_NoneBlack")
    flat = next(i for i, im in enumerate(j["images"]) if im.get("name") == "Shader_NoneNormal")
    for k in list(tpl["textureProperties"].keys()):
        if k not in ("_MainTex", "_ShadeTexture"):
            tpl["textureProperties"][k] = flat if "Bump" in k else black
    vrm["materialProperties"].append(tpl)
    return len(j["materials"]) - 1


def _append_box(pos: list, nrm: list, uv: list, tri: list, center: np.ndarray, ax: np.ndarray, ay: np.ndarray, az: np.ndarray, sx: float, sy: float, sz: float) -> None:
    """Appends a clean outward-facing 3D box (local axes ax, ay, az; half-extents sx, sy, sz)."""
    faces = [
        (ax, ay, az, sx, sy, sz),
        (-ax, -ay, az, sx, sy, sz),
        (ay, az, ax, sy, sz, sx),
        (-ay, -az, ax, sy, sz, sx),
        (az, ax, ay, sz, sx, sy),
        (-az, -ax, ay, sz, sx, sy),
    ]
    for n, u_ax, v_ax, dn, du, dv in faces:
        base = len(pos)
        for su, sv in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
            pos.append(center + n * dn + u_ax * (su * du) + v_ax * (sv * dv))
            nrm.append(n)
            uv.append([0.5, 0.5])
        tri += [base, base + 1, base + 2, base, base + 2, base + 3]


def _append_disc_housing(pos: list, nrm: list, uv: list, tri: list, center: np.ndarray, out_ax: np.ndarray, up_ax: np.ndarray, fwd_ax: np.ndarray, radius: float, depth: float, segs: int = 28) -> None:
    """Appends a smooth beveled cylindrical headphone earcup aligned along out_ax."""
    # Profile rings from inner pad (z=-depth*0.35) to outer dome cap (z=+depth*0.65)
    rings = [
        (-depth * 0.35, radius * 0.88),
        (-depth * 0.15, radius * 1.00),
        (depth * 0.32, radius * 1.00),
        (depth * 0.55, radius * 0.84),
        (depth * 0.66, radius * 0.45),
    ]
    base_idx = len(pos)
    for z_off, rad in rings:
        for k in range(segs):
            a = k / segs * math.tau
            ca, sa = math.cos(a), math.sin(a)
            radial = fwd_ax * ca + up_ax * sa
            pos.append(center + out_ax * z_off + radial * rad)
            nn = radial * 0.8 + out_ax * (0.6 if z_off > 0 else -0.4)
            nrm.append(nn / np.linalg.norm(nn))
            uv.append([0.5, 0.5])
    # Connect rings
    for ri in range(len(rings) - 1):
        r0 = base_idx + ri * segs
        r1 = base_idx + (ri + 1) * segs
        for k in range(segs):
            k2 = (k + 1) % segs
            tri += [r0 + k, r0 + k2, r1 + k, r0 + k2, r1 + k2, r1 + k]
    # Outer cap center
    cap_c = len(pos)
    pos.append(center + out_ax * (depth * 0.70))
    nrm.append(out_ax)
    uv.append([0.5, 0.5])
    top_ring = base_idx + (len(rings) - 1) * segs
    for k in range(segs):
        k2 = (k + 1) % segs
        tri += [top_ring + k, top_ring + k2, cap_c]


def add_headphones(g: Glb, head: int, head_at: np.ndarray, hair: np.ndarray) -> None:
    """Builds Nous Girl's iconic retro-futuristic over-ear headphones from nous-girl.png:
    - smooth white beveled headband arching snugly over the crown
    - notched mechanical temple clasps / yoke forks above each ear
    - sleek circular jet-black over-ear cups with crisp white crescent highlight arcs
    """
    forward = np.array([0.0, 0.0, -1.0])
    centre = head_at + np.array([0.0, 0.075, 0.0])
    up = np.array([0.0, math.cos(BAND_LEAN), 0.0]) + forward * math.sin(BAND_LEAN)
    normal = np.array([0.0, -math.sin(BAND_LEAN), 0.0]) + forward * math.cos(BAND_LEAN)
    rel = hair.astype(np.float64) - centre
    rel = rel[np.isfinite(rel).all(axis=1) & (np.linalg.norm(rel, axis=1) < 0.2)]

    radius = []
    angles = np.radians(np.linspace(14, 166, 61))
    for t in angles:
        d = np.array([math.cos(t), 0.0, 0.0]) + up * math.sin(t)
        with np.errstate(all="ignore"):
            along = rel @ d
        off = rel - np.outer(along, d)
        near = (np.linalg.norm(off, axis=1) < 0.012) & (along > 0)
        radius.append(float(np.percentile(along[near], 92)) if near.any() else 0.102)
    r = np.array(radius)
    r = np.maximum.reduce([np.concatenate([r[:1], r[:-1]]), r, np.concatenate([r[1:], r[-1:]])])
    r = np.convolve(np.pad(r, 3, mode="edge"), np.ones(7) / 7.0, mode="valid") + 0.0012

    # White parts: smooth arched band + temple clasp collars + white crescent arcs on the black earcups
    w_pos, w_nrm, w_uv, w_tri = [], [], [], []
    # Black parts: fork yokes + circular over-ear headphone housings
    b_pos, b_nrm, b_uv, b_tri = [], [], [], []

    hw = 0.0102
    profile = [
        (-hw, 0.0, -normal),
        (-hw * 0.90, 0.0032, None),
        (0.0, 0.0044, None),
        (hw * 0.90, 0.0032, None),
        (hw, 0.0, normal),
        (0.0, -0.0010, None),
    ]
    n_prof = len(profile)
    for i, (t, rad) in enumerate(zip(angles, r)):
        d = np.array([math.cos(t), 0.0, 0.0]) + up * math.sin(t)
        # Subtle mechanical step near the lower ends (temple clasps)
        end_t = min(i / 6.0, (len(angles) - 1 - i) / 6.0, 1.0)
        end_scale = 0.78 + 0.22 * end_t
        for k, (side, lift, fixed_n) in enumerate(profile):
            p = centre + d * (rad + lift) + normal * (side * end_scale) - head_at
            if fixed_n is not None:
                nn = fixed_n
            elif lift < 0:
                nn = -d
            else:
                nn = d + normal * (side / max(hw, 1e-4) * 0.35)
                nn = nn / np.linalg.norm(nn)
            w_pos.append(p)
            w_nrm.append(nn)
            w_uv.append([i / (len(angles) - 1), k / n_prof])
    for i in range(len(angles) - 1):
        for k in range(n_prof):
            k2 = (k + 1) % n_prof
            a = i * n_prof + k
            b = i * n_prof + k2
            c = (i + 1) * n_prof + k
            d_idx = (i + 1) * n_prof + k2
            w_tri += [a, b, c, b, d_idx, c]

    # Temple clasps + mechanical yokes + circular jet-black earcups + iconic white crescent highlight on both sides
    for side_sign, end_idx in ((1.0, 0), (-1.0, len(angles) - 1)):
        t_end = angles[end_idx]
        d_end = np.array([math.cos(t_end), 0.0, 0.0]) + up * math.sin(t_end)
        end_pt = centre + d_end * (r[end_idx] + 0.002) - head_at

        out_ax = np.array([side_sign, -0.08, -0.10])
        out_ax /= np.linalg.norm(out_ax)
        up_ax = np.array([0.0, 1.0, 0.0])
        fwd_ax = np.cross(up_ax, out_ax)
        fwd_ax /= np.linalg.norm(fwd_ax)
        up_ax = np.cross(out_ax, fwd_ax)
        up_ax /= np.linalg.norm(up_ax)

        # Notched white temple clasp block right at headband end (matching nous-girl.png!)
        _append_box(w_pos, w_nrm, w_uv, w_tri, end_pt + out_ax * 0.001, out_ax, up_ax, fwd_ax, 0.0045, 0.0075, 0.0095)
        # Black yoke connector stepping down into the earcup
        cup_center = np.array([side_sign * 0.100, 0.052, -0.008])
        yoke_mid = 0.5 * (end_pt + cup_center + up_ax * 0.022)
        _append_box(b_pos, b_nrm, b_uv, b_tri, yoke_mid, out_ax, up_ax, fwd_ax, 0.0055, 0.015, 0.0075)
        # Sleek circular jet-black over-ear headphone cup
        _append_disc_housing(b_pos, b_nrm, b_uv, b_tri, cup_center, out_ax, up_ax, fwd_ax, radius=0.035, depth=0.022, segs=28)

        # Iconic bright white curved crescent highlight arc sitting cleanly proud on the outer face of the black earcup (nous-girl.png!)
        arc_angles = np.radians(np.linspace(34, 146, 21))
        arc_r_in, arc_r_out = 0.011, 0.0175
        arc_z = 0.022 * 0.74
        arc_base = len(w_pos)
        for a in arc_angles:
            ca, sa = math.cos(a), math.sin(a)
            radial = fwd_ax * ca + up_ax * sa
            w_pos.append(cup_center + out_ax * arc_z + radial * arc_r_in)
            w_nrm.append(out_ax)
            w_uv.append([0.5, 0.5])
            w_pos.append(cup_center + out_ax * arc_z + radial * arc_r_out)
            w_nrm.append(out_ax)
            w_uv.append([0.5, 0.5])
        for k in range(len(arc_angles) - 1):
            p0 = arc_base + k * 2
            w_tri += [p0, p0 + 1, p0 + 2, p0 + 1, p0 + 3, p0 + 2]
            w_tri += [p0, p0 + 2, p0 + 1, p0 + 1, p0 + 2, p0 + 3]

    w_mat = _make_mtoon_material(g, "NousHeadphones_White", [0.98, 0.98, 0.98, 1.0], [0.82, 0.82, 0.82, 1.0], [0.06, 0.06, 0.06, 1.0], outline_width=0.11)
    b_mat = _make_mtoon_material(g, "NousHeadphones_Black", [0.05, 0.05, 0.05, 1.0], [0.015, 0.015, 0.015, 1.0], [0.02, 0.02, 0.02, 1.0], outline_width=0.10, rim=[0.14, 0.14, 0.14, 1.0])

    j = g.json
    j["meshes"].append({
        "name": "NousHeadphones",
        "primitives": [
            {
                "attributes": {
                    "POSITION": g.add_accessor(np.array(w_pos, dtype=np.float32), "VEC3", 5126, 34962, bounds=True),
                    "NORMAL": g.add_accessor(np.array(w_nrm, dtype=np.float32), "VEC3", 5126, 34962),
                    "TEXCOORD_0": g.add_accessor(np.array(w_uv, dtype=np.float32), "VEC2", 5126, 34962),
                },
                "indices": g.add_accessor(np.array(w_tri, dtype=np.uint16), "SCALAR", 5123, 34963),
                "material": w_mat,
                "mode": 4,
            },
            {
                "attributes": {
                    "POSITION": g.add_accessor(np.array(b_pos, dtype=np.float32), "VEC3", 5126, 34962, bounds=True),
                    "NORMAL": g.add_accessor(np.array(b_nrm, dtype=np.float32), "VEC3", 5126, 34962),
                    "TEXCOORD_0": g.add_accessor(np.array(b_uv, dtype=np.float32), "VEC2", 5126, 34962),
                },
                "indices": g.add_accessor(np.array(b_tri, dtype=np.uint16), "SCALAR", 5123, 34963),
                "material": b_mat,
                "mode": 4,
            },
        ],
    })
    j["nodes"].append({"name": "NousHeadphones", "mesh": len(j["meshes"]) - 1})
    j["nodes"][head].setdefault("children", []).append(len(j["nodes"]) - 1)


def add_tech_collar(g: Glb) -> None:
    """Adds Nous Girl's sleek standing white mock-neck / high tech collar (from nous-girl.png) parented to the neck bone,
    with crisp black ink rim bands at the top edge and base seam."""
    j = g.json
    vrm = j["extensions"]["VRM"]
    neck = next(b["node"] for b in vrm["humanoid"]["humanBones"] if b["bone"] == "neck")
    neck_at = world_position(g, neck)

    # Build a tapered standing mock-neck cylinder from collarbone (y=1.326) up to mid-neck (y=1.384)
    segs = 36
    # Profile rows: (world_y, rx, rz, z_center, is_black_trim)
    rows = [
        (1.324, 0.056, 0.050, 0.008),
        (1.331, 0.052, 0.047, 0.009),
        (1.354, 0.046, 0.044, 0.011),
        (1.378, 0.044, 0.043, 0.012),
        (1.384, 0.043, 0.042, 0.012),
        # Inner bevel lip so top rim has clean thickness
        (1.383, 0.039, 0.038, 0.012),
        (1.355, 0.039, 0.038, 0.012),
    ]
    w_pos, w_nrm, w_uv, w_tri = [], [], [], []
    for ri, (wy, rx, rz, zc) in enumerate(rows):
        v = ri / (len(rows) - 1)
        for k in range(segs + 1):
            u = k / segs
            a = u * math.tau
            x = rx * math.sin(a)
            z = zc - rz * math.cos(a)  # a=0 is front (-z)
            # Subtle retro-anime dip at the very front of the collar
            front_dip = -0.003 * max(0.0, math.cos(a)) ** 2 if ri >= 3 else 0.0
            p = np.array([x, wy + front_dip, z]) - neck_at
            n = np.array([math.sin(a) / rx, 0.12 if ri == 4 else 0.0, -math.cos(a) / rz])
            if ri >= 5:
                n = -n
            n /= np.linalg.norm(n)
            w_pos.append(p)
            w_nrm.append(n)
            w_uv.append([u, v])
    stride = segs + 1
    for ri in range(len(rows) - 1):
        for k in range(segs):
            a = ri * stride + k
            b = a + 1
            c = (ri + 1) * stride + k
            d = c + 1
            w_tri += [a, c, b, b, c, d]

    # Textured white standing collar with crisp black ink rim bands at top & bottom seam + thin vertical front tech seam
    tw, th = 256, 128
    img = np.full((th, tw, 4), 248, dtype=np.uint8)
    img[..., 3] = 255
    # Bottom black ink collar base seam
    img[0:14, :, :3] = 16
    # Subtle thin secondary tech line
    img[22:26, :, :3] = 35
    # Crisp black ink top rim edge
    img[74:86, :, :3] = 16
    # Dark inner collar lining
    img[86:, :, :3] = 32
    # Clean front center clasp line (u=0 / u=1)
    img[14:76, 0:4, :3] = 24
    img[14:76, tw - 4 : tw, :3] = 24

    collar_png = to_png(img)
    c_view = g.add_view(collar_png)
    j["images"].append({"name": "NousCollar_Tex", "bufferView": c_view, "mimeType": "image/png"})
    j["textures"].append({"source": len(j["images"]) - 1})
    tex_idx = len(j["textures"]) - 1

    j["materials"].append({
        "name": "NousTechCollar",
        "doubleSided": True,
        "pbrMetallicRoughness": {
            "baseColorFactor": [1.0, 1.0, 1.0, 1.0],
            "baseColorTexture": {"index": tex_idx},
            "metallicFactor": 0.0,
            "roughnessFactor": 1.0,
        },
    })
    tpl = copy.deepcopy(next(p for p in vrm["materialProperties"] if "Tops" in p["name"]))
    tpl["name"] = "NousTechCollar"
    tpl["vectorProperties"]["_Color"] = [0.99, 0.99, 0.99, 1.0]
    tpl["vectorProperties"]["_ShadeColor"] = [0.82, 0.82, 0.82, 1.0]
    tpl["vectorProperties"]["_OutlineColor"] = [0.06, 0.06, 0.06, 1.0]
    tpl["vectorProperties"]["_RimColor"] = [0.0, 0.0, 0.0, 1.0]
    tpl["vectorProperties"]["_EmissionColor"] = [0.0, 0.0, 0.0, 1.0]
    tpl["floatProperties"]["_ShadeToony"] = 0.92
    tpl["floatProperties"]["_OutlineWidthMode"] = 1.0
    tpl["floatProperties"]["_OutlineWidth"] = 0.10
    tpl["floatProperties"]["_OutlineLightingMix"] = 0.0
    tpl["floatProperties"]["_CullMode"] = 0.0
    tpl["textureProperties"]["_MainTex"] = tex_idx
    tpl["textureProperties"]["_ShadeTexture"] = tex_idx
    black = next(i for i, im in enumerate(j["images"]) if im.get("name") == "Shader_NoneBlack")
    flat = next(i for i, im in enumerate(j["images"]) if im.get("name") == "Shader_NoneNormal")
    for k in list(tpl["textureProperties"].keys()):
        if k not in ("_MainTex", "_ShadeTexture"):
            tpl["textureProperties"][k] = flat if "Bump" in k else black
    vrm["materialProperties"].append(tpl)

    j["meshes"].append({
        "name": "NousTechCollar",
        "primitives": [{
            "attributes": {
                "POSITION": g.add_accessor(np.array(w_pos, dtype=np.float32), "VEC3", 5126, 34962, bounds=True),
                "NORMAL": g.add_accessor(np.array(w_nrm, dtype=np.float32), "VEC3", 5126, 34962),
                "TEXCOORD_0": g.add_accessor(np.array(w_uv, dtype=np.float32), "VEC2", 5126, 34962),
            },
            "indices": g.add_accessor(np.array(w_tri, dtype=np.uint16), "SCALAR", 5123, 34963),
            "material": len(j["materials"]) - 1,
            "mode": 4,
        }],
    })
    j["nodes"].append({"name": "NousTechCollar", "mesh": len(j["meshes"]) - 1})
    j["nodes"][neck].setdefault("children", []).append(len(j["nodes"]) - 1)


# ---------------------------------------------------------------------------
# 3. High-Res Pure Monochrome Japanese Bishoujo Textures (Pillow + NumPy 2x SSAA)
# ---------------------------------------------------------------------------


def _iris_boxes(orig_iris_png: bytes) -> list[tuple[float, float, float, float]]:
    """Finds exact (cx, cy, rx, ry) of left and right irises from Shino's original EyeIris alpha mask."""
    arr = pixels(orig_iris_png)
    h, w = arr.shape[:2]
    alpha = arr[..., 3] > 20
    boxes = []
    for x0, x1 in ((0, w // 2), (w // 2, w)):
        ys, xs = np.nonzero(alpha[:, x0:x1])
        xs = xs + x0
        cx = 0.5 * (xs.min() + xs.max()) / w
        cy = 0.5 * (ys.min() + ys.max()) / h
        rx = 0.5 * (xs.max() - xs.min()) / w
        ry = 0.5 * (ys.max() - ys.min()) / h
        boxes.append((cx, cy, rx, ry))
    return boxes


def paint_eye_iris(orig_iris_png: bytes) -> bytes:
    """2x-supersampled pure monochrome Japanese bishoujo jewel iris:
    deep ink outer limbal ring, upper eyelash shadow gradient, silky radial monochrome fibers,
    crisp vertical-oval pupil, and luminous silver-white lower crescent glow."""
    orig = open_rgba(orig_iris_png)
    tw, th = orig.size
    sw, sh = tw * 2, th * 2
    boxes = _iris_boxes(orig_iris_png)
    orig_alpha = np.array(orig.resize((sw, sh), Image.Resampling.LANCZOS))[..., 3].astype(np.float32) / 255.0

    yy, xx = np.mgrid[0:sh, 0:sw].astype(np.float32)
    xx /= sw
    yy /= sh

    lum = np.full((sh, sw), 20.0, dtype=np.float32)
    for cx, cy, rx, ry in boxes:
        dx = (xx - cx) / max(rx, 1e-4)
        dy = (yy - cy) / max(ry, 1e-4)
        r = np.hypot(dx, dy)
        inside = r < 1.15
        if not inside.any():
            continue
        ang = np.arctan2(dy, dx)

        # Base vertical gradient: deep poised ink upper half -> crisp high-contrast dark slate -> bright silver crescent
        v = np.clip((dy + 1.0) * 0.5, 0.0, 1.0)
        base = 16.0 + 58.0 * (v**1.65)

        # Fine silky radial monochrome striations (36 soft iris fibers)
        fibers = 0.5 + 0.5 * np.cos(ang * 34.0 + 1.5 * np.sin(ang * 7.0))
        fiber_band = np.exp(-((r - 0.56) / 0.28) ** 2)
        base += (fibers - 0.45) * 22.0 * fiber_band * (0.30 + 0.70 * v)

        # Crisp luminous silver-white lower crescent reflection (high-contrast poised jewel gleam)
        cr_dx = dx / 0.64
        cr_dy = (dy - 0.48) / 0.30
        crescent = np.exp(-(cr_dx * cr_dx + cr_dy * cr_dy) * 1.65) * smoothstep((dy - 0.10) / 0.28) * smoothstep((0.92 - r) / 0.16)
        base = base * (1.0 - 0.88 * crescent) + 236.0 * (0.88 * crescent)

        # Delicate bright ring right beneath the pupil for anime sparkle depth
        sub_ring = np.exp(-((r - 0.35) / 0.055) ** 2) * smoothstep((dy - 0.08) / 0.24)
        base = np.maximum(base, 196.0 * sub_ring)

        # Upper eyelash cast shadow (rich glossy jet-black gradient over top 50% of iris)
        top_sh = smoothstep((-dy + 0.06) / 0.46)
        base *= 1.0 - 0.78 * top_sh

        # Deep crisp vertical-oval pupil
        rp = np.hypot(dx / 0.33, (dy + 0.01) / 0.40)
        pupil = smoothstep((1.05 - rp) / 0.20)
        base = base * (1.0 - pupil) + 6.0 * pupil

        # Crisp jet-black outer limbal ring framing the entire iris
        rim = smoothstep((r - 0.78) / 0.14)
        base = base * (1.0 - rim) + 8.0 * rim

        lum = np.where(inside, base, lum)

    g8 = np.clip(lum, 0, 255).astype(np.uint8)
    a8 = np.clip(orig_alpha * 255.0, 0, 255).astype(np.uint8)
    out = np.stack([g8, g8, g8, a8], axis=-1)
    im = Image.fromarray(out).resize((tw, th), Image.Resampling.LANCZOS)
    return save_png(im)


def paint_eye_highlight(orig_iris_png: bytes) -> bytes:
    """2x-supersampled crisp dual/triple Japanese anime eye catchlights aligned to the exact iris centers."""
    tw, th = png_size(orig_iris_png)
    sw, sh = tw * 2, th * 2
    boxes = _iris_boxes(orig_iris_png)

    im = Image.new("RGBA", (sw, sh), (255, 255, 255, 0))
    draw = ImageDraw.Draw(im)
    for cx, cy, rx, ry in boxes:
        cxp, cyp, rxp, ryp = cx * sw, cy * sh, rx * sw, ry * sh
        # Primary bright upper-left tilted oval catchlight
        p1x, p1y = cxp - rxp * 0.34, cyp - ryp * 0.30
        r1x, r1y = rxp * 0.23, ryp * 0.19
        draw.ellipse([p1x - r1x, p1y - r1y, p1x + r1x, p1y + r1y], fill=(255, 255, 255, 248))
        # Secondary crisp lower-right sparkle dot
        p2x, p2y = cxp + rxp * 0.32, cyp + ryp * 0.34
        r2x, r2y = rxp * 0.10, ryp * 0.095
        draw.ellipse([p2x - r2x, p2y - r2y, p2x + r2x, p2y + r2y], fill=(255, 255, 255, 232))
        # Tiny upper-right accent pinpoint
        p3x, p3y = cxp + rxp * 0.36, cyp - ryp * 0.18
        r3x, r3y = rxp * 0.06, ryp * 0.06
        draw.ellipse([p3x - r3x, p3y - r3y, p3x + r3x, p3y + r3y], fill=(255, 255, 255, 215))

    # Subtle 1px soften at 2x so edges look crisp and anti-aliased without fuzziness
    im = im.filter(ImageFilter.GaussianBlur(radius=1.1)).resize((tw, th), Image.Resampling.LANCZOS)
    return save_png(im)


def refine_lash_or_line(orig_png: bytes, boost: float = 1.25, ink: int = 12) -> bytes:
    """Keeps Shino's delicate tapered Japanese anime lash/eyeline silhouette crisp without morphological bloat."""
    arr = pixels(orig_png).astype(np.float32)
    lum = (0.2126 * arr[..., 0] + 0.7152 * arr[..., 1] + 0.0722 * arr[..., 2]) / 255.0
    a = arr[..., 3] / 255.0
    # Darken lash/line stroke to clean ink while preserving delicate feathery alpha tips
    a_new = np.clip((a**0.82) * boost, 0.0, 1.0)
    # Keep tiny subtle lighter double-eyelid highlight where lum was very bright
    g = np.where(lum > 0.72, 195.0, ink + (1.0 - a_new) * 18.0)
    g8 = np.clip(g, 0, 255).astype(np.uint8)
    a8 = np.clip(a_new * 255.0, 0, 255).astype(np.uint8)
    return to_png(np.stack([g8, g8, g8, a8], axis=-1))


def paint_face_skin(g: Glb, orig_face_png: bytes) -> bytes:
    """Creates a clean 1024x1024 pure-monochrome porcelain Japanese bishoujo face texture with 2x SSAA:
    - clean porcelain base retaining gentle ear/socket depth
    - smooth Gaussian-feathered monochrome blush + 3 ultra-fine anti-aliased manga blush hairlines
    - minimal anime nose tip shadow
    - delicate bishoujo mouth with upturned corners, subtle lower-lip shade, and crisp gloss specular dot
    - crisp round beauty mole under the mouth
    - smoothly feathered chin-on-neck shadow
    """
    im_orig = open_rgba(orig_face_png)
    tw, th = min(im_orig.width, MAX_TEXTURE), min(im_orig.height, MAX_TEXTURE)
    if im_orig.size != (tw, th):
        im_orig = im_orig.resize((tw, th), Image.Resampling.LANCZOS)
    arr = np.array(im_orig, dtype=np.float32)
    lum = (0.2126 * arr[..., 0] + 0.7152 * arr[..., 1] + 0.0722 * arr[..., 2]) / 255.0
    # Porcelain monochrome curve: luminous #f9f9f9 skin while keeping delicate socket/ear AO (#d8d8d8..#ececec)
    # Wipe out Shino's baked mouth/nose marks gently by lifting midtones smoothly while preserving ear shading
    porcelain = np.interp(lum, [0.0, 0.38, 0.62, 0.76, 1.0], [180.0, 224.0, 242.0, 250.0, 253.0])
    # Erase Shino's baked mouth & nose marks 100% cleanly (zero ghost lower-lip shadow!)
    yy, xx = np.mgrid[0:th, 0:tw].astype(np.float32)
    mouth_zone = smoothstep(1.0 - np.hypot((xx / tw - 0.5) / 0.14, (yy / th - 0.76) / 0.09))
    nose_zone = smoothstep(1.0 - np.hypot((xx / tw - 0.5) / 0.06, (yy / th - 0.65) / 0.06))
    clear_zone = np.clip(np.maximum(mouth_zone, nose_zone), 0.0, 1.0)
    porcelain = porcelain * (1.0 - clear_zone) + 252.0 * clear_zone

    g8 = np.clip(porcelain, 0, 255).astype(np.uint8)
    base_rgba = np.stack([g8, g8, g8, np.full_like(g8, 255)], axis=-1)

    # Locate exact 3D facial landmarks on the sculpted Face_00_SKIN UV map using FaceMouth's frontmost lip seam
    vrm = g.json["extensions"]["VRM"]
    bind = next(b for grp in vrm["blendShapeMaster"]["blendShapeGroups"] if grp["presetName"] == "a" for b in grp["binds"])
    face = g.json["meshes"][bind["mesh"]]
    skin = max((p for p in face["primitives"] if "Face_00_SKIN" in g.json["materials"][p["material"]]["name"]), key=lambda p: g.json["accessors"][p["indices"]]["count"])
    pos = g.read(skin["attributes"]["POSITION"]).astype(np.float64)
    uv = g.read(skin["attributes"]["TEXCOORD_0"]).astype(np.float64)
    idx = g.read(skin["indices"]).reshape(-1, 3)
    mouth_prim = next(p for p in face["primitives"] if "FaceMouth" in g.json["materials"][p["material"]]["name"])
    mpos = g.read(mouth_prim["attributes"]["POSITION"])[np.unique(g.read(mouth_prim["indices"]))].astype(np.float64)
    front_mouth = mpos[(np.abs(mpos[:, 0]) < 0.008) & (mpos[:, 2] < np.percentile(mpos[:, 2], 15))]
    line_y = float(np.median(front_mouth[:, 1]))
    mid = pos[(np.abs(pos[:, 0]) < 0.004) & (pos[:, 1] > line_y + 0.010) & (pos[:, 1] < line_y + 0.050)]
    nose_y = float(mid[np.argmin(mid[:, 2]), 1])

    sw, sh = tw * 2, th * 2

    def texel(x: float, y: float) -> tuple[float, float] | None:
        best = None
        for tri in idx:
            a, b, c = pos[tri][:, :2]
            m = np.array([b - a, c - a]).T
            if abs(np.linalg.det(m)) < 1e-12:
                continue
            s, t = np.linalg.solve(m, np.array([x, y]) - a)
            if s < -1e-6 or t < -1e-6 or s + t > 1 + 1e-6:
                continue
            z = float(pos[tri][:, 2] @ np.array([1.0 - s - t, s, t]))
            if best is None or z < best[0]:
                uv_pt = uv[tri[0]] * (1.0 - s - t) + uv[tri[1]] * s + uv[tri[2]] * t
                best = (z, (float(uv_pt[0]) * sw, float(uv_pt[1]) * sh))
        return None if best is None else best[1]

    canvas = Image.fromarray(base_rgba).resize((sw, sh), Image.Resampling.LANCZOS)

    # Clean spotless monochrome porcelain cheeks (zero grey blush smudges — true to Nous Research's chic ink style!)
    # 1) Minimal Japanese anime nose (tiny delicate vertical shadow dot + whisper of bridge)
    features = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    fdraw = ImageDraw.Draw(features)
    n_tip = texel(0.0005, nose_y - 0.0028)
    n_top = texel(0.0016, nose_y + 0.0024)
    if n_tip and n_top:
        fdraw.line([n_tip, n_top], fill=(38, 38, 38, 165), width=3)
        fdraw.ellipse([n_tip[0] - 2.6, n_tip[1] - 2.0, n_tip[0] + 2.6, n_tip[1] + 2.0], fill=(28, 28, 28, 195))

    # 4) Clean Japanese anime smile mouth: single delicate curved ink stroke with cute upturned corners (no lipstick/lip fill!)
    lip_pts = []
    for k in range(25):
        u = (k / 24.0) * 2.0 - 1.0  # -1..+1
        x = u * 0.0086
        # Gentle cute anime smile arc curving softly upward toward the corners
        y = line_y + 0.0002 + 0.0019 * (u**2)
        pt = texel(x, y)
        if pt:
            lip_pts.append(pt)
    if len(lip_pts) >= 2:
        for k in range(len(lip_pts) - 1):
            t_mid = abs(((k + 0.5) / (len(lip_pts) - 1)) * 2.0 - 1.0)
            w_px = max(2, round(5.6 * (1.0 - 0.42 * (t_mid**1.5))))
            fdraw.line([lip_pts[k], lip_pts[k + 1]], fill=(14, 14, 14, 246), width=w_px)

    features = features.filter(ImageFilter.GaussianBlur(radius=0.5))
    canvas = Image.alpha_composite(canvas, features)
    canvas = canvas.resize((tw, th), Image.Resampling.LANCZOS)

    # 6) Smooth chin shadow onto the neck portion of Face_00_SKIN
    head_y = float(world_position(g, next(b["node"] for b in vrm["humanoid"]["humanBones"] if b["bone"] == "head"))[1])
    skin_pts = pos[np.unique(g.read(skin["indices"]))]
    chin_z = float(skin_pts[(np.abs(skin_pts[:, 0]) < 0.012) & (skin_pts[:, 1] < head_y - 0.01)][:, 2].min())
    out = paint(g, "Face_00_SKIN", np.array(canvas, dtype=np.uint8), lambda at: chin_shadow(at, chin_z + 0.02, head_y - 0.012))
    return to_png(out)


def paint_hair_ink() -> bytes:
    """2x-supersampled, horizontally tileable Japanese anime monochrome hair texture:
    - lustrous charcoal-black base with fine silky vertical hair-strand shading
    - smooth arched Angel-Ring highlight band with crisp, organically tapered anime light needles
    - subtle silver rim lift near bob ends for 3D depth on both light and dark themes
    """
    tw, th = 1024, 512
    sw, sh = tw * 2, th * 2
    yy, xx = np.mgrid[0:sh, 0:sw].astype(np.float32)
    u = xx / sw  # 0..1 wraps seamlessly 360° around the head (0.5 = front bangs)
    v = yy / sh  # 0 = crown, 1 = bob ends
    phi = u * math.tau

    # Fine multi-octave silky hair strand luminance (strictly periodic in phi -> 100% seamless!)
    rng = np.random.default_rng(42)
    strands = np.zeros(sw, dtype=np.float32)
    for freq, amp in ((18, 0.25), (37, 0.30), (79, 0.25), (143, 0.20)):
        phase = float(rng.uniform(0, math.tau))
        strands += amp * np.sin(freq * phi[0] + phase)
    strands = (strands - strands.min()) / max(strands.max() - strands.min(), 1e-4)

    # Deep glossy jet-black ink base (#050505 -> #0c0c0c) with subtle silky strand depth
    base = (5.0 + 7.0 * strands[None, :]) * (0.75 + 0.25 * smoothstep(v / 0.12))

    # Curved Japanese Anime Angel-Ring Highlight arching cleanly around the head (peaks slightly higher in front bangs)
    ring_center = 0.215 + 0.036 * (1.0 - np.cos(phi - math.pi)) * 0.5  # higher over front (u=0.5), bowing gently to sides/back
    # Subtle tight sheen immediately around the angel ring without washing the hair grey
    dv = v - ring_center
    halo = np.exp(-((dv / 0.038) ** 2))
    base += 18.0 * halo * (0.55 + 0.45 * strands[None, :])

    # Crisp organically tapered anime highlight spindles/needles (like hand-inked Japanese VTuber / ref.jpg gloss!)
    needle = np.zeros((sh, sw), dtype=np.float32)
    n_spindles = 68
    for i in range(n_spindles):
        uc = (i + rng.uniform(-0.22, 0.22)) / n_spindles
        # Skip occasional strands so highlight breaks naturally into manga hair clusters
        if rng.random() < 0.24:
            continue
        # Shortest distance around periodic circle u in [0, 1)
        du = np.abs(((u - uc + 0.5) % 1.0) - 0.5)
        hw = float(rng.uniform(0.0028, 0.0075))
        # Tapered vertical extent: longer downward tail than upward spike (classic anime hair highlight!)
        up_len = float(rng.uniform(0.022, 0.056))
        dn_len = float(rng.uniform(0.034, 0.082))
        vc = float(ring_center[0, int((uc % 1.0) * sw)] + rng.uniform(-0.012, 0.012))
        dv_i = v - vc
        # Diamond/spindle contour: width tapers cleanly to a sharp needle point at top and bottom!
        v_norm = np.where(dv_i < 0, -dv_i / up_len, dv_i / dn_len)
        local_hw = hw * np.maximum(1.0 - v_norm**1.15, 0.0)
        mask = smoothstep((local_hw - du) / max(hw * 0.28, 1e-4)) * (v_norm < 1.0)
        strength = float(rng.uniform(0.75, 1.0))
        needle = np.maximum(needle, mask * strength)

    # Subtle secondary reflection thread right below the main angel ring (keeps hair deep black)
    dv2 = v - (ring_center + 0.088)
    sub_band = np.exp(-((dv2 / 0.011) ** 2)) * smoothstep((strands[None, :] - 0.45) / 0.45) * 0.35
    lum = base * (1.0 - 0.95 * needle) + 248.0 * (0.95 * needle)
    lum = np.maximum(lum, 8.0 + 36.0 * sub_band)

    g8 = np.clip(lum, 0, 255).astype(np.uint8)
    rgba = np.stack([g8, g8, g8, np.full_like(g8, 255)], axis=-1)
    im = Image.fromarray(rgba).resize((tw, th), Image.Resampling.LANCZOS)
    return save_png(im)


def paint(g: Glb, part: str, rgba: np.ndarray, shade) -> np.ndarray:
    """Draws onto a texture, texel by texel, from 3D surface positions."""
    j = g.json
    h, w = rgba.shape[:2]
    for prim in (p for m in j["meshes"] for p in m["primitives"] if part in j["materials"][p["material"]]["name"]):
        pos = g.read(prim["attributes"]["POSITION"]).astype(np.float64)
        uv = g.read(prim["attributes"]["TEXCOORD_0"]).astype(np.float64)
        for tri in g.read(prim["indices"]).reshape(-1, 3):
            t = (uv[tri] % 1.0001) * [w, h]
            lo = np.maximum(np.floor(t.min(axis=0)).astype(int) - 1, 0)
            hi = np.minimum(np.ceil(t.max(axis=0)).astype(int) + 2, [w, h])
            m = np.array([t[1] - t[0], t[2] - t[0]]).T
            if abs(np.linalg.det(m)) < 1e-9 or (hi <= lo).any():
                continue
            xs, ys = np.meshgrid(np.arange(lo[0], hi[0]), np.arange(lo[1], hi[1]))
            st = np.linalg.solve(m, np.stack([xs.ravel() + 0.5 - t[0][0], ys.ravel() + 0.5 - t[0][1]]))
            inside = (st[0] >= -0.08) & (st[1] >= -0.08) & (st.sum(axis=0) <= 1.08)
            if not inside.any():
                continue
            at = pos[tri[0]] + np.outer(st[0][inside], pos[tri[1]] - pos[tri[0]]) + np.outer(st[1][inside], pos[tri[2]] - pos[tri[0]])
            value, drawn = shade(at)
            rgba[ys.ravel()[inside][drawn], xs.ravel()[inside][drawn], :3] = value[drawn][:, None]
    return rgba


def nous_jacket(p: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Nous Girl's iconic white retro-cyberpunk tech jacket / bodysuit (matching nous-girl.png):
    - crisp luminous white shoulders & upper chest so jet-black bob hair pops with high graphic contrast
    - bold curved black graphic double-piping arching gracefully over both shoulders (exact nous-girl.png curves!)
    - sleek tailored dark collar base trim, subtle V-chevron chest seam, smooth curved dark side panels, striped cuffs
    """
    ax, y, z = np.abs(p[:, 0]), p[:, 1], p[:, 2]
    front = z < 0.012
    val = np.full(len(p), 246, dtype=np.uint8)  # crisp white retro-tech jacket base

    # Bold curved black shoulder-to-sleeve graphic piping (matching the curved double stripes in nous-girl.png!)
    sh_curve = 0.088 + 0.044 * np.clip((1.335 - y) / 0.145, 0.0, 1.0) + 0.016 * np.clip((y - 1.305) / 0.06, 0.0, 1.0)
    outer_stripe = (np.abs(ax - (sh_curve + 0.023)) < 0.0075) & (y > 1.12)
    inner_stripe = (np.abs(ax - sh_curve) < 0.0036) & (y > 1.14)
    # Sleek tailored V-chevron chest yoke line (clean anime pilot-suit geometry)
    yoke_y = 1.242 + 0.55 * np.clip(ax, 0.0, 0.11)
    yoke = front & (np.abs(y - yoke_y) < 0.0032) & (ax < 0.118)
    # Thin refined center zipper line down the front
    center_seam = front & (ax < 0.0028) & (y < 1.332)
    # Crisp thin collar base trim line (keeps upper collarbone clean white under the 3D standing mock-neck collar!)
    collar_trim = (np.abs(y - 1.326) < 0.0045) & (ax < 0.082)
    # Smoothly tapered dark tech side/waist panels (angled gracefully inward toward the waist, no harsh boxes)
    waist_curve = 0.086 + 0.032 * np.clip((y - 1.06) / 0.17, 0.0, 1.0)
    side_panel = (ax > waist_curve) & (ax < 0.155) & (y < 1.225)
    # Sleek double-stripe tech cuffs near sleeve ends
    sleeve = ax > 0.195
    sleeve_band = ((ax > 0.214) & (ax < 0.228)) | ((ax > 0.236) & (ax < 0.243))
    # Clean dark lower hem trim
    hem = (y < 0.96) & ~sleeve

    ink = outer_stripe | inner_stripe | yoke | center_seam | collar_trim | side_panel | sleeve_band | hem
    val[ink] = 16
    # Subtle pure-monochrome light-grey chest accent inside the V-yoke for retro-tech layered depth
    inner_yoke = front & ~ink & (y > yoke_y) & (y < 1.322) & (ax < sh_curve)
    val[inner_yoke] = 236
    return val, np.ones(len(p), dtype=bool)


def chin_shadow(p: np.ndarray, behind: float = -1.0, top: float = 1.44) -> tuple[np.ndarray, np.ndarray]:
    """Soft cel shadow cast by the chin onto the front of the neck."""
    under = CHIN_SHADOW + 0.35 * np.clip(0.025 - p[:, 0], 0, 0.06)
    drawn = (p[:, 2] < 0.02) & (p[:, 2] > behind) & (np.abs(p[:, 0]) < 0.058) & (p[:, 1] > under) & (p[:, 1] < top)
    return np.full(len(p), 208, dtype=np.uint8), drawn


# ---------------------------------------------------------------------------
# Kami (official oh-my-hermes logo / hermes-agent-hero.png style)
# ---------------------------------------------------------------------------


def sculpt_face_kami(g: Glb, head_at: np.ndarray) -> None:
    """Reshapes Sakurada Fumiriya to youthful anime bishounen proportions matching assets/omh-logo.png & kami-refs:
    - larger, sharper expressive anime eyes (proportional blendshape scaling so blinks/expressions stay aligned)
    - shorter youthful lower face + crisp slender V-jaw
    - spherical anime normal transfer for clean 2D manga shading
    """
    j = g.json
    face = next(m for m in j["meshes"] if m["name"].startswith("Face"))
    iris = next(p for p in face["primitives"] if "EyeIris" in j["materials"][p["material"]]["name"])
    at = g.read(iris["attributes"]["POSITION"])[np.unique(g.read(iris["indices"]))].astype(np.float64)
    eyes = [at[at[:, 0] < 0].mean(axis=0)[:2], at[at[:, 0] > 0].mean(axis=0)[:2]]
    eye_y = float(np.mean([e[1] for e in eyes]))

    k_eye, k_tall, k_reach, k_iris = 0.22, 1.38, 0.038, 1.12
    grown: dict[int, np.ndarray] = {}
    moved: set[int] = set()
    for prim in face["primitives"]:
        base = prim["attributes"]["POSITION"]
        if base not in grown:
            pos = g.read(base).astype(np.float64)
            grow = np.ones(len(pos))
            # Enlarge Sakurada's small narrow eyes into expressive Japanese anime bishounen eyes
            for eye in eyes:
                w = np.clip(1.0 - np.linalg.norm(pos[:, :2] - eye, axis=1) / k_reach, 0.0, 1.0)
                k = k_eye * smoothstep(w)
                pos[:, 0] = eye[0] + (pos[:, 0] - eye[0]) * (1.0 + k)
                pos[:, 1] = eye[1] + (pos[:, 1] - eye[1]) * (1.0 + k_tall * k)
                grow += k
            for other in face["primitives"]:
                if other["attributes"]["POSITION"] == base and any(part in j["materials"][other["material"]]["name"] for part in ("EyeIris", "EyeHighlight")):
                    used = np.unique(g.read(other["indices"]))
                    for eye in eyes:
                        mine = used[(pos[used, 0] < 0) == (eye[0] < 0)]
                        pos[mine, :2] = eye + (pos[mine, :2] - eye) * k_iris

            # Youthful anime lower-face proportion: lift chin gently 8.5mm so face isn't overly long
            low = smoothstep((eye_y - pos[:, 1]) / 0.105)
            pos[:, 1] += 0.0085 * low
            # Slightly soften nose projection for cleaner 3/4 manga silhouette
            nose_y = eye_y - 0.038
            nw = np.exp(-((pos[:, 0] / 0.009) ** 2 + ((pos[:, 1] - nose_y) / 0.014) ** 2)) * smoothstep((-0.104 - pos[:, 2]) / 0.018)
            pos[:, 2] += 0.0018 * nw

            put(g, base, pos)
            grown[base] = grow

        for target in prim.get("targets", []):
            delta_at = target.get("POSITION")
            if delta_at is None or delta_at in moved or "sparse" in j["accessors"][delta_at]:
                continue
            moved.add(delta_at)
            delta = g.read(delta_at).astype(np.float64)
            delta[:, 0] *= grown[base]
            delta[:, 1] *= 1.0 + k_tall * (grown[base] - 1.0)
            put(g, delta_at, delta)

    skin_prims = [p for p in face["primitives"] if "Face_00_SKIN" in j["materials"][p["material"]]["name"]]
    main_skin = max(skin_prims, key=lambda p: j["accessors"][p["indices"]]["count"])
    pos_acc = main_skin["attributes"]["POSITION"]
    nrm_acc = main_skin["attributes"]["NORMAL"]
    pos = g.read(pos_acc).astype(np.float64)
    nrm = g.read(nrm_acc).astype(np.float64)
    used = np.unique(g.read(main_skin["indices"]))

    # Spherical anime face normal transfer for crisp 2D manga shading on cheek & jaw
    center = np.array([head_at[0], head_at[1] + 0.062, head_at[2] - 0.005])
    radii = np.array([0.088, 0.112, 0.098])
    rel = (pos[used] - center) / radii
    sp_nrm = rel / np.maximum(np.linalg.norm(rel, axis=1, keepdims=True), 1e-6)
    w_front = smoothstep((0.005 - pos[used, 2]) / 0.040) * smoothstep((pos[used, 1] - (head_at[1] - 0.048)) / 0.025)
    blend = 0.76 * w_front[:, None]
    mixed = (1.0 - blend) * nrm[used] + blend * sp_nrm
    mixed /= np.maximum(np.linalg.norm(mixed, axis=1, keepdims=True), 1e-6)
    nrm[used] = mixed
    put(g, nrm_acc, nrm)


def style_kami_hair(g: Glb, head_at: np.ndarray) -> None:
    """Sculpts cohesive, sleek wind-swept anime bishounen hair matching assets/omh-logo.png (no chaotic jagged spikes)."""
    j = g.json
    hair_mesh = next(m for m in j["meshes"] if m["name"].startswith("Hair"))
    middle = head_at + np.array([0.0, 0.092, -0.005])

    by_pos: dict[int, list[dict]] = {}
    for prim in hair_mesh["primitives"]:
        by_pos.setdefault(prim["attributes"]["POSITION"], []).append(prim)

    for pos_acc, prims in by_pos.items():
        pos = g.read(pos_acc).astype(np.float64)
        uv_orig_acc = prims[0]["attributes"]["TEXCOORD_0"]
        uv_orig = g.read(uv_orig_acc).astype(np.float64)
        uv_out = np.zeros((len(pos), 2), dtype=np.float64)

        for prim in prims:
            used = np.unique(g.read(prim["indices"]))
            lock = pos[used].copy()
            v_param = np.clip(uv_orig[used, 1], 0.0, 1.0)
            cx = float(lock[:, 0].mean() - head_at[0])
            cy = float(lock[:, 1].mean() - head_at[1])
            cz = float(lock[:, 2].mean() - head_at[2])
            az_m = math.atan2(cx, -cz)

            out = lock - middle
            dist = np.linalg.norm(out, axis=1, keepdims=True)
            out_dir = out / np.maximum(dist, 1e-6)
            tip_w = v_param**1.55
            # Smooth cohesive wave by azimuth so neighboring strands flow together like sculpted anime hair
            wave = 0.5 + 0.5 * math.cos(az_m * 5.0 + 0.8)

            if cz < -0.040 and cy < 0.145:
                # Sleek layered bangs framing forehead & temples cleanly above enlarged bishounen eyes
                lock += out_dir * ((0.008 + 0.008 * wave) * tip_w)[:, None]
                lock[:, 1] += 0.009 * tip_w
            elif cy > 0.132 or cz > 0.020:
                # Crown & back hair: smooth unified backward-swept anime silhouette (omh-logo.png)
                flare = 0.016 + 0.020 * wave
                lock += out_dir * (flare * tip_w)[:, None]
                lock[:, 1] += (0.012 + 0.016 * wave) * (v_param**1.8) if cy > 0.11 else 0.005 * tip_w
                lock[:, 2] += (0.012 + 0.014 * wave) * (v_param**1.6)
            else:
                # Side framing locks: sleek soft flare around temples/ears
                lock += out_dir * ((0.012 + 0.012 * wave) * tip_w)[:, None]
                lock[:, 2] += 0.008 * tip_w

            pos[used] = lock

            dx = lock[:, 0] - head_at[0]
            dz = lock[:, 2] - head_at[2]
            az = np.arctan2(dx, -dz)
            mean_az = math.atan2(float(np.sin(az).mean()), float(np.cos(az).mean()))
            az_unwrap = mean_az + np.arctan2(np.sin(az - mean_az), np.cos(az - mean_az))
            uv_out[used, 0] = 0.5 + az_unwrap / math.tau
            uv_out[used, 1] = np.clip((head_at[1] + 0.25 - lock[:, 1]) / 0.34, 0.0, 1.0)

        put(g, pos_acc, pos)
        uv_acc = g.add_accessor(uv_out.astype(np.float32), "VEC2", 5126, 34962)
        for prim in prims:
            prim["attributes"]["TEXCOORD_0"] = uv_acc

    for tex in j.get("textures", []):
        im_idx = tex.get("source")
        if im_idx is not None and j["images"][im_idx].get("name", "").endswith("Hair_00_01"):
            samplers = j.setdefault("samplers", [])
            samplers.append({"magFilter": 9729, "minFilter": 9987, "wrapS": 10497, "wrapT": 33071})
            tex["sampler"] = len(samplers) - 1


def paint_kami_hair_ink() -> bytes:
    """Jet-black anime hair texture with sleek, subtle curved white manga highlight arcs (omh-logo.png)."""
    tw, th = 1024, 512
    sw, sh = tw * 2, th * 2
    yy, xx = np.mgrid[0:sh, 0:sw].astype(np.float32)
    u = xx / sw
    v = yy / sh
    phi = u * math.tau

    rng = np.random.default_rng(77)
    strands = np.zeros(sw, dtype=np.float32)
    for freq, amp in ((18, 0.3), (39, 0.35), (79, 0.35)):
        strands += amp * np.sin(freq * phi[0] + float(rng.uniform(0, math.tau)))
    strands = (strands - strands.min()) / max(strands.max() - strands.min(), 1e-4)

    base = 6.0 + 9.0 * strands[None, :]
    ring_c = 0.28 + 0.03 * np.cos(phi - math.pi)
    halo = np.exp(-(((v - ring_c) / 0.048) ** 2))
    base = base + 20.0 * halo * (0.5 + 0.5 * strands[None, :])

    streak = np.zeros((sh, sw), dtype=np.float32)
    for i in range(22):
        uc = (i + rng.uniform(-0.20, 0.20)) / 22.0
        if rng.random() < 0.38:
            continue
        vc = float(0.26 + 0.03 * math.cos(uc * math.tau - math.pi) + rng.uniform(-0.04, 0.04))
        arc_w = float(rng.uniform(0.016, 0.034))
        thick = float(rng.uniform(0.005, 0.010))
        tilt = float(rng.uniform(-0.14, 0.14))
        du = ((u - uc + 0.5) % 1.0) - 0.5
        s = du / arc_w
        curve_v = vc + tilt * s + 0.020 * (s**2)
        local_t = thick * np.maximum(1.0 - s * s, 0.0) ** 1.4
        m = smoothstep((local_t - np.abs(v - curve_v)) / max(thick * 0.28, 1e-4)) * (np.abs(s) < 1.0)
        streak = np.maximum(streak, m)

    lum = base * (1.0 - 0.90 * streak) + 236.0 * (0.90 * streak)
    g8 = np.clip(lum, 0, 255).astype(np.uint8)
    rgba = np.stack([g8, g8, g8, np.full_like(g8, 255)], axis=-1)
    return save_png(Image.fromarray(rgba).resize((tw, th), Image.Resampling.LANCZOS))


def add_kami_scarf(g: Glb) -> None:
    """Builds Kami's iconic layered draped black-and-white graphic cowl/scarf from assets/omh-logo.png & hermes-agent-hero.png:
    3 overlapping bold sculptural folds wrapping high around his neck and sweeping down across his shoulders."""
    j = g.json
    vrm = j["extensions"]["VRM"]
    neck = next(b["node"] for b in vrm["humanoid"]["humanBones"] if b["bone"] == "neck")
    neck_at = world_position(g, neck)

    segs = 44
    # Layered billowing cowl/scarf profile sitting cleanly OUTSIDE Kami's shoulders & upper chest (zero chest clipping!)
    rows = [
        (1.482, 0.158, 0.140, -0.010, 0.00),
        (1.504, 0.146, 0.130, -0.008, 0.14),
        (1.522, 0.154, 0.138, -0.012, 0.30),  # lower bold billowing fold ridge
        (1.545, 0.120, 0.112, -0.004, 0.46),  # recessed shadow crease
        (1.568, 0.128, 0.118, -0.008, 0.62),  # middle bold billowing fold ridge
        (1.592, 0.098, 0.094, 0.000, 0.78),   # recessed upper crease
        (1.614, 0.100, 0.096, 0.000, 0.92),   # top high cowl rim
        (1.616, 0.076, 0.074, 0.004, 0.97),   # inner rim roll
        (1.582, 0.072, 0.070, 0.006, 1.00),   # inner lining
    ]
    pos, nrm, uv, tri = [], [], [], []
    for ri, (wy, rx, rz, zc, v) in enumerate(rows):
        for k in range(segs + 1):
            u = k / segs
            a = u * math.tau  # a=0 front (-z), a=pi back (+z)
            # Sweeping diagonal anime scarf drape: dips gracefully in front, rises higher behind the neck (omh-logo.png!)
            front_cos = math.cos(a)
            asym = math.sin(a)
            drape_y = -0.022 * front_cos + 0.014 * (1.0 - front_cos) * 0.5 + 0.007 * asym
            # Subtle organic fold undulation around the neck
            wave_r = 1.0 + 0.05 * math.cos(a * 2.0 - 0.5)
            x = rx * wave_r * math.sin(a)
            z = zc - rz * wave_r * math.cos(a)
            p = np.array([x, wy + drape_y, z]) - neck_at
            n = np.array([math.sin(a) / rx, 0.18 if ri in (2, 4, 6) else 0.0, -math.cos(a) / rz])
            if ri >= 7:
                n = -n
            n /= np.linalg.norm(n)
            pos.append(p)
            nrm.append(n)
            uv.append([u, v])
    stride = segs + 1
    for ri in range(len(rows) - 1):
        for k in range(segs):
            a = ri * stride + k
            b = a + 1
            c = (ri + 1) * stride + k
            d = c + 1
            tri += [a, c, b, b, c, d]

    # Sleek matte jet-black draped scarf with razor-thin crisp manga fold edge lines (no thick zebra bars!)
    tw, th = 512, 256
    yy, xx = np.mgrid[0:th, 0:tw].astype(np.float32)
    u_g = xx / tw
    v_g = yy / th
    lum = np.full((th, tw), 16.0, dtype=np.float32)
    # Subtle dark charcoal shading along fold ridges + crisp thin 2-3px graphic white fold edge highlights
    wave = 0.032 * np.sin(u_g * math.tau - 0.4)
    ridge1 = np.exp(-(((v_g - (0.31 + wave)) / 0.07) ** 2))
    ridge2 = np.exp(-(((v_g - (0.64 + wave * 0.8)) / 0.07) ** 2))
    lum += 18.0 * np.maximum(ridge1, ridge2)
    edge1 = np.abs(v_g - (0.32 + wave)) < 0.011
    edge2 = np.abs(v_g - (0.65 + wave * 0.8)) < 0.010
    rim_line = np.abs(v_g - 0.91) < 0.010
    lum[edge1 | edge2] = 215.0
    lum[rim_line] = 205.0
    g8 = np.clip(lum, 0, 255).astype(np.uint8)
    scarf_im = Image.fromarray(np.stack([g8, g8, g8, np.full_like(g8, 255)], axis=-1)).filter(ImageFilter.GaussianBlur(radius=0.5))
    scarf_png = save_png(scarf_im)

    s_view = g.add_view(scarf_png)
    j["images"].append({"name": "KamiScarf_Tex", "bufferView": s_view, "mimeType": "image/png"})
    j["textures"].append({"source": len(j["images"]) - 1})
    tex_idx = len(j["textures"]) - 1

    j["materials"].append({
        "name": "KamiScarf",
        "doubleSided": True,
        "pbrMetallicRoughness": {
            "baseColorFactor": [1.0, 1.0, 1.0, 1.0],
            "baseColorTexture": {"index": tex_idx},
            "metallicFactor": 0.0,
            "roughnessFactor": 1.0,
        },
    })
    tpl = copy.deepcopy(next(p for p in vrm["materialProperties"] if "Tops" in p["name"]))
    tpl["name"] = "KamiScarf"
    tpl["vectorProperties"]["_Color"] = [1.0, 1.0, 1.0, 1.0]
    tpl["vectorProperties"]["_ShadeColor"] = [0.76, 0.76, 0.76, 1.0]
    tpl["vectorProperties"]["_OutlineColor"] = [0.03, 0.03, 0.03, 1.0]
    tpl["vectorProperties"]["_RimColor"] = [0.10, 0.10, 0.10, 1.0]
    tpl["vectorProperties"]["_EmissionColor"] = [0.0, 0.0, 0.0, 1.0]
    tpl["floatProperties"]["_ShadeToony"] = 0.92
    tpl["floatProperties"]["_RimFresnelPower"] = 5.0
    tpl["floatProperties"]["_RimLift"] = 0.0
    tpl["floatProperties"]["_OutlineWidthMode"] = 1.0
    tpl["floatProperties"]["_OutlineWidth"] = 0.13
    tpl["floatProperties"]["_OutlineLightingMix"] = 0.0
    tpl["floatProperties"]["_CullMode"] = 0.0
    tpl["textureProperties"]["_MainTex"] = tex_idx
    tpl["textureProperties"]["_ShadeTexture"] = tex_idx
    black = next(i for i, im in enumerate(j["images"]) if im.get("name") == "Shader_NoneBlack")
    flat = next(i for i, im in enumerate(j["images"]) if im.get("name") == "Shader_NoneNormal")
    for k in list(tpl["textureProperties"].keys()):
        if k not in ("_MainTex", "_ShadeTexture"):
            tpl["textureProperties"][k] = flat if "Bump" in k else black
    vrm["materialProperties"].append(tpl)

    j["meshes"].append({
        "name": "KamiScarf",
        "primitives": [{
            "attributes": {
                "POSITION": g.add_accessor(np.array(pos, dtype=np.float32), "VEC3", 5126, 34962, bounds=True),
                "NORMAL": g.add_accessor(np.array(nrm, dtype=np.float32), "VEC3", 5126, 34962),
                "TEXCOORD_0": g.add_accessor(np.array(uv, dtype=np.float32), "VEC2", 5126, 34962),
            },
            "indices": g.add_accessor(np.array(tri, dtype=np.uint16), "SCALAR", 5123, 34963),
            "material": len(j["materials"]) - 1,
            "mode": 4,
        }],
    })
    j["nodes"].append({"name": "KamiScarf", "mesh": len(j["meshes"]) - 1})
    j["nodes"][neck].setdefault("children", []).append(len(j["nodes"]) - 1)


def paint_kami_eye_iris(orig_iris_png: bytes) -> bytes:
    """Sharp cool Kami anime iris: deep ink upper shadow + crisp subtle sage-emerald lower gleam (bridging omh-logo.png & kami-refs)."""
    orig = open_rgba(orig_iris_png)
    tw, th = orig.size
    sw, sh = tw * 2, th * 2
    boxes = _iris_boxes(orig_iris_png)
    orig_alpha = np.array(orig.resize((sw, sh), Image.Resampling.LANCZOS))[..., 3].astype(np.float32) / 255.0

    yy, xx = np.mgrid[0:sh, 0:sw].astype(np.float32)
    xx /= sw
    yy /= sh

    rgb = np.full((sh, sw, 3), 14.0, dtype=np.float32)
    for cx, cy, rx, ry in boxes:
        dx = (xx - cx) / max(rx, 1e-4)
        dy = (yy - cy) / max(ry, 1e-4)
        r = np.hypot(dx, dy)
        inside = r < 1.15
        if not inside.any():
            continue
        v = np.clip((dy + 1.0) * 0.5, 0.0, 1.0)
        # Sharp dark ink base with cool muted emerald-sage gleam in the lower iris
        base_r = 14.0 + 48.0 * (v**1.6)
        base_g = 18.0 + 92.0 * (v**1.4)
        base_b = 16.0 + 62.0 * (v**1.55)
        cr = np.exp(-((dx / 0.62) ** 2 + ((dy - 0.44) / 0.30) ** 2) * 1.6) * smoothstep((dy - 0.06) / 0.28) * smoothstep((0.90 - r) / 0.16)
        base_r = base_r * (1.0 - 0.78 * cr) + 148.0 * (0.78 * cr)
        base_g = base_g * (1.0 - 0.82 * cr) + 212.0 * (0.82 * cr)
        base_b = base_b * (1.0 - 0.78 * cr) + 168.0 * (0.78 * cr)
        top_sh = smoothstep((-dy + 0.08) / 0.44)
        base_r *= 1.0 - 0.80 * top_sh
        base_g *= 1.0 - 0.78 * top_sh
        base_b *= 1.0 - 0.80 * top_sh
        rp = np.hypot(dx / 0.32, (dy + 0.02) / 0.38)
        pupil = smoothstep((1.05 - rp) / 0.20)
        rim = smoothstep((r - 0.78) / 0.14)
        dark = np.maximum(pupil, rim)
        for ch, val in enumerate((base_r, base_g, base_b)):
            rgb[..., ch] = np.where(inside, val * (1.0 - dark) + 8.0 * dark, rgb[..., ch])

    out = np.concatenate([np.clip(rgb, 0, 255).astype(np.uint8), np.clip(orig_alpha * 255.0, 0, 255).astype(np.uint8)[..., None]], axis=-1)
    return save_png(Image.fromarray(out).resize((tw, th), Image.Resampling.LANCZOS))


def paint_kami_face_skin(g: Glb, orig_face_png: bytes, head_at: np.ndarray) -> bytes:
    """Clean porcelain monochrome manga face for Kami: spotless skin, sharp minimal nose & cool anime mouth line,
    plus crisp triangular chin-on-neck ink shadow matching assets/omh-logo.png."""
    im_orig = open_rgba(orig_face_png)
    tw, th = min(im_orig.width, MAX_TEXTURE), min(im_orig.height, MAX_TEXTURE)
    if im_orig.size != (tw, th):
        im_orig = im_orig.resize((tw, th), Image.Resampling.LANCZOS)
    arr = np.array(im_orig, dtype=np.float32)
    lum = (0.2126 * arr[..., 0] + 0.7152 * arr[..., 1] + 0.0722 * arr[..., 2]) / 255.0
    porcelain = np.interp(lum, [0.0, 0.35, 0.62, 0.78, 1.0], [176.0, 224.0, 244.0, 251.0, 254.0])
    # Clear Sakurada's original baked orange mouth & nose cleanly (no double mouth!) before painting ONE crisp anime mouth
    yy, xx = np.mgrid[0:th, 0:tw].astype(np.float32)
    clear_zone = np.clip(
        np.exp(-(((xx / tw - 0.5) / 0.14) ** 2 + ((yy / th - 0.76) / 0.09) ** 2))
        + np.exp(-(((xx / tw - 0.5) / 0.06) ** 2 + ((yy / th - 0.65) / 0.07) ** 2)),
        0.0,
        1.0,
    )
    porcelain = porcelain * (1.0 - 0.96 * clear_zone) + 252.0 * (0.96 * clear_zone)
    g8 = np.clip(porcelain, 0, 255).astype(np.uint8)
    base_rgba = np.stack([g8, g8, g8, np.full_like(g8, 255)], axis=-1)

    vrm = g.json["extensions"]["VRM"]
    bind = next(b for grp in vrm["blendShapeMaster"]["blendShapeGroups"] if grp["presetName"] == "a" for b in grp["binds"])
    face = g.json["meshes"][bind["mesh"]]
    skin = max((p for p in face["primitives"] if "Face_00_SKIN" in g.json["materials"][p["material"]]["name"]), key=lambda p: g.json["accessors"][p["indices"]]["count"])
    pos = g.read(skin["attributes"]["POSITION"]).astype(np.float64)
    uv = g.read(skin["attributes"]["TEXCOORD_0"]).astype(np.float64)
    idx = g.read(skin["indices"]).reshape(-1, 3)
    # Locate the exact front outer lip seam using FaceMouth's frontmost center vertices (never offset above the mesh seam!)
    mouth_prim = next(p for p in face["primitives"] if "FaceMouth" in g.json["materials"][p["material"]]["name"])
    mpos = g.read(mouth_prim["attributes"]["POSITION"])[np.unique(g.read(mouth_prim["indices"]))].astype(np.float64)
    front_mouth = mpos[(np.abs(mpos[:, 0]) < 0.008) & (mpos[:, 2] < np.percentile(mpos[:, 2], 15))]
    line_y = float(np.median(front_mouth[:, 1]))
    mid = pos[(np.abs(pos[:, 0]) < 0.005) & (pos[:, 1] > line_y + 0.012) & (pos[:, 1] < line_y + 0.055)]
    nose_y = float(mid[np.argmin(mid[:, 2]), 1])

    sw, sh = tw * 2, th * 2

    def texel(x: float, y: float) -> tuple[float, float] | None:
        best = None
        for tri in idx:
            a, b, c = pos[tri][:, :2]
            m = np.array([b - a, c - a]).T
            if abs(np.linalg.det(m)) < 1e-12:
                continue
            s, t = np.linalg.solve(m, np.array([x, y]) - a)
            if s < -1e-6 or t < -1e-6 or s + t > 1 + 1e-6:
                continue
            z = float(pos[tri][:, 2] @ np.array([1.0 - s - t, s, t]))
            if best is None or z < best[0]:
                uv_pt = uv[tri[0]] * (1.0 - s - t) + uv[tri[1]] * s + uv[tri[2]] * t
                best = (z, (float(uv_pt[0]) * sw, float(uv_pt[1]) * sh))
        return None if best is None else best[1]

    canvas = Image.fromarray(base_rgba).resize((sw, sh), Image.Resampling.LANCZOS)
    features = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    fdraw = ImageDraw.Draw(features)
    # Crisp minimal manga nose tip line
    n0 = texel(0.0005, nose_y - 0.0032)
    n1 = texel(0.0018, nose_y + 0.0035)
    if n0 and n1:
        fdraw.line([n0, n1], fill=(24, 24, 24, 200), width=3)
    # Cool confident anime mouth stroke (single crisp subtle smirk/poised line matching omh-logo.png)
    m_pts = []
    for k in range(21):
        u = (k / 20.0) * 2.0 - 1.0
        pt = texel(u * 0.0105, line_y + 0.0004 + 0.0009 * (u**2) + 0.0003 * u)
        if pt:
            m_pts.append(pt)
    for k in range(len(m_pts) - 1):
        t_mid = abs(((k + 0.5) / (len(m_pts) - 1)) * 2.0 - 1.0)
        w_px = max(2, round(4.4 * (1.0 - 0.45 * (t_mid**1.4))))
        fdraw.line([m_pts[k], m_pts[k + 1]], fill=(18, 18, 18, 240), width=w_px)

    features = features.filter(ImageFilter.GaussianBlur(radius=0.5))
    canvas = Image.alpha_composite(canvas, features).resize((tw, th), Image.Resampling.LANCZOS)
    return save_png(canvas)


def coat(p: np.ndarray, neck: float) -> tuple[np.ndarray, np.ndarray]:
    """Kami's dark trench coat: deep jet-black ink with crisp light-silver asymmetric lapel trim."""
    value = np.full(len(p), 16, dtype=np.uint8)
    edge = np.clip(0.28 * (neck - p[:, 1]), 0.0, 0.085)
    trim = (p[:, 2] < 0.01) & (p[:, 1] < neck + 0.02) & (np.abs(p[:, 0] - edge) < 0.0045)
    # Subtle second lapel highlight on the opposite side
    trim |= (p[:, 2] < 0.01) & (p[:, 1] < neck - 0.02) & (np.abs(p[:, 0] + 0.045) < 0.0032)
    value[trim] = 215
    return value, np.ones(len(p), dtype=bool)


# ---------------------------------------------------------------------------
# Main build pipeline
# ---------------------------------------------------------------------------


def main(src: Path, dst: Path, who: str = "nous") -> None:
    g = Glb(src)
    j = g.json
    vrm = j["extensions"]["VRM"]
    head = next(b["node"] for b in vrm["humanoid"]["humanBones"] if b["bone"] == "head")
    head_at = world_position(g, head)

    if who == "nous":
        sculpt_face_nous(g, head_at)
        j["nodes"][head]["scale"] = [HEAD_LARGER] * 3
        hair_points = style_bob_hair(g, head_at)
        cap = next(p for m in j["meshes"] for p in m["primitives"] if "HairBack" in j["materials"][p["material"]]["name"])
        add_headphones(g, head, head_at, np.concatenate([hair_points, g.read(cap["attributes"]["POSITION"])]))
        add_tech_collar(g)
        # Remove Shino's mismatched school-uniform chest bow (Accessory_01) so the retro-tech collar & jacket stay clean
        body_mesh = next(m for m in j["meshes"] if m["name"].startswith("Body"))
        body_mesh["primitives"] = [p for p in body_mesh["primitives"] if "Accessory_01" not in j["materials"][p["material"]]["name"]]
    else:
        sculpt_face_kami(g, head_at)
        j["nodes"][head]["scale"] = [1.09] * 3
        style_kami_hair(g, head_at)
        add_kami_scarf(g)
        # Remove Sakurada's school tie (Accessory_01) so Kami's draped cowl/scarf & dark coat stay authentic to omh-logo.png
        body_mesh = next(m for m in j["meshes"] if m["name"].startswith("Body"))
        body_mesh["primitives"] = [p for p in body_mesh["primitives"] if "Accessory_01" not in j["materials"][p["material"]]["name"]]

    # Pure monochrome MToon shading tuned for Japanese VTuber polish
    black = next(i for i, im in enumerate(j["images"]) if im.get("name") == "Shader_NoneBlack")
    flat = next(i for i, im in enumerate(j["images"]) if im.get("name") == "Shader_NoneNormal")
    for props in vrm["materialProperties"]:
        name = props["name"]
        if name.startswith(("Nous", "Kami")):
            continue
        vec = props.get("vectorProperties", {})
        num = props.get("floatProperties", {})
        for key, value in list(vec.items()):
            if key.endswith("Color") and len(value) == 4:
                vec[key] = grey(value)
        if who == "nous":
            if "SKIN" in name:
                vec["_Color"] = [0.99, 0.99, 0.99, 1.0]
                vec["_ShadeColor"] = [0.87, 0.87, 0.87, 1.0]
                num["_ShadeToony"] = 0.88
                num["_ShadeShift"] = -0.06
                vec["_RimColor"] = [0.0, 0.0, 0.0, 1.0]
                if "Face_00_SKIN" in name:
                    # Remove baked 3D lower-lip bump shadow from Face_00_nml so only the clean anime smile line shows!
                    props["textureProperties"]["_BumpMap"] = flat
                if "_OutlineColor" in vec:
                    vec["_OutlineColor"] = [0.22, 0.22, 0.22, 1.0]
                    num["_OutlineLightingMix"] = 0.0
                    num["_OutlineWidth"] = num.get("_OutlineWidth", 0.1) * 0.95
            elif "EYE" in name or "FACE" in name:
                vec["_Color"] = [1.0, 1.0, 1.0, 1.0]
                vec["_ShadeColor"] = [0.92, 0.92, 0.92, 1.0]
                num["_ShadeToony"] = 0.92
                vec["_RimColor"] = [0.0, 0.0, 0.0, 1.0]
                if "_OutlineColor" in vec:
                    vec["_OutlineColor"] = [0.12, 0.12, 0.12, 1.0]
                    num["_OutlineLightingMix"] = 0.0
            elif "HAIR" in name:
                drawn = name.endswith("HAIR_01")
                vec["_Color"] = [1.0, 1.0, 1.0, 1.0] if drawn else [0.03, 0.03, 0.03, 1.0]
                vec["_ShadeColor"] = [0.55, 0.55, 0.55, 1.0] if drawn else [0.01, 0.01, 0.01, 1.0]
                num["_ShadeToony"] = 0.92
                num["_ShadeShift"] = -0.04
                # Razor-thin outer edge Fresnel rim only (RimLift=0 so jet-black hair stays true black!)
                vec["_RimColor"] = [0.10, 0.10, 0.10, 1.0]
                num["_RimFresnelPower"] = 5.5
                num["_RimLift"] = 0.0
                props["textureProperties"]["_SphereAdd"] = black
                if drawn:
                    props["textureProperties"]["_BumpMap"] = flat
                if "_OutlineColor" in vec:
                    vec["_OutlineColor"] = [0.02, 0.02, 0.02, 1.0]
                    num["_OutlineLightingMix"] = 0.0
                    num["_OutlineWidth"] = num.get("_OutlineWidth", 0.1) * 1.05
            elif "CLOTH" in name:
                vec["_Color"] = [0.99, 0.99, 0.99, 1.0]
                vec["_ShadeColor"] = [0.80, 0.80, 0.80, 1.0]
                num["_ShadeToony"] = 0.92
                vec["_RimColor"] = [0.04, 0.04, 0.04, 1.0]
                num["_RimFresnelPower"] = 4.0
                if "_OutlineColor" in vec:
                    vec["_OutlineColor"] = [0.08, 0.08, 0.08, 1.0]
                    num["_OutlineLightingMix"] = 0.0
                    num["_OutlineWidth"] = num.get("_OutlineWidth", 0.1) * 1.15
            if "_EmissionColor" in vec:
                vec["_EmissionColor"] = [0.0, 0.0, 0.0, vec["_EmissionColor"][3]]
        else:
            # Kami material tuning: crisp manga ink matching assets/omh-logo.png (deep jet-black hair, clean skin, thin ink outline)
            if "SKIN" in name:
                vec["_Color"] = [0.99, 0.99, 0.99, 1.0]
                vec["_ShadeColor"] = [0.86, 0.86, 0.86, 1.0]
                num["_ShadeToony"] = 0.90
                num["_ShadeShift"] = -0.05
                vec["_RimColor"] = [0.0, 0.0, 0.0, 1.0]
                if "_OutlineColor" in vec:
                    vec["_OutlineColor"] = [0.16, 0.16, 0.16, 1.0]
                    num["_OutlineLightingMix"] = 0.0
                    num["_OutlineWidth"] = num.get("_OutlineWidth", 0.1) * 1.0
            elif "EYE" in name or "FACE" in name:
                vec["_Color"] = [1.0, 1.0, 1.0, 1.0]
                vec["_ShadeColor"] = [0.92, 0.92, 0.92, 1.0]
                num["_ShadeToony"] = 0.92
                vec["_RimColor"] = [0.0, 0.0, 0.0, 1.0]
                if "_OutlineColor" in vec:
                    vec["_OutlineColor"] = [0.10, 0.10, 0.10, 1.0]
                    num["_OutlineLightingMix"] = 0.0
            elif "HAIR" in name:
                drawn = name.endswith("HAIR_01")
                vec["_Color"] = [1.0, 1.0, 1.0, 1.0] if drawn else [0.03, 0.03, 0.03, 1.0]
                vec["_ShadeColor"] = [0.55, 0.55, 0.55, 1.0] if drawn else [0.01, 0.01, 0.01, 1.0]
                num["_ShadeToony"] = 0.92
                vec["_RimColor"] = [0.12, 0.12, 0.12, 1.0]
                num["_RimFresnelPower"] = 5.2
                num["_RimLift"] = 0.0
                props["textureProperties"]["_SphereAdd"] = black
                if drawn:
                    props["textureProperties"]["_BumpMap"] = flat
                if "_OutlineColor" in vec:
                    vec["_OutlineColor"] = [0.02, 0.02, 0.02, 1.0]
                    num["_OutlineLightingMix"] = 0.0
                    num["_OutlineWidth"] = num.get("_OutlineWidth", 0.1) * 1.1
            elif "CLOTH" in name:
                vec["_Color"] = [0.98, 0.98, 0.98, 1.0]
                vec["_ShadeColor"] = [0.76, 0.76, 0.76, 1.0]
                num["_ShadeToony"] = 0.92
                vec["_RimColor"] = [0.06, 0.06, 0.06, 1.0]
                num["_RimFresnelPower"] = 4.5
                num["_RimLift"] = 0.0
                if "_OutlineColor" in vec:
                    vec["_OutlineColor"] = [0.04, 0.04, 0.04, 1.0]
                    num["_OutlineLightingMix"] = 0.0
                    num["_OutlineWidth"] = num.get("_OutlineWidth", 0.1) * 1.15
            if "_EmissionColor" in vec:
                vec["_EmissionColor"] = [0.0, 0.0, 0.0, vec["_EmissionColor"][3]]

    if who == "nous":
        orig_iris_idx = next(i for i, im in enumerate(j["images"]) if "EyeIris" in im.get("name", ""))
        orig_iris_png = g.views[j["images"][orig_iris_idx]["bufferView"]]
        for i, im in enumerate(j["images"]):
            name = im.get("name", "")
            if name.startswith("Nous"):
                continue
            png = g.views[im["bufferView"]]
            if name == "Thumbnail":
                # Keep embedded VRM thumbnail lightweight (saves ~2.5 MB)
                thumb = open_rgba(png).convert("L").convert("RGBA").resize((256, 256), Image.Resampling.LANCZOS)
                g.views[im["bufferView"]] = save_png(thumb)
                continue
            if name.endswith("Hair_00_01"):
                g.views[im["bufferView"]] = paint_hair_ink()
                continue
            if "EyeIris" in name:
                g.views[im["bufferView"]] = paint_eye_iris(png)
                continue
            if "EyeHighlight" in name:
                g.views[im["bufferView"]] = paint_eye_highlight(orig_iris_png)
                continue
            if "FaceEyeline" in name:
                g.views[im["bufferView"]] = refine_lash_or_line(png, boost=1.35, ink=12)
                continue
            if "FaceEyelash" in name:
                g.views[im["bufferView"]] = refine_lash_or_line(png, boost=1.22, ink=14)
                continue
            if "FaceBrow" in name:
                g.views[im["bufferView"]] = refine_lash_or_line(png, boost=1.18, ink=24)
                continue
            if name.endswith("_Face_00"):
                g.views[im["bufferView"]] = paint_face_skin(g, png)
                continue

            # All other non-normal textures: clean pure monochrome + size cap
            img = open_rgba(png)
            if max(img.size) > MAX_TEXTURE:
                img.thumbnail((MAX_TEXTURE, MAX_TEXTURE), Image.Resampling.LANCZOS)
            if not name.endswith("_nml") and "Normal" not in name and not name.endswith(("_out", "_spe")):
                arr = np.array(img, dtype=np.float32)
                lum = (0.2126 * arr[..., 0] + 0.7152 * arr[..., 1] + 0.0722 * arr[..., 2]) / 255.0
                if name.endswith("_Body_00"):
                    lum = np.interp(lum, [0.0, 0.35, 0.65, 1.0], [0.70, 0.88, 0.97, 0.99])
                elif "EyeWhite" in name:
                    lum = np.interp(lum, [0.0, 0.5, 1.0], [0.76, 0.99, 1.0])
                elif "FaceMouth" in name:
                    lum = np.interp(lum, [0.0, 0.5, 1.0], [0.16, 0.42, 0.78])
                elif "Accessory" in name:
                    lum = np.interp(lum, [0.0, 0.25, 0.5, 1.0], [0.08, 0.14, 0.92, 0.98])
                elif "Bottoms" in name:
                    lum = np.interp(lum, [0.0, 0.45, 0.85, 1.0], [0.07, 0.12, 0.88, 0.96])
                elif "Shoes" in name:
                    lum = np.interp(lum, [0.0, 0.5, 1.0], [0.08, 0.14, 0.92])
                elif "Hair" in name:
                    lum = np.interp(lum, [0.0, 0.5, 1.0], [0.06, 0.14, 0.42])
                g8 = np.clip(lum * 255.0, 0, 255).astype(np.uint8)
                arr[..., 0] = g8
                arr[..., 1] = g8
                arr[..., 2] = g8
                img = Image.fromarray(arr.astype(np.uint8))
            if "Tops" in name:
                painted = paint(g, "Tops", np.array(img, dtype=np.uint8), nous_jacket)
                # Subtle 0.45px AA smooth on jacket graphic stripe edges
                img = Image.fromarray(painted).filter(ImageFilter.GaussianBlur(radius=0.45))
            if name.endswith("_Body_00"):
                painted = paint(g, "Body_00_SKIN", np.array(img, dtype=np.uint8), chin_shadow)
                img = Image.fromarray(painted)
            g.views[im["bufferView"]] = save_png(img)
    else:
        # Kami texture pipeline: high-res Pillow manga ink matching assets/omh-logo.png
        orig_iris_idx = next(i for i, im in enumerate(j["images"]) if "EyeIris" in im.get("name", ""))
        orig_iris_png = g.views[j["images"][orig_iris_idx]["bufferView"]]
        for i, im in enumerate(j["images"]):
            name = im.get("name", "")
            if name.startswith("Kami"):
                continue
            png = g.views[im["bufferView"]]
            if name == "Thumbnail":
                thumb = open_rgba(png).convert("L").convert("RGBA").resize((256, 256), Image.Resampling.LANCZOS)
                g.views[im["bufferView"]] = save_png(thumb)
                continue
            if name.endswith("Hair_00_01"):
                g.views[im["bufferView"]] = paint_kami_hair_ink()
                continue
            if "EyeIris" in name:
                g.views[im["bufferView"]] = paint_kami_eye_iris(png)
                continue
            if "EyeHighlight" in name:
                g.views[im["bufferView"]] = paint_eye_highlight(orig_iris_png)
                continue
            if "FaceEyeline" in name:
                g.views[im["bufferView"]] = refine_lash_or_line(png, boost=1.35, ink=10)
                continue
            if "FaceEyelash" in name:
                g.views[im["bufferView"]] = refine_lash_or_line(png, boost=1.25, ink=12)
                continue
            if "FaceBrow" in name:
                g.views[im["bufferView"]] = refine_lash_or_line(png, boost=1.35, ink=14)
                continue
            if name.endswith("_Face_00"):
                g.views[im["bufferView"]] = paint_kami_face_skin(g, png, head_at)
                continue

            img = open_rgba(png)
            if max(img.size) > MAX_TEXTURE:
                img.thumbnail((MAX_TEXTURE, MAX_TEXTURE), Image.Resampling.LANCZOS)
            if not name.endswith("_nml") and "Normal" not in name and not name.endswith(("_out", "_spe")):
                arr = np.array(img, dtype=np.float32)
                lum = (0.2126 * arr[..., 0] + 0.7152 * arr[..., 1] + 0.0722 * arr[..., 2]) / 255.0
                if name.endswith("_Body_00"):
                    lum = np.interp(lum, [0.0, 0.35, 0.65, 1.0], [0.70, 0.88, 0.97, 0.99])
                elif "EyeWhite" in name:
                    lum = np.interp(lum, [0.0, 0.5, 1.0], [0.76, 0.99, 1.0])
                elif "FaceMouth" in name:
                    lum = np.interp(lum, [0.0, 0.5, 1.0], [0.16, 0.42, 0.78])
                elif any(k in name for k in ("Bottoms", "Shoes", "Accessory", "Onepiece")):
                    lum = np.interp(lum, [0.0, 0.5, 1.0], [0.05, 0.10, 0.24])
                elif "Hair" in name:
                    lum = np.interp(lum, [0.0, 0.5, 1.0], [0.03, 0.08, 0.20])
                g8 = np.clip(lum * 255.0, 0, 255).astype(np.uint8)
                arr[..., 0] = g8
                arr[..., 1] = g8
                arr[..., 2] = g8
                img = Image.fromarray(arr.astype(np.uint8))
            if "Tops" in name:
                painted = paint(g, "Tops", np.array(img, dtype=np.uint8), lambda at: coat(at, head_at[1] - 0.085))
                img = Image.fromarray(painted).filter(ImageFilter.GaussianBlur(radius=0.45))
            if name.endswith("_Body_00"):
                # Crisp graphic chin-on-neck ink shadow matching assets/omh-logo.png
                painted = paint(
                    g,
                    "Body_00_SKIN",
                    np.array(img, dtype=np.uint8),
                    lambda at: (
                        np.full(len(at), 40, dtype=np.uint8),
                        (at[:, 2] < 0.03) & (np.abs(at[:, 0]) < 0.06) & (at[:, 1] > head_at[1] - 0.08) & (at[:, 1] < head_at[1] + 0.02),
                    ),
                )
                img = Image.fromarray(painted)
            g.views[im["bufferView"]] = save_png(img)

    meta = vrm["meta"]
    meta["title"] = f"{who.capitalize()} (oh-my-her)"
    meta["version"] = "2" if who == "nous" else "1"

    # Compact unreferenced images (e.g. replaced normal maps) and off-camera/body normal maps to cut VRM size & VRAM
    # without altering any bust-up hero textures (face, eyes, mouth, hair albedo, headphones, collar, scarf, tops).
    referenced_tex: set[int] = set()
    for m in j.get("materials", []):
        for v in m.values():
            if isinstance(v, dict) and isinstance(v.get("index"), int):
                referenced_tex.add(v["index"])
        pbr = m.get("pbrMetallicRoughness") or {}
        for v in pbr.values():
            if isinstance(v, dict) and isinstance(v.get("index"), int):
                referenced_tex.add(v["index"])
    for mp in vrm.get("materialProperties", []):
        for tid in (mp.get("textureProperties") or {}).values():
            if isinstance(tid, int) and tid >= 0:
                referenced_tex.add(tid)
    if isinstance(meta.get("texture"), int) and meta["texture"] >= 0:
        referenced_tex.add(meta["texture"])
    textures = j.get("textures", [])
    referenced_imgs = {textures[t]["source"] for t in referenced_tex if 0 <= t < len(textures) and "source" in textures[t]}
    tiny_png = save_png(Image.new("RGBA", (4, 4), (128, 128, 255, 255)))
    for idx, im in enumerate(j.get("images", [])):
        if "bufferView" not in im:
            continue
        name = im.get("name", "")
        if idx not in referenced_imgs:
            g.views[im["bufferView"]] = tiny_png
        elif any(k in name for k in ("Body_00_nml", "HairBack_00_nml", "Bottoms_", "Shoes_")):
            img = open_rgba(g.views[im["bufferView"]])
            if max(img.size) > 256:
                img.thumbnail((256, 256), Image.Resampling.LANCZOS)
                g.views[im["bufferView"]] = save_png(img)

    dst.parent.mkdir(parents=True, exist_ok=True)
    g.save(dst)
    print(f"{dst}: {dst.stat().st_size / 1e6:.1f} MB, head at y={head_at[1]:.3f}, {len(j['images'])} images")


if __name__ == "__main__":
    if len(sys.argv) not in (3, 4) or sys.argv[3:] not in ([], ["nous"], ["kami"]):
        raise SystemExit(__doc__)
    main(Path(sys.argv[1]), Path(sys.argv[2]), *sys.argv[3:])
