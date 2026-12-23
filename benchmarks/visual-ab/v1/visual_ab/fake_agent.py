"""Stands in for an agent in tests: writes a small artifact and prints Claude-shaped events.

`--behaviour` picks the ending: good, crash, slow, none, corrupt, black, silent,
leak_meta, leak_visible, limit, burn, or wrong_ratio.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time


def say(**event: object) -> None:
    print(json.dumps(event), flush=True)


def film(args: argparse.Namespace) -> None:
    wide, high = (int(value) for value in args.aspect.split(":"))
    if args.behaviour == "wrong_ratio":
        wide, high = high, wide
    size = f"{wide * 20}x{high * 20}"
    hue = int(hashlib.sha256(args.seed.encode()).hexdigest()[:4], 16) % 360
    picture = f"color=black:s={size}:r=30:d=3" if args.behaviour == "black" else f"testsrc2=s={size}:r=30:d=3,hue=h={hue}"
    command = [args.ffmpeg, "-v", "error", "-nostdin", "-y", "-f", "lavfi", "-i", picture]
    if args.behaviour != "silent":
        command += ["-f", "lavfi", "-i", f"sine=f={220 + hue}:d=3", "-c:a", "aac", "-shortest"]
    if args.behaviour == "leak_meta":
        command += ["-metadata", "comment=made with visual-ab", "-metadata", "title=omh-show-reel"]
    subprocess.run([*command, "-c:v", "libx264", "-pix_fmt", "yuv420p", "film.mp4"], check=True)


def screen(args: argparse.Namespace) -> None:
    hue = int(hashlib.sha256(args.seed.encode()).hexdigest()[:4], 16) % 360
    note = "Made with omh-frontend" if args.behaviour == "leak_visible" else "Ready"
    hidden = "<!-- omh-frontend -->" if args.behaviour == "leak_meta" else ""
    paint = "background:#000;color:#000" if args.behaviour == "black" else f"background:hsl({hue} 60% 90%);color:#111"
    Path("index.html").write_text(
        f'<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width">{hidden}<title>Page</title>'
        f'<body style="{paint};font:20px sans-serif"><h1>Page</h1><p>{note}</p></body>\n', encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("kind", "behaviour", "seed", "ffmpeg", "aspect"):
        parser.add_argument(f"--{name}", required=True)
    args = parser.parse_args()
    sys.stdin.read()
    usage = {"input_tokens": 50, "output_tokens": 100, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 10}
    say(type="system", subtype="init", skills=[], mcp_servers=[], plugins=[])
    opened = sorted(path.parent.name for path in Path(".claude/skills").glob("*/SKILL.md"))[:1]
    say(type="assistant", message={"id": "one", "usage": usage, "content": [
        {"type": "tool_use", "name": "Read", "input": {"file_path": f".claude/skills/{name}/SKILL.md"}} for name in opened]})
    if args.behaviour == "crash":
        return 9
    if args.behaviour == "limit":
        say(type="result", is_error=True, api_error_status=429, result="You've hit your usage limit")
        return 1
    if args.behaviour == "burn":
        say(type="assistant", message={"id": "two", "usage": {**usage, "output_tokens": 10**9}, "content": []})
        time.sleep(60)
    if args.behaviour == "slow":
        time.sleep(60)
    if args.behaviour == "corrupt":
        name = "film.mp4" if args.kind == "film" else "index.html"
        Path(name).write_bytes(b"\x00\x01not a film" if args.kind == "film" else b"")
    elif args.behaviour != "none":
        (film if args.kind == "film" else screen)(args)
    say(type="result", is_error=False, result="Done", modelUsage={"fake": {"inputTokens": 50, "outputTokens": 100}})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
