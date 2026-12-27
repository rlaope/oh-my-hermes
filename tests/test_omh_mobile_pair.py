"""`omh mobile pair`, `unpair` and `ssh-command`: the app's interactive key line in `~/.ssh/authorized_keys`.

The contract is `docs/OMH-MOBILE.md` (The link). Every test works in a temporary home: nothing here reads or writes
the real `~/.ssh`, and every host probe is injected.
"""

from __future__ import annotations

import argparse
import base64
import contextlib
import io
import json
import os
import shlex
import signal
import socket
import struct
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from _cli_harness import run_cli
from _local_package import load_local_package

load_local_package()

from omh.commands import mobile as mobile_command  # noqa: E402
from omh.surfaces import mobile_chat, mobile_pair  # noqa: E402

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

    def pair(self, key: str, *, dry_run: bool = False, facts=None, invocation=INVOCATION,
             name: str = ""):
        return mobile_pair.pair(key, home=self.home, invocation=invocation, dry_run=dry_run,
                                facts=dict(facts or FACTS), platform="darwin", name=name)

    def write_keys(self, data: bytes) -> None:
        self.keys.parent.mkdir(mode=0o700, exist_ok=True)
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
        line = mobile_pair.authorized_keys_line(key, mobile_pair.forced_command(INVOCATION, key.fingerprint), "Pixel 9")
        self.assertEqual(
            line,
            "command=\"exec $SHELL -lc '/opt/omh/bin/python -P -m omh.cli mobile ssh-command "
            f"--phone {key.fingerprint}'\",restrict ssh-ed25519 {_blob(1)} omh-mobile Pixel 9",
        )
        parsed = mobile_pair.parse_key_line(line)
        self.assertTrue(parsed.tagged)
        self.assertEqual(parsed.name, "Pixel 9")
        self.assertEqual((parsed.key_type, parsed.blob_b64), ("ssh-ed25519", _blob(1)))

    def test_a_path_with_spaces_and_quotes_survives_both_quoting_layers(self) -> None:
        invocation = ["/Users/demo/it's omh/bin/python", "-P", "-m", "omh.cli", "--omh-home", "/tmp/a b"]
        command = mobile_pair.forced_command(invocation, "SHA256:x")
        line = mobile_pair.authorized_keys_line(mobile_pair.parse_public_key(_app_line()), command)
        options = mobile_pair.parse_key_line(line).options
        # sshd's reading of command="...": only \" is an escape
        quoted = options[len('command="'):options.index('",restrict')]
        self.assertEqual(quoted.replace('\\"', '"'), command)
        # the outer shell's words, then the login shell's -c string, give back the exact argv
        outer = shlex.split(command)
        self.assertEqual(outer[:3], ["exec", "$SHELL", "-lc"])
        self.assertEqual(shlex.split(outer[3]), [*invocation, "mobile", "ssh-command", "--phone", "SHA256:x"])

    def test_a_path_with_a_backslash_or_newline_is_refused(self) -> None:
        for path in ("/opt/a\\b/python", "/opt/a\nb/python"):
            with self.assertRaises(mobile_pair.PairError) as raised:
                mobile_pair.forced_command([path, "-P", "-m", "omh.cli"], "SHA256:x")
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
        self.assertEqual(mobile_pair.app_command("omh mobile status"), "status_text")
        self.assertEqual(mobile_pair.app_command("$SHELL -lc 'omh mobile chat'"), "chat")
        self.assertEqual(mobile_pair.app_command("omh mobile chat"), "chat")
        self.assertEqual(mobile_pair.app_command("$SHELL -lc 'omh mobile session'"), "old_session")
        self.assertEqual(mobile_pair.app_command("omh mobile session --hermes"), "old_session")
        for asked in (None, "", "sh", "omh mobile chat; id", "$SHELL -lc 'omh mobile chat' && id",
                      "$SHELL -lc 'omh mobile chat; id'", "omh mobile chat --phone SHA256:x", "omh mobile  chat",
                      "omh mobile Chat", "$SHELL -lc 'omh mobile pair x'", "omh mobile status --json > /tmp/x",
                      "internal-sftp", "$SHELL -lc 'omh doctor'", "omh mobile session --print-command", "hermes --tui"):
            with self.subTest(asked=asked):
                self.assertIsNone(mobile_pair.app_command(asked))

    def ask(self, command: str, phone: str | None, home: Path) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        args = argparse.Namespace(omh_home=None, hermes_home=None, scope=None, phone=phone)
        with mock.patch.object(mobile_command, "cmd_mobile_status", return_value=0), \
                mock.patch.object(mobile_command.Path, "home", return_value=home), \
                mock.patch.dict(os.environ, {"SSH_ORIGINAL_COMMAND": command}), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            return mobile_command.cmd_mobile_ssh_command(args), out.getvalue(), err.getvalue()

    def test_what_each_phone_gets(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            key = mobile_pair.parse_public_key(_app_line())
            (home / ".ssh").mkdir()
            line = mobile_pair.authorized_keys_line(key, mobile_pair.forced_command(INVOCATION, key.fingerprint), "Pixel")
            old = line.replace(f" --phone {key.fingerprint}", "").replace(_blob(1), _blob(2))
            (home / ".ssh" / "authorized_keys").write_text(f"{line}\n{old}\n")
            with mock.patch.object(mobile_command.mobile_chat, "join_omher", return_value=True) as join:
                self.assertEqual(self.ask("omh mobile chat", key.fingerprint, home)[0], 0)
                self.assertEqual((join.call_args.kwargs["phone"], join.call_args.kwargs["name"]),
                                 (key.fingerprint, "Pixel"))
                self.assertEqual(self.ask("omh mobile status --json", key.fingerprint, home)[0], 0)
                # a phone paired before the chat: status, and nothing else
                self.assertEqual(self.ask("omh mobile status --json", None, home)[0], 0)
                for command, phone in (("omh mobile chat", None), ("omh mobile session", None),
                                       ("omh mobile session --hermes", key.fingerprint)):
                    code, _, err = self.ask(command, phone, home)
                    self.assertEqual(code, 2)
                    self.assertIn("Install the new app and pair again", err)
                # removed: the connection it still has may start nothing
                (home / ".ssh" / "authorized_keys").write_text("")
                for command, phone in (("omh mobile chat", key.fingerprint), ("omh mobile status --json", key.fingerprint),
                                       ("omh mobile status --json", None)):
                    code, _, err = self.ask(command, phone, home)
                    self.assertEqual(code, 2)
                    self.assertIn("was removed", err)
                self.assertEqual(join.call_count, 1)

    def test_omher_closed_is_one_fixed_line_for_the_app(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            key = mobile_pair.parse_public_key(_app_line())
            (home / ".ssh").mkdir()
            (home / ".ssh" / "authorized_keys").write_text(
                mobile_pair.authorized_keys_line(key, mobile_pair.forced_command(INVOCATION, key.fingerprint)) + "\n")
            code, out, _ = self.ask("omh mobile chat", key.fingerprint, home)
            self.assertEqual((code, json.loads(out)), (3, {"omher_chat": 0, "error": "omher_closed"}))


class PairFileTests(_Home):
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
        self.assertEqual([p.name for p in self.keys.parent.iterdir()], ["authorized_keys"])

    def test_pairing_twice_is_already_paired_and_changes_nothing(self) -> None:
        self.pair(_app_line())
        before = self.keys.read_bytes()
        payload, code = self.pair(_app_line(1).replace("omh-mobile", "another-comment"))
        self.assertEqual((code, payload["status"], payload["changed"]), (0, "already_paired", False))
        self.assertEqual(self.keys.read_bytes(), before)

    def test_a_key_paired_before_the_chat_is_refused_and_stays_as_it_is(self) -> None:
        old = f"command=\"exec $SHELL -lc '/opt/omh/bin/python -P -m omh.cli mobile ssh-command'\",restrict,pty {_app_line()}"
        elsewhere = f'command="/usr/bin/other",environment="X=mobile ssh-command" {_app_line()}'
        for line, status in ((old, "old_key"), (_app_line(), "unlimited_key"), (elsewhere, "unlimited_key")):
            with self.subTest(line=line):
                self.write_keys(f"{line}\n".encode())
                payload, code = self.pair(_app_line())
                self.assertEqual((code, payload["status"], payload["changed"]), (1, status, False))
                self.assertEqual("still opens a full terminal" in payload["error"]["message"], status == "unlimited_key")
                self.assertIn("omh mobile unpair SHA256:", payload["error"]["message"])
                self.assertEqual(self.keys.read_text(), f"{line}\n")

    def test_a_moved_install_or_a_new_name_updates_the_line_in_place(self) -> None:
        self.write_keys(f"ssh-ed25519 {_blob(9)} me\n".encode())
        first, _ = self.pair(_app_line())
        self.assertEqual(first["status"], "paired")
        moved, code = self.pair(_app_line(), invocation=["/new/python", "-P", "-m", "omh.cli"], name=" Pixel   9 ")
        self.assertEqual((code, moved["status"], moved["line_numbers"]), (0, "updated", [2]))
        self.assertEqual(self.keys.read_text(), f"ssh-ed25519 {_blob(9)} me\n{moved['line']}\n")
        self.assertTrue(moved["line"].endswith("omh-mobile Pixel 9"))
        self.assertIn("/new/python", moved["line"])

    def test_a_name_that_would_not_stay_in_the_comment_is_refused(self) -> None:
        for name in ("x" * 41, "a\x07b", "a\u2028b" + "\x00"):
            with self.subTest(name=name):
                payload, code = self.pair(_app_line(), name=name)
                self.assertEqual((code, payload["status"]), (1, "invalid_name"))
                self.assertFalse(self.keys.exists())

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

    @unittest.skipUnless(os.name == "posix", "modes")
    def test_a_group_writable_ssh_dir_is_named_in_next_steps(self) -> None:
        self.keys.parent.mkdir()
        os.chmod(self.keys.parent, 0o775)
        payload, _ = self.pair(_app_line())
        self.assertTrue(any("chmod 700 ~/.ssh" in step for step in payload["next_steps"]))


class UnpairAndListTests(_Home):
    def test_list_matches_only_the_exact_command_and_options_for_this_install(self) -> None:
        invocation = [*INVOCATION, "--omh-home", "/my files", "--hermes-home", "/h", "--scope", "personal"]
        key = mobile_pair.parse_public_key(_app_line())
        expected = mobile_pair.authorized_keys_line(key, mobile_pair.forced_command(invocation, key.fingerprint))
        lines = [
            expected,
            mobile_pair.authorized_keys_line(key, "echo other"),
            expected.replace("restrict", "restrict,port-forwarding"),
            expected.replace("restrict", "restrict,pty"),
            expected.replace(f" --phone {key.fingerprint}", ""),
            expected.replace("/opt/omh", "/other/omh"),
            expected.replace("/my files", "/elsewhere"),
            expected.replace("personal", "team"),
            _app_line(),
        ]
        original = ("\n".join(lines) + "\n").encode()
        self.write_keys(original)
        listed, code = mobile_pair.list_pairs(home=self.home, invocation=invocation)
        self.assertEqual(code, 0)
        self.assertEqual([row["matches_dispatcher"] for row in listed["pairs"]], [True] + [False] * 8)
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


class ConnectionCodeTests(unittest.TestCase):
    def test_a_link_for_each_host_says_what_the_app_reads(self) -> None:
        key = "q2V0dGhlbW9ja2ZpbmdlcnByaW50bm90+mVhbDA/abc"  # as in apps/omh-mobile/src-tauri/src/code.rs
        facts = dict(FACTS, port=22, user="me@example.com", host_key_fingerprints=[
            {"type": "ssh-ed25519", "fingerprint": f"SHA256:{key}", "path": "x"}] * 4,
            host_candidates=[{"host": "studio.local", "kind": "local_name"}, {"host": "10.0.0.4", "kind": "lan"}])
        payload = mobile_pair.connection_codes(facts, name="Studio Mac")
        k = key.replace("+", "-").replace("/", "_")
        self.assertEqual(payload["codes"][0]["link"],
                         "omhmobile://add?v=1&n=Studio%20Mac&h=studio.local&p=22&u=me%40example.com" + f"&k={k}" * 3)
        self.assertIn("&h=10.0.0.4&", payload["codes"][1]["link"])

    def test_no_host_key_means_no_code(self) -> None:
        payload = mobile_pair.connection_codes(dict(FACTS, host_key_fingerprints=[]), name="")
        self.assertEqual(payload["codes"], [])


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

    def test_consent_flag_cannot_be_abbreviated(self) -> None:
        with self.assertRaises(SystemExit) as raised:
            self.cli("pair", "--allow", _app_line())
        self.assertEqual(raised.exception.code, 2)
        self.assertFalse(self.keys.parent.exists())

    def test_json_shape_is_stable_and_one_line(self) -> None:
        code, stdout, stderr = self.cli("pair", "--json", _app_line())
        self.assertEqual(code, 0, stderr)
        self.assertEqual(len(stdout.splitlines()), 1)
        payload = json.loads(stdout)
        self.assertEqual(set(payload), PAIR_KEYS)
        self.assertEqual(payload["schema_version"], "omh_mobile_pair/v1")
        self.assertEqual(payload["status"], "paired")
        self.assertEqual(payload["authorized_keys"], str(self.keys))
        self.assertIn(f"'{sys.executable} -P -m omh.cli mobile ssh-command --phone ", payload["line"])
        self.assertIsInstance(payload["host_candidates"], list)
        self.assertIsNone(payload["remote_login_on"])
        self.assertIsNone(payload["tailscale_running"])
        self.assertTrue(payload["next_steps"])

    def test_text_output_and_errors(self) -> None:
        code, stdout, _ = self.cli("pair", _app_line())
        self.assertEqual(code, 0)
        self.assertIn("Paired:", stdout)
        self.assertIn("The phone gets no terminal", stdout)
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
            code, stdout, stderr = run_cli([*pair, _app_line()], output_json=False)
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
                                 "mobile", "ssh-command", "--phone", mobile_pair.key_fingerprint(_blob(1))])

    def test_a_hand_pasted_key_is_said_to_open_a_terminal(self) -> None:
        self.cli("pair", _app_line())
        self.assertIn("The phone gets no terminal", self.cli("pair", "--list")[1])
        self.write_keys(self.keys.read_bytes() + f"{_app_line(2)}\n".encode())
        stdout = self.cli("pair", "--list")[1]
        self.assertIn(f"OPENS A FULL TERMINAL as your account; remove it: omh mobile unpair {mobile_pair.key_fingerprint(_blob(2))}",
                      stdout)
        self.assertNotIn("The phone gets no terminal", stdout)
        rows = json.loads(self.cli("pair", "--list", "--json")[1])["pairs"]
        self.assertEqual([row["opens_terminal"] for row in rows], [False, True])

    @unittest.skipUnless(hasattr(os, "geteuid"), "accounts are POSIX")
    def test_unpair_from_another_account_changes_nothing(self) -> None:
        self.cli("pair", _app_line())
        before = self.keys.read_bytes()
        with mock.patch.object(mobile_pair.os, "geteuid", return_value=os.geteuid() + 1), \
                mock.patch.object(mobile_pair, "end_phone_connections") as end:
            code, stdout, stderr = self.cli("unpair", "--all")
        self.assertEqual(code, 1)
        self.assertIn("without sudo", stdout + stderr)
        self.assertEqual(self.keys.read_bytes(), before)
        end.assert_not_called()

    def test_the_command_an_older_app_copies_pairs_nothing(self) -> None:
        code, stdout, stderr = self.cli("pair", "--allow-interactive", _app_line())
        self.assertEqual((code, stdout), (2, ""))
        self.assertIn("Install the new app", stderr)
        _, stdout, _ = self.cli("pair", "--list")
        self.assertIn("No phone is paired", stdout)

    def test_list_and_unpair_from_the_cli(self) -> None:
        self.cli("pair", _app_line())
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
        self.cli("pair", _app_line())
        code, stdout, _ = self.cli("unpair", "--all")
        self.assertEqual(code, 0)
        self.assertIn("The phone may still be connected", stdout)

    def test_unpair_looks_again_only_when_no_phone_is_left(self) -> None:
        self.cli("pair", _app_line(1))
        _, stdout, _ = self.cli("unpair", "--json", mobile_pair.key_fingerprint(_blob(2)))
        self.assertIsNone(json.loads(stdout)["connections"])
        self.cli("unpair", "--all")
        _, stdout, _ = self.cli("unpair", "--all", "--json")
        self.assertFalse(json.loads(stdout)["connections"]["checked"])


@unittest.skipUnless(hasattr(socket, "AF_UNIX"), "needs Unix sockets")
class JoinOmherTests(unittest.TestCase):
    """`mobile_chat.join_omher` against a stand-in for omher's socket."""

    def test_the_first_line_is_omhs_and_the_rest_is_copied_unchanged(self) -> None:
        with tempfile.TemporaryDirectory(dir="/tmp") as folder:  # a socket path has about 100 bytes
            home = Path(folder)
            path = mobile_chat.chat_socket(home)
            path.parent.mkdir(parents=True)
            seen = []
            big = b"x" * 300_000 + b"\n"

            def omher(server: socket.socket) -> None:
                link, _ = server.accept()
                with link, link.makefile("rb") as lines:
                    seen.extend([lines.readline(), lines.readline()])
                    link.sendall(big)
                    seen.append(lines.read())  # ends when the phone is gone

            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
                server.bind(str(path))
                server.listen(1)
                thread = threading.Thread(target=omher, args=(server,), daemon=True)
                thread.start()
                phone_in, to_omh = os.pipe()
                from_omh, phone_out = os.pipe()
                joined = []
                run = threading.Thread(daemon=True, target=lambda: joined.append(mobile_chat.join_omher(
                    home=home, phone="SHA256:a", name="Pixel", stdin=phone_in, stdout=phone_out)))
                run.start()
                os.write(to_omh, b'{"phone":"SHA256:other"}\n')
                got = b""
                while len(got) < len(big):
                    got += os.read(from_omh, 65536)
                os.close(to_omh)
                run.join(5)
                thread.join(5)
                for descriptor in (phone_in, from_omh, phone_out):
                    os.close(descriptor)
            self.assertEqual((joined, got), ([True], big))
            self.assertEqual(json.loads(seen[0]), {"phone": "SHA256:a", "name": "Pixel"})
            self.assertEqual(seen[1:], [b'{"phone":"SHA256:other"}\n', b""])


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
        "  601   100   501    03:00 sshd-session: me@notty",
        f"  602   601   501    03:00 {PHONE} --phone SHA256:Two+/2",
        "  401   100   502    01:00 sshd-session: other@notty",
        f"  402   401   502    01:00 {PHONE}",
        "  500     1   501    00:10 -zsh",
        "  501   500   501    00:01 omh mobile unpair --all",
    ])

    def end(self, *, table: str | None = TABLE, own_pid: int = 501, dry_run: bool = False, refuse: bool = False,
            fingerprint: str | None = None):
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
            dry_run=dry_run, fingerprint=fingerprint,
        )

    def test_only_this_accounts_phone_connection_ends(self) -> None:
        report = self.end()
        self.assertEqual(self.signals, [(201, signal.SIGTERM), (601, signal.SIGTERM)])
        self.assertEqual(report["ended"], [{"pid": 201, "open_for": "05:00"}, {"pid": 601, "open_for": "03:00"}])
        self.assertEqual(report["others"], [{"pid": 301, "open_for": "02:00"}])
        self.assertEqual(report["still_open"], [])

    def test_removing_one_phone_leaves_another_named_one_connected(self) -> None:
        report = self.end(fingerprint="SHA256:Two+/2")  # and the one whose key line has no name for it
        self.assertEqual([row["pid"] for row in report["ended"]], [201, 601])
        report = self.end(fingerprint="SHA256:Three")
        self.assertEqual([row["pid"] for row in report["ended"]], [201])
        self.assertEqual([row["pid"] for row in report["others"]], [301])  # 601 is a phone, so it is not listed here

    def test_a_dry_run_ends_nothing(self) -> None:
        report = self.end(dry_run=True)
        self.assertEqual((self.signals, [row["pid"] for row in report["ended"]]), ([], [201, 601]))

    def test_the_connection_it_runs_in_and_a_refused_one_are_named(self) -> None:
        report = self.end(own_pid=202)
        self.assertEqual(self.signals, [(601, signal.SIGTERM)])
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
        command = mobile_pair.forced_command(mobile_pair.omh_invocation("/opt/omh python/bin/python", []), "SHA256:a+/9")
        shell_line = shlex.split(command.replace("$SHELL", "/bin/zsh"))[1:]
        self.assertEqual(mobile_pair.Process(1, 1, 1, "0", " ".join(shell_line)).phone, "SHA256:a+/9")


if __name__ == "__main__":
    unittest.main()
