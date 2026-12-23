"""Offline renderer: asynchronous seeks, local modules, exact footage, limits and the neutral scaffold.

Classes named Host* need a real browser and FFmpeg and follow the opt-in of test_show_reel_toolkit_runtime.py
(SHOW_REEL_HOST_TOOLS, SHOW_REEL_FONT). Everything else runs by default.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import time
import unicodedata
import unittest
import zlib

from _module_patch import patch_modules

ROOT = Path(__file__).resolve().parents[1]
KIT = ROOT / "src/skills/show_reel_toolkit"
NODE = shutil.which("node")
FFMPEG = shutil.which("ffmpeg")


def load(name):
    path = KIT / "scripts" / name
    with patch_modules({}):
        sys.path.insert(0, str(path.parent))
        try:
            return runpy.run_path(str(path))
        finally:
            sys.path.pop(0)


@unittest.skipUnless(NODE, "optional Node unavailable")
class RendererRulesTests(unittest.TestCase):
    def node(self, script, *args):
        script = "const api=await import(process.argv[1]);\n" + script
        result = subprocess.run([NODE, "--input-type=module", "-e", script, (KIT / "scripts/render.mjs").as_uri(), *args],
                                capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_a_90_second_sequence_fits_and_both_limits_are_named(self):
        got = self.node("""
const base={duration:90,fps:30,width:1920,height:1080};
const files=n=>['reel/index.html',...Array.from({length:n-1},(_,i)=>`assets/seq/f${i}.jpg`)];
api.validateConfig({...base,render_files:files(2710)});api.validateConfig({...base,render_files:files(4096)});
let message='';try{api.validateConfig({...base,render_files:files(4097)});}catch(e){message=e.message;}
console.log(JSON.stringify(message));""")
        for part in ("4097", "4096", "1024 MiB"):
            self.assertIn(part, got)

    def test_total_bytes_are_bounded_and_videos_count_apart(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "root"
            root.mkdir()
            (root / "a.bin").write_bytes(b"a" * 60)
            (root / "b.bin").write_bytes(b"b" * 60)
            (root / "c.mp4").write_bytes(b"c" * 500)
            got = self.node("""
const root=process.argv[2],names=['a.bin','b.bin','c.mp4'];
const ok=api.snapshotAssets(root,names,120,500);
const refuse=(...a)=>{try{api.snapshotAssets(root,names,...a);return null;}catch(e){return e.message;}};
console.log(JSON.stringify({inputs:ok.inputs,held:Object.keys(ok.buffers),videos:Object.keys(ok.videos),files:refuse(119,500),video:refuse(120,499)}));""", str(root))
        self.assertEqual(got["inputs"]["c.mp4"], hashlib.sha256(b"c" * 500).hexdigest())
        self.assertEqual(got["held"], ["a.bin", "b.bin"])
        self.assertEqual(got["videos"], ["c.mp4"])
        for message, name in ((got["files"], "b.bin"), (got["video"], "c.mp4")):
            self.assertIn(name, message)
            self.assertIn("4096 render_files", message)
            self.assertIn("1024 MiB", message)

    def test_texture_names_with_spaces_and_hangul_resolve_and_escapes_do_not(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "root"
            (root / "assets").mkdir(parents=True)
            good = ["assets/Base Color (1).png", "assets/질감.ktx2", "assets/three@0.187+x.mjs"]
            for name in good:
                (root / name).write_bytes(b"x")
            bad = ["../x", "assets/../x", "a%2fb.png", "a\\b.png", "a\x00.png", "a?.png", "a#b.png", " a.png", "assets//a.png", "a:b.png", "a\n.png"]
            got = self.node("""
const [root,good,bad]=[process.argv[2],...process.argv.slice(3).map(x=>JSON.parse(x))];
const refused=p=>{try{api.resolveAsset(root,p,new Set([p]));return false;}catch(e){return /unsafe asset path/.test(e.message);}};
console.log(JSON.stringify([good.map(refused),bad.map(refused)]));""", str(root), json.dumps(good), json.dumps(bad))
        self.assertEqual(got, [[False] * len(good), [True] * len(bad)])

    def test_policy_admits_only_the_pages_own_import_map(self):
        body = '\n{"imports":{"three":"./lib/three.module.js"}}\n'
        page = f'<script type="importmap">{body}</script><script>alert(1)</script><script type="module" src="s.js"></script>'
        got = self.node("console.log(JSON.stringify([api.contentPolicy(process.argv[2]),api.contentPolicy(process.argv[3]),api.contentPolicy('')]));",
                        page, page.replace("\n", "\r\n"))
        digest = base64.b64encode(hashlib.sha256(body.encode()).digest()).decode()
        script = [re.search(r"script-src ([^;]*)", policy)[1] for policy in got]
        self.assertEqual(script[0], f"'self' 'wasm-unsafe-eval' 'sha256-{digest}'")
        self.assertEqual(script[1], script[0], "the browser hashes the map after CRLF becomes LF")
        self.assertEqual(script[2], "'self' 'wasm-unsafe-eval'")
        self.assertIn("default-src 'none'", got[0])
        self.assertNotIn("http", got[0])
        self.assertNotIn("'unsafe-eval'", got[0])

    def test_only_a_real_import_map_is_admitted_as_inline_script(self):
        body = '{"imports":{"kit":"./kit.js"}}'
        maps = [f"<script type=importmap>{body}</script>", f"<SCRIPT nonce='a>b' TYPE = 'ImportMap'>{body}</SCRIPT >", f'<script\ntype="importmap"\n>{body}</script>']
        others = [f'<script data-type="importmap">{body}</script>', '<script data-type="importmap">alert(1)</script>', '<script type="importmap">alert(1)</script>',
                  '<script type="module" data-x=" type=importmap">alert(1)</script>', '<script type="module" type="importmap">{}</script>',
                  '<script type="importmap-shim">{}</script>', '<script type="importmap">[]</script>', '<script-x type="importmap">{}</script>']
        got = self.node("console.log(JSON.stringify(process.argv.slice(2).map(x=>api.contentPolicy(x).includes('sha256-'))));", *maps, *others)
        self.assertEqual(got, [True] * len(maps) + [False] * len(others))

    def test_policy_reports_name_only_outside_addresses(self):
        blocked = ["https://example.invalid", "wss://example.invalid/x", "HTTP://a.invalid", "inline", "eval", "blob", "data", None]
        reports = [json.dumps({"csp-report": {"blocked-uri": value}}) for value in blocked] + ["", "[]", "not json"]
        got = self.node("console.log(JSON.stringify(process.argv.slice(2).map(api.refusedAddress)));", *reports)
        self.assertEqual(got, blocked[:3] + [None] * 8)

    def test_a_listed_name_is_found_in_either_unicode_form(self):
        composed, decomposed = "assets/caf\u00e9 \ud55c\uae00.png", unicodedata.normalize("NFD", "assets/caf\u00e9 \ud55c\uae00.png")
        self.assertNotEqual(composed, decomposed)
        got = self.node("""
const [a,b]=process.argv.slice(2),config=files=>({duration:1,fps:4,width:320,height:180,render_files:files});
const refused=files=>{try{api.validateConfig(config(files));return false;}catch(e){return /unique/.test(e.message);}};
console.log(JSON.stringify([[a,b],[b,a],[a,a],['x.png',a]].map(([listed,asked])=>api.declaredNames([listed])(asked)).concat(refused([a,b]),refused([a,'x.png']))));""", composed, decomposed)
        self.assertEqual(got, [composed, decomposed, composed, composed, True, False])

    def test_footage_selection_stays_short_and_covers_every_wanted_frame(self):
        got = self.node("""
const cases=[[0,1,2,3],[5],Array.from({length:900},(_,i)=>i*2),Array.from({length:400},(_,i)=>i*i)];
console.log(JSON.stringify(cases.map(c=>[c,api.frameRuns(c)])));""")
        for wanted, runs in got:
            self.assertLessEqual(len(runs), 64)
            covered = {n for a, b in runs for n in range(a, b + 1)}
            self.assertLessEqual(set(wanted), covered)
        self.assertEqual(got[0][1], [[0, 3]])
        self.assertEqual(got[1][1], [[5, 5]])

    def test_source_geometry_times_and_hdr(self):
        got = self.node("""
const s={width:1920,height:1080,pix_fmt:'yuv420p',avg_frame_rate:'25/1',color_space:'bt709'},times=[2,2.04,2.08];
const refuse=(a,b)=>{try{api.describeVideo('v.mp4',a,b);return false;}catch{return true;}};
console.log(JSON.stringify([api.describeVideo('v.mp4',s,times),api.describeVideo('v.mp4',{...s,side_data_list:[{rotation:-90}]},times),
 api.describeVideo('v.mov',{...s,width:720,height:576,sample_aspect_ratio:'16:15',color_space:undefined,pix_fmt:'yuva444p12le'},times),
 [refuse({...s,color_transfer:'smpte2084'},times),refuse(undefined,times),refuse(s,[]),refuse(s,[0,NaN]),refuse(s,[0,.2,.1])]]));""")
        plain, turned, pal, refused = got
        self.assertEqual((plain["width"], plain["height"], plain["times"], plain["duration"]), (1920, 1080, [0, .04, .08], .12))
        self.assertEqual((turned["width"], turned["height"]), (1080, 1920))
        self.assertEqual((pal["width"], pal["matrix"], pal["alpha"]), (768, "smpte170m", True))
        self.assertFalse(plain["alpha"])
        self.assertEqual(refused, [True] * 5)

    def test_draft_fps_only_lowers_the_rate(self):
        got = self.node("""
const c={duration:2,fps:30,width:64,height:64},f=o=>{try{return api.captureSettings(o,c).fps;}catch(e){return e.message;}};
console.log(JSON.stringify([f({}),f({fps:'12',scale:'0.5'}),f({fps:'60'}),f({fps:'0'}),f({fps:'x'})]));""")
        self.assertEqual(got[:2], [30, 12])
        self.assertTrue(all("invalid --fps" in message for message in got[2:]), got)

    def test_engine_maps_film_time_to_source_frames_and_awaits_scene_promises(self):
        script = r"""
const fs=await import('node:fs'),vm=(await import('node:vm')).default;
const element=()=>({style:{},isConnected:true,appendChild(){},getContext:()=>({}),addEventListener(){}});
const times=n=>Array.from({length:n},(_,i)=>i);
const c={console,Intl,URL,URLSearchParams,location:{search:'?render=1',href:'http://127.0.0.1/reel/index.html'},document:{createElement:element},
 __videos:{'assets/a b.mp4':{id:'0',width:16,height:16,duration:4,times:times(96).map(i=>i/24)},
           'assets/ms.webm':{id:'1',width:16,height:16,duration:2,times:times(60).map(i=>Math.round(i/30*1000)/1000)}}};
c.window=c;c.addEventListener=()=>{};vm.createContext(c);
vm.runInContext(fs.readFileSync(process.argv[2],'utf8'),c);
const R=c.REEL,plan=(o,t,src='../assets/a b.mp4')=>{const v=R.video(element(),src,o);return t.map(x=>v&&c.__video.plan([[x,x]])).map(p=>p[v.id].at(-1));};
const one=(o,ts,src='../assets/a b.mp4')=>{
  const ctx=vm.createContext({console,Intl,URL,URLSearchParams,location:c.location,document:c.document,__videos:c.__videos});ctx.window=ctx;ctx.addEventListener=()=>{};
  vm.runInContext(fs.readFileSync(process.argv[2],'utf8'),ctx);const v=ctx.REEL.video(element(),src,o);
  return ts.map(t=>ctx.__video.plan([[t,t]])[v.id][0]);};
const refuse=(o,src)=>{try{one(o,[0],src);return '';}catch(e){return e.message;}};
R.overlay(()=>new Promise(r=>setTimeout(()=>{c.done=true;r();},20)));
const pending=c.__seek(1);await pending;
console.log(JSON.stringify({
 offset:one({at:1,in:.5,out:1.5},[0,1,1+1/24,1.5,1.999,2,3]),
 half:one({speed:.5},[0,1,2]),back:one({speed:-1,in:1,out:2},[0,.5,1,5]),
 ramp:one({time:lt=>lt*lt},[0,1,1.5]),
 ms:one({},times(60).map(i=>i/30),'../assets/ms.webm'),
 sub:(()=>{const v=R.video(element(),'../assets/ms.webm',{});return c.__video.plan([[.98,1],[.99,1],[1.01,1]])['1'];})(),
 awaited:c.done===true,
 refused:[refuse({},'../assets/none.mp4'),refuse({in:2,out:1}),refuse({in:9}),refuse({out:9}),refuse({time:()=>NaN})]}));"""
        got = self.node(script, str(KIT / "assets/engine/engine.js"))
        # 24 fps source: in 0.5 s = frame 12, out 1.5 s excludes frame 36; it holds outside the window.
        self.assertEqual(got["offset"], [12, 12, 13, 24, 35, 35, 35])
        self.assertEqual(got["half"], [0, 12, 24])
        self.assertEqual(got["back"], [47, 36, 24, 24])
        self.assertEqual(got["ramp"], [0, 24, 54])
        self.assertEqual(got["ms"], list(range(60)), "millisecond container timestamps slip a frame")
        self.assertEqual(got["sub"], [30], "sub-frame samples must share the output frame's footage")
        self.assertTrue(got["awaited"])
        self.assertIn("render_files", got["refused"][0])
        self.assertTrue(all(got["refused"]), got["refused"])


@unittest.skipUnless(NODE and FFMPEG and sys.platform != "win32", "optional Node/FFmpeg unavailable")
class CaptureStreamTests(unittest.TestCase):
    """Chrome can switch between rgb24 and rgba PNGs inside one film; no frame may be lost or blended differently."""

    W, H, FPS = 64, 36, 12

    def capture(self, levels, *, sub=1, scale=1, stills=False, frames=None):
        """Send one flat grey PNG per level, in runs of both pixel formats, through the renderer's own FFmpeg stages."""
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        folder = self.root / "100%d"  # a percent sign in the path must not become part of the still name pattern
        folder.mkdir()
        for i, level in enumerate(levels):
            alpha = i % 7 in (2, 3, 6)
            (self.root / f"in{i:04d}").write_bytes(png(self.W, self.H, (level,) * 3, alpha=alpha))
        width, height = (self.W, self.H) if scale >= 1 else (round(self.W * scale), round(self.H * scale))
        options = {"capture": {"scale": scale, "sub": sub, "fps": self.FPS, "crf": 1, "preset": "ultrafast", "color": "swscale", "outWidth": width, "outHeight": height},
                   "count": frames or len(levels) // sub, "stills": stills, "partial": str(folder), "staged": str(folder / "encoded.mp4"), "maxBytes": 10**8}
        script = """
import fs from 'node:fs';import path from 'node:path';
const [,url,ffmpeg,root,options]=process.argv,api=await import(url);
const sink=api.openSink(ffmpeg,JSON.parse(options));sink.input.on('error',()=>{});
for(const name of fs.readdirSync(root).filter(x=>x.startsWith('in')).sort())sink.input.write(fs.readFileSync(path.join(root,name)));
sink.input.end();
try{await sink.done;}catch(e){console.error(e.message);process.exitCode=3;}"""
        result = subprocess.run([NODE, "--input-type=module", "-e", script, (KIT / "scripts/render.mjs").as_uri(), FFMPEG, str(self.root), json.dumps(options)],
                                capture_output=True, text=True, encoding="utf-8", timeout=60)
        return result, folder, (width, height)

    def grey(self, source, size):
        raw = subprocess.run([FFMPEG, "-v", "error", "-i", "-", "-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], input=source.read_bytes(), capture_output=True, check=True, timeout=60).stdout
        frame = size[0] * size[1] * 3
        self.assertEqual(len(raw) % frame, 0)
        return [raw[at + frame // 2] for at in range(0, len(raw), frame)]

    def test_every_frame_survives_a_pixel_format_change(self):
        for sub, scale in ((1, 1), (2, 1), (4, 1), (1, .5), (4, .5), (1, 2), (3, 2)):
            with self.subTest(sub=sub, scale=scale):
                levels = [20 + i * 37 % 200 for i in range(20 * sub)]
                result, folder, size = self.capture(levels, sub=sub, scale=scale)
                self.assertEqual((result.returncode, result.stderr), (0, ""))
                got = self.grey(folder / "encoded.mp4", size)
                want = [sum(levels[i:i + sub]) / sub for i in range(0, len(levels), sub)]
                self.assertEqual(len(got), len(want))
                for i, (a, b) in enumerate(zip(got, want)):
                    self.assertLessEqual(abs(a - b), 4, f"frame {i}: {a}, expected {b}")

    def test_stills_get_one_pixel_format_and_keep_their_values(self):
        levels = [10, 60, 110, 160, 210, 250, 30, 90]
        result, folder, size = self.capture(levels, stills=True)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        files = sorted(folder.iterdir())
        self.assertEqual([f.name for f in files], [f"{i:06d}.png" for i in range(8)])
        self.assertEqual({f.read_bytes()[25] for f in files}, {2})  # PNG colour type 2: RGB without alpha
        self.assertEqual([self.grey(f, size)[0] for f in files], levels)

    def test_a_cancelled_render_starts_no_encoder(self):
        with tempfile.TemporaryDirectory() as td:
            script = """
import {ChildProcess} from 'node:child_process';
const [,url,ffmpeg,partial]=process.argv,api=await import(url);let spawned=0;const spawn=ChildProcess.prototype.spawn;
ChildProcess.prototype.spawn=function(...args){spawned++;return spawn.apply(this,args);};
const options=cancelled=>({capture:{scale:1,sub:1,fps:4,crf:16,preset:'ultrafast',color:'swscale'},count:1,stills:false,partial,staged:partial+'/v.mp4',maxBytes:1e6,cancelled});
const attempt=async cancelled=>{spawned=0;try{await api.openSink(ffmpeg,options(cancelled)).kill();return [spawned,''];}catch(e){return [spawned,e.message];}};
console.log(JSON.stringify([await attempt(()=>true),await attempt(()=>false)]));"""
            result = subprocess.run([NODE, "--input-type=module", "-e", script, (KIT / "scripts/render.mjs").as_uri(), FFMPEG, td], capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), [[0, "cancelled before the encoder"], [2, ""]])

    def test_a_failed_encoder_ends_the_capture_with_its_own_message(self):
        self.FPS = -1
        result, _, _ = self.capture([50] * 40)
        self.assertEqual(result.returncode, 3)
        self.assertIn("failed", result.stderr)


class ScaffoldTests(unittest.TestCase):
    def project(self, root, **kwargs):
        font = root / "Face.ttf"
        font.write_bytes(b"font-fixture")
        out = root / "project"
        load("new_project.py")["initialize"](out, **{"fonts": [font], **kwargs})
        return out

    def test_channel_and_ratio_set_the_canvas_and_conflicts_refuse(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            font = root / "Face.ttf"
            font.write_bytes(b"font-fixture")
            cases = {("--channel", "shorts"): (1080, 1920), ("--channel", "youtube"): (1920, 1080), ("--channel", "feed"): (1080, 1350),
                     ("--channel", "square"): (1080, 1080), ("--ratio", "9:16"): (1080, 1920), (): (1920, 1080), ("--width", "640", "--height", "360"): (640, 360)}
            for i, (flags, size) in enumerate(cases.items()):
                with self.subTest(flags=flags):
                    dest = root / f"p{i}"
                    result = subprocess.run([sys.executable, str(KIT / "scripts/new_project.py"), str(dest), "--font", str(font), *flags], capture_output=True, text=True, timeout=30)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    config = json.loads((dest / "project.json").read_text(encoding="utf-8"))
                    self.assertEqual((config["width"], config["height"]), size)
                    self.assertIn(f"width: {size[0]}, height: {size[1]}", (dest / "reel/scenes.js").read_text(encoding="utf-8"))
            for flags in (("--channel", "shorts", "--width", "640"), ("--channel", "shorts", "--ratio", "1:1"), ("--channel", "radio")):
                dest = root / "refused"
                result = subprocess.run([sys.executable, str(KIT / "scripts/new_project.py"), str(dest), "--font", str(font), *flags], capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, 2, flags)
                self.assertFalse(dest.exists())

    def test_font_names_with_spaces_and_hangul_become_safe_copies(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            fonts = []
            for i, name in enumerate(("My Display Bold.ttf", "본고딕.otf", "명조.otf", "Plain-Name.ttf")):
                path = root / name
                path.write_bytes(b"font-%d" % i)
                fonts.append(path)
            out = self.project(root, fonts=fonts)
            config = json.loads((out / "project.json").read_text(encoding="utf-8"))
            self.assertEqual([row["source_name"] for row in config["fonts"]], [f.name for f in fonts])
            css = (out / "reel/fonts/fonts.css").read_text(encoding="utf-8")
            for source, row in zip(fonts, config["fonts"]):
                self.assertRegex(row["file"], r"^reel/fonts/[A-Za-z0-9][A-Za-z0-9._-]*$")
                self.assertEqual((out / row["file"]).read_bytes(), source.read_bytes())
                self.assertIn(row["file"], config["render_files"])
                self.assertIn(Path(row["file"]).name, css)
            self.assertEqual(len({row["file"] for row in config["fonts"]}), 4)
            self.assertEqual(config["fonts"][3]["file"], "reel/fonts/Plain-Name.ttf")
            names = ", ".join(f'"{family}"' for family in dict.fromkeys(row["family"] for row in config["fonts"]))
            self.assertIn(f"--mono: {names}, monospace;", css)  # none is monospaced: keep the supplied fonts, not a system one

    def test_a_new_project_runs_through_timeline_without_edits(self):
        with tempfile.TemporaryDirectory() as td:
            out = self.project(Path(td), duration=12.5, fps=24)
            self.assertFalse((out / "timing.json").exists())
            script = json.loads((out / "script.json").read_text(encoding="utf-8"))
            self.assertEqual(script, {"duration": 12.5, "fps": 24, "lines": [], "sfx": [], "scenes": [{"id": "placeholder", "start": 0, "end": 12.5}]})
            self.assertIn("id: 'placeholder', start: 0, end: REEL.duration", (out / "reel/scenes.js").read_text(encoding="utf-8"))
            result = subprocess.run([sys.executable, str(KIT / "scripts/timeline.py"), str(out / "script.json")], capture_output=True, text=True, encoding="utf-8", timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertNotRegex(result.stdout, "WARN|FAIL")
            timeline = json.loads((out / "timeline.json").read_text(encoding="utf-8"))
            self.assertEqual((timeline["duration"], timeline["fps"], timeline["scenes"]), (12.5, 24, [{"id": "placeholder", "start": 0, "end": 12.5}]))
            page = json.loads((out / "reel/timeline.js").read_text(encoding="utf-8").split("window.TL = ")[1].rstrip().rstrip(";"))
            self.assertEqual(page["cues"], {"scene.placeholder": 0, "scene.placeholder.end": 12.5})

    def test_the_mono_token_puts_supplied_monospaced_fonts_first(self):
        cases = {"Sans": (0, (2, 11, 6, 4)), "Fixed": (1, (0, 0, 0, 0)), "Panose": (0, (2, 11, 6, 9)), "Symbol": (0, (5, 0, 0, 9))}
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            fonts = []
            for family, (pitch, panose) in cases.items():
                path = root / f"{family}.ttf"
                path.write_bytes(sfnt(family, pitch, panose))
                fonts.append(path)
            css = (self.project(root, fonts=fonts) / "reel/fonts/fonts.css").read_text(encoding="utf-8")
        self.assertIn('--mono: "Fixed", "Panose", "Sans", "Symbol", monospace;', css)
        self.assertIn('--display: "Sans", "Fixed", "Panose", "Symbol", sans-serif;', css)

    def test_unsafe_asset_names_and_colours_leave_no_project(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            texture = root / "Base Color.png"
            texture.write_bytes(b"x")
            percent = root / "a%2fb.png"
            percent.write_bytes(b"x")
            for kwargs in ({"assets": [percent]}, {"assets": [texture, texture]}, {"bg": "red"}, {"ink": "#fff"}, {"accent": "#000000;}"}):
                with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                    self.project(root, **kwargs)
                self.assertFalse((root / "project").exists())
            out = self.project(root, assets=[texture])
            self.assertEqual((out / "assets/Base Color.png").read_bytes(), b"x")

    def test_scaffold_is_a_placeholder_in_the_projects_own_colours(self):
        with tempfile.TemporaryDirectory() as td:
            out = self.project(Path(td), bg="#102030", ink="#F0F0F0", accent="#33AA55")
            page = (out / "reel/index.html").read_text(encoding="utf-8")
            for token in ("--bg: #102030;", "--ink: #F0F0F0;", "--accent: #33AA55;"):
                self.assertIn(token, page)
            scenes = (out / "reel/scenes.js").read_text(encoding="utf-8")
            self.assertIn("PLACEHOLDER", scenes)
            self.assertFalse((out / "reel/_example_scenes.js").exists())
            for name in ("scenes.js", "fx.js", "index.html"):
                text = (out / "reel" / name).read_text(encoding="utf-8")
                body = re.sub(r"/\*.*?\*/|<!--.*?-->", "", text, flags=re.S)
                self.assertNotRegex(body, r"(?i)timecode|letterbox|vignette|grain|corners|F3C27A|F3EFE6|FFE2B0|Pretendard|Anton", name)
                if name != "index.html":
                    self.assertNotRegex(body, r"#[0-9A-Fa-f]{3,8}\b|rgba?\(", name)


def sfnt(family, fixed_pitch, panose):
    """The tables new_project.py reads, and no glyphs."""
    text = family.encode("utf-16-be")
    tables = {b"OS/2": bytes(4) + struct.pack(">H", 400) + bytes(26) + bytes(panose) + bytes(6),
              b"name": struct.pack(">HHH", 0, 1, 18) + struct.pack(">6H", 3, 1, 1033, 1, len(text), 0) + text,
              b"post": bytes(12) + struct.pack(">I", fixed_pitch) + bytes(16)}
    head, body = b"", b""
    for tag, data in tables.items():
        head += struct.pack(">4sIII", tag, 0, 12 + 16 * len(tables) + len(body), len(data))
        body += data
    return b"\x00\x01\x00\x00" + struct.pack(">HHHH", len(tables), 0, 0, 0) + head + body


def png(width, height, rgb, alpha=False):
    chunk = lambda kind, data: struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    rows = (b"\x00" + (bytes(rgb) + b"\xff" * alpha) * width) * height
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6 if alpha else 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")


# (module (func (export "add") (param i32 i32) (result i32) local.get 0 local.get 1 i32.add))
ADD_WASM = bytes.fromhex("0061736d0100000001070160027f7f017f030201000707010361646400000a09010700200020016a0b")


@unittest.skipUnless(os.environ.get("SHOW_REEL_HOST_TOOLS"), "optional real browser/FFmpeg: run explicit host smoke")
class HostRendererTests(unittest.TestCase):
    W, H, BITS = 320, 180, 8

    def setUp(self):
        self.tools = json.loads(Path(os.environ["SHOW_REEL_HOST_TOOLS"]).read_text(encoding="utf-8"))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.dest = self.root / "project"

    def ffmpeg(self, *args, **kwargs):
        result = subprocess.run([self.tools["binaries"]["ffmpeg"], "-v", "error", "-nostdin", *map(str, args)] if "input" not in kwargs
                                else [self.tools["binaries"]["ffmpeg"], "-v", "error", *map(str, args)], capture_output=True, timeout=120, **kwargs)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def scaffold(self, scenes, *, duration, fps=30, files=None, page=None):
        result = subprocess.run([sys.executable, str(KIT / "scripts/new_project.py"), str(self.dest), "--font", os.environ["SHOW_REEL_FONT"],
                                 "--duration", str(duration), "--fps", str(fps), "--width", str(self.W), "--height", str(self.H)], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        path = self.dest / "reel/scenes.js"
        path.write_text(path.read_text(encoding="utf-8").split("/* PLACEHOLDER")[0] + scenes, encoding="utf-8", newline="\n")
        config_path = self.dest / "project.json"
        config = json.loads(config_path.read_text(encoding="utf-8"))
        for name, data in (files or {}).items():
            (self.dest / name).parent.mkdir(parents=True, exist_ok=True)
            (self.dest / name).write_bytes(data)
            config["render_files"].append(name)
        config_path.write_text(json.dumps(config), encoding="utf-8", newline="\n")
        if page:
            index = self.dest / "reel/index.html"
            index.write_text(page(index.read_text(encoding="utf-8")), encoding="utf-8", newline="\n")

    def render(self, out, *flags):
        t = self.tools
        command = [t["binaries"]["node"], str(KIT / "scripts/render.mjs"), "--dir", str(self.dest / "reel"), "--out", str(out), "--browser", t["chrome"],
                   "--dependency-root", t["available_puppeteer_core"]["root"], "--ffmpeg", t["binaries"]["ffmpeg"], "--ffprobe", t["binaries"]["ffprobe"], *flags]
        return subprocess.run(command, capture_output=True, text=True, encoding="utf-8", timeout=180)

    def coded_clip(self, frames, rate, suffix=".mp4"):
        """A clip whose frame n shows n as black and white columns, most significant bit first."""
        out = self.root / f"clip-{str(rate).replace('/', '_')}{suffix}"
        column = self.W // self.BITS
        raw = b"".join(b"".join((b"\xff" if n >> (self.BITS - 1 - b) & 1 else b"\x00") * column for b in range(self.BITS)) * self.H for n in range(frames))
        codec = ["-c:v", "libvpx-vp9", "-crf", "10", "-b:v", "0", "-deadline", "realtime"] if suffix == ".webm" else ["-c:v", "libx264", "-crf", "12"]
        self.ffmpeg("-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{self.W}x{self.H}", "-r", rate, "-i", "-", *codec, "-g", "12", "-pix_fmt", "yuv420p", out, input=raw)
        return out.read_bytes()

    def read_codes(self, video):
        raw = self.ffmpeg("-i", video, "-f", "rawvideo", "-pix_fmt", "gray", "-")
        size, column, codes = self.W * self.H, self.W // self.BITS, []
        for at in range(0, len(raw), size):
            row = raw[at + size // 2:at + size // 2 + self.W]
            levels = [row[b * column + column // 2] for b in range(self.BITS)]
            self.assertTrue(all(v < 40 or v > 215 for v in levels), f"blended footage in frame {at // size}: {levels}")
            codes.append(int("".join("1" if v > 127 else "0" for v in levels), 2))
        return codes

    def test_each_output_frame_shows_the_expected_source_frame(self):
        # One second each: same rate with an in point, 24 and 59.94 and ms-timestamp WebM sources, a late start with an out point, half speed, backwards.
        cases = [("a.mp4", "30", "in:.5", lambda t: t + .5), ("b.mp4", "24", "in:1", lambda t: t + 1), ("c.mp4", "60000/1001", "in:.75", lambda t: t + .75),
                 ("d.webm", "30", "in:.2", lambda t: t + .2), ("a.mp4", "30", "at:4.4,in:1,out:1.3", lambda t: min(max(1 + t - .4, 1), 1.3 - .002)),
                 ("a.mp4", "30", "in:2,speed:.5", lambda t: 2 + t / 2), ("b.mp4", "24", "in:.5,out:2,speed:-1", lambda t: min(2 - t, 2 - .002))]
        clips = {"assets/a.mp4": self.coded_clip(120, "30"), "assets/b.mp4": self.coded_clip(100, "24"),
                 "assets/c.mp4": self.coded_clip(180, "60000/1001"), "assets/d.webm": self.coded_clip(60, "30", ".webm")}
        scenes = "".join(f"REEL.scene({{id:'s{i}',start:{i},end:{i + 1},setup(el){{REEL.video(el,'../assets/{name}',{{{options}}});}}}});\n" for i, (name, _, options, _) in enumerate(cases))
        self.scaffold(scenes, duration=len(cases), files=clips)
        config_path = self.dest / "project.json"
        config = json.loads(config_path.read_text(encoding="utf-8"))
        config["cuts"] = list(range(1, len(cases)))
        config_path.write_text(json.dumps(config), encoding="utf-8")
        expected = []
        for _, rate, _, source in cases:
            num, den = (int(x) for x in (rate + "/1").split("/")[:2])
            expected += [int((source(k / 30) + .001) * num / den) for k in range(30)]
        hashes = []
        for name, flags in (("one.mp4", ()), ("two.mp4", ()), ("blur.mp4", ("--sub", "4", "--shutter", "1"))):
            result = self.render(self.root / name, *flags)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(self.read_codes(self.root / name), expected, name)
            hashes.append(self.ffmpeg("-i", self.root / name, "-f", "framemd5", "-"))
        self.assertEqual(hashes[0], hashes[1], "two renders of one project differ")
        receipt = json.loads(Path(str(self.root / "one.mp4") + ".receipt.json").read_text(encoding="utf-8"))
        self.assertEqual(receipt["inputs"]["assets/a.mp4"], hashlib.sha256(clips["assets/a.mp4"]).hexdigest())
        self.assertEqual(receipt["videos"]["assets/d.webm"], {"source_frames": 60, "first": 6, "last": 35, "distinct": 30})
        self.assertEqual(list(self.root.glob("*.partial-*")), [])
        # Out of order stills land on the same frames.
        result = self.render(self.root / "stills", "--stills", "1.5,0,1.5")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(sorted(p.name for p in (self.root / "stills").iterdir()), ["000000.png", "000001.png", "000002.png"])
        self.assertEqual([self.read_codes(self.root / "stills" / f"{i:06}.png")[0] for i in range(3)], [36, 15, 36])

    def test_footage_keeps_its_colours(self):
        colors = [(16, 16, 16), (200, 40, 40), (40, 160, 60), (30, 60, 200), (235, 200, 60)]
        step = self.W // len(colors)
        row = b"".join(bytes(c) * step for c in colors)
        clip = self.root / "patches.mp4"
        self.ffmpeg("-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{self.W}x{self.H}", "-r", "30", "-i", "-", "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv444p",
                    "-c:v", "libx264", "-crf", "1", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", clip, input=row * self.H * 6)
        self.scaffold("REEL.scene({id:'v',start:0,end:.2,setup(el){REEL.video(el,'../assets/p.mp4');}});", duration=.2, files={"assets/p.mp4": clip.read_bytes()})
        result = self.render(self.root / "s", "--stills", "0")
        self.assertEqual(result.returncode, 0, result.stderr)
        raw = self.ffmpeg("-i", self.root / "s/000000.png", "-f", "rawvideo", "-pix_fmt", "rgb24", "-")
        for i, color in enumerate(colors):
            at = (self.H // 2 * self.W + i * step + step // 2) * 3
            self.assertTrue(all(abs(a - b) <= 3 for a, b in zip(raw[at:at + 3], color)), (tuple(raw[at:at + 3]), color))

    def test_playing_a_video_undeclared_footage_and_broken_footage_refuse(self):
        faults = {
            "drawn with REEL.video|draw it with REEL.video": ("const v=document.createElement('video');v.muted=true;v.src='../assets/a.mp4';document.body.append(v);", None),
            "add it to render_files": ("REEL.scene({id:'v',start:0,end:1,setup(el){REEL.video(el,'../assets/other.mp4');}});", None),
            "subprocess failed": ("", b"#EXTM3U\n#EXTINF:1,\n/etc/hosts\n"),
        }
        clip = self.coded_clip(12, "30")
        for message, (scene, data) in faults.items():
            with self.subTest(message=message):
                self.dest = self.root / f"p{len(message)}"
                self.scaffold(scene, duration=1, files={"assets/a.mp4": data or clip})
                out = self.root / f"o{len(message)}.mp4"
                result = self.render(out)
                self.assertNotEqual(result.returncode, 0)
                self.assertRegex(result.stderr, message)
                self.assertFalse(out.exists())

    def test_seek_promises_are_awaited_and_a_stuck_seek_names_its_frame(self):
        slow = "REEL.scene({id:'a',start:0,end:1,setup(el){this.el2=el;},async render(lt){await new Promise(r=>setTimeout(r,30));this.el2.style.background=lt<.5?'#ff0000':'#0000ff';}});"
        self.scaffold(slow, duration=1, fps=4)
        result = self.render(self.root / "slow.mp4", "--crf", "0")
        self.assertEqual(result.returncode, 0, result.stderr)
        raw = self.ffmpeg("-i", self.root / "slow.mp4", "-vf", "crop=2:2:160:90", "-f", "rawvideo", "-pix_fmt", "rgb24", "-")
        self.assertEqual([raw[i * 12] > 127 for i in range(4)], [True, True, False, False])
        for name, body in {"stuck": "return new Promise(()=>{})", "busy": "for(;;);", "thrown": "throw Error('scene broke')"}.items():
            with self.subTest(fault=name):
                self.dest = self.root / name
                self.scaffold(f"REEL.scene({{id:'a',start:0,end:1,render(lt){{if(lt>=.5){{{body}}}}}}});", duration=1, fps=4)
                result = self.render(self.root / f"{name}.mp4", "--seek-timeout", "1")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("frame 2 (t=0.5 s): " + ("scene broke" if name == "thrown" else "did not finish in 1 s"), result.stderr)
                failure = json.loads(Path(str(self.root / f"{name}.mp4") + ".failure.json").read_text(encoding="utf-8"))
                self.assertTrue(all(failure["cleanup"].values()))
                with self.assertRaises(ProcessLookupError):
                    os.kill(failure["browser_pid"], 0)

    def test_modules_import_map_wasm_worker_and_external_textures_load(self):
        gltf = json.dumps({"asset": {"version": "2.0"}, "images": [{"uri": "Base Color.png"}], "buffers": [{"uri": "mesh.bin", "byteLength": 4}]}).encode()
        scene = b"""
import {paint} from 'kit';
import {offset} from 'kit/extra/offset.mjs';
const load=async()=>{
  const wasm=await WebAssembly.instantiateStreaming(fetch('../assets/add.wasm'));
  const gltf=await (await fetch('../assets/scene.gltf')).json();
  const mesh=new Uint8Array(await (await fetch('../assets/'+gltf.buffers[0].uri)).arrayBuffer());
  const bitmap=await createImageBitmap(await (await fetch('../assets/'+gltf.images[0].uri)).blob());
  const embedded=new Image();embedded.src=URL.createObjectURL(await (await fetch('../assets/Base Color.png')).blob());await embedded.decode();
  const worker=new Worker(URL.createObjectURL(new Blob(['onmessage=e=>postMessage(e.data*2)'])));
  const doubled=await new Promise((ok,no)=>{worker.onmessage=e=>ok(e.data);worker.onerror=no;worker.postMessage(21);});worker.terminate();
  if(wasm.instance.exports.add(2,3)!==5||mesh[3]!==4||doubled!==42||offset!==7||embedded.naturalWidth!==4)throw Error('module inputs wrong');
  return bitmap;
};
REEL.config({duration:1,fps:4,width:320,height:180});
REEL.scene({id:'gl',start:0,end:1,async setup(el){this.draw=paint(el,await load());},render(lt){this.draw(lt);}});
"""
        kit = b"""
export function paint(el,bitmap){
  const c=document.createElement('canvas');c.width=320;c.height=180;c.style.position='absolute';el.append(c);
  const gl=c.getContext('webgl2',{preserveDrawingBuffer:true}),p=gl.createProgram();
  for(const [type,src] of [[gl.VERTEX_SHADER,'#version 300 es\\nvoid main(){vec2 v=vec2(gl_VertexID%2*4-1,gl_VertexID/2*4-1);gl_Position=vec4(v,0,1);}'],
    [gl.FRAGMENT_SHADER,'#version 300 es\\nprecision highp float;uniform sampler2D m;uniform float t;out vec4 o;void main(){o=gl_FragCoord.x<320.*t?texture(m,vec2(.5)):vec4(0,0,0,1);}']]){
    const s=gl.createShader(type);gl.shaderSource(s,src);gl.compileShader(s);if(!gl.getShaderParameter(s,gl.COMPILE_STATUS))throw Error(gl.getShaderInfoLog(s));gl.attachShader(p,s);}
  gl.linkProgram(p);gl.useProgram(p);gl.bindTexture(gl.TEXTURE_2D,gl.createTexture());
  gl.texImage2D(gl.TEXTURE_2D,0,gl.RGBA,gl.RGBA,gl.UNSIGNED_BYTE,bitmap);gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_MIN_FILTER,gl.NEAREST);
  return t=>{gl.uniform1f(gl.getUniformLocation(p,'t'),t);gl.drawArrays(gl.TRIANGLES,0,3);};
}
"""
        files = {"reel/main.js": scene, "reel/lib/kit.js": kit, "reel/lib/extra/offset.mjs": b"export const offset=7;", "assets/add.wasm": ADD_WASM,
                 "assets/scene.gltf": gltf, "assets/mesh.bin": bytes([1, 2, 3, 4]), "assets/Base Color.png": png(4, 4, (20, 200, 90))}
        imports = '<script type="importmap">\n{"imports":{"kit":"./lib/kit.js","kit/extra/":"./lib/extra/"}}\n</script>\n</head>'
        self.scaffold("", duration=1, fps=4, files=files,
                      page=lambda s: s.replace("</head>", imports).replace('<script src="scenes.js"></script>', '<script type="module" src="main.js"></script>'))
        result = self.render(self.root / "s", "--stills", "0,.5")
        self.assertEqual(result.returncode, 0, result.stderr)
        raw = self.ffmpeg("-i", self.root / "s/000001.png", "-f", "rawvideo", "-pix_fmt", "rgb24", "-")
        left, right = (tuple(raw[(90 * 320 + x) * 3:(90 * 320 + x) * 3 + 3]) for x in (40, 280))
        self.assertTrue(all(abs(a - b) <= 1 for a, b in zip(left, (20, 200, 90))), left)
        self.assertEqual(right, (0, 0, 0))
        # The same page with an inline script beside the map, or with one import undeclared, still refuses.
        index = self.dest / "reel/index.html"
        page = index.read_text(encoding="utf-8")
        index.write_text(page.replace("</head>", "<script>globalThis.sneaked=1</script></head>"), encoding="utf-8")
        result = self.render(self.root / "inline", "--stills", "0")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("inline script", result.stderr)
        index.write_text(page, encoding="utf-8")
        config = json.loads((self.dest / "project.json").read_text(encoding="utf-8"))
        config["render_files"].remove("reel/lib/extra/offset.mjs")
        (self.dest / "project.json").write_text(json.dumps(config), encoding="utf-8")
        result = self.render(self.root / "undeclared", "--stills", "0", "--timeout", "10")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("undeclared asset: reel/lib/extra/offset.mjs", result.stderr)

    def test_half_size_low_rate_draft_keeps_the_film_length(self):
        self.scaffold("REEL.scene({id:'a',start:0,end:2,render(){}});", duration=2, fps=30)
        out = self.root / "draft.mp4"
        result = self.render(out, "--scale", "0.5", "--fps", "12")
        self.assertEqual(result.returncode, 0, result.stderr)
        receipt = json.loads(result.stdout)
        self.assertEqual((receipt["decoded_frames"], receipt["width"], receipt["height"], receipt["quality"]["fps"]), (24, 160, 90, 12))

    def test_a_refused_request_inside_a_worker_fails_the_render(self):
        nested = "new Worker(URL.createObjectURL(new Blob([`fetch('https://example.invalid/nested').catch(()=>{})`])))"
        sources = {"fetch": ("fetch('https://example.invalid/first').catch(()=>{})", "https://example.invalid/first"),
                   "last frame": ("onmessage=()=>fetch('https://example.invalid/last').catch(()=>{})", "https://example.invalid/last"),
                   "socket": ("try{new WebSocket('wss://example.invalid/s')}catch(e){}", "wss://example.invalid/s"),
                   "nested": (nested, "https://example.invalid/nested"),
                   "clean": ("try{new Function('1')}catch(e){}postMessage(1)", None)}
        for name, (source, address) in sources.items():
            with self.subTest(worker=name):
                self.dest = self.root / name
                self.scaffold(f"const w=new Worker(URL.createObjectURL(new Blob([{json.dumps(source)}])));"
                              "REEL.scene({id:'a',start:0,end:1,render(lt){if(lt>=.75)w.postMessage(1);}});", duration=1, fps=4)
                for flags in ((), ("--stills", "0,.75")):
                    out = self.root / f"{name} out {len(flags)}"
                    result = self.render(out, *flags)
                    if address is None:
                        self.assertEqual(result.returncode, 0, result.stderr)
                        continue
                    self.assertNotEqual(result.returncode, 0, result.stdout)
                    self.assertFalse(out.exists())
                    failure = json.loads(Path(str(out) + ".failure.json").read_text(encoding="utf-8"))
                    self.assertIn(f"external request refused: {address}", failure["error"])

    def test_a_signal_during_a_stalled_encode_cleans_up_and_writes_the_failure(self):
        """The encoder stops reading, so only the renderer's own cleanup can end it and the decoder."""
        real, wrapper, pids = self.tools["binaries"]["ffmpeg"], self.root / "ffmpeg-stalled", self.root / "pids"
        wrapper.write_text(f"""#!{sys.executable}
import os, sys, time
args = sys.argv[1:]
if "image2pipe" in args or "nut" in args:
    with open({str(pids)!r}, "a") as stream:
        stream.write(f"{{os.getpid()}}\\n")
if "libx264" in args:
    time.sleep(120)
os.execv({real!r}, [{real!r}, *args])
""", encoding="utf-8", newline="\n")
        wrapper.chmod(0o755)
        self.scaffold("REEL.scene({id:'a',start:0,end:60,render(){}});", duration=60, fps=30)
        t = self.tools
        for name, signals in {"int": [signal.SIGINT], "term": [signal.SIGTERM], "hup": [signal.SIGHUP], "twice": [signal.SIGINT, signal.SIGINT]}.items():
            with self.subTest(signals=name):
                pids.unlink(missing_ok=True)
                out = self.root / f"{name}.mp4"
                command = [t["binaries"]["node"], str(KIT / "scripts/render.mjs"), "--dir", str(self.dest / "reel"), "--out", str(out), "--browser", t["chrome"],
                           "--dependency-root", t["available_puppeteer_core"]["root"], "--ffmpeg", str(wrapper), "--ffprobe", t["binaries"]["ffprobe"]]
                process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                started = []
                try:
                    deadline = time.monotonic() + 30
                    while len(started) < 2 and time.monotonic() < deadline and process.poll() is None:
                        time.sleep(.05)
                        started = [int(line) for line in pids.read_text().split()] if pids.exists() else []
                    self.assertEqual(len(started), 2, "decoder and encoder did not start")
                    for number in signals:
                        process.send_signal(number)
                        time.sleep(.02)
                    _, stderr = process.communicate(timeout=30)
                    self.assertEqual(process.returncode, 1, stderr)
                    failure = json.loads(Path(str(out) + ".failure.json").read_text(encoding="utf-8"))
                    self.assertIn(f"cancelled: {signals[0].name}", failure["error"])
                    self.assertEqual(set(failure["cleanup"].values()), {True})
                    self.assertFalse(out.exists())
                    for pid in (*started, failure["browser_pid"]):
                        with self.assertRaises(ProcessLookupError):
                            os.kill(pid, 0)
                finally:
                    if process.poll() is None:
                        process.kill()
                    process.communicate(timeout=10)
                    for pid in started:
                        try:
                            os.kill(pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass

    def test_a_page_that_navigates_outside_is_refused_by_address(self):
        # The content policy does not cover navigation; the request filter has to stop it.
        self.scaffold("setTimeout(()=>{location.href='https://example.invalid/away';},0);REEL.scene({id:'a',start:0,end:1,render(){}});", duration=1, fps=4)
        out = self.root / "away.mp4"
        self.assertNotEqual(self.render(out).returncode, 0)
        self.assertFalse(out.exists())
        failure = json.loads(Path(str(out) + ".failure.json").read_text(encoding="utf-8"))
        self.assertIn("external request refused: https://example.invalid/away", failure["error"])

    def test_footage_that_changes_while_it_is_read_fails_the_render(self):
        self.scaffold("REEL.scene({id:'a',start:0,end:1,setup(el){this.clip=REEL.video(el,'../assets/clip.mp4',{});},render(){}});",
                      duration=1, fps=4, files={"assets/clip.mp4": self.coded_clip(8, 8)})
        real, wrapper = self.tools["binaries"]["ffmpeg"], self.root / "ffmpeg-touch"
        clip = self.dest / "assets/clip.mp4"
        wrapper.write_text(f"""#!{sys.executable}
import os, subprocess, sys
code = subprocess.run([{real!r}, *sys.argv[1:]]).returncode
if {str(clip)!r} in sys.argv:
    os.utime({str(clip)!r}, (1, 1))
sys.exit(code)
""", encoding="utf-8", newline="\n")
        wrapper.chmod(0o755)
        self.assertEqual(self.render(self.root / "steady", "--stills", "0").returncode, 0)
        self.tools["binaries"]["ffmpeg"] = str(wrapper)
        result = self.render(self.root / "changed", "--stills", "0")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("video changed during the render: assets/clip.mp4", result.stderr)

    def test_names_listed_decomposed_load_when_the_page_writes_them_composed(self):
        name = "caf\u00e9 \ud55c\uae00"
        listed = {"assets/" + unicodedata.normalize("NFD", name) + ".png": png(4, 4, (20, 200, 90)),
                  "assets/" + unicodedata.normalize("NFD", name) + ".mp4": self.coded_clip(8, 8)}
        self.scaffold(f"REEL.scene({{id:'a',start:0,end:1,setup(el){{const im=document.createElement('img');im.src='../assets/{name}.png';im.style.cssText='position:absolute;width:320px;height:180px;z-index:2';el.append(im);"
                      f"this.clip=REEL.video(el,'../assets/{name}.mp4',{{}});}},render(){{}}}});", duration=1, fps=4, files=listed)
        result = self.render(self.root / "s", "--stills", "0")
        self.assertEqual(result.returncode, 0, result.stderr)
        raw = self.ffmpeg("-i", self.root / "s/000000.png", "-f", "rawvideo", "-pix_fmt", "rgb24", "-")
        self.assertEqual(tuple(raw[:3]), (20, 200, 90))

    def test_a_film_survives_captures_that_change_pixel_format(self):
        """Chrome's own switch is not reproducible in a small scene, so a wrapper re-encodes some of its PNGs as rgba."""
        real, wrapper = self.tools["binaries"]["ffmpeg"], self.root / "ffmpeg-mixed"
        wrapper.write_text(f"""#!{sys.executable}
import re, subprocess, sys
real, args = {real!r}, sys.argv[1:]
if "image2pipe" not in args:
    sys.exit(subprocess.run([real, *args]).returncode)
data = sys.stdin.buffer.read()
rgba = subprocess.run([real, "-v", "error", "-f", "image2pipe", "-c:v", "png", "-i", "-", "-fps_mode", "passthrough", "-pix_fmt", "rgba", "-c:v", "png", "-f", "image2pipe", "-"], input=data, capture_output=True, check=True).stdout
split = lambda raw: [b"\\x89PNG\\r\\n\\x1a\\n" + part for part in raw.split(b"\\x89PNG\\r\\n\\x1a\\n")[1:]]
mixed = [b if i % 7 in (2, 3, 6) else a for i, (a, b) in enumerate(zip(split(data), split(rgba), strict=True))]
sys.exit(subprocess.run([real, *args], input=b"".join(mixed)).returncode)
""", encoding="utf-8", newline="\n")
        wrapper.chmod(0o755)
        self.scaffold("REEL.scene({id:'a',start:0,end:2,setup(el){this.d=document.createElement('div');el.append(this.d);},"
                      "render(lt){this.d.style.cssText=`position:absolute;left:${lt*100}px;top:40px;width:60px;height:60px;background:#fff`;}});", duration=2, fps=12)
        frames = {}
        for sub in ("1", "4"):
            for name, tool in (("plain", real), ("mixed", str(wrapper))):
                self.tools["binaries"]["ffmpeg"] = tool
                out = self.root / f"{name}{sub}.mp4"
                result = self.render(out, "--sub", sub)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout)["decoded_frames"], 24)
                self.tools["binaries"]["ffmpeg"] = real
                frames[name] = self.ffmpeg("-i", out, "-f", "framemd5", "-")
            self.assertEqual(frames["plain"], frames["mixed"], f"--sub {sub}")


if __name__ == "__main__":
    unittest.main()
