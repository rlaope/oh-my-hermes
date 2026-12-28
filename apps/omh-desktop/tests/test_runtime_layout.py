"""Desktop discovery follows the native Windows and Unix installers."""
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "adapter"))
import desktop_runtime
import environment
import bridge


class RuntimeLayout(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()

    def test_windows_launchers_use_the_interpreter_token_only(self):
        expected = r"C:\Users\홍 길동\Python\python.exe"
        command = f'@echo off\r\r\n"{expected}" -I -c "print(42)" %*\r\n'
        read = desktop_runtime._windows_python
        self.assertEqual(read("hermes.cmd", command.encode("utf-8-sig")), expected)
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as z:
            z.writestr("__main__.py", "raise RuntimeError()")
        data = f"MZ\0#!{expected} -I\n\r\n".encode() + archive.getvalue()
        self.assertEqual(read("hermes.exe", data), expected)
        self.assertIsNone(read("hermes.exe", data[:-12]))
        self.assertIsNone(read("hermes.exe", data.replace(b" -I", b" -x")))
        for invalid in ("python.exe", r"%HOME%\python.exe", r"C:\not-python.exe", r".\python.exe"):
            self.assertIsNone(read("hermes.cmd", command.replace(expected, invalid).encode()))

    @patch.object(sys, "platform", "win32")
    def test_windows_profile_and_stdio_use_actual_installer_home(self):
        root = self.root / "Local/hermes"
        source = root / "hermes-agent"
        (source / "tui_gateway").mkdir(parents=True)
        python = source / "venv/Scripts/python.exe"
        python.parent.mkdir(parents=True)
        python.write_bytes(b"")
        python.chmod(0o700)
        profile = root / "profiles/work"
        profile.mkdir(parents=True)
        (profile / "config.yaml").write_text("model: local\n")
        (root / "active_profile").write_text("work\n")
        env = {"USERPROFILE": str(self.root), "HOME": "ignored", "LOCALAPPDATA": str(root.parent), "PATH": ""}
        runtime = environment.Environment(env)
        self.assertEqual(runtime.profile, "work")
        self.assertEqual(runtime.install, (source, python))
        resolved, spawn, _ = runtime.connect("work")
        self.assertEqual(spawn.env["HERMES_HOME"], str(profile))
        self.assertEqual(spawn.env["PYTHONIOENCODING"], "utf-8")
        self.assertTrue(environment._workspaces(resolved).is_relative_to(root.parent))
        self.assertEqual(environment.Environment({**env, "HERMES_HOME": str(root)}).profile, "default")
        with patch.object(bridge.subprocess, "CREATE_NO_WINDOW", 0x08000000, create=True), \
                patch.object(bridge.subprocess, "Popen") as start, patch.object(bridge.rpc, "DesktopClient") as client:
            bridge._desktop_client(spawn)
            client.call_args.kwargs["popen"](list(spawn.argv), env=spawn.env)
            self.assertEqual(start.call_args.kwargs["creationflags"], 0x08000000)

    @patch.object(sys, "platform", "linux")
    def test_linux_keeps_workspaces_in_user_data_even_with_a_relative_override(self):
        env = {"HOME": str(self.root), "XDG_DATA_HOME": "relative"}
        self.assertTrue(environment._workspaces(env).is_relative_to(self.root / ".local/share"))
        env["XDG_DATA_HOME"] = str(self.root / "Data")
        workspace = environment.project_directory(env, {"project": "none"}, create=True)
        self.assertTrue(workspace.is_relative_to(self.root / "Data"))
        self.assertEqual(environment.project_kind(env, str(workspace)), "none")
