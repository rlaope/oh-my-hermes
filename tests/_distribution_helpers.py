from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from tools.package_manager.metadata import canonical_version


PROJECT_ROOT = Path(__file__).resolve().parents[1]
PROJECT_VERSION = canonical_version()
NPM_PACKAGE_SOURCE = PROJECT_ROOT / "packaging" / "npm"
STAGE_NPM = PROJECT_ROOT / "tools" / "package_manager" / "stage_npm.py"
RENDER_HOMEBREW = (
    PROJECT_ROOT / "tools" / "package_manager" / "render_homebrew.py"
)


def run(
    command: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        cwd=cwd or PROJECT_ROOT,
        env=env,
        check=check,
        capture_output=True,
        text=True,
    )


def _build(output_dir: Path, *options: str, env: dict[str, str] | None, timeout: int | None) -> Path:
    """Serialize setuptools writes to the checkout, including its shared sdist tree and egg-info."""
    from omh.system.local_store import file_lock

    output_dir.mkdir(parents=True, exist_ok=True)
    with file_lock(PROJECT_ROOT / "build" / "distribution-tests", timeout_seconds=600):
        result = subprocess.run(
            [require_tool("uv"), "build", *options, "--out-dir", str(output_dir)],
            cwd=PROJECT_ROOT, env=env, timeout=timeout, capture_output=True, text=True,
        )
    wheels = list(output_dir.glob("*.whl"))
    if result.returncode or len(wheels) != 1 or not wheels[0].name.startswith("oh_my_hermes-"):
        raise AssertionError(f"expected one OMH wheel, found {wheels}: {result.stdout}{result.stderr}")
    return wheels[0]


def build_wheel(output_dir: Path, *, env: dict[str, str] | None = None, timeout: int | None = None) -> Path:
    return _build(output_dir, "--wheel", env=env, timeout=timeout)


def build_distributions(output_dir: Path, *, env: dict[str, str] | None = None) -> tuple[Path, Path]:
    wheel = _build(output_dir, env=env, timeout=180)
    (sdist,) = output_dir.glob("*.tar.gz")
    return wheel, sdist


class WheelTestCase(unittest.TestCase):
    """Build once for these consumers. Every test gets its own writable files and inode."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._original_wheel = build_wheel(Path(cls.enterClassContext(TemporaryDirectory())))

    def setUp(self) -> None:
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.wheel = self.root / "wheel" / self._original_wheel.name
        self.wheel.parent.mkdir()
        shutil.copy2(self._original_wheel, self.wheel)


def stage_npm_package(wheel: Path, output_dir: Path) -> Path:
    if not STAGE_NPM.is_file():
        raise AssertionError(f"npm staging entry point is missing: {STAGE_NPM}")
    run(
        [
            sys.executable,
            str(STAGE_NPM),
            "--wheel",
            str(wheel),
            "--output",
            str(output_dir),
        ]
    )
    return output_dir


def pack_npm_package(
    package_dir: Path,
    output_dir: Path,
    *,
    env: dict[str, str] | None = None,
) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    result = run(
        command_for(
            Path(require_tool("npm")),
            "pack",
            "--json",
            "--pack-destination",
            str(output_dir),
        ),
        cwd=package_dir,
        env=env,
    )
    payload = json.loads(result.stdout)
    if isinstance(payload, list):
        packed = payload[0]
    else:
        packed = payload["oh-my-hermes"]
    return output_dir / packed["filename"]


def locate_global_omh(prefix: Path, *, platform: str = os.name) -> Path:
    names = (
        ("omh.cmd", "omh.exe", "omh")
        if platform == "nt"
        else ("omh", "omh.exe", "omh.cmd")
    )
    candidates = [
        directory / name
        for directory in (prefix / "bin", prefix)
        for name in names
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    raise AssertionError(f"global installation did not expose omh under {prefix}")


def command_for(
    binary: Path,
    *arguments: str,
    platform: str = os.name,
) -> list[str]:
    if platform == "nt" and binary.suffix.casefold() == ".cmd":
        return ["cmd", "/d", "/c", str(binary), *arguments]
    return [str(binary), *arguments]


def require_tool(name: str) -> str:
    executable = shutil.which(name)
    if executable is None:
        raise AssertionError(f"required distribution test tool is missing: {name}")
    return executable
