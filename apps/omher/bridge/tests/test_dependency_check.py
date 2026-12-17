"""The bridge refuses to start with a clear diagnostic when its own third-party modules are missing, instead of
failing later inside the first gateway connection (`websockets`) or profile read (`yaml`)."""

from __future__ import annotations

import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import mock
import unittest

BRIDGE_DIR = Path(__file__).resolve().parents[1]
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

import omher_bridge as ob  # noqa: E402


class DependencyCheck(unittest.TestCase):
    def test_nothing_missing_when_every_module_imports(self) -> None:
        self.assertEqual(ob.missing_bridge_dependencies(), [])

    def test_names_a_missing_package_and_a_missing_websockets_submodule(self) -> None:
        def fake_import(name: str):
            if name == "websockets.asyncio.server":
                raise ImportError("no websockets.asyncio.server")
            if name in ("yaml", "hermes_yaml"):
                raise ImportError("No module named 'yaml'")
            return SimpleNamespace()

        with mock.patch.object(ob.importlib, "import_module", side_effect=fake_import):
            self.assertEqual(ob.missing_bridge_dependencies(), ["websockets", "hermes_yaml or yaml"])

    def test_both_supported_yaml_environments_start_independently(self) -> None:
        for present, absent in (("hermes_yaml", "yaml"), ("yaml", "hermes_yaml")):
            with self.subTest(present=present), mock.patch.dict(sys.modules, {present: SimpleNamespace(), absent: None}):
                self.assertEqual(ob.missing_bridge_dependencies(), [])

    def test_broken_pm_stops_before_gateway_and_does_not_echo_exception_contents(self) -> None:
        with mock.patch.object(ob, "activate_hermes_dependencies", side_effect=RuntimeError("private-value")), \
                mock.patch.object(ob.asyncio, "run") as run, mock.patch("sys.stderr") as stderr:
            self.assertEqual(ob.main(["--token", "token-value"]), 2)
        run.assert_not_called()
        printed = "".join(call.args[0] for call in stderr.write.call_args_list if call.args)
        self.assertIn("dependency activation failed", printed)
        self.assertNotIn("private-value", printed)
        self.assertNotIn("token-value", printed)

    def test_activation_reports_false_without_a_pm_package(self) -> None:
        with mock.patch.dict(sys.modules, {"pm.environments": None}):
            self.assertFalse(ob.activate_hermes_dependencies(Path("/hermes")))

    def test_activation_reports_true_and_calls_activate_dependencies(self) -> None:
        activate = mock.MagicMock()
        fake = SimpleNamespace(activate_dependencies=activate)
        with mock.patch.dict(sys.modules, {"pm": fake, "pm.environments": fake}):
            self.assertTrue(ob.activate_hermes_dependencies(Path("/hermes")))
        activate.assert_called_once_with(Path("/hermes"))

    def test_error_distinguishes_skipped_activation_from_a_still_missing_module(self) -> None:
        interpreter = r"C:\hermes\tools\python.exe"
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            skipped = ob.bridge_dependency_error(["websockets"], root, False, interpreter)
            activated = ob.bridge_dependency_error(["websockets"], root, True, interpreter)
            dangling = ob.bridge_dependency_error(["websockets"], root / "gone", False, interpreter)

        # the last line is what the omher shell puts in its error: it must stand on its own
        self.assertIn("missing Python modules: websockets", skipped[-1])
        self.assertIn(interpreter, skipped[-1])
        self.assertIn("without PM activation", skipped[-1])
        self.assertIn("Repair the Hermes installation", skipped[-1])
        self.assertNotIn("pip install", "\n".join(skipped))
        self.assertIn("PM activation completed", activated[-1])
        self.assertIn("root missing:", dangling[-1])
        self.assertIn("Repair the Hermes root", dangling[-1])

    def test_main_returns_2_and_prints_the_error_when_a_module_is_missing(self) -> None:
        err = mock.patch.object(ob, "missing_bridge_dependencies", return_value=["websockets"])
        act = mock.patch.object(ob, "activate_hermes_dependencies", return_value=False)
        run = mock.patch.object(ob.asyncio, "run")
        with TemporaryDirectory() as tmp, err as missing, act as activated, run as asyncio_run, \
                mock.patch("sys.stderr") as stderr:
            code = ob.main(["--token", "t", "--hermes-root", tmp])
        self.assertEqual(code, 2)
        missing.assert_called_once_with()
        activated.assert_called_once_with(Path(tmp))
        asyncio_run.assert_not_called()
        printed = "".join(call.args[0] for call in stderr.write.call_args_list if call.args)
        self.assertIn("missing Python modules: websockets", printed)
        self.assertIn("without PM activation", printed)


if __name__ == "__main__":
    unittest.main()
