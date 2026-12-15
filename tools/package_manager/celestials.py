#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Package the standalone Hermes Desktop theme from the release wheel."""

from __future__ import annotations

import argparse
from pathlib import Path
import stat
import sys
from zipfile import BadZipFile, ZipFile, ZipInfo

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.package_manager.metadata import (  # noqa: E402
    DistributionError,
    PROJECT_ROOT,
    inspect_wheel,
    prepare_distribution_output,
)


PLUGIN = "omh-celestials/plugin.js"
WHEEL_MEMBER = f"omh/install/desktop/{PLUGIN}"
SOURCE = PROJECT_ROOT / "src/install/desktop" / PLUGIN
README = PROJECT_ROOT / "examples/desktop-plugins/omh-celestials/README.md"


def build_celestials(wheel: Path, output: Path) -> Path:
    """Verify the wheel payload before creating the two-file Desktop archive."""
    if wheel.is_symlink() or not wheel.is_file():
        raise DistributionError("Celestials requires a regular wheel file")
    inspect_wheel(wheel)
    expected = SOURCE.read_bytes()
    with ZipFile(wheel) as archive:
        if archive.namelist().count(WHEEL_MEMBER) != 1:
            raise DistributionError(f"wheel must contain exactly one {WHEEL_MEMBER}")
        member = archive.getinfo(WHEEL_MEMBER)
        if stat.S_ISLNK(member.external_attr >> 16):
            raise DistributionError("Celestials wheel member must not be a link")
        if member.file_size != len(expected):
            raise DistributionError("Celestials wheel member size differs from the generated plugin")
        plugin = archive.read(member)
        if plugin != expected:
            raise DistributionError("Celestials wheel member differs from the generated plugin")

    readme = README.read_bytes()
    output = prepare_distribution_output(output)
    with ZipFile(output, "x") as archive:
        # Fixed order, DOS epoch and Unix modes. Store verbatim so zip bytes
        # also stay identical across zlib versions on release retries.
        for name, content in ((PLUGIN, plugin), ("omh-celestials/README.md", readme)):
            entry = ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = (stat.S_IFREG | 0o644) << 16
            archive.writestr(entry, content)
    return output


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheel", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        output = build_celestials(args.wheel, args.output)
    except (DistributionError, BadZipFile, OSError) as exc:
        print(f"omh distribution: {exc}", file=sys.stderr)
        return 2
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
