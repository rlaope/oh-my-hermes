"""`omh mobile pair`, `unpair` and `ssh-command`: the app's interactive key line in `~/.ssh/authorized_keys`.

The contract is `docs/OMH-MOBILE.md` (The link). Every test works in a temporary home: nothing here reads or writes
the real `~/.ssh`, and every host probe is injected.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import shlex
import signal
import struct
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from _cli_harness import run_cli
from _local_package import load_local_package
from _platform_support import requires_enforced_file_lock, requires_posix_permissions

load_local_package()

from omh.commands import mobile as mobile_command  # noqa: E402
from omh.surfaces import mobile_pair  # noqa: E402
from omh.system import local_store  # noqa: E402

# A key OpenSSH itself fingerprinted (sshd's "Accepted publickey ... ED25519 SHA256:..." line).
KNOWN_BLOB = "AAAAC3NzaC1lZDI1NTE5AAAAIAVqbpokFvlDPWfMi2jlYPm/PJRObbPhii7XSYJBbCx4"
KNOWN_FINGERPRINT = "SHA256:/dLK1V+o9em4xtL2K+M+ixUoxKfOoHD/MOUeluB7PuM"

INVOCATION = ["/opt/omh/bin/python", "-P", "-m", "omh.cli"]
PAIR_KEYS = {
    "schema_version", "status", "dry_run", "changed", "authorized_keys", "line_numbers", "key_fingerprint", "line",
    "host_candidates", "port", "user", "host_key_fingerprints", "remote_login_on", "tailscale_running", "next_steps",
    "error", "access_notice",
}


def _blob(seed: int) -> str:
    name = b"ssh-ed25519"
    raw = struct.pack(">I", len(name)) + name + struct.pack(">I", 32) + bytes([seed]) * 32
    return base64.b64encode(raw).decode("ascii")


def _app_line(seed: int = 1) -> str:
    return f"ssh-ed25519 {_blob(seed)} omh-mobile"


FACTS = {
    "host_candidates": [{"host": "studio.local", "kind": "local_name"}, {"host": "192.168.1.20", "kind": "lan"}],
    "port": 22,
    "user": "me",
    "host_key_fingerprints": [{"type": "ssh-ed25519", "fingerprint": KNOWN_FINGERPRINT,
                               "path": "/etc/ssh/ssh_host_ed25519_key.pub"}],
    "remote_login_on": True,
}


class _Home(unittest.TestCase):
    def setUp(self) -> None:
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.keys = self.home / ".ssh" / "authorized_keys"

    def pair(self, key: str, *, dry_run: bool = False, facts=None, invocation=INVOCATION, home=None):
        return mobile_pair.pair(key, home=home or self.home, invocation=invocation, dry_run=dry_run,
                                facts=dict(facts or FACTS), platform="darwin", allow_interactive=True)

    def write_keys(self, data: bytes) -> None:
        self.keys.parent.mkdir(mode=0o700)
        self.keys.write_bytes(data)


class KeyValidationTests(unittest.TestCase):
    def test_the_app_line_is_accepted_and_fingerprinted_as_openssh_does(self) -> None:
        key = mobile_pair.parse_public_key(f"ssh-ed25519 {KNOWN_BLOB} omh-mobile\n")
        self.assertEqual(key.blob_b64, KNOWN_BLOB)
        self.assertEqual(key.fingerprint, KNOWN_FINGERPRINT)
        self.assertEqual(mobile_pair.parse_public_key(f"  ssh-ed25519 {KNOWN_BLOB}  ").blob_b64, KNOWN_BLOB)

    def test_refusals(self) -> None:
        cases = {
            "": "No key given",
            f"ssh-ed25519 {KNOWN_BLOB} omh-mobile\nssh-ed25519 {_blob(2)} x": "one line",
            f"ssh-ed25519 {KNOWN_BLOB}\rx": "one line",
            f'command="sh" ssh-ed25519 {KNOWN_BLOB} omh-mobile': "options or anything else",
            f"no-pty ssh-ed25519 {KNOWN_BLOB}": "options or anything else",
            "ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAABAQ x": "Only ssh-ed25519",
            "ecdsa-sha2-nistp256 AAAAE2VjZHNh x": "Only ssh-ed25519",
            "ssh-ed25519": "no key data",
            "ssh-ed25519 not*base64": "not valid base64",
            # an RSA blob labelled ed25519, and an ed25519 blob with a byte too many
            "ssh-ed25519 AAAAB3NzaC1yc2EAAAADAQABAAABAQ==": "not an ssh-ed25519 public key",
            "ssh-ed25519 " + base64.b64encode(base64.b64decode(_blob(3)) + b"\x00").decode(): "not an ssh-ed25519",
        }
        for text, message in cases.items():
            with self.subTest(text=text[:40]):
                with self.assertRaises(mobile_pair.PairError) as raised:
                    mobile_pair.parse_public_key(text)
                self.assertEqual(raised.exception.code, "invalid_key")
                self.assertIn(message, raised.exception.message)


class LineFormatTests(unittest.TestCase):
    def test_forced_command_line(self) -> None:
        key = mobile_pair.parse_public_key(_app_line())
        line = mobile_pair.authorized_keys_line(key, mobile_pair.forced_command(INVOCATION))
        self.assertEqual(
            line,
            "command=\"exec $SHELL -lc '/opt/omh/bin/python -P -m omh.cli mobile ssh-command'\",restrict,pty "
            f"ssh-ed25519 {_blob(1)} omh-mobile",
        )
        parsed = mobile_pair.parse_key_line(line)
        self.assertTrue(parsed.tagged)
        self.assertEqual((parsed.key_type, parsed.blob_b64), ("ssh-ed25519", _blob(1)))

    def test_a_path_with_spaces_and_quotes_survives_both_quoting_layers(self) -> None:
        invocation = ["/Users/demo/it's omh/bin/python", "-P", "-m", "omh.cli", "--omh-home", "/tmp/a b"]
        command = mobile_pair.forced_command(invocation)
        line = mobile_pair.authorized_keys_line(mobile_pair.parse_public_key(_app_line()), command)
        options = mobile_pair.parse_key_line(line).options
        # sshd's reading of command="...": only \" is an escape
        quoted = options[len('command="'):options.index('",restrict')]
        self.assertEqual(quoted.replace('\\"', '"'), command)
        # the outer shell's words, then the login shell's -c string, give back the exact argv
        outer = shlex.split(command)
        self.assertEqual(outer[:3], ["exec", "$SHELL", "-lc"])
        self.assertEqual(shlex.split(outer[3]), [*invocation, "mobile", "ssh-command"])

    def test_a_path_with_a_backslash_or_newline_is_refused(self) -> None:
        for path in ("/opt/a\\b/python", "/opt/a\nb/python"):
            with self.assertRaises(mobile_pair.PairError) as raised:
                mobile_pair.forced_command([path, "-P", "-m", "omh.cli"])
            self.assertEqual(raised.exception.code, "unsafe_path")

    def test_parse_key_line_reads_options_with_quoted_spaces(self) -> None:
        parsed = mobile_pair.parse_key_line(f'from="10.0.0.1",command="echo \\"a b\\"" ssh-ed25519 {_blob(4)} me@laptop')
        self.assertEqual(parsed.blob_b64, _blob(4))
        self.assertEqual(parsed.comment, "me@laptop")
        self.assertFalse(parsed.tagged)
        self.assertIsNone(mobile_pair.parse_key_line("# a comment"))
        self.assertIsNone(mobile_pair.parse_key_line("   "))


class AppCommandTests(unittest.TestCase):
    def test_only_the_app_commands_run(self) -> None:
        self.assertEqual(mobile_pair.app_command("$SHELL -lc 'omh mobile status --json'"), "status_json")
        self.assertEqual(mobile_pair.app_command("$SHELL -lc 'omh mobile session'"), "session")
        self.assertEqual(mobile_pair.app_command("omh mobile session"), "session")
        self.assertEqual(mobile_pair.app_command("omh mobile status"), "status_text")
        self.assertEqual(mobile_pair.app_command("$SHELL -lc 'omh mobile session --hermes'"), "session_hermes")
        self.assertEqual(mobile_pair.app_command("omh mobile session --hermes"), "session_hermes")
        for asked in (None, "", "sh", "omh mobile session; id", "$SHELL -lc 'omh mobile session' && id",
                      "$SHELL -lc 'omh mobile pair x'", "omh mobile status --json > /tmp/x", "internal-sftp",
                      "$SHELL -lc 'omh doctor'",
                      # near misses of the Hermes session: nothing rides along with it
                      "omh mobile session --hermes; id", "$SHELL -lc 'omh mobile session --hermes; id'",
                      "omh mobile session --hermes --print-command", "omh mobile session --print-command --hermes",
                      "omh mobile session  --hermes", "omh mobile session --Hermes", "omh mobile session --hermes=1",
                      "omh mobile session --hermes-home /tmp", "omh mobile session --hermes && id",
                      "$SHELL -lc 'omh mobile session --hermes' && id", "hermes --tui"):
            with self.subTest(asked=asked):
                self.assertIsNone(mobile_pair.app_command(asked))

    def test_ssh_command_runs_status_and_session_and_refuses_the_rest(self) -> None:
        args = argparse.Namespace(omh_home=None, hermes_home=None, scope=None)
        with mock.patch.object(mobile_command, "cmd_mobile_status", return_value=0) as status, \
                mock.patch.object(mobile_command, "cmd_mobile_session", return_value=5) as session, \
                mock.patch.dict(os.environ, {"SSH_ORIGINAL_COMMAND": "$SHELL -lc 'omh mobile status --json'"}):
            self.assertEqual(mobile_command.cmd_mobile_ssh_command(args), 0)
            self.assertTrue(status.call_args.args[0].json)
            os.environ["SSH_ORIGINAL_COMMAND"] = "$SHELL -lc 'omh mobile session'"
            self.assertEqual(mobile_command.cmd_mobile_ssh_command(args), 5)
            self.assertFalse(session.call_args.args[0].print_command)
            self.assertFalse(session.call_args.args[0].hermes)
            os.environ["SSH_ORIGINAL_COMMAND"] = "$SHELL -lc 'omh mobile session --hermes'"
            self.assertEqual(mobile_command.cmd_mobile_ssh_command(args), 5)
            self.assertFalse(session.call_args.args[0].print_command)
            self.assertTrue(session.call_args.args[0].hermes)
            os.environ["SSH_ORIGINAL_COMMAND"] = "omh mobile session --print-command; id"
            with mock.patch("sys.stderr") as stderr:
                self.assertEqual(mobile_command.cmd_mobile_ssh_command(args), 2)
            self.assertIn("SSH accepts only", "".join(call.args[0] for call in stderr.write.call_args_list))
            os.environ["SSH_ORIGINAL_COMMAND"] = "omh mobile session --hermes --print-command"
            with mock.patch("sys.stderr"):
                self.assertEqual(mobile_command.cmd_mobile_ssh_command(args), 2)
            self.assertEqual((status.call_count, session.call_count), (1, 2))


class PairFileTests(_Home):
    def test_replacing_a_tagged_line_also_requires_interactive_consent(self) -> None:
        original = (_app_line() + "\n").encode()
        self.write_keys(original)
        payload, code = mobile_pair.pair(
            _app_line(), home=self.home, invocation=INVOCATION, dry_run=False, facts=FACTS, platform="darwin",
        )
        self.assertEqual((code, payload["changed"], payload["status"]), (1, False, "interactive_consent_required"))
        self.assertEqual(self.keys.read_bytes(), original)

    def test_new_home_gets_ssh_dir_and_file_with_safe_modes(self) -> None:
        payload, code = self.pair(_app_line())
        self.assertEqual((code, payload["status"], payload["changed"]), (0, "paired", True))
        self.assertEqual(self.keys.read_text(), payload["line"] + "\n")
        self.assertEqual(payload["line_numbers"], [1])
        if os.name == "posix":
            self.assertEqual(self.keys.parent.stat().st_mode & 0o777, 0o700)
            self.assertEqual(self.keys.stat().st_mode & 0o777, 0o600)

    def test_existing_lines_are_kept_byte_for_byte(self) -> None:
        existing = (b"# my keys\r\nssh-ed25519 " + _blob(9).encode() + b" me@laptop\n\n"
                    b"ssh-rsa AAAAB3Nza\xff\xfe odd bytes")  # no final newline, a non-UTF-8 byte
        self.write_keys(existing)
        os.chmod(self.keys, 0o644)
        payload, code = self.pair(_app_line())
        self.assertEqual(code, 0)
        data = self.keys.read_bytes()
        self.assertTrue(data.startswith(existing + b"\n"))
        self.assertEqual(data[len(existing) + 1:], payload["line"].encode() + b"\n")
        self.assertEqual(payload["line_numbers"], [5])
        if os.name == "posix":
            self.assertEqual(self.keys.stat().st_mode & 0o777, 0o644)
        self.assertEqual(sorted(p.name for p in self.keys.parent.iterdir()), [".authorized_keys.lock", "authorized_keys"])

    def test_pairing_twice_is_already_paired_and_changes_nothing(self) -> None:
        self.pair(_app_line())
        before = self.keys.read_bytes()
        payload, code = self.pair(_app_line(1).replace("omh-mobile", "another-comment"))
        self.assertEqual((code, payload["status"], payload["changed"]), (0, "already_paired", False))
        self.assertEqual(self.keys.read_bytes(), before)

    def test_a_raw_tagged_line_or_an_old_command_is_replaced_in_place(self) -> None:
        self.write_keys(f"ssh-ed25519 {_blob(9)} me\n{_app_line()}\n# end\n{_app_line()}\n".encode())
        payload, code = self.pair(_app_line())
        self.assertEqual((code, payload["status"], payload["line_numbers"]), (0, "updated", [2]))
        self.assertEqual(self.keys.read_text(), f"ssh-ed25519 {_blob(9)} me\n{payload['line']}\n# end\n")
        moved, _ = self.pair(_app_line(), invocation=["/new/python", "-P", "-m", "omh.cli"])
        self.assertEqual(moved["status"], "updated")
        self.assertIn("/new/python", self.keys.read_text())
        self.assertNotIn("/opt/omh", self.keys.read_text())

    def test_the_same_key_on_an_untagged_line_is_a_conflict_and_nothing_changes(self) -> None:
        original = f"ssh-ed25519 {_blob(1)} me@phone\n".encode()
        self.write_keys(original)
        payload, code = self.pair(_app_line())
        self.assertEqual((code, payload["status"], payload["line_numbers"]), (1, "conflict", [1]))
        self.assertEqual(payload["error"]["code"], "conflict")
        self.assertEqual(self.keys.read_bytes(), original)

    def test_dry_run_changes_nothing(self) -> None:
        payload, code = self.pair(_app_line(), dry_run=True)
        self.assertEqual((code, payload["status"], payload["dry_run"], payload["changed"]), (0, "paired", True, False))
        self.assertIn("command=", payload["line"])
        self.assertFalse(self.keys.parent.exists())

    def test_an_invalid_key_writes_nothing_and_exits_2(self) -> None:
        payload, code = self.pair('command="sh" ' + _app_line())
        self.assertEqual((code, payload["status"], payload["error"]["code"]), (2, "invalid_key", "invalid_key"))
        self.assertFalse(self.keys.parent.exists())

    @unittest.skipUnless(os.name == "posix", "symlinks and modes")
    def test_a_linked_file_stays_a_link(self) -> None:
        real = self.home / "dotfiles" / "authorized_keys"
        real.parent.mkdir()
        real.write_text(f"ssh-ed25519 {_blob(9)} me\n")
        self.keys.parent.mkdir(mode=0o700)
        self.keys.symlink_to(real)
        self.pair(_app_line())
        self.assertTrue(self.keys.is_symlink())
        self.assertIn("omh-mobile", real.read_text())

    @requires_posix_permissions
    def test_a_link_out_of_a_read_only_folder_is_followed(self) -> None:
        real = self.home / "dotfiles" / "authorized_keys"
        real.parent.mkdir()
        real.touch()
        self.keys.parent.mkdir(mode=0o700)
        self.keys.symlink_to(real)
        self.addCleanup(self.keys.parent.chmod, 0o700)
        self.keys.parent.chmod(0o500)
        self.assertEqual(self.pair(_app_line())[0]["status"], "paired")
        self.assertIn("omh-mobile", real.read_text())

    @unittest.skipUnless(os.name == "posix", "modes")
    def test_a_group_writable_ssh_dir_is_named_in_next_steps(self) -> None:
        self.keys.parent.mkdir()
        os.chmod(self.keys.parent, 0o775)
        payload, _ = self.pair(_app_line())
        self.assertTrue(any("chmod 700 ~/.ssh" in step for step in payload["next_steps"]))


class SameInstantTests(_Home):
    """Two of pair and unpair at once: each reads the file before the other one has written it."""

    def unpair(self, seed: int):
        return mobile_pair.unpair(_app_line(seed), home=self.home, remove_all=False, dry_run=False)

    def test_an_answer_without_the_lock_is_an_error_and_changes_nothing(self) -> None:
        self.pair(_app_line(1))
        before = self.keys.read_bytes()
        held = mock.patch.object(local_store, "_acquire_os_file_lock", side_effect=local_store.FileLockTimeout("held"))
        for why, without_lock in (("held", held), ("none here", mock.patch.multiple(local_store, fcntl=None, msvcrt=None))):
            for change in (lambda: self.pair(_app_line(2)), lambda: self.unpair(1)):
                self.keys.write_bytes(before)
                with self.subTest(why=why), without_lock:
                    payload, code = change()
                    self.assertEqual((code, payload["status"], payload["changed"]), (1, "error", False))
                    self.assertEqual(payload["error"]["code"], "write_failed")
                    self.assertEqual(self.keys.read_bytes(), before)

    def at_once(self, first, second) -> None:
        """`second` starts when `first` has read the file and is about to write it."""
        write = mobile_pair.write_atomic
        other = threading.Thread(target=second)

        def held(path, data):
            if other.ident is None:
                other.start()
                other.join(1)  # it ends here only when nothing holds the file
            return write(path, data)

        with mock.patch.object(mobile_pair, "write_atomic", held):
            first()
            other.join()

    @requires_enforced_file_lock
    @unittest.skipUnless(os.name == "posix", "symlinks and modes")
    def test_two_links_to_one_file_keep_both_keys(self) -> None:
        """Mutation: lock beside the link instead of beside its target."""
        real = self.home / "dotfiles" / "authorized_keys"
        real.parent.mkdir()
        real.touch()
        homes = [self.home / "one", self.home / "two"]
        for home in homes:
            (home / ".ssh").mkdir(mode=0o700, parents=True)
            (home / ".ssh" / "authorized_keys").symlink_to(real)
        self.at_once(lambda: self.pair(_app_line(1), home=homes[0]), lambda: self.pair(_app_line(2), home=homes[1]))
        self.assertEqual([_blob(seed) in real.read_text() for seed in (1, 2)], [True, True])

    @requires_enforced_file_lock
    def test_both_keep_their_effect(self) -> None:
        mine = f"ssh-ed25519 {_blob(9)} me@laptop\n"
        for first, second, left in (
            (("pair", 3), ("pair", 4), {1, 2, 3, 4}),
            (("unpair", 1), ("unpair", 2), set()),
            (("pair", 3), ("unpair", 1), {2, 3}),
            (("unpair", 1), ("pair", 3), {2, 3}),
        ):
            with self.subTest(first=first, second=second):
                self.keys.parent.mkdir(mode=0o700, exist_ok=True)
                self.keys.write_text(mine)
                self.pair(_app_line(1))
                self.pair(_app_line(2))
                answers = []

                def run(what, seed):
                    answers.append((self.pair(_app_line(seed)) if what == "pair" else self.unpair(seed))[0]["status"])

                self.at_once(lambda: run(*first), lambda: run(*second))
                text = self.keys.read_text()
                self.assertEqual({seed for seed in range(1, 5) if _blob(seed) in text}, left)
                self.assertTrue(text.startswith(mine))
                self.assertEqual(sorted(answers), sorted(f"{what}ed" for what, _seed in (first, second)))


class UnpairAndListTests(_Home):
    def test_list_matches_only_the_exact_command_and_options_for_this_install(self) -> None:
        invocation = [*INVOCATION, "--omh-home", "/my files", "--hermes-home", "/h", "--scope", "personal"]
        key = mobile_pair.parse_public_key(_app_line())
        expected = mobile_pair.authorized_keys_line(key, mobile_pair.forced_command(invocation))
        lines = [
            expected,
            mobile_pair.authorized_keys_line(key, "echo other"),
            expected.replace("restrict,pty", "restrict,pty,port-forwarding"),
            expected.replace("restrict,pty", "restrict"),
            expected.replace("/opt/omh", "/other/omh"),
            expected.replace("/my files", "/elsewhere"),
            expected.replace("personal", "team"),
            _app_line(),
        ]
        original = ("\n".join(lines) + "\n").encode()
        self.write_keys(original)
        listed, code = mobile_pair.list_pairs(home=self.home, invocation=invocation)
        self.assertEqual(code, 0)
        self.assertEqual([row["matches_dispatcher"] for row in listed["pairs"]], [True] + [False] * 7)
        self.assertIn("different SSH options or command", mobile_command.format_pairs(listed))
        self.assertEqual(self.keys.read_bytes(), original)

    def test_unpair_removes_only_tagged_lines(self) -> None:
        mine = f"ssh-ed25519 {_blob(9)} me@laptop\n"
        self.write_keys(mine.encode())
        self.pair(_app_line(1))
        self.pair(_app_line(2))
        listed, _ = mobile_pair.list_pairs(home=self.home, invocation=INVOCATION)
        self.assertEqual([row["line_number"] for row in listed["pairs"]], [2, 3])
        self.assertTrue(all(row["matches_dispatcher"] for row in listed["pairs"]))
        fingerprint = mobile_pair.key_fingerprint(_blob(1))

        dry, code = mobile_pair.unpair(fingerprint, home=self.home, remove_all=False, dry_run=True)
        self.assertEqual((code, dry["status"], dry["changed"]), (0, "unpaired", False))
        self.assertEqual(len(mobile_pair.list_pairs(home=self.home, invocation=INVOCATION)[0]["pairs"]), 2)

        payload, code = mobile_pair.unpair(fingerprint, home=self.home, remove_all=False, dry_run=False)
        self.assertEqual((code, payload["status"], payload["changed"]), (0, "unpaired", True))
        self.assertEqual(payload["removed"], [{"line_number": 2, "key_type": "ssh-ed25519", "fingerprint": fingerprint}])

        payload, _ = mobile_pair.unpair(_app_line(2), home=self.home, remove_all=False, dry_run=False)
        self.assertEqual(payload["status"], "unpaired")
        self.assertEqual(self.keys.read_text(), mine)

        again, code = mobile_pair.unpair(None, home=self.home, remove_all=True, dry_run=False)
        self.assertEqual((code, again["status"], again["changed"]), (0, "not_paired", False))

    def test_unpair_all_and_a_raw_tagged_line(self) -> None:
        self.write_keys(f"{_app_line(1)}\nssh-ed25519 {_blob(9)} me\n{_app_line(2)}\n".encode())
        payload, _ = mobile_pair.unpair(None, home=self.home, remove_all=True, dry_run=False)
        self.assertEqual([row["line_number"] for row in payload["removed"]], [1, 3])
        self.assertEqual(self.keys.read_text(), f"ssh-ed25519 {_blob(9)} me\n")

    def test_unpair_needs_exactly_one_target(self) -> None:
        for target, remove_all in ((None, False), ("SHA256:x", True)):
            payload, code = mobile_pair.unpair(target, home=self.home, remove_all=remove_all, dry_run=False)
            self.assertEqual((code, payload["status"]), (2, "invalid_target"))


class HostFactTests(unittest.TestCase):
    def _run(self, table):
        return lambda argv: table.get(tuple(argv))

    def test_remote_login_on_macos(self) -> None:
        argv = ("launchctl", "print-disabled", "system")
        for text, expected in (('\t"com.openssh.sshd" => enabled\n', True), ('"com.openssh.sshd" => disabled', False),
                               ('"com.openssh.sshd" => false', True), ('"com.apple.x" => enabled', None)):
            with self.subTest(text=text):
                state = mobile_pair.remote_login_state(platform="darwin", run=self._run({argv: (0, text, "")}))
                self.assertIs(state, expected)
        self.assertIsNone(mobile_pair.remote_login_state(platform="darwin", run=self._run({})))

    def test_remote_login_on_linux(self) -> None:
        argv = ("systemctl", "is-active", "ssh.service", "sshd.service", "ssh.socket")
        on = self._run({argv: (0, "inactive\nactive\ninactive\n", "")})
        off = self._run({argv: (3, "inactive\ninactive\ninactive\n", "")})
        self.assertIs(mobile_pair.remote_login_state(platform="linux", run=on), True)
        self.assertIs(mobile_pair.remote_login_state(platform="linux", run=off), False)
        self.assertIsNone(mobile_pair.remote_login_state(platform="linux", run=self._run({})))
        self.assertIsNone(mobile_pair.remote_login_state(platform="win32", run=on))

    def test_host_candidates_rank_lan_then_tailscale(self) -> None:
        ifconfig = ("lo0: flags\n\tinet 127.0.0.1 netmask 0xff000000\nen0: flags\n\tinet 169.254.3.4 netmask x\n"
                    "\tinet 100.83.1.2 --> 100.83.1.2\n\tinet 192.168.50.196 netmask 0xffffff00\n")
        run = self._run({("scutil", "--get", "LocalHostName"): (0, "studio\n", ""), ("ifconfig",): (0, ifconfig, "")})
        self.assertEqual(
            mobile_pair.host_candidates(platform="darwin", run=run, node_name="studio.lan"),
            [{"host": "studio.local", "kind": "local_name"}, {"host": "192.168.50.196", "kind": "lan"},
             {"host": "100.83.1.2", "kind": "tailscale_range"}],
        )
        ip = "1: lo    inet 127.0.0.1/8 scope host lo\n2: eth0    inet 10.0.0.5/24 brd 10.0.0.255 scope global\n"
        run = self._run({("ip", "-o", "-4", "addr", "show"): (0, ip, "")})
        self.assertEqual(
            mobile_pair.host_candidates(platform="linux", run=run, node_name="box"),
            [{"host": "box", "kind": "host_name"}, {"host": "10.0.0.5", "kind": "lan"}],
        )

    def test_host_candidates_add_tailscale_magicdns_and_trust_its_ip_list(self) -> None:
        ifconfig = ("en0: flags\n\tinet 100.83.1.2 netmask x\n\ten0: flags\n\tinet 100.64.9.9 netmask x\n"
                    "\ten1: flags\n\tinet 192.168.50.196 netmask 0xffffff00\n")
        status = json.dumps({
            "BackendState": "Running",
            "Self": {"DNSName": "studio.tail1234.ts.net.", "TailscaleIPs": ["100.83.1.2", "fd7a:115c:a1e0::53"]},
        })
        run = self._run({
            ("scutil", "--get", "LocalHostName"): (0, "studio\n", ""),
            ("ifconfig",): (0, ifconfig, ""),
            ("tailscale", "status", "--json"): (0, status, ""),
        })
        self.assertEqual(
            mobile_pair.host_candidates(platform="darwin", run=run, node_name="studio.lan"),
            [{"host": "studio.local", "kind": "local_name"}, {"host": "192.168.50.196", "kind": "lan"},
             {"host": "studio.tail1234.ts.net", "kind": "tailscale_name"},
             {"host": "100.83.1.2", "kind": "tailscale_range"}, {"host": "100.64.9.9", "kind": "other"}],
        )

    def test_host_candidates_keep_old_range_check_without_tailscale_cli(self) -> None:
        ifconfig = "en0: flags\n\tinet 100.83.1.2 netmask x\n"
        run = self._run({("scutil", "--get", "LocalHostName"): (0, "studio\n", ""), ("ifconfig",): (0, ifconfig, "")})
        self.assertEqual(
            mobile_pair.host_candidates(platform="darwin", run=run, node_name="studio.lan"),
            [{"host": "studio.local", "kind": "local_name"}, {"host": "100.83.1.2", "kind": "tailscale_range"}],
        )
        # On macOS the app bundle's CLI is tried when `tailscale` is not on PATH.
        app = mobile_pair._TAILSCALE_MAC_APP
        run = self._run({
            ("scutil", "--get", "LocalHostName"): (0, "studio\n", ""),
            ("ifconfig",): (0, ifconfig, ""),
            (app, "status", "--json"): (0, json.dumps({
                "BackendState": "Running",
                "Self": {"DNSName": "studio.tail1234.ts.net.", "TailscaleIPs": ["100.83.1.2"]},
            }), ""),
        })
        self.assertIn({"host": "studio.tail1234.ts.net", "kind": "tailscale_name"},
                      mobile_pair.host_candidates(platform="darwin", run=run, node_name="studio.lan"))

    def test_tailscale_stopped_bad_json_or_not_installed_keeps_old_behaviour(self) -> None:
        ifconfig = "en0: flags\n\tinet 100.83.1.2 netmask x\n"
        base = {("scutil", "--get", "LocalHostName"): (0, "studio\n", ""), ("ifconfig",): (0, ifconfig, "")}
        # Stopped: no MagicDNS candidate, IP list is still trusted, next_steps tells the person to start Tailscale.
        stopped = json.dumps({"BackendState": "Stopped", "Self": {"DNSName": "studio.tail1234.ts.net.",
                                                                 "TailscaleIPs": ["100.83.1.2"]}})
        run = self._run({**base, ("tailscale", "status", "--json"): (0, stopped, "")})
        self.assertEqual(
            mobile_pair.host_candidates(platform="darwin", run=run, node_name="studio.lan"),
            [{"host": "studio.local", "kind": "local_name"}, {"host": "100.83.1.2", "kind": "tailscale_range"}],
        )
        info = mobile_pair.tailscale_status(platform="darwin", run=run)
        self.assertIsNotNone(info)
        self.assertFalse(info.running)
        facts = dict(FACTS, host_key_fingerprints=[], remote_login_on=True, tailscale_running=False)
        steps = mobile_pair.next_steps(platform="darwin", facts=facts, status="paired", warnings=[])
        self.assertTrue(any("Tailscale is not running" in step for step in steps))
        facts_on = dict(facts, tailscale_running=True)
        self.assertFalse(any("Tailscale is not running" in step for step in
                             mobile_pair.next_steps(platform="darwin", facts=facts_on, status="paired", warnings=[])))
        # Bad JSON and a non-zero exit both read as no Tailscale status: the old range check applies.
        for reply in ((0, "not json", ""), (1, "", "failed to connect to local tailscaled")):
            run = self._run({**base, ("tailscale", "status", "--json"): reply})
            self.assertIsNone(mobile_pair.tailscale_status(platform="darwin", run=run))
            self.assertEqual(
                mobile_pair.host_candidates(platform="darwin", run=run, node_name="studio.lan"),
                [{"host": "studio.local", "kind": "local_name"}, {"host": "100.83.1.2", "kind": "tailscale_range"}],
            )
        # A MagicDNS name that is not a host name (a space or a shell character) is not offered as a candidate.
        weird = json.dumps({"BackendState": "Running", "Self": {"DNSName": "studio; rm -rf /.", "TailscaleIPs": []}})
        run = self._run({**base, ("tailscale", "status", "--json"): (0, weird, "")})
        info = mobile_pair.tailscale_status(platform="darwin", run=run)
        self.assertIsNotNone(info)
        self.assertIsNone(info.dns_name)
        # Not installed: run returns None (as the injected runner does for a missing command).
        run = self._run(base)
        self.assertEqual(
            mobile_pair.host_candidates(platform="darwin", run=run, node_name="studio.lan"),
            [{"host": "studio.local", "kind": "local_name"}, {"host": "100.83.1.2", "kind": "tailscale_range"}],
        )
        self.assertEqual(
            mobile_pair.connect_facts(platform="darwin", run=run, read=lambda p: None, node_name="studio.lan",
                                     user="me")["tailscale_running"],
            None,
        )

    def test_host_key_fingerprints_ed25519_first(self) -> None:
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (directory / "ssh_host_ed25519_key.pub").write_text(f"ssh-ed25519 {KNOWN_BLOB} root@studio\n")
        (directory / "ssh_host_ecdsa_key.pub").write_text("ecdsa-sha2-nistp256 AAAA root@studio\n")
        (directory / "ssh_host_rsa_key.pub").write_text("garbage\n")
        rows = mobile_pair.host_key_fingerprints(key_dir=str(directory), read=lambda p: Path(p).read_text())
        self.assertEqual(rows[0]["type"], "ssh-ed25519")
        self.assertEqual(rows[0]["fingerprint"], KNOWN_FINGERPRINT)
        self.assertEqual([row["type"] for row in rows], ["ssh-ed25519", "ecdsa-sha2-nistp256"])

    def test_ssh_port_from_sshd_config_on_linux_only(self) -> None:
        read = {"/etc/ssh/sshd_config": "#Port 22\nPort 2222\n"}.get
        self.assertEqual(mobile_pair.ssh_port(platform="linux", read=read), 2222)
        self.assertEqual(mobile_pair.ssh_port(platform="darwin", read=read), 22)

    def test_next_steps_hand_remote_login_to_the_person(self) -> None:
        facts = dict(FACTS, remote_login_on=False, host_key_fingerprints=[])
        mac = mobile_pair.next_steps(platform="darwin", facts=facts, status="paired", warnings=[])
        self.assertIn("System Settings > General > Sharing > Remote Login", mac[0])
        self.assertIn("sudo systemsetup -setremotelogin on", mac[0])
        self.assertTrue(any("ssh-keygen -lf" in step for step in mac))
        linux = mobile_pair.next_steps(platform="linux", facts=dict(facts, remote_login_on=None), status="paired",
                                       warnings=[])
        self.assertTrue(linux[0].startswith("Could not tell"))
        self.assertIn("openssh-server", linux[0])
        on = mobile_pair.next_steps(platform="darwin", facts=FACTS, status="paired", warnings=[])
        self.assertFalse(any("Remote Login" in step for step in on))


@unittest.skipIf(os.name == "nt", "a Windows interpreter path has backslashes, so pair refuses it as unsafe_path "
                                    "(the app reaches macOS and Linux computers only)")
class PairCliTests(_Home):
    def cli(self, *argv: str):
        with mock.patch.object(mobile_command.Path, "home", return_value=self.home), \
                mock.patch.object(mobile_command, "run_probe", return_value=None), \
                mock.patch.object(mobile_command, "read_probe_file", return_value=None):
            return run_cli(["mobile", *argv], output_json=False)

    def test_pair_without_consent_refuses_the_write_but_allows_a_preview(self) -> None:
        code, stdout, _ = self.cli("pair", "--json", _app_line())
        payload = json.loads(stdout)
        self.assertEqual((code, payload["changed"], payload["status"]), (1, False, "interactive_consent_required"))
        self.assertIn("--allow-interactive", payload["error"]["message"])
        self.assertIn("interactive terminal access as this account", payload["access_notice"])
        self.assertFalse(self.keys.parent.exists())
        code, _, stderr = self.cli("pair", _app_line())
        self.assertEqual(code, 1)
        self.assertIn("interactive terminal access", stderr)
        code, stdout, _ = self.cli("pair", "--dry-run", _app_line())
        self.assertEqual(code, 0)
        self.assertIn("interactive terminal access", stdout)
        self.assertFalse(self.keys.parent.exists())

    def test_consent_flag_cannot_be_abbreviated(self) -> None:
        with self.assertRaises(SystemExit) as raised:
            self.cli("pair", "--allow", _app_line())
        self.assertEqual(raised.exception.code, 2)
        self.assertFalse(self.keys.parent.exists())

    def test_json_shape_is_stable_and_one_line(self) -> None:
        code, stdout, stderr = self.cli("pair", "--allow-interactive", "--json", _app_line())
        self.assertEqual(code, 0, stderr)
        self.assertEqual(len(stdout.splitlines()), 1)
        payload = json.loads(stdout)
        self.assertEqual(set(payload), PAIR_KEYS)
        self.assertEqual(payload["schema_version"], "omh_mobile_pair/v1")
        self.assertEqual(payload["status"], "paired")
        self.assertEqual(payload["authorized_keys"], str(self.keys))
        self.assertIn(f"'{sys.executable} -P -m omh.cli mobile ssh-command'", payload["line"])
        self.assertIsInstance(payload["host_candidates"], list)
        self.assertIsNone(payload["remote_login_on"])
        self.assertIsNone(payload["tailscale_running"])
        self.assertTrue(payload["next_steps"])

    def test_text_output_and_errors(self) -> None:
        code, stdout, _ = self.cli("pair", "--allow-interactive", _app_line())
        self.assertEqual(code, 0)
        self.assertIn("Paired:", stdout)
        self.assertIn("interactive terminal access as this account", stdout)
        self.assertIn("Type these into the app:", stdout)
        self.assertIn("  port  22", stdout)
        code, _, stderr = self.cli("pair", "ssh-rsa AAAA x")
        self.assertEqual(code, 2)
        self.assertIn("Only ssh-ed25519", stderr)
        code, _, stderr = self.cli("pair")
        self.assertEqual(code, 2)
        self.assertIn("omh mobile pair --dry-run 'ssh-ed25519", stderr)

    def test_home_options_reach_the_forced_command(self) -> None:
        omh_home = str(self.home / "omh home")
        with mock.patch.object(mobile_command.Path, "home", return_value=self.home), \
                mock.patch.object(mobile_command, "run_probe", return_value=None), \
                mock.patch.object(mobile_command, "read_probe_file", return_value=None):
            pair = ["--omh-home", omh_home, "mobile", "pair", "--json"]
            code, stdout, stderr = run_cli([*pair, "--allow-interactive", _app_line()], output_json=False)
            self.assertEqual(code, 0, stderr)
            code, listed, stderr = run_cli([*pair, "--list"], output_json=False)
            self.assertEqual(code, 0, stderr)
            self.assertTrue(json.loads(listed)["pairs"][0]["matches_dispatcher"])
        options = mobile_pair.parse_key_line(json.loads(stdout)["line"]).options
        command = options[len('command="'):options.index('",restrict')].replace('\\"', '"')
        inner = shlex.split(shlex.split(command)[3])
        _, listed, _ = self.cli("pair", "--list", "--json")
        self.assertFalse(json.loads(listed)["pairs"][0]["matches_dispatcher"])
        self.assertEqual(inner, [sys.executable, "-P", "-m", "omh.cli", "--omh-home", omh_home,
                                 "mobile", "ssh-command"])

    def test_list_and_unpair_from_the_cli(self) -> None:
        self.cli("pair", "--allow-interactive", _app_line())
        code, stdout, _ = self.cli("pair", "--list", "--json")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(stdout)["schema_version"], "omh_mobile_pairs/v1")
        self.assertTrue(json.loads(stdout)["pairs"][0]["matches_dispatcher"])
        code, stdout, _ = self.cli("unpair", "--all", "--dry-run")
        self.assertIn("Would remove 1", stdout)
        code, stdout, _ = self.cli("unpair", "--json", mobile_pair.key_fingerprint(_blob(1)))
        self.assertEqual((code, json.loads(stdout)["status"]), (0, "unpaired"))
        code, stdout, _ = self.cli("pair", "--list")
        self.assertIn("No phone is paired", stdout)

    def test_unpair_says_when_it_could_not_look_for_open_connections(self) -> None:
        self.cli("pair", "--allow-interactive", _app_line())
        code, stdout, _ = self.cli("unpair", "--all")
        self.assertEqual(code, 0)
        self.assertIn("The phone may still be connected", stdout)

    def test_unpair_looks_again_only_when_no_phone_is_left(self) -> None:
        self.cli("pair", "--allow-interactive", _app_line(1))
        _, stdout, _ = self.cli("unpair", "--json", mobile_pair.key_fingerprint(_blob(2)))
        self.assertIsNone(json.loads(stdout)["connections"])
        self.cli("unpair", "--all")
        _, stdout, _ = self.cli("unpair", "--all", "--json")
        self.assertFalse(json.loads(stdout)["connections"]["checked"])


class OpenConnectionsTests(unittest.TestCase):
    """`unpair` ends the connections that run the phone's command and names the ones it leaves open."""

    PHONE = "/bin/zsh -lc /opt/omh python/bin/python -P -m omh.cli --omh-home /h/.omh mobile ssh-command"
    TABLE = "\n".join([
        "    1     0     0 30-00:00:00 /sbin/launchd",
        "  100     1   501    10:00 sshd: /usr/sbin/sshd -D [listener] 0 of 10-100 startups",
        "  200   100     0    05:00 sshd-session: me [priv]",
        "  201   200   501    05:00 sshd-session: me@ttys001",
        f"  202   201   501    05:00 {PHONE}",
        "  301   100   501    02:00 sshd: me@pts/3",
        "  302   301   501    02:00 -zsh",
        "  303   302   501    02:00 grep -r -m omh.cli mobile ssh-command",
        "  401   100   502    01:00 sshd-session: other@notty",
        f"  402   401   502    01:00 {PHONE}",
        "  500     1   501    00:10 -zsh",
        "  501   500   501    00:01 omh mobile unpair --all",
    ])

    def end(self, *, table: str | None = TABLE, own_pid: int = 501, dry_run: bool = False, refuse: bool = False):
        gone: set[int] = set()
        self.signals: list[tuple[int, int]] = []

        def kill(pid: int, number: int) -> None:
            if number:
                self.signals.append((pid, number))
                if refuse:
                    raise PermissionError
                gone.add(pid)
            elif pid in gone:
                raise ProcessLookupError

        return mobile_pair.end_phone_connections(
            run=lambda argv: None if table is None else (0, table, ""), kill=kill, uid=501, own_pid=own_pid,
            dry_run=dry_run,
        )

    def test_only_this_accounts_phone_connection_ends(self) -> None:
        report = self.end()
        self.assertEqual(self.signals, [(201, signal.SIGTERM)])
        self.assertEqual(report["ended"], [{"pid": 201, "open_for": "05:00"}])
        self.assertEqual(report["others"], [{"pid": 301, "open_for": "02:00"}])
        self.assertEqual(report["still_open"], [])

    def test_a_dry_run_ends_nothing(self) -> None:
        report = self.end(dry_run=True)
        self.assertEqual((self.signals, [row["pid"] for row in report["ended"]]), ([], [201]))

    def test_the_connection_it_runs_in_and_a_refused_one_are_named(self) -> None:
        report = self.end(own_pid=202)
        self.assertEqual(self.signals, [])
        self.assertEqual(report["still_open"], [{"pid": 201, "open_for": "05:00", "reason": "runs_this_command"}])
        report = self.end(refuse=True)
        self.assertEqual((report["ended"], report["still_open"][0]["reason"]), ([], "could_not_end"))

    def test_a_connection_that_does_not_go_away_is_named(self) -> None:
        with mock.patch.object(mobile_pair, "_CONNECTION_END_SECONDS", 0):
            report = mobile_pair.end_phone_connections(
                run=lambda argv: (0, self.TABLE, ""), kill=lambda pid, number: None, uid=501, own_pid=501,
                dry_run=False,
            )
        self.assertEqual((report["ended"], report["still_open"][0]["reason"]), ([], "could_not_end"))

    def test_no_process_list_is_reported_as_not_checked(self) -> None:
        self.assertFalse(self.end(table=None)["checked"])

    def test_the_forced_command_is_what_is_looked_for(self) -> None:
        command = mobile_pair.forced_command(mobile_pair.omh_invocation("/opt/omh python/bin/python", []))
        shell_line = shlex.split(command.replace("$SHELL", "/bin/zsh"))[1:]
        self.assertTrue(mobile_pair.Process(1, 1, 1, "0", " ".join(shell_line)).is_phone_command)


if __name__ == "__main__":
    unittest.main()
