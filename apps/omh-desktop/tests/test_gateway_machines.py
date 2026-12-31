"""A remote read uses only the four archive operations and one live reader."""

from pathlib import Path
import json
import os
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "adapter"))

import gateway_machines as machines
from gateway_projection import project
from gateway_reader import READ_FIELDS


class GatewayMachinesTest(unittest.TestCase):
    def setUp(self):
        self.monitor = machines.MachineMonitor(lambda: SimpleNamespace(profiles={}))
        self.addCleanup(self.monitor.close)

    def test_ssh_requires_an_explicit_plain_host_and_existing_trust(self):
        with patch.object(machines.shutil, "which", return_value="/usr/bin/ssh"), \
                patch.object(subprocess, "Popen") as start:
            self.assertEqual(self.monitor.read("gateway.snapshot", {})["bots"], [])
            for alias in ["-oProxyCommand=bad", "user@host", "host;date", "host\n", "a:b", "", 1, "a" * 129]:
                with self.assertRaises(ValueError):
                    self.monitor.read("gateway.machine.open", {"alias": alias})
            start.assert_not_called()
            with patch.dict(os.environ, HERMES_HOME="/private/profile", PROVIDER_API_KEY="hidden",
                            SSH_AUTH_SOCK="/local/keyring"):
                machines._ssh("office-Mac.local")
            env = start.call_args.kwargs["env"]
            self.assertNotIn("HERMES_HOME", env)
            self.assertNotIn("PROVIDER_API_KEY", env)
            self.assertEqual(env["SSH_AUTH_SOCK"], "/local/keyring")
            self.assertEqual(env["SSH_ASKPASS_REQUIRE"], "never")
            args = start.call_args.args[0]
            self.assertEqual(args[-3:-1], ["--", "office-Mac.local"])
            self.assertNotIn("office-Mac.local", args[-1])
            self.assertFalse(start.call_args.kwargs.get("shell"))
            for option in ("StrictHostKeyChecking=yes", "BatchMode=yes", "PermitLocalCommand=no",
                           "ClearAllForwardings=yes", "ForwardAgent=no", "RemoteCommand=none"):
                self.assertIn("-o" + option, args)

    def test_remote_data_cannot_control_local_state(self):
        record = {"revision": "a" * 24, "bots": [], "threads": [], "busy": True,
                  "machine": "spoof", "__proto__": {}, "tab": "conversations"}
        reply = project("gateway.snapshot", record)
        self.assertEqual(set(reply), {"revision", "bots", "threads", "truncated", "issues"})
        for data in [{"issues": float("nan")}, {"threads": [{}]}, {"revision": []}, {"bots": [{}]}]:
            with self.assertRaises((ValueError, KeyError)):
                project("gateway.snapshot", {**record, **data})
        self.assertEqual(set(READ_FIELDS), {"gateway.snapshot", "gateway.history", "gateway.document", "gateway.usage"})
        for method in ("gateway.status", "gateway.restart", "gateway.snapshot", "prompt.submit"):
            with self.assertRaises(ValueError):
                self.monitor.read(method, {"machine": None})

    def test_reader_excludes_local_data_and_rejects_unexpected_output(self):
        command, code = machines._reader_command()
        self.assertNotIn(str(Path.home()), command)
        self.assertLess(len(command), 2048)
        self.assertLess(len(code), 100_000)
        with patch.object(machines, "_ssh") as start:
            process = start.return_value
            process.stdout.readline.return_value = b'{"result":{"unchanged":true}}\n'
            reader = machines._Reader("trusted")
            result = reader.read("gateway.snapshot", {"machine": "local-token", "secret": "private", "refresh": True})
            self.assertEqual(result, {"unchanged": True})
            frame = process.stdin.write.call_args.args[0]
            self.assertEqual(frame[:len(code)], code)
            self.assertEqual(json.loads(frame[len(code):]), {"method": "gateway.snapshot", "params": {"refresh": True}})
            process.stdout.readline.return_value = b'invalid noisy output\n'
            process.poll.return_value = None
            with self.assertRaisesRegex(ValueError, "SSH"):
                reader.read("gateway.usage", {})
            process.kill.assert_called_once()
            process.stdout.readline.assert_called_with(machines._LIMIT + 1)

    def test_shutdown_reaps_a_silent_reader_before_the_exchange_timeout(self):
        # Use a local child that never consumes the startup payload or replies.
        process = subprocess.Popen([sys.executable, "-I", "-c", "import time; time.sleep(15)"],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.addCleanup(process.wait, 3)
        self.addCleanup(process.kill)
        started = threading.Event()
        errors = []

        def open_reader():
            try:
                self.monitor.read("gateway.machine.open", {"alias": "local-test"})
            except ValueError as error:
                errors.append(str(error))

        def launch(alias):
            started.set()
            return process

        with patch.object(machines, "_ssh", launch):
            thread = threading.Thread(target=open_reader, daemon=True)
            thread.start()
            self.assertTrue(started.wait(3))
            self.monitor.stop()
            thread.join(3)
        self.assertFalse(thread.is_alive())
        self.assertIsNotNone(process.poll())
        self.assertEqual(len(errors), 1)
        self.assertIsNone(self.monitor.reader)

    def test_actual_reader_protocol_in_an_isolated_home(self):
        # Exercise exactly the isolated Python program OpenSSH runs, including
        # its in-memory modules. Use the test interpreter's installed OMH.
        import shlex

        command, _ = machines._reader_command()
        program = shlex.split(shlex.split(command)[2])[-1]
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory).resolve()
            (home / "SOUL.md").write_text("reader only", encoding="utf-8")
            env = {**os.environ, "HOME": str(home), "HERMES_HOME": str(home), "OMH_HOME": str(home / "omh")}

            def remote(alias):
                return subprocess.Popen([sys.executable, "-IBu", "-c", program], stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, env=env)

            with patch.object(machines, "_ssh", remote):
                first = self.monitor.read("gateway.machine.open", {"alias": "reader"})
                monitor_id = first["machine"]
                bot = first["snapshot"]["bots"][0]
                self.assertEqual(bot["files"], ["SOUL.md"])
                self.assertNotIn("reader only", str(first))
                self.assertNotIn(str(home), str(first))
                params = {"machine": monitor_id}
                self.assertEqual(self.monitor.read("gateway.snapshot", {
                    **params, "revision": first["snapshot"]["revision"]}), {"unchanged": True})
                self.assertEqual(self.monitor.read("gateway.document", {
                    **params, "name": "SOUL.md", "profile": bot["name"]})["text"], "reader only")
                self.assertEqual(self.monitor.read("gateway.usage", params)["rows"], [])
                for method, fields in [("gateway.document", {"name": "../private", "profile": bot["name"]}),
                                       ("gateway.history", {"id": "bad"}), ("gateway.status", {})]:
                    with self.assertRaises(ValueError):
                        self.monitor.read(method, {**params, **fields})
                first_process = self.monitor.reader.process
                other = self.monitor.read("gateway.machine.open", {"alias": "another"})
                self.assertNotEqual(other["machine"], monitor_id)
                self.assertIsNotNone(first_process.poll())
                with self.assertRaises(ValueError):
                    self.monitor.read("gateway.snapshot", params)
                self.monitor.read("gateway.close", {})
                self.assertEqual(self.monitor.read("gateway.snapshot", {})["bots"], [])
                with self.assertRaises(ValueError):
                    self.monitor.read("gateway.snapshot", {"machine": other["machine"]})

    def test_reader_close_suppresses_broken_pipe_and_clears_monitor_reader(self):
        from unittest.mock import Mock
        import gateway_machines
        broken_proc = Mock()
        broken_proc.poll.return_value = 0
        broken_proc.stdin.close.side_effect = BrokenPipeError("broken")
        broken_proc.stdout.close.side_effect = OSError("closed")
        reader = object.__new__(gateway_machines._Reader)
        reader.process = broken_proc
        self.monitor.reader = reader
        self.monitor.close()
        self.assertIsNone(self.monitor.reader)
