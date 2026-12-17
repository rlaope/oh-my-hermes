"""Hermes named machines (BOUNDARY rule 105): the bots' switch on a Remote machines row runs Hermes 1.0.5's own
`hermes machines add|allow|deny` as fixed argvs and reads the state back from `machines list --json`. A Hermes whose
`machines --help` fails (before 1.0.5) changes nothing. Every test uses a temp Hermes home and a fake runner: no real
profile, no real `hermes`, and never the real `gateway-connections.json`."""
from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import omher_bridge as ob  # noqa: E402


def listing(*machines) -> str:
    rows = [{"id": "local", "label": "This device", "kind": "local", "target": "this machine", "primary": True,
             "agent_exec": False}]
    rows += [{"id": m["id"], "label": m["label"], "kind": "ssh", "target": m.get("target", f"ssh://{m['id']}"),
              "primary": False, "agent_exec": m["agent_exec"]} for m in machines]
    return json.dumps({"primary": "local", "machines": rows}, indent=2)


class FakeHermes:
    """`hermes machines` as v1.0.5 answers it, kept in memory; records every argv."""

    def __init__(self, old: bool = False, fail: str | None = None):
        self.old, self.fail = old, fail
        self.machines: list[dict] = []
        self.argvs: list[list[str]] = []

    def run(self, argv, home, timeout):
        self.argvs.append(list(argv))
        args = argv[4:]
        if self.old:
            return 2, "hermes: 'machines' is not a `hermes` command."
        if args == ["--help"]:
            return 0, "usage: hermes machines ..."
        if args == ["list", "--json"]:
            return 0, "⚠ an update note\n" + listing(*self.machines)
        if self.fail == args[0]:
            return 1, "Error: SSH target needs a host."
        if args[0] == "add":
            label = args[1]
            self.machines.append({"id": "new-1", "label": label, "target": f"ssh://{args[2]}",
                                  "agent_exec": "--no-agent" not in args})
            return 0, ""
        if args[0] in ("allow", "deny"):
            # Hermes 1.0.5 resolves an exact ID before trying a case-insensitive label.
            found = next((m for m in self.machines if m["id"] == args[1]), None)
            if found is None:
                found = next((m for m in self.machines if m["label"].lower() == args[1].lower()), None)
            if found:
                found["agent_exec"] = args[0] == "allow"
                return 0, ""
            return 1, f'Error: No saved machine matching "{args[1]}".'
        return 2, "unknown"


class Argv(unittest.TestCase):
    def test_fixed_argvs(self):
        self.assertEqual(ob.machines_argv("/h", "help"), ["/h", "-p", "default", "machines", "--help"])
        self.assertEqual(ob.machines_argv("/h", "list"), ["/h", "-p", "default", "machines", "list", "--json"])
        self.assertEqual(ob.machines_argv("/h", "allow", "atlas"), ["/h", "-p", "default", "machines", "allow", "atlas"])
        self.assertEqual(ob.machines_argv("/h", "deny", "mac-mini"), ["/h", "-p", "default", "machines", "deny", "mac-mini"])
        self.assertEqual(ob.machines_argv("/h", "add", "atlas", "demo@atlas.example"),
                         ["/h", "-p", "default", "machines", "add", "atlas", "demo@atlas.example", "--no-agent", "--no-test"])
        self.assertEqual(ob.machines_argv("/h", "add", "atlas", "atlas", 2222, "/Users/me/.ssh/id_ed25519"),
                         ["/h", "-p", "default", "machines", "add", "atlas", "atlas:2222", "--key",
                          "/Users/me/.ssh/id_ed25519", "--no-agent", "--no-test"])

    def test_refuses_other_verbs_and_bad_values(self):
        for verb in ("remove", "rm", "test", "check", "list --json", ""):
            with self.assertRaises(ValueError):
                ob.machines_argv("/h", verb, "atlas", "atlas")
        for label in ("", " atlas", "-x", "--help", "a\nb", "x" * 41, None, 7):
            with self.assertRaises(ValueError):
                ob.machines_argv("/h", "add", label, "atlas")
        for mid in ("Mac mini", "-x", "x" * 81, None, 7):
            with self.assertRaises(ValueError):
                ob.machines_argv("/h", "allow", mid)
        for host in ("-oProxyCommand=x", "a b", "atlas;id", "user@", "$(id)", "h:22", ""):
            with self.assertRaises(ValueError):
                ob.machines_argv("/h", "add", "atlas", host)
        for port in (0, 65536, True, "22"):
            with self.assertRaises(ValueError):
                ob.machines_argv("/h", "add", "atlas", "atlas", port)
        for key in ("id_rsa", "-i", "/k\n", "~/.ssh/id"):
            with self.assertRaises(ValueError):
                ob.machines_argv("/h", "add", "atlas", "atlas", None, key)

    def test_runs_through_the_shared_runner(self):
        seen = []
        with mock.patch.object(ob, "_run_hermes_argv", lambda argv, home, timeout: seen.append((argv, home, timeout)) or (0, "")):
            ob.run_hermes_machines("/h", "deny", Path("/root"), 20.0, label="atlas")
        self.assertEqual(seen, [(["/h", "-p", "default", "machines", "deny", "atlas"], Path("/root"), 20.0)])


class Rows(unittest.TestCase):
    def test_keeps_ssh_rows_field_by_field(self):
        out = "⚠ note\n" + listing({"id": "atlas", "label": "atlas\x1b", "agent_exec": True},
                                    {"id": "mini", "label": "Mac mini", "agent_exec": "yes"})
        self.assertEqual(ob.machines_rows(out), [
            {"id": "atlas", "label": "atlas", "target": "ssh://atlas", "agent_exec": True},
            {"id": "mini", "label": "Mac mini", "target": "ssh://mini", "agent_exec": False},
        ])

    def test_no_list_is_none(self):
        for out in ("", "Error: busy", '{"ok": false}', "{not json"):
            self.assertIsNone(ob.machines_rows(out))

    def test_incomplete_or_malformed_lists_cannot_establish_a_unique_match(self):
        rows = [{"id": f"m{i}", "label": f"Machine {i}", "agent_exec": False} for i in range(ob.MACHINES_ROWS)]
        self.assertIsNone(ob.machines_rows(listing(*rows)))  # plus the local row
        self.assertIsNone(ob.machines_rows(listing({"id": "-bad", "label": "Atlas", "agent_exec": True})))


class Ops(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name) / "hermes"
        self.home.mkdir()
        (self.home / "config.yaml").write_text("model: x\n", encoding="utf-8")
        self.bridge = ob.Bridge(token="t", hermes_home=self.home)

    def tearDown(self):
        self._tmp.cleanup()

    def _with(self, fake, coro):
        with mock.patch.object(ob, "hermes_path", lambda *a, **k: "/h"), \
                mock.patch.object(ob, "_run_hermes_argv", fake.run):
            return asyncio.run(coro)

    def verbs(self, fake):
        return [a[4] for a in fake.argvs if a[4] not in ("--help", "list")]

    def test_on_adds_then_allows_and_reads_back(self):
        fake = FakeHermes()
        out = self._with(fake, self.bridge.op_machines_set({"label": "atlas", "host": "demo@atlas", "port": 2222, "on": True}))
        self.assertEqual(out["outcome"], "ok")
        self.assertTrue(out["on"])
        self.assertEqual(self.verbs(fake), ["add", "allow"])
        add = next(a for a in fake.argvs if a[4] == "add")
        self.assertEqual(add, ["/h", "-p", "default", "machines", "add", "atlas", "demo@atlas:2222", "--no-agent", "--no-test"])
        self.assertEqual([a[4] for a in fake.argvs], ["--help", "list", "add", "list", "allow", "list"])
        self.assertEqual(fake.argvs[-2][-1], "new-1")

    def test_on_for_a_known_machine_only_allows_and_off_denies(self):
        fake = FakeHermes()
        fake.machines = [{"id": "atlas", "label": "Atlas", "agent_exec": False}]
        out = self._with(fake, self.bridge.op_machines_set({"label": "atlas", "host": "atlas", "on": True}))
        self.assertEqual((out["outcome"], out["on"]), ("ok", True))
        out = self._with(fake, self.bridge.op_machines_set({"label": "atlas", "host": "atlas", "on": False}))
        self.assertEqual((out["outcome"], out["on"]), ("ok", False))
        self.assertEqual(self.verbs(fake), ["allow", "deny"])
        self.assertEqual(fake.argvs[-2][-1], "atlas")

    def test_permission_changes_use_the_verified_id_even_if_another_id_matches_the_label(self):
        fake = FakeHermes()
        fake.machines = [{"id": "atlas", "label": "Other", "target": "ssh://production", "agent_exec": False},
                         {"id": "dev-1", "label": "Atlas", "target": "ssh://Dev@STAGING", "agent_exec": False}]
        for on in (True, False):
            out = self._with(fake, self.bridge.op_machines_set({"label": "atlas", "host": "Dev@staging",
                                                                 "port": 22, "on": on}))
            self.assertEqual((out["outcome"], out["on"]), ("ok", on))
            self.assertFalse(fake.machines[0]["agent_exec"])
            self.assertEqual(fake.machines[1]["agent_exec"], on)
            self.assertEqual(fake.argvs[-2][-1], "dev-1")

    def test_a_label_alone_cannot_authorize_or_revoke_a_different_target(self):
        for target in ("ssh://other", "ssh://dev@other", "ssh://dev@atlas:2222", "ssh://Dev@atlas", "ssh://atlas",
                       "ssh://dev@atlas/", "ssh://dev@at\nlas", "", None):
            for on in (True, False):
                with self.subTest(target=target, on=on):
                    fake = FakeHermes()
                    fake.machines = [{"id": "m1", "label": "Atlas", "target": target, "agent_exec": not on}]
                    with self.assertRaises(ob.BridgeError) as error:
                        self._with(fake, self.bridge.op_machines_set({"label": "atlas", "host": "dev@atlas", "on": on}))
                    self.assertEqual(error.exception.code, "machine_conflict")
                    self.assertEqual(self.verbs(fake), [])

    def test_ambiguous_entries_do_not_change_permissions(self):
        for mid, label in (("m2", "ATLAS"), ("m1", "Other")):
            with self.subTest(mid=mid):
                fake = FakeHermes()
                fake.machines = [{"id": "m1", "label": "Atlas", "target": "ssh://atlas:22", "agent_exec": False},
                                 {"id": mid, "label": label, "target": "ssh://other", "agent_exec": False}]
                with self.assertRaises(ob.BridgeError) as error:
                    self._with(fake, self.bridge.op_machines_set({"label": "atlas", "host": "atlas", "on": True}))
                self.assertEqual(error.exception.code, "machine_conflict")
                self.assertEqual(self.verbs(fake), [])

    def test_an_add_must_be_read_back_at_the_expected_destination_before_allow(self):
        class DifferentTarget(FakeHermes):
            def run(self, argv, home, timeout):
                result = super().run(argv, home, timeout)
                if argv[4] == "add":
                    self.machines[0]["target"] = "ssh://other"
                return result

        fake = DifferentTarget()
        with self.assertRaises(ob.BridgeError) as error:
            self._with(fake, self.bridge.op_machines_set({"label": "atlas", "host": "atlas", "on": True}))
        self.assertEqual(error.exception.code, "machine_conflict")
        self.assertEqual(self.verbs(fake), ["add"])
        self.assertFalse(fake.machines[0]["agent_exec"])

    def test_an_unconfirmed_add_stays_disabled(self):
        class Unreadable(FakeHermes):
            def run(self, argv, home, timeout):
                result = super().run(argv, home, timeout)
                return (1, "unavailable") if self.machines and argv[4] == "list" else result

        fake = Unreadable()
        with self.assertRaises(ob.BridgeError) as error:
            self._with(fake, self.bridge.op_machines_set({"label": "atlas", "host": "atlas", "on": True}))
        self.assertEqual(error.exception.code, "cannot_tell")
        self.assertEqual(self.verbs(fake), ["add"])
        self.assertFalse(fake.machines[0]["agent_exec"])

    def test_changed_identity_in_readback_is_not_success(self):
        class Replaced(FakeHermes):
            def run(self, argv, home, timeout):
                result = super().run(argv, home, timeout)
                if argv[4] in ("allow", "deny"):
                    self.machines[0]["id"] = "changed"
                return result

        for on in (True, False):
            with self.subTest(on=on):
                fake = Replaced()
                fake.machines = [{"id": "atlas", "label": "Atlas", "target": "ssh://atlas:22", "agent_exec": not on}]
                with self.assertRaises(ob.BridgeError) as error:
                    self._with(fake, self.bridge.op_machines_set({"label": "atlas", "host": "atlas", "on": on}))
                self.assertEqual(error.exception.code, "machine_conflict")
                self.assertFalse(self.bridge._machines_busy)

    def test_off_for_an_unknown_machine_runs_nothing(self):
        fake = FakeHermes()
        out = self._with(fake, self.bridge.op_machines_set({"label": "atlas", "host": "atlas", "on": False}))
        self.assertEqual((out["outcome"], out["on"]), ("ok", False))
        self.assertEqual(self.verbs(fake), [])

    def test_a_failed_add_reports_hermes_words_and_stops(self):
        fake = FakeHermes(fail="add")
        out = self._with(fake, self.bridge.op_machines_set({"label": "atlas", "host": "atlas", "on": True}))
        self.assertEqual(out["outcome"], "failed")
        self.assertFalse(out["on"])
        self.assertIn("SSH target needs a host", out["line"])
        self.assertEqual(self.verbs(fake), ["add"])

    def test_old_hermes_lists_as_old_and_changes_nothing(self):
        fake = FakeHermes(old=True)
        out = self._with(fake, self.bridge.op_machines_list({}))
        self.assertEqual(out, {"supported": False, "why": "old", "machines": []})
        with self.assertRaises(ob.BridgeError) as e:
            self._with(fake, self.bridge.op_machines_set({"label": "atlas", "host": "atlas", "on": True}))
        self.assertEqual(e.exception.code, "old_hermes")
        self.assertEqual([a[4] for a in fake.argvs], ["--help", "--help"])

    def test_no_hermes(self):
        with mock.patch.object(ob, "hermes_path", lambda *a, **k: None):
            self.assertEqual(asyncio.run(self.bridge.op_machines_list({})), {"supported": False, "why": "missing", "machines": []})
            with self.assertRaises(ob.BridgeError) as e:
                asyncio.run(self.bridge.op_machines_set({"label": "atlas", "host": "atlas", "on": True}))
            self.assertEqual(e.exception.code, "no_hermes")

    def test_the_page_sends_only_checked_fields(self):
        fake = FakeHermes()
        for bad in ({"label": "atlas", "host": "atlas", "on": "yes"}, {"label": "-x", "host": "atlas", "on": True},
                    {"label": "atlas", "host": "a;b", "on": True}, {"label": "atlas", "host": "atlas", "port": 0, "on": True},
                    {"label": "atlas", "host": "atlas", "key": "rel/key", "on": True},
                    {"label": "atlas", "host": "atlas", "on": True, "argv": ["rm"]}):
            with self.assertRaises(ob.BridgeError, msg=bad):
                self._with(fake, self.bridge.op_machines_set(bad))
        self.assertEqual(fake.argvs, [])
        with self.assertRaises(ob.BridgeError):
            self._with(fake, self.bridge.op_machines_list({"extra": 1}))

    def test_list_is_a_guarded_read_and_set_is_not(self):
        self.assertIn("machines.list", ob.GUARDED_READ_OPS)
        self.assertNotIn("machines.set", ob.GUARDED_READ_OPS)

    def test_never_opens_the_registry_or_tokens_file(self):
        src = (HERE.parent / "omher_bridge.py").read_text(encoding="utf-8")
        self.assertNotIn("gateway-connections.json", src)
        self.assertNotIn("gateway-connection-tokens", src)


if __name__ == "__main__":
    unittest.main()
