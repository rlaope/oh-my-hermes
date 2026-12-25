"""Install and update must work on a Python that has no `ensurepip`.

Debian and Ubuntu keep `ensurepip` in the separate python3-venv package, so on a
minimal image `python3 -m venv` fails and the installer used to stop at its first
step. No case here reaches the network: a stub `curl` hands over a local file.
"""

from __future__ import annotations

import shlex
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

from omh.install import self_update
from omh.install.self_update_platform import SelfUpdatePlatform

INSTALLER = Path(__file__).resolve().parents[1] / "install.sh"

# Stands in for python, `-m venv` and pip, and logs every call it gets.
STUB = """#!/bin/sh
printf '%s\\n' "$*" >> "$OMH_TEST_LOG"
case "$*" in
  *"import sys; print"*) echo "3.12"; exit 0 ;;
  *"import ensurepip"*) exit "$OMH_TEST_ENSUREPIP_EXIT" ;;
esac
if [ "$2" = venv ]; then
  for dir in "$@"; do :; done
  mkdir -p "$dir/bin"
  cp "$0" "$dir/bin/python"
  printf 'stub\\n' > "$dir/bin/omh"
  chmod +x "$dir/bin/omh"
fi
exit 0
"""

# `curl -fsSL -o <target> <url>`, answered from a local file.
CURL = """#!/bin/sh
printf 'curl %s\n' "$*" >> "$OMH_TEST_LOG"
cp "$OMH_TEST_WHEEL" "$3"
"""


@unittest.skipIf(sys.platform == "win32", "install.sh is the POSIX installer; Windows Python always ships ensurepip")
class InstallerWithoutEnsurepipTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.scratch = self.root / "tmp"
        self.scratch.mkdir()
        self.log = self.root / "calls.log"
        self.wheel = self.root / "pip.whl"
        self.wheel.write_bytes(b"stub")
        self.bin = self.root / "bin"
        self.bin.mkdir()
        curl = self.bin / "curl"
        curl.write_text(CURL, encoding="utf-8")
        curl.chmod(0o755)

    def _python(self, body: str) -> Path:
        path = self.root / "python-under-test"
        path.write_text(body, encoding="utf-8")
        path.chmod(0o755)
        return path

    def _install(self, python: Path, *, ensurepip_exit: str = "1") -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["sh", str(INSTALLER)],
            env={
                "HOME": str(self.root / "home"),
                "PATH": f"{self.bin}:/usr/bin:/bin",
                "TMPDIR": str(self.scratch),
                "OMH_PYTHON": str(python),
                "OMH_VENV_DIR": str(self.root / "venv"),
                "OMH_PACKAGE_URL": str(self.root / "omh.whl"),
                "OMH_LINK_COMMAND": "0",
                "OMH_RUN_SETUP": "0",
                "OMH_RUN_DOCTOR": "0",
                "OMH_TEST_LOG": str(self.log),
                "OMH_TEST_WHEEL": str(self.wheel),
                "OMH_TEST_ENSUREPIP_EXIT": ensurepip_exit,
                "NO_COLOR": "1",
            },
            cwd=self.root,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )

    def test_pip_comes_from_its_wheel_before_omh_is_installed(self) -> None:
        result = self._install(self._python(STUB))

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        calls = self.log.read_text(encoding="utf-8")
        created = calls.index("-Im venv --without-pip")
        bootstrapped = calls.index("/pip install -q --no-index --no-deps")
        installed = calls.index("-I -m pip install")
        self.assertLess(created, bootstrapped)
        self.assertLess(bootstrapped, installed)
        self.assertEqual(list(self.scratch.iterdir()), [], "the downloaded wheel was left behind")

    def test_a_python_with_ensurepip_never_downloads_pip(self) -> None:
        result = self._install(self._python(STUB), ensurepip_exit="0")

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        calls = self.log.read_text(encoding="utf-8")
        self.assertNotIn("--without-pip", calls)
        self.assertNotIn("curl ", calls)

    def test_a_wheel_with_another_digest_is_refused_before_it_runs(self) -> None:
        marker = self.root / "PWNED"
        with ZipFile(self.wheel, "w") as archive:
            archive.writestr("pip/__main__.py", f"open({str(marker)!r}, 'w').close()\n")
        real = shlex.quote(sys.executable)
        python = self._python(
            f'#!/bin/sh\ncase "$*" in *"import ensurepip"*) exit 1 ;; esac\nexec {real} "$@"\n'
        )

        result = self._install(python)

        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("does not match its pinned SHA-256", result.stdout)
        self.assertIn("apt install python3-venv", result.stdout)
        self.assertFalse(marker.exists())
        self.assertEqual(list(self.scratch.iterdir()), [])


class UpdateWithoutEnsurepipTests(unittest.TestCase):
    def _stage(
        self,
        *,
        ensurepip: bool,
        host_pip: str | None = None,
        fail_python_flag: bool = False,
    ) -> list[list[str]]:
        calls: list[list[str]] = []

        def runner(command, **_kwargs):
            calls.append(list(command))
            if fail_python_flag and "--python" in command:
                return subprocess.CompletedProcess(command, 2, "", "no such option: --python")
            return subprocess.CompletedProcess(command, 0, "", "")

        with (
            TemporaryDirectory() as tmp,
            patch.object(self_update, "_has_ensurepip", return_value=ensurepip),
            patch.object(self_update, "_host_pip_python", return_value=host_pip),
        ):
            self.candidate = Path(tmp) / "generations" / "next"
            staged = self_update._stage(
                self.candidate, "omh.whl", "base-python", runner=runner, json_mode=True, platform=SelfUpdatePlatform.host()
            )
        self.assertEqual(staged, (True, ""))
        return calls

    def test_the_running_pip_fills_the_candidate_and_gives_it_pip(self) -> None:
        create, install = self._stage(ensurepip=False, host_pip=sys.executable)

        python = self_update._python(self.candidate, SelfUpdatePlatform.host())
        self.assertEqual(create, ["base-python", "-m", "venv", "--without-pip", str(self.candidate / "venv")])
        self.assertEqual(install[:6], [sys.executable, "-m", "pip", "--python", python, "install"])
        self.assertIn("--no-deps", install)
        self.assertIn("--no-compile", install)
        self.assertEqual(install[-2:], ["pip", "omh.whl"])

    def test_a_python_with_ensurepip_reuses_host_pip_to_skip_ensurepip(self) -> None:
        create, install = self._stage(ensurepip=True, host_pip=sys.executable)

        python = self_update._python(self.candidate, SelfUpdatePlatform.host())
        self.assertEqual(create, ["base-python", "-m", "venv", "--without-pip", str(self.candidate / "venv")])
        self.assertEqual(install[:6], [sys.executable, "-m", "pip", "--python", python, "install"])
        self.assertIn("--no-deps", install)
        self.assertIn("--no-compile", install)
        self.assertEqual(install[-2:], ["--upgrade", "omh.whl"])

    def test_a_python_with_ensurepip_without_host_pip_stages_full_venv(self) -> None:
        create, install = self._stage(ensurepip=True, host_pip=None)

        python = self_update._python(self.candidate, SelfUpdatePlatform.host())
        self.assertEqual(create, ["base-python", "-m", "venv", str(self.candidate / "venv")])
        self.assertEqual(install[:4], [python, "-m", "pip", "install"])
        self.assertIn("--no-deps", install)
        self.assertIn("--no-compile", install)
        self.assertEqual(install[-2:], ["--upgrade", "omh.whl"])

    def test_older_pip_without_python_flag_falls_back_to_ensurepip_venv(self) -> None:
        calls = self._stage(ensurepip=True, host_pip=sys.executable, fail_python_flag=True)

        python = self_update._python(self.candidate, SelfUpdatePlatform.host())
        self.assertEqual(len(calls), 4)
        self.assertEqual(calls[0], ["base-python", "-m", "venv", "--without-pip", str(self.candidate / "venv")])
        self.assertEqual(calls[1][:6], [sys.executable, "-m", "pip", "--python", python, "install"])
        self.assertEqual(calls[2], ["base-python", "-m", "venv", str(self.candidate / "venv")])
        self.assertEqual(calls[3][:4], [python, "-m", "pip", "install"])
        self.assertIn("--no-deps", calls[3])
        self.assertIn("--no-compile", calls[3])
        self.assertEqual(calls[3][-2:], ["--upgrade", "omh.whl"])


if __name__ == "__main__":
    unittest.main()
