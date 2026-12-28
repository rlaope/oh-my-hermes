"""Explicit installation of the standalone Oh-My-Hermes Desktop app."""
from __future__ import annotations

import json
from pathlib import Path
import zipfile

from ..core.errors import OmhError
from ..install.desktop_app import DesktopInstallError, install, status


def cmd_desktop(args) -> int:
    try:
        result = install(args.source, args.sha256) if args.desktop_command == "install" else status()
    except (DesktopInstallError, OSError, ValueError, zipfile.BadZipFile) as exc:
        raise OmhError(str(exc)) from exc
    if args.json:
        print(json.dumps(result))
    elif result.get("supported") is False:
        print(f"Desktop status is available on macOS. Download Windows and Linux packages at {result['downloads']}")
    elif result.get("installed"):
        print(f"Oh-My-Hermes Desktop {result['version']}\n{result['path']}")
        if args.desktop_command == "install":
            print("Open Oh-My-Hermes from Applications to continue your sessions.")
    else:
        print(result.get("error") or "Desktop is not installed. Run `omh desktop install`.")
    return int("error" in result)


def _add_desktop_commands(sub) -> None:
    group = sub.add_parser("desktop", help="Install or inspect the standalone Oh-My-Hermes Desktop app.")
    commands = group.add_subparsers(dest="desktop_command", required=True)
    install_cmd = commands.add_parser("install", help="Install the official desktop release on macOS.")
    install_cmd.add_argument("--from", dest="source", type=Path, help="Use a local Oh-My-Hermes.app or release .zip.")
    install_cmd.add_argument("--sha256", help="Expected SHA256 for a local zip (otherwise read .zip.sha256).")
    install_cmd.add_argument("--json", action="store_true")
    install_cmd.set_defaults(func=cmd_desktop)
    status_cmd = commands.add_parser("status", help="Show the installed desktop path and version without a network request.")
    status_cmd.add_argument("--json", action="store_true")
    status_cmd.set_defaults(func=cmd_desktop)
