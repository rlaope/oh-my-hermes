"""Verify that Desktop downloads ship the same plugin as the packaged installer."""

from __future__ import annotations

from pathlib import Path
import re
import shutil
import stat
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile, ZipInfo

from _distribution_helpers import PROJECT_ROOT, PROJECT_VERSION, require_tool, run
from tools.package_manager.celestials import build_celestials
from tools.package_manager.metadata import DistributionError


WORKFLOW = PROJECT_ROOT / ".github/workflows/release.yml"
TOOL = PROJECT_ROOT / "tools/package_manager/celestials.py"
PLUGIN = "omh-celestials/plugin.js"
WHEEL_MEMBER = f"omh/install/desktop/{PLUGIN}"
SOURCE = PROJECT_ROOT / "src/install/desktop" / PLUGIN
README = PROJECT_ROOT / "examples/desktop-plugins/omh-celestials/README.md"


class CelestialsReleaseTests(unittest.TestCase):
    def test_standalone_archive_matches_the_built_wheel_and_is_reproducible(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            # The parallel distribution suites also run setuptools. Do not share
            # their build/lib, egg-info, or bdist directories.
            project = root / "source"
            shutil.copytree(PROJECT_ROOT / "src", project / "src", ignore=shutil.ignore_patterns("__pycache__", "*.egg-info"))
            for name in ("pyproject.toml", "README.md", "LICENSE"):
                shutil.copyfile(PROJECT_ROOT / name, project / name)
            run([require_tool("uv"), "build", "--wheel", "--out-dir", str(root / "wheel")], cwd=project)
            wheel, = (root / "wheel").glob("*.whl")
            command = [sys.executable, str(TOOL), "--wheel", str(wheel), "--output"]
            first = root / "first" / "omh-celestials.zip"
            second = root / "second" / first.name
            run([*command, str(first)])
            run([*command, str(second)])
            self.assertEqual(first.read_bytes(), second.read_bytes())
            with ZipFile(wheel) as package, ZipFile(first) as archive:
                self.assertEqual(archive.namelist(), [PLUGIN, "omh-celestials/README.md"])
                self.assertEqual(archive.read(PLUGIN), package.read(WHEEL_MEMBER))
                self.assertEqual(archive.read(PLUGIN), SOURCE.read_bytes())
                self.assertEqual(archive.read("omh-celestials/README.md"), README.read_bytes())
                for entry in archive.infolist():
                    self.assertEqual(entry.date_time, (1980, 1, 1, 0, 0, 0))
                    self.assertEqual(entry.external_attr >> 16, stat.S_IFREG | 0o644)

            first.write_bytes(b"existing release")
            result = run([*command, str(first)], check=False)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(first.read_bytes(), b"existing release")

    def test_missing_ambiguous_linked_or_stale_plugin_is_never_packaged(self) -> None:
        plugin = SOURCE.read_bytes()
        changed = bytes([plugin[0] ^ 1]) + plugin[1:]
        link = ZipInfo(WHEEL_MEMBER)
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        for case, members, reason in (
            ("missing", [], "exactly one"),
            ("duplicate", [(WHEEL_MEMBER, plugin)] * 2, "exactly one"),
            ("link", [(link, plugin)], "must not be a link"),
            ("truncated", [(WHEEL_MEMBER, plugin[:-1])], "size differs"),
            ("changed", [(WHEEL_MEMBER, changed)], "differs"),
        ):
            with self.subTest(case=case), TemporaryDirectory() as tmp:
                wheel = Path(tmp) / f"oh_my_hermes-{PROJECT_VERSION}-py3-none-any.whl"
                output = Path(tmp) / "omh-celestials.zip"
                with ZipFile(wheel, "w") as package:
                    package.writestr(
                        f"oh_my_hermes-{PROJECT_VERSION}.dist-info/METADATA",
                        f"Name: oh-my-hermes\nVersion: {PROJECT_VERSION}\nRequires-Python: >=3.11\n",
                    )
                    for i, (member, content) in enumerate(members):
                        if i:
                            with self.assertWarns(UserWarning):
                                package.writestr(member, content)
                        else:
                            package.writestr(member, content)
                with self.assertRaisesRegex(DistributionError, reason):
                    build_celestials(wheel, output)
                self.assertFalse(output.exists())

    def test_release_checks_builds_and_creates_before_npm(self) -> None:
        workflow = WORKFLOW.read_text()
        workflow = re.sub(r" \\\n +", " ", workflow)
        label = '"$OMH_CELESTIALS#OMH Celestials for Hermes Desktop"'
        steps = (
            "node examples/desktop-plugins/omh-celestials/build.mjs --check",
            "tests.test_celestials_release",
            'uv build --wheel --out-dir "$wheel_dir"',
            'celestials="$root/omh-celestials.zip"',
            'uv run tools/package_manager/celestials.py --wheel "$wheel" --output "$celestials"',
            'echo "OMH_CELESTIALS=$celestials"',
            'gh release create "$RELEASE_TAG"',
            f'{label} --verify-tag',
            'gh release download "$RELEASE_TAG" --pattern "$(basename "$OMH_CELESTIALS")"',
            'cmp "$OMH_CELESTIALS" "$verified/$(basename "$OMH_CELESTIALS")"',
            "- name: Publish or verify npm package",
        )
        self.assertNotIn("--clobber", workflow)
        for step in steps:
            self.assertIn(step, workflow)
            workflow = workflow.split(step, 1)[1]

    def test_release_verification_rejects_byte_drift(self) -> None:
        bash = shutil.which("bash")
        if not bash:
            self.skipTest("the distribution release runs under bash")
        workflow = WORKFLOW.read_text()
        # The create/resume step runs in test_release_resume. Exercise the actual
        # download and cmp fragment with a local file standing in for GitHub.
        start = workflow.index("\n", workflow.index('cmp "$OMH_WHEEL" "$release_wheel"'))
        verify = workflow[start:workflow.index("          release_sha256=", start)]
        script = r"""
set -euo pipefail
RELEASE_TAG=v1.2.3
OMH_CELESTIALS=omh-celestials.zip
verified=verified
gh() {
  [[ "$1" == release && "$2" == download && "$3" == "$RELEASE_TAG" ]] || return 20
  [[ "$5" == "$OMH_CELESTIALS" && "$7" == "$verified" ]] || return 21
  cp remote "$7/$5"
}
""" + verify
        for remote, status in ((b"zip", 0), (b"bad", 1)):
            with self.subTest(remote=remote), TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / "verified").mkdir()
                (root / "omh-celestials.zip").write_bytes(b"zip")
                (root / "remote").write_bytes(remote)
                result = run([bash, "-c", script], cwd=root, env={"PATH": "/usr/bin:/bin"}, check=False)
                self.assertEqual(result.returncode, status, result.stderr)
                self.assertEqual((root / "verified/omh-celestials.zip").read_bytes(), remote)
