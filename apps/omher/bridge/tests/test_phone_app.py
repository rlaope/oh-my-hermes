"""The phone app's way in: the owner-only socket `omh mobile chat` joins (`PhoneDoor`), and the whole way over SSH.

Every connection on the socket is a phone because it is on the socket. A program of the same account can open it too:
the socket limits phones, not bots."""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

import omher_bridge as ob  # noqa: E402
from test_bridge import Env  # noqa: E402

REPO = HERE.parents[3]
PHONE = "SHA256:" + "A" * 43
SSHD = "/usr/sbin/sshd"
NOT_PAIRED = '{"error":"not_paired","omher_chat":0}\n'


@unittest.skipUnless(os.name == "posix", "Unix sockets")
class PhoneAppCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="omher-phone-", dir="/tmp"))  # a socket path has about 100 bytes
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.bridge = self.make()
        await self.bridge.start(watch=False)
        self.addAsyncCleanup(self.bridge.close)
        self.path = self.tmp / ".omher" / "phone" / "chat.sock"

    def make(self, **kw) -> ob.Bridge:
        bridge = ob.Bridge(token="t", hermes_home=self.tmp / "hermes", omher_home=self.tmp / ".omher", eager=False,
                           brief_setup=False, **kw)
        bridge.local_desktop = True
        return bridge

    async def on(self) -> None:
        self.assertTrue((await self.bridge.op_phone_app_set({"on": True}))["open"])

    async def join(self, first: object = None):
        reader, writer = await asyncio.open_unix_connection(str(self.path), limit=ob.UI_FRAME_MAX)
        self.addCleanup(writer.close)
        writer.write(json.dumps({"phone": PHONE, "name": "Pixel"} if first is None else first).encode() + b"\n")
        return reader, writer

    async def line(self, reader) -> dict:
        return json.loads(await asyncio.wait_for(reader.readline(), 10))

    async def ask(self, reader, writer, op: str, **params) -> dict:
        writer.write(json.dumps({"id": "7", "op": op, **params}).encode() + b"\n")
        while True:
            answer = await self.line(reader)
            if answer.get("id") == "7":
                return answer


class Door(PhoneAppCase):
    async def test_off_until_the_person_turns_it_on_and_gone_when_off(self) -> None:
        self.assertFalse(self.path.exists())
        await self.on()
        self.assertEqual(stat.S_IMODE(os.lstat(self.path).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.lstat(self.path.parent).st_mode), 0o700)
        reader, _ = await self.join()
        self.assertEqual((await self.line(reader))["omher_chat"], ob.PHONE_PROTOCOL)
        state = await self.bridge.op_phone_app_get({})
        self.assertEqual([(p["id"], p["name"]) for p in state["phones"]], [(PHONE, "Pixel")])
        await self.bridge.op_phone_app_set({"on": False})
        self.assertFalse(self.path.exists())
        self.assertEqual(await asyncio.wait_for(reader.read(), 10), b"")

    async def test_the_code_a_phone_scans_comes_from_omh(self) -> None:
        link = "omhmobile://add?v=1&n=S&h=studio.local&p=22&u=me&k=x"
        good = {"schema_version": "omh_mobile_code/v1", "remote_login_on": True, "host_key_fingerprints": ["SHA256:x"],
                "codes": [{"host": "studio.local", "kind": "local_name", "link": link}]}
        with mock.patch.object(ob, "omh_path", return_value="/x/omh"), \
                mock.patch.object(ob, "run_omh_read", return_value=json.dumps(good)) as run:
            self.assertEqual(await self.bridge.op_phone_app_codes({}), {
                "omh": "ok", "ssh": True, "fingerprints": ["SHA256:x"], "codes": [{"host": "studio.local", "link": link}]})
            for bad in (None, "", "{}", json.dumps({**good, "codes": [{"host": "x", "link": "https://example.com"}]})):
                run.return_value = bad
                self.assertEqual((await self.bridge.op_phone_app_codes({}))["omh"], "unavailable")
        with mock.patch.object(ob, "omh_path", return_value=None):
            self.assertEqual((await self.bridge.op_phone_app_codes({}))["omh"], "missing")

    async def test_it_opens_again_with_omher_and_over_a_socket_a_crash_left(self) -> None:
        await self.on()
        with socket.socket(socket.AF_UNIX) as left:
            os.unlink(self.path)
            left.bind(str(self.path))
        again = self.make()
        await again.start(watch=False)
        self.addAsyncCleanup(again.close)
        reader, _ = await self.join()
        self.assertEqual((await self.line(reader))["version"], ob.VERSION)
        await self.bridge.close()  # the first one's end leaves the second one's socket alone
        self.assertTrue(self.path.exists())

    async def test_a_file_or_a_link_in_its_place_is_not_touched(self) -> None:
        self.path.parent.mkdir(parents=True)
        self.path.write_text("mine")
        with self.assertRaises(ob.BridgeError):
            await self.bridge.op_phone_app_set({"on": True})
        self.assertEqual(self.path.read_text(), "mine")
        shutil.rmtree(self.path.parent)
        (self.tmp / "elsewhere").mkdir()
        self.path.parent.symlink_to(self.tmp / "elsewhere")
        with self.assertRaises(ob.BridgeError):
            await self.bridge.op_phone_app_set({"on": True})
        self.assertEqual(list((self.tmp / "elsewhere").iterdir()), [])

    async def test_a_bridge_that_is_not_the_desktops_has_no_door(self) -> None:
        self.bridge.local_desktop = False
        self.assertFalse((await self.bridge.op_phone_app_get({}))["supported"])
        with self.assertRaises(ob.BridgeError):
            await self.bridge.op_phone_app_set({"on": True})

    async def test_another_account_and_a_first_line_without_a_phone_get_nothing(self) -> None:
        await self.on()
        with mock.patch.object(ob, "peer_uid", return_value=os.getuid() + 1):
            reader, _ = await self.join()
            self.assertEqual(await asyncio.wait_for(reader.read(), 10), b"")
        for first in ({}, [], {"phone": "x"}, {"phone": PHONE + "\n"}, {"id": 1, "op": "hello"}):
            with self.subTest(first=first):
                reader, _ = await self.join(first)
                self.assertEqual(await asyncio.wait_for(reader.read(), 10), b"")

    async def test_one_that_says_who_it_is_after_the_switch_went_off_gets_nothing(self) -> None:
        await self.on()
        reader, writer = await asyncio.open_unix_connection(str(self.path))
        self.addCleanup(writer.close)
        await asyncio.sleep(0.1)
        await self.bridge.op_phone_app_set({"on": False})
        writer.write(json.dumps({"phone": PHONE, "name": "Pixel"}).encode() + b"\n")
        self.assertEqual(await asyncio.wait_for(reader.read(), 10), b"")
        self.assertEqual(self.bridge.phone_door.links, set())

    async def test_peer_uid_is_this_account(self) -> None:
        a, b = socket.socketpair(socket.AF_UNIX)
        with a, b:
            self.assertEqual(ob.peer_uid(a), os.getuid())


class Limits(PhoneAppCase):
    async def test_every_op_that_is_not_on_the_list_is_refused_whatever_the_phone_says(self) -> None:
        await self.on()
        ran = []

        def spy(op):
            async def fn(_p):
                ran.append(op)
                return {}
            return fn
        self.bridge.ops = {op: spy(op) for op in self.bridge.ops}
        reader, writer = await self.join()
        for op in self.bridge.ops.keys() - self.bridge.PHONE_OPS:
            answer = await self.ask(reader, writer, op, client="desktop", phone=False, headers={"X-Omher-Client": ""})
            self.assertEqual((answer["ok"], answer["error"]["code"]), (False, "forbidden"), op)
        self.assertEqual(ran, [])
        self.assertIn("phone_app.set", self.bridge.ops)
        self.assertNotIn("phone_app.set", self.bridge.PHONE_OPS)

    async def test_always_is_refused_and_no_secret_card_is_told(self) -> None:
        await self.on()
        reader, writer = await self.join()
        await self.line(reader)
        answer = await self.ask(reader, writer, "approval.respond", bot="kami", request_id="r", choice="always")
        self.assertFalse(answer["ok"])
        await self.bridge.emit("secure.request", "kami", kind="sudo")
        await self.bridge.emit("bots.update", "kami")
        self.assertEqual((await self.line(reader))["event"], "bots.update")

    async def test_noise_and_a_line_that_is_too_long(self) -> None:
        await self.on()
        with mock.patch.object(ob, "UI_FRAME_MAX", 4096):
            await self.bridge.op_phone_app_set({"on": False})
            await self.on()
        reader, writer = await self.join()
        other, other_writer = await self.join()
        writer.write(b"\xff\xfe not json\n[]\n7\n")
        self.assertTrue((await self.ask(reader, writer, "hello"))["ok"])
        writer.write(b"x" * 20_000 + b"\n")
        with contextlib.suppress(OSError):
            await asyncio.wait_for(reader.read(), 10)
        self.assertEqual(len(self.bridge.phone_door.links), 1)
        self.assertTrue((await self.ask(other, other_writer, "hello"))["ok"])

    async def test_a_phone_that_reads_nothing_is_dropped_and_holds_nobody_up(self) -> None:
        await self.on()
        asleep = socket.socket(socket.AF_UNIX)
        self.addCleanup(asleep.close)
        asleep.connect(str(self.path))
        asleep.sendall(json.dumps({"phone": PHONE}).encode() + b"\n")
        reader, _ = await self.join()
        with mock.patch.object(ob, "PHONE_SEND_S", 0.2):
            await asyncio.sleep(0.1)
            sending = asyncio.ensure_future(self.bridge.emit("bots.update", "kami", pad="x" * 3_000_000))
            await self.line(reader)
            answer = await self.line(reader)
            await asyncio.wait_for(sending, 10)
        self.assertEqual(answer["event"], "bots.update")
        await asyncio.sleep(0.1)
        self.assertEqual(len(self.bridge.phone_door.links), 1)


class Turn(PhoneAppCase):
    async def test_a_turn_goes_on_when_the_phone_disappears(self) -> None:
        with mock.patch.object(tempfile, "tempdir", "/tmp"):
            env = Env()
        async with env:
            env.bridge.local_desktop = True
            self.path = env.home / ".omher" / "phone" / "chat.sock"
            await env.bridge.op_phone_app_set({"on": True})
            reader, writer = await self.join()
            await self.line(reader)
            self.assertTrue((await self.ask(reader, writer, "chat.open", bot="kami"))["ok"])
            hermes = env.clients["kami"]
            hermes.push("message.start")
            while (await self.line(reader)).get("event") != "turn.start":
                pass
            writer.transport.abort()
            while env.bridge.phone_door.links:
                await asyncio.sleep(0.01)
            reader, writer = await self.join()
            await self.line(reader)
            self.assertTrue((await self.ask(reader, writer, "chat.open", bot="kami"))["ok"])
            hermes.push("message.complete", {"text": "the whole answer", "status": "complete"})
            seen = []
            while not seen or seen[-1].get("event") != "turn.end":
                seen.append(await self.line(reader))
            self.assertEqual(seen[-1]["outcome"], "done")
            self.assertIn("the whole answer", json.dumps([e for e in seen if e.get("event") == "message"]))
            self.assertEqual(env.connects.count("kami"), 1)  # the bot's connection to Hermes was never touched


class OverSsh(PhoneAppCase):
    """The whole way: a real `sshd` started for the test, the key line `omh mobile pair` writes, omh, the socket."""

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        missing = [p for p in (SSHD, shutil.which("ssh"), shutil.which("ssh-keygen")) if not p or not Path(p).exists()]
        if missing:
            if os.environ.get("OMHER_REQUIRE_SSHD") == "1":
                self.fail("OMHER_REQUIRE_SSHD=1 but sshd, ssh or ssh-keygen is missing")
            self.skipTest("no sshd here")
        for name in ("host", "phone", "other"):
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "omh-mobile", "-f", self.tmp / name],
                           check=True)
        # the key line's interpreter: this checkout's omh, with the test's HOME (sshd gives a session the real one)
        self.omh = self.tmp / "python"
        self.omh.write_text(f"#!/bin/sh\nHOME='{self.tmp}' PYTHONPATH='{self.package()}' exec '{sys.executable}' \"$@\"\n")
        self.omh.chmod(0o755)
        (self.tmp / ".ssh").mkdir(mode=0o700)
        self.keys = self.tmp / ".ssh" / "authorized_keys"
        self.pair()
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        (self.tmp / "sshd_config").write_text(
            f"Port {self.port}\nListenAddress 127.0.0.1\nHostKey {self.tmp}/host\nAuthorizedKeysFile {self.keys}\n"
            "PidFile none\nStrictModes no\nUsePAM no\nPasswordAuthentication no\nSubsystem sftp internal-sftp\n")
        self.sshd = await asyncio.create_subprocess_exec(SSHD, "-D", "-f", str(self.tmp / "sshd_config"), "-E",
                                                         str(self.tmp / "sshd.log"))
        self.addAsyncCleanup(self.stop, self.sshd)
        for _ in range(100):
            with socket.socket() as probe:
                if probe.connect_ex(("127.0.0.1", self.port)) == 0:
                    return
            await asyncio.sleep(0.05)
        log = (self.tmp / "sshd.log").read_text()
        if os.environ.get("OMHER_REQUIRE_SSHD") == "1":
            self.fail(f"OMHER_REQUIRE_SSHD=1 but sshd did not start: {log}")
        self.skipTest(f"sshd did not start here: {log}")

    def package(self) -> Path:
        """`omh` as one package, as pyproject.toml's package-dir puts it together from `src/omh` and `src/*`."""
        folder = self.tmp / "package"
        if not folder.exists():
            (folder / "omh").mkdir(parents=True)
            for part in [*(REPO / "src" / "omh").iterdir(), *(p for p in (REPO / "src").iterdir() if p.name != "omh")]:
                if not (folder / "omh" / part.name).exists():
                    (folder / "omh" / part.name).symlink_to(part)
        return folder

    def key_line(self, name: str = "phone") -> str:
        code = ("import sys; from pathlib import Path; from omh.surfaces import mobile_pair as m; "
                "k = m.parse_public_key(Path(sys.argv[1]).read_text()); "
                "print(m.authorized_keys_line(k, m.forced_command([sys.argv[2], '-P', '-m', 'omh.cli'], k.fingerprint), 'Pixel'))")
        return subprocess.run([sys.executable, "-c", code, self.tmp / f"{name}.pub", self.omh], check=True, text=True,
                              stdout=subprocess.PIPE, env={**os.environ, "PYTHONPATH": str(self.package())}).stdout

    def pair(self, *, old: bool = False) -> None:
        line = self.key_line()
        if old:
            line = line.replace(line[line.index(" --phone "):line.index("'\"")], "").replace("restrict", "restrict,pty")
        self.keys.write_text(line)

    async def stop(self, process) -> None:
        if process.returncode is None:
            process.terminate()
        await process.wait()

    async def ssh(self, *command: str, options: tuple[str, ...] = (), key: str = "phone"):
        import getpass
        process = await asyncio.create_subprocess_exec(
            "ssh", "-F", "none", "-i", str(self.tmp / key), "-o", "IdentitiesOnly=yes", "-o", "IdentityAgent=none",
            "-o", "StrictHostKeyChecking=no", "-o", f"UserKnownHostsFile={self.tmp}/known", "-o", "LogLevel=ERROR",
            *options, "-p", str(self.port), "-l", getpass.getuser(), "127.0.0.1", *command,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, limit=ob.UI_FRAME_MAX)
        self.addAsyncCleanup(self.stop, process)
        return process

    async def run_ssh(self, *command: str, options: tuple[str, ...] = ()) -> tuple[int, str, str]:
        process = await self.ssh(*command, options=options)
        out, err = await asyncio.wait_for(process.communicate(b""), 30)
        return process.returncode, out.decode(), err.decode()

    async def test_the_chat_and_nothing_else(self) -> None:
        code, out, _ = await self.run_ssh("omh mobile chat")
        self.assertEqual((code, json.loads(out)["error"]), (3, "omher_closed"))
        await self.on()
        phone = await self.ssh("$SHELL -lc 'omh mobile chat'")
        while "omher_chat" not in (first := (await asyncio.wait_for(phone.stdout.readline(), 30)).decode()):
            self.assertTrue(first)
        self.assertEqual(json.loads(first), {"omher_chat": ob.PHONE_PROTOCOL, "version": ob.VERSION})
        state = await self.bridge.op_phone_app_get({})
        self.assertEqual([p["name"] for p in state["phones"]], ["Pixel"])
        self.assertTrue((await self.ask(phone.stdout, phone.stdin, "hello"))["ok"])
        self.assertEqual((await self.ask(phone.stdout, phone.stdin, "phone_app.set", on=False))["error"]["code"], "forbidden")
        phone.kill()  # the phone disappears: omher drops only that client
        for _ in range(100):
            if not self.bridge.phone_door.links:
                break
            await asyncio.sleep(0.05)
        self.assertEqual((self.bridge.phone_door.links, self.bridge.phone_door.server is not None), (set(), True))
        for command in ((), ("id",), ("omh mobile chat; id",), ("omh mobile session",), ("omh mobile session --hermes",)):
            with self.subTest(command=command):
                code, out, _ = await self.run_ssh(*command)
                self.assertEqual((code, out), (2, ""))
        code, out, _ = await self.run_ssh("sftp", options=("-s",))
        self.assertEqual((code, out), (2, ""))
        code, _, err = await self.run_ssh("omh mobile chat", options=("-tt",))
        self.assertIn("PTY allocation request failed", err)

    async def test_a_key_line_from_before_the_chat_gets_no_terminal_and_no_chat(self) -> None:
        await self.on()
        self.pair(old=True)
        for command in ("omh mobile session", "omh mobile session --hermes", "omh mobile chat"):
            code, out, err = await self.run_ssh(command)
            self.assertEqual((code, out), (2, NOT_PAIRED if command.endswith("chat") else ""))
            self.assertIn("Install the new app and pair again", err)
        self.assertEqual(self.bridge.phone_door.links, set())

    async def test_a_removed_phone_starts_nothing_on_a_connection_it_still_has(self) -> None:
        await self.on()
        control = ("-o", f"ControlPath={self.tmp}/c", "-o", "ControlMaster=auto", "-o", "ControlPersist=20")
        code, *_ = await self.run_ssh("omh mobile session", options=control)
        self.assertEqual(code, 2)
        self.addAsyncCleanup(self.run_ssh, options=("-o", f"ControlPath={self.tmp}/c", "-O", "exit"))
        self.keys.write_text("")
        code, out, err = await self.run_ssh("omh mobile chat", options=control)
        self.assertEqual((code, out), (2, NOT_PAIRED))
        self.assertIn("was removed on the computer", err)

    async def test_removing_one_of_two_phones_ends_only_its_connection(self) -> None:
        self.keys.write_text(self.key_line() + self.key_line("other"))
        await self.on()
        phones = {}
        for key in ("phone", "other"):
            phones[key] = await self.ssh("omh mobile chat", key=key)
            self.assertEqual((await self.line(phones[key].stdout))["omher_chat"], ob.PHONE_PROTOCOL)
        gone = (await asyncio.to_thread(subprocess.run, ["ssh-keygen", "-lf", self.tmp / "phone.pub"], check=True, text=True,
                                        stdout=subprocess.PIPE)).stdout.split()[1]
        # Only what this test's sshd started is in the list omh reads, so it can signal nothing else on this computer.
        code = """if 1:
            import json, os, subprocess, sys
            from omh.surfaces import mobile_pair as m
            def run(command):
                rows = m.parse_processes(subprocess.run(command, check=True, text=True, stdout=subprocess.PIPE).stdout)
                mine = {int(sys.argv[1])}
                while more := {p.pid for p in rows.values() if p.ppid in mine} - mine:
                    mine |= more
                return 0, "".join(f"{p.pid} {p.ppid} {p.uid} {p.elapsed} {p.command}\\n" for p in rows.values() if p.pid in mine)
            print(json.dumps(m.end_phone_connections(run=run, kill=os.kill, uid=os.getuid(), own_pid=os.getpid(),
                                                     dry_run=False, fingerprint=sys.argv[2])))"""
        ended = await asyncio.create_subprocess_exec(sys.executable, "-c", code, str(self.sshd.pid), gone,
                                                     env={**os.environ, "PYTHONPATH": str(self.package())},
                                                     stdout=subprocess.PIPE)
        report = json.loads((await asyncio.wait_for(ended.communicate(), 30))[0])
        self.assertEqual((len(report["ended"]), report["still_open"]), (1, []))
        await asyncio.wait_for(phones["phone"].wait(), 5)
        self.assertTrue((await self.ask(phones["other"].stdout, phones["other"].stdin, "hello"))["ok"])
        self.assertEqual(len(self.bridge.phone_door.links), 1)


if __name__ == "__main__":
    unittest.main()
