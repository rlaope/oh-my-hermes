"""An Intel release runner may replace the macOS host without changing either updater target."""

from __future__ import annotations

import unittest
from pathlib import Path

WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "omher-release.yml"


class OmherReleaseMacOSTests(unittest.TestCase):
    def setUp(self) -> None:
        self.workflow = WORKFLOW.read_text(encoding="utf-8")
        self.build = self.workflow.split("\n  build:\n", 1)[1].split("\n  release:\n", 1)[0]

    def test_only_macos_changes_host_on_retry_or_explicit_dispatch(self) -> None:
        option = self.workflow.split("      intel_macos:\n", 1)[1].split("\n      republish:", 1)[0]
        self.assertIn("type: boolean", option)
        self.assertIn("default: false", option)
        self.assertIn(
            "runs-on: ${{ matrix.os == 'macos-latest' && (github.run_attempt > 1 || inputs.intel_macos) "
            "&& 'macos-15-intel' || matrix.os }}",
            self.build,
        )
        self.assertEqual(self.workflow.count("macos-15-intel"), 1)
        self.assertIn("ref: ${{ inputs.tag || github.ref }}", self.build)
        self.assertIn("pnpm tauri build --target ${{ matrix.target }}", self.build)

    def test_both_macos_architectures_are_checked_before_upload(self) -> None:
        entries = self.build.split("          - os: ")
        for target, arch, label in (
            ("aarch64-apple-darwin", "arm64", "macos-arm64"),
            ("x86_64-apple-darwin", "x86_64", "macos-x64"),
        ):
            with self.subTest(target=target):
                entry, = [item for item in entries if f"target: {target}" in item]
                self.assertTrue(entry.startswith("macos-latest\n"))
                self.assertIn(f"arch: {arch}\n", entry)
                self.assertIn(f"label: {label}\n", entry)

        check = self.build.split("      - uses: actions/upload-artifact@", 1)[0]
        macos = check.split("        if: runner.os == 'macOS'\n", 1)[1].split("      - name:", 1)[0]
        self.assertIn("target/${{ matrix.target }}/release/bundle/macos/*.app", macos)
        self.assertIn('lipo -verify_arch "${{ matrix.arch }}" "$app/Contents/MacOS/omher"', macos)
        self.assertIn('codesign --verify --deep --strict "$app"', macos)


if __name__ == "__main__":
    unittest.main()
