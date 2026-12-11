"""`omh mobile status` and `omh mobile session`: the computer side of the omh-mobile phone app.

The contract is `docs/OMH-MOBILE.md`. Every host probe is injected here
(platform, command runner, file reader, `which`), so the same assertions hold
on macOS, Linux and Windows CI.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from _cli_harness import run_cli
from _local_package import load_local_package

load_local_package()

from omh.commands import mobile as mobile_command  # noqa: E402
from omh.commands.fast_dispatch import SUBCOMMAND_REGISTRARS, registrar_for  # noqa: E402
from omh.paths import resolve_paths  # noqa: E402
from omh.surfaces import mobile_status  # noqa: E402

NOW = datetime(2026, 12, 9, 3, 0, 0, tzinfo=timezone.utc)

VM_STAT = """Mach Virtual Memory Statistics: (page size of 16384 bytes)
Pages free:                               12345.
Pages active:                            100000.
Pages inactive:                           50000.
Pages speculative:                         1000.
Pages wired down:                         20000.
Pages occupied by compressor:              5000.
"""

PMSET_CHARGING = (
    "Now drawing from 'AC Power'\n"
    " -InternalBattery-0 (id=6946915)\t87%; charging; 1:02 remaining present: true\n"
)
PMSET_CHARGED = (
    "Now drawing from 'AC Power'\n"
    " -InternalBattery-0 (id=6946915)\t100%; charged; 0:00 remaining present: true\n"
)
PMSET_DISCHARGING = (
    "Now drawing from 'Battery Power'\n"
    " -InternalBattery-0 (id=6946915)\t42%; discharging; 3:10 remaining present: true\n"
)
PMSET_DESKTOP = "Now drawing from 'AC Power'\n"

TOP_LEVEL_KEYS = {"schema_version", "generated_at", "host", "system", "omh", "runs", "session", "dag"}
HOST_KEYS = {"name", "os", "os_version", "arch", "uptime_seconds"}
SYSTEM_KEYS = {"cpu", "memory", "disk", "battery"}
OMH_KEYS = {
    "version", "plugin", "active", "live", "open_call_count", "todo", "hud_line", "hud_schema", "evidence_boundary",
}
RUNS_KEYS = {"menubar_schema", "headline", "summary", "hermes_sessions", "coding_run", "evidence_boundary"}
SESSION_KEYS = {"name", "tmux_available", "exists", "attached_clients", "created_at"}


def _runner(table: dict[tuple[str, ...], tuple[int, str, str] | None]):
    """A command runner answering from `table`; an unlisted command is one that could not start."""
    calls: list[list[str]] = []

    def run(argv: list[str]):
        calls.append(list(argv))
        return table.get(tuple(argv))

    run.calls = calls  # type: ignore[attr-defined]
    return run


def _reader(files: dict[str, str]):
    return lambda path: files.get(path)


def _no_tmux(_name: str) -> None:
    return None


def _tmux(name: str) -> str | None:
    return "/usr/bin/tmux" if name == "tmux" else None


TMUX_LIST = ("/usr/bin/tmux", "list-sessions", "-F", "#{session_name}\t#{session_attached}\t#{session_created}")


class HostProbeParsingTests(unittest.TestCase):
    def test_vm_stat_used_is_active_wired_and_compressed_pages(self) -> None:
        self.assertEqual(mobile_status.parse_vm_stat_used(VM_STAT), (100000 + 20000 + 5000) * 16384)

    def test_vm_stat_without_page_size_or_rows_is_unknown(self) -> None:
        self.assertIsNone(mobile_status.parse_vm_stat_used("Pages active: 10."))
        self.assertIsNone(mobile_status.parse_vm_stat_used("(page size of 4096 bytes)\nPages active: 10."))

    def test_pmset_battery_states(self) -> None:
        self.assertEqual(
            mobile_status.parse_pmset_battery(PMSET_CHARGING), {"percent": 87, "charging": True, "source": "ac"}
        )
        self.assertEqual(
            mobile_status.parse_pmset_battery(PMSET_CHARGED), {"percent": 100, "charging": False, "source": "ac"}
        )
        self.assertEqual(
            mobile_status.parse_pmset_battery(PMSET_DISCHARGING),
            {"percent": 42, "charging": False, "source": "battery"},
        )

    def test_mac_without_a_battery_has_battery_null(self) -> None:
        self.assertIsNone(mobile_status.parse_pmset_battery(PMSET_DESKTOP))

    def test_linux_battery_skips_peripheral_batteries_and_reads_mains(self) -> None:
        base = "/sys/class/power_supply"
        files = {
            f"{base}/AC/type": "Mains\n",
            f"{base}/AC/online": "1\n",
            f"{base}/BAT0/type": "Battery\n",
            f"{base}/BAT0/capacity": "64\n",
            f"{base}/BAT0/status": "Charging\n",
            f"{base}/hid-mouse/type": "Battery\n",
            f"{base}/hid-mouse/scope": "Device\n",
            f"{base}/hid-mouse/capacity": "5\n",
        }
        battery = mobile_status.linux_battery_from_supplies(["AC", "BAT0", "hid-mouse"], _reader(files))
        self.assertEqual(battery, {"percent": 64, "charging": True, "source": "ac"})
        only_mouse = mobile_status.linux_battery_from_supplies(["hid-mouse"], _reader(files))
        self.assertIsNone(only_mouse)

    def test_linux_battery_on_a_usb_c_charger_is_on_power_even_when_mains_reads_zero(self) -> None:
        base = "/sys/class/power_supply"
        files = {
            f"{base}/AC/type": "Mains\n",
            f"{base}/AC/online": "0\n",
            f"{base}/BAT0/type": "Battery\n",
            f"{base}/BAT0/capacity": "100\n",
            f"{base}/BAT0/status": "Full\n",
            f"{base}/ucsi-source-psy-USBC000:001/type": "USB\n",
            f"{base}/ucsi-source-psy-USBC000:001/online": "1\n",
        }
        supplies = ["AC", "BAT0", "ucsi-source-psy-USBC000:001"]
        battery = mobile_status.linux_battery_from_supplies(supplies, _reader(files))
        self.assertEqual(battery, {"percent": 100, "charging": False, "source": "ac"})
        files[f"{base}/ucsi-source-psy-USBC000:001/online"] = "0\n"
        files[f"{base}/BAT0/status"] = "Discharging\n"
        unplugged = mobile_status.linux_battery_from_supplies(supplies, _reader(files))
        self.assertEqual(unplugged, {"percent": 100, "charging": False, "source": "battery"})

    def test_linux_battery_with_unreadable_fields_is_null_not_zero(self) -> None:
        base = "/sys/class/power_supply"
        battery = mobile_status.linux_battery_from_supplies(["BAT0"], _reader({f"{base}/BAT0/type": "Battery"}))
        self.assertEqual(battery, {"percent": None, "charging": None, "source": None})

    def test_windows_power_status(self) -> None:
        self.assertIsNone(mobile_status.windows_battery_from_status(1, 128, 255))
        self.assertIsNone(mobile_status.windows_battery_from_status(255, 255, 255))
        self.assertEqual(
            mobile_status.windows_battery_from_status(1, 8, 70), {"percent": 70, "charging": True, "source": "ac"}
        )
        self.assertEqual(
            mobile_status.windows_battery_from_status(255, 1, 255),
            {"percent": None, "charging": False, "source": None},
        )


class HostAndSystemSnapshotTests(unittest.TestCase):
    def test_darwin_snapshot_from_fixed_commands(self) -> None:
        boot = int(NOW.timestamp()) - 86400
        run = _runner({
            ("sysctl", "-n", "kern.boottime"): (0, f"{{ sec = {boot}, usec = 5 }} Tue Dec  8 03:00:00 2026\n", ""),
            ("sysctl", "-n", "hw.memsize"): (0, "34359738368\n", ""),
            ("vm_stat",): (0, VM_STAT, ""),
            ("pmset", "-g", "batt"): (0, PMSET_CHARGING, ""),
        })
        host = mobile_status.host_snapshot(platform="darwin", run=run, read=_reader({}), now=NOW)
        system = mobile_status.system_snapshot(platform="darwin", run=run, read=_reader({}))
        self.assertEqual(host["os"], "darwin")
        self.assertEqual(host["uptime_seconds"], 86400)
        self.assertEqual(system["memory"], {"total_bytes": 34359738368, "used_bytes": 125000 * 16384})
        self.assertEqual(system["battery"], {"percent": 87, "charging": True, "source": "ac"})
        self.assertEqual(system["disk"]["path"], "/")
        for argv in run.calls:  # type: ignore[attr-defined]
            self.assertIn(argv[0], {"sysctl", "vm_stat", "pmset"})

    def test_darwin_probes_that_fail_are_null_never_zero(self) -> None:
        run = _runner({("sysctl", "-n", "hw.memsize"): (1, "", "denied")})
        host = mobile_status.host_snapshot(platform="darwin", run=run, read=_reader({}), now=NOW)
        system = mobile_status.system_snapshot(platform="darwin", run=run, read=_reader({}))
        self.assertIsNone(host["uptime_seconds"])
        self.assertEqual(system["memory"], {"total_bytes": None, "used_bytes": None})
        self.assertIsNone(system["battery"])

    def test_linux_snapshot_from_proc(self) -> None:
        files = {
            "/proc/uptime": "3600.55 7000.00\n",
            "/proc/meminfo": "MemTotal:       16000000 kB\nMemFree:  1000 kB\nMemAvailable:    6000000 kB\n",
        }
        host = mobile_status.host_snapshot(platform="linux", run=_runner({}), read=_reader(files), now=NOW)
        system = mobile_status.system_snapshot(platform="linux", run=_runner({}), read=_reader(files))
        self.assertEqual(host["uptime_seconds"], 3600)
        self.assertEqual(system["memory"], {"total_bytes": 16000000 * 1024, "used_bytes": 10000000 * 1024})

    def test_linux_without_proc_is_null(self) -> None:
        host = mobile_status.host_snapshot(platform="linux", run=_runner({}), read=_reader({}), now=NOW)
        system = mobile_status.system_snapshot(platform="linux", run=_runner({}), read=_reader({}))
        self.assertIsNone(host["uptime_seconds"])
        self.assertEqual(system["memory"], {"total_bytes": None, "used_bytes": None})

    def test_unknown_platform_reports_null_for_everything_it_cannot_observe(self) -> None:
        run = _runner({})
        host = mobile_status.host_snapshot(platform="sunos5", run=run, read=_reader({}), now=NOW)
        system = mobile_status.system_snapshot(platform="sunos5", run=run, read=_reader({}))
        self.assertIsNone(host["uptime_seconds"])
        self.assertEqual(system["memory"], {"total_bytes": None, "used_bytes": None})
        self.assertIsNone(system["battery"])
        self.assertEqual(run.calls, [])  # type: ignore[attr-defined]

    def test_load_average_is_null_where_the_os_has_none(self) -> None:
        with mock.patch.object(mobile_status.os, "getloadavg", None, create=True):
            cpu = mobile_status.system_snapshot(platform="sunos5", run=_runner({}), read=_reader({}))["cpu"]
        self.assertEqual((cpu["load_1m"], cpu["load_5m"], cpu["load_15m"]), (None, None, None))

    def test_disk_that_cannot_be_read_is_null(self) -> None:
        with mock.patch.object(mobile_status.shutil, "disk_usage", side_effect=OSError("gone")):
            disk = mobile_status.system_snapshot(platform="linux", run=_runner({}), read=_reader({}))["disk"]
        self.assertEqual(disk, {"path": "/", "total_bytes": None, "used_bytes": None})

    def test_windows_disk_is_the_system_drive(self) -> None:
        with mock.patch.dict(mobile_status.os.environ, {"SystemDrive": "D:"}), \
                mock.patch.object(mobile_status.shutil, "disk_usage", side_effect=OSError("not here")), \
                mock.patch.object(mobile_status, "_windows_kernel32", return_value=None):
            system = mobile_status.system_snapshot(platform="win32", run=_runner({}), read=_reader({}))
        self.assertEqual(system["disk"]["path"], "D:\\")
        self.assertEqual(system["memory"], {"total_bytes": None, "used_bytes": None})
        self.assertIsNone(system["battery"])


class SessionSnapshotTests(unittest.TestCase):
    def test_without_tmux(self) -> None:
        session = mobile_status.session_snapshot(platform="linux", run=_runner({}), which=_no_tmux)
        self.assertEqual(session, {
            "name": "omh-mobile", "tmux_available": False, "exists": None, "attached_clients": None,
            "created_at": None,
        })

    def test_windows_never_uses_tmux(self) -> None:
        run = _runner({})
        session = mobile_status.session_snapshot(platform="win32", run=run, which=_tmux)
        self.assertFalse(session["tmux_available"])
        self.assertEqual(run.calls, [])  # type: ignore[attr-defined]

    def test_tmux_without_a_server_means_no_session(self) -> None:
        run = _runner({TMUX_LIST: (1, "", "no server running on /tmp/tmux-501/default\n")})
        session = mobile_status.session_snapshot(platform="darwin", run=run, which=_tmux)
        self.assertEqual((session["tmux_available"], session["exists"]), (True, False))
        self.assertIsNone(session["attached_clients"])
        self.assertIsNone(session["created_at"])

    def test_tmux_whose_socket_is_gone_means_no_session(self) -> None:
        stderr = "error connecting to /tmp/tmux-501/default (No such file or directory)\n"
        run = _runner({TMUX_LIST: (1, "", stderr)})
        session = mobile_status.session_snapshot(platform="darwin", run=run, which=_tmux)
        self.assertEqual((session["tmux_available"], session["exists"]), (True, False))

    def test_tmux_socket_it_may_not_open_is_unknown_not_absent(self) -> None:
        stderr = "error connecting to /tmp/tmux-501/default (Permission denied)\n"
        run = _runner({TMUX_LIST: (1, "", stderr)})
        session = mobile_status.session_snapshot(platform="darwin", run=run, which=_tmux)
        self.assertTrue(session["tmux_available"])
        self.assertIsNone(session["exists"])
        self.assertIsNone(session["attached_clients"])
        self.assertIsNone(session["created_at"])

    def test_tmux_error_of_another_kind_is_unknown(self) -> None:
        run = _runner({TMUX_LIST: (1, "", "something else\n")})
        session = mobile_status.session_snapshot(platform="darwin", run=run, which=_tmux)
        self.assertTrue(session["tmux_available"])
        self.assertIsNone(session["exists"])

    def test_tmux_that_times_out_is_unknown(self) -> None:
        session = mobile_status.session_snapshot(platform="darwin", run=_runner({}), which=_tmux)
        self.assertTrue(session["tmux_available"])
        self.assertIsNone(session["exists"])

    def test_running_session(self) -> None:
        created = int(datetime(2026, 12, 9, 2, 40, tzinfo=timezone.utc).timestamp())
        listing = f"work\t0\t100\nomh-mobile\t1\t{created}\n"
        run = _runner({TMUX_LIST: (0, listing, "")})
        session = mobile_status.session_snapshot(platform="linux", run=run, which=_tmux)
        self.assertEqual(session, {
            "name": "omh-mobile", "tmux_available": True, "exists": True, "attached_clients": 1,
            "created_at": "2026-12-09T02:40:00Z",
        })

    def test_server_running_other_sessions_only(self) -> None:
        run = _runner({TMUX_LIST: (0, "omh-mobile-old\t0\t100\n", "")})
        session = mobile_status.session_snapshot(platform="linux", run=run, which=_tmux)
        self.assertFalse(session["exists"])
        self.assertIsNone(session["attached_clients"])


class ProjectionTests(unittest.TestCase):
    def test_omh_projection_keeps_hud_values(self) -> None:
        hud = {
            "schema_version": "omh_hud/v1",
            "version": "5.0.4",
            "plugin": {"status": "ready"},
            "active": True,
            "activity": {"live": True, "open_call_count": 2},
            "todo": {"status": "active", "title": "Ship", "counts": {"done": 1, "total": 3}},
            "display": {"line": "[omh] v5.0.4 | plugin:ready"},
            "evidence_boundary": "HUD is metadata-only.",
        }
        projected = mobile_status.omh_projection(hud)
        self.assertEqual(set(projected), OMH_KEYS)
        self.assertEqual(
            projected["todo"],
            {"title": "Ship", "done": 1, "total": 3, "status": "active", "items": [], "updated_at": None},
        )
        self.assertEqual(projected["open_call_count"], 2)
        self.assertEqual(projected["evidence_boundary"], "HUD is metadata-only.")

    def test_todo_items_are_the_huds_rows_bounded(self) -> None:
        items = [{"phase": "I. Scope", "state": "done", "text": "Read the repo"}]
        items += [{"phase": "", "state": "pending", "text": f"step {n}"} for n in range(20)]
        projected = mobile_status.omh_projection({"todo": {
            "status": "active", "title": "Ship", "counts": {"done": 1, "total": 21}, "items": items,
            "updated_at": "2026-12-09T02:59:00Z",
        }})
        todo = projected["todo"]
        self.assertEqual(todo["updated_at"], "2026-12-09T02:59:00Z")
        self.assertEqual(len(todo["items"]), mobile_status.MOBILE_LIST_LIMIT)
        self.assertEqual(todo["items"][0], {"text": "Read the repo", "state": "done", "phase": "I. Scope"})
        # an empty phase is null, not ""
        self.assertEqual(todo["items"][1], {"text": "step 0", "state": "pending", "phase": None})

    def test_todo_rows_skip_blank_and_malformed_items_and_cap_text(self) -> None:
        projected = mobile_status.omh_projection({"todo": {
            "status": "active", "items": [{"text": "  "}, "row", {"text": "x" * 500, "state": 3}],
        }})
        self.assertEqual(projected["todo"]["items"], [{"text": "x" * 160, "state": None, "phase": None}])

    def test_omh_projection_of_an_empty_hud_is_null_not_zero(self) -> None:
        projected = mobile_status.omh_projection({"todo": {"status": "absent"}})
        self.assertEqual({key for key, value in projected.items() if value is not None}, set())

    def test_runs_projection(self) -> None:
        menubar = {
            "schema_version": "menubar_status/v2",
            "display": {"headline": "OMH ready", "summary_line": "sessions live 1 / total 9"},
            "hermes_sessions": {"observed": True, "live": 1, "open": 2, "total": 9},
            "current_external_coding_executor": {
                "selected": True, "run_id": "run-1", "name": "Codex", "status": "running", "status_label": "Running",
            },
            "evidence_boundary": "metadata only",
        }
        projected = mobile_status.runs_projection(menubar)
        self.assertEqual(set(projected), RUNS_KEYS)
        self.assertEqual(projected["hermes_sessions"], {"live": 1, "open": 2, "total": 9})
        self.assertEqual(projected["coding_run"]["run_id"], "run-1")

    def test_runs_projection_unobserved_sessions_and_no_run_are_null(self) -> None:
        projected = mobile_status.runs_projection({
            "schema_version": "menubar_status/v2",
            "hermes_sessions": {"observed": False, "live": 0, "open": 0, "total": 0},
            "current_external_coding_executor": {"selected": False},
        })
        self.assertIsNone(projected["hermes_sessions"])
        self.assertIsNone(projected["coding_run"])


class DagProjectionTests(unittest.TestCase):
    PATHS = resolve_paths("/nonexistent/omh", "/nonexistent/hermes")

    def listed(self, runs: list[object]):
        return mock.patch(
            "omh.plugin_bundle.omh.desktop_runs.list_runs", return_value={"runs": runs, "truncated": False},
        )

    def test_newest_runs_with_their_counts(self) -> None:
        entry = {
            "key": "k", "run": "hermes-docs", "title": "hermes-docs", "goal": "Write the docs", "state": "running",
            "counts": {"total": 4, "done": 2, "running": 1, "out": 0, "failed": 0, "parked": 0, "waiting": 1},
            "started": 1796956565.7, "updated": 1796956721.0, "ended": None, "session": "s", "verdict": "verified",
        }
        with self.listed([entry, {**entry, "run": "older"}]) as listed:
            dag = mobile_status.dag_projection(self.PATHS, limit=1)
        self.assertEqual(listed.call_args.kwargs["limit"], 1)
        self.assertEqual(dag["claim_boundary"], mobile_status.DAG_CLAIM_BOUNDARY)
        self.assertEqual(dag["runs"], [{
            "run": "hermes-docs", "title": "hermes-docs", "state": "running", "verdict": "verified",
            "counts": {"total": 4, "done": 2, "running": 1, "failed": 0, "waiting": 1},
            "updated_at": "2026-12-11T02:38:41Z",
        }])

    def test_unknown_values_are_null_not_zero(self) -> None:
        with self.listed([{"run": "r", "counts": {"total": True, "done": "3"}, "updated": None}]):
            run = mobile_status.dag_projection(self.PATHS)["runs"][0]
        self.assertEqual(run["counts"], {"total": None, "done": None, "running": None, "failed": None, "waiting": None})
        self.assertIsNone(run["updated_at"])
        self.assertIsNone(run["verdict"])

    def test_no_runs_or_an_unreadable_store_is_null(self) -> None:
        with self.listed([]):
            self.assertIsNone(mobile_status.dag_projection(self.PATHS))
        with mock.patch("omh.plugin_bundle.omh.desktop_runs.list_runs", side_effect=OSError("gone")):
            self.assertIsNone(mobile_status.dag_projection(self.PATHS))


class _Homes(unittest.TestCase):
    def setUp(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.omh_home = str(root / "omh")
        self.hermes_home = str(root / "hermes")

    def homes(self) -> list[str]:
        return ["--omh-home", self.omh_home, "--hermes-home", self.hermes_home]


class PayloadTests(_Homes):
    def test_payload_schema_and_keys(self) -> None:
        paths = resolve_paths(self.omh_home, self.hermes_home)
        payload = mobile_status.build_mobile_status_payload(
            paths, platform="sunos5", run=_runner({}), read=_reader({}), which=_no_tmux, now=NOW,
        )
        self.assertEqual(set(payload), TOP_LEVEL_KEYS)
        self.assertEqual(payload["schema_version"], "omh_mobile_status/v1")
        self.assertEqual(payload["generated_at"], "2026-12-09T03:00:00Z")
        self.assertEqual(set(payload["host"]), HOST_KEYS)
        self.assertEqual(set(payload["system"]), SYSTEM_KEYS)
        self.assertEqual(set(payload["system"]["cpu"]), {"cores", "load_1m", "load_5m", "load_15m"})
        self.assertEqual(set(payload["system"]["memory"]), {"total_bytes", "used_bytes"})
        self.assertEqual(set(payload["system"]["disk"]), {"path", "total_bytes", "used_bytes"})
        self.assertEqual(set(payload["omh"]), OMH_KEYS)
        self.assertEqual(set(payload["runs"]), RUNS_KEYS)
        self.assertEqual(set(payload["session"]), SESSION_KEYS)
        self.assertEqual(payload["runs"]["menubar_schema"], "menubar_status/v2")
        self.assertEqual(payload["omh"]["hud_schema"], "omh_hud/v1")
        # An empty OMH home: no todo, no observed Hermes sessions; nulls, not zeros.
        self.assertIsNone(payload["omh"]["todo"])
        self.assertIsNone(payload["runs"]["hermes_sessions"])
        self.assertIsNone(payload["dag"])
        json.loads(json.dumps(payload))

    def test_hud_line_is_the_line_omh_hud_prints(self) -> None:
        code, stdout, stderr = run_cli([*self.homes(), "hud"], output_json=False)
        self.assertEqual(code, 0, stderr)
        paths = resolve_paths(self.omh_home, self.hermes_home)
        payload = mobile_status.build_mobile_status_payload(
            paths, platform="sunos5", run=_runner({}), read=_reader({}), which=_no_tmux, now=NOW,
        )
        self.assertEqual(payload["omh"]["hud_line"], stdout.strip())


class MobileCliTests(_Homes):
    def _quiet_host(self):
        return (
            mock.patch.object(mobile_status, "run_probe", return_value=None),
            mock.patch.object(mobile_status, "read_probe_file", return_value=None),
            mock.patch("shutil.which", return_value=None),
        )

    def test_status_json_is_one_valid_payload(self) -> None:
        run, read, which = self._quiet_host()
        with run, read, which:
            code, stdout, stderr = run_cli([*self.homes(), "mobile", "status", "--json"], output_json=False)
        self.assertEqual(code, 0, stderr)
        payload = json.loads(stdout)
        self.assertEqual(set(payload), TOP_LEVEL_KEYS)
        self.assertEqual(payload["session"]["tmux_available"], False)
        self.assertEqual(payload["host"]["os"], sys.platform)

    def test_status_json_is_one_line_even_when_pretty_is_asked_for(self) -> None:
        run, read, which = self._quiet_host()
        with run, read, which, mock.patch.dict("os.environ", {"OMH_JSON_PRETTY": "1"}):
            code, stdout, stderr = run_cli(
                [*self.homes(), "--pretty", "mobile", "status", "--json"], output_json=False
            )
            print_code, print_stdout, _ = run_cli(
                [*self.homes(), "--pretty", "mobile", "session", "--print-command"], output_json=False
            )
        self.assertEqual((code, print_code), (0, 0), stderr)
        for output in (stdout, print_stdout):
            self.assertEqual(len(output.splitlines()), 1, output[:200])
            json.loads(output)

    def test_status_text_is_a_short_summary(self) -> None:
        run, read, which = self._quiet_host()
        with run, read, which:
            code, stdout, stderr = run_cli([*self.homes(), "mobile", "status"], output_json=False)
        self.assertEqual(code, 0, stderr)
        lines = stdout.splitlines()
        self.assertLessEqual(len(lines), 10)
        self.assertTrue(lines[1].startswith("CPU: "))
        self.assertTrue(any(line.startswith("OMH: [omh] v") for line in lines))
        self.assertIn("Session omh-mobile: tmux not available", stdout)
        with self.assertRaises(json.JSONDecodeError):
            json.loads(stdout)

    def test_print_command_without_tmux_is_the_tui_alone(self) -> None:
        with mock.patch("shutil.which", return_value=None):
            code, stdout, stderr = run_cli([*self.homes(), "mobile", "session", "--print-command"], output_json=False)
        self.assertEqual(code, 0, stderr)
        self.assertEqual(stderr, "")
        self.assertEqual(
            json.loads(stdout),
            [sys.executable, "-P", "-m", "omh.cli", "--omh-home", self.omh_home, "--hermes-home", self.hermes_home],
        )

    def test_session_argv_with_tmux(self) -> None:
        args = argparse.Namespace(omh_home=None, hermes_home=None, scope="project")
        argv, in_tmux = mobile_command.mobile_session_argv(args, platform="linux", which=_tmux)
        self.assertTrue(in_tmux)
        self.assertEqual(
            argv,
            ["/usr/bin/tmux", "new-session", "-A", "-s", "omh-mobile",
             sys.executable, "-P", "-m", "omh.cli", "--scope", "project",
             ";", "set-option", "-t", "omh-mobile", "status", "off"],
        )

    def test_print_command_with_tmux_hides_the_status_line_of_this_session_only(self) -> None:
        # The tmux this computer would use (tmux_path is None on Windows, so stand it in there too).
        with mock.patch.object(mobile_command, "tmux_path", return_value="/usr/bin/tmux"):
            code, stdout, stderr = run_cli([*self.homes(), "mobile", "session", "--print-command"], output_json=False)
        self.assertEqual(code, 0, stderr)
        argv = json.loads(stdout)
        self.assertEqual(argv[:5], ["/usr/bin/tmux", "new-session", "-A", "-s", "omh-mobile"])
        # The second tmux command targets the mobile session by name: never `-g`, never the server's other sessions.
        self.assertEqual(argv[argv.index(";"):], [";", "set-option", "-t", "omh-mobile", "status", "off"])
        self.assertNotIn("-g", argv)
        self.assertEqual(argv.count(";"), 1)

    def test_hermes_session_argv_with_tmux_passes_the_home_into_the_new_session(self) -> None:
        which = {"tmux": "/usr/bin/tmux", "hermes": "/opt/hermes/bin/hermes"}.get
        args = argparse.Namespace(omh_home=None, hermes_home="/h/profiles/en", scope=None)
        argv, in_tmux, home = mobile_command.hermes_session_argv(args, platform="linux", which=which, environ={})
        self.assertTrue(in_tmux)
        self.assertEqual(home, "/h/profiles/en")
        self.assertEqual(
            argv,
            ["/usr/bin/tmux", "new-session", "-A", "-s", "hermes-mobile", "-e", "HERMES_HOME=/h/profiles/en",
             "/opt/hermes/bin/hermes", "--tui",
             ";", "set-option", "-t", "hermes-mobile", "status", "off"],
        )
        # without --hermes-home, the HERMES_HOME of the command's environment; with neither, no -e at all
        args.hermes_home = None
        argv, _, home = mobile_command.hermes_session_argv(
            args, platform="linux", which=which, environ={"HERMES_HOME": "/h/env"})
        self.assertEqual((home, argv[5:7]), ("/h/env", ["-e", "HERMES_HOME=/h/env"]))
        argv, _, home = mobile_command.hermes_session_argv(args, platform="linux", which=which, environ={})
        self.assertIsNone(home)
        self.assertNotIn("-e", argv)
        self.assertEqual(argv[5:7], ["/opt/hermes/bin/hermes", "--tui"])

    def test_hermes_session_argv_without_tmux_or_hermes(self) -> None:
        args = argparse.Namespace(omh_home=None, hermes_home=None, scope=None)
        hermes_only = {"hermes": "/opt/hermes/bin/hermes"}.get
        self.assertEqual(
            mobile_command.hermes_session_argv(args, platform="linux", which=hermes_only, environ={}),
            (["/opt/hermes/bin/hermes", "--tui"], False, None),
        )
        self.assertIsNone(mobile_command.hermes_session_argv(args, platform="linux", which=_tmux, environ={}))

    def test_hermes_session_without_hermes_says_so_and_exits_127(self) -> None:
        with mock.patch("shutil.which", side_effect=_tmux), \
                mock.patch.object(mobile_command.subprocess, "Popen") as popen:
            code, stdout, stderr = run_cli([*self.homes(), "mobile", "session", "--hermes"], output_json=False)
        self.assertEqual(code, 127)
        self.assertEqual(stdout, "")
        self.assertEqual(stderr.strip().splitlines(), [mobile_command.NO_HERMES_NOTE])
        popen.assert_not_called()

    def test_hermes_session_print_command_and_run(self) -> None:
        # the tmux this computer would use (tmux_path is None on Windows, so stand it in there too)
        with mock.patch.object(mobile_command, "tmux_path", return_value="/usr/bin/tmux"), \
                mock.patch("shutil.which", side_effect={"hermes": "/opt/hermes/bin/hermes"}.get):
            code, stdout, stderr = run_cli(
                [*self.homes(), "mobile", "session", "--hermes", "--print-command"], output_json=False)
        self.assertEqual(code, 0, stderr)
        argv = json.loads(stdout)
        self.assertEqual(argv[:7], ["/usr/bin/tmux", "new-session", "-A", "-s", "hermes-mobile", "-e",
                                    f"HERMES_HOME={self.hermes_home}"])
        self.assertEqual(argv[argv.index(";"):], [";", "set-option", "-t", "hermes-mobile", "status", "off"])
        # without tmux: Hermes alone, the home in its environment, after the one-line note
        child = mock.Mock()
        child.wait.return_value = 4
        with mock.patch("shutil.which", side_effect={"hermes": "/opt/hermes/bin/hermes"}.get), \
                mock.patch.object(mobile_command.subprocess, "Popen", return_value=child) as popen:
            code, _stdout, stderr = run_cli([*self.homes(), "mobile", "session", "--hermes"], output_json=False)
        self.assertEqual(code, 4)
        self.assertEqual(stderr.strip().splitlines(), [mobile_command.NO_TMUX_NOTE])
        self.assertEqual(popen.call_args.args[0], ["/opt/hermes/bin/hermes", "--tui"])
        self.assertEqual(popen.call_args.kwargs["env"]["HERMES_HOME"], self.hermes_home)

    def test_session_argv_on_windows_skips_tmux(self) -> None:
        args = argparse.Namespace(omh_home=None, hermes_home=None, scope=None)
        argv, in_tmux = mobile_command.mobile_session_argv(args, platform="win32", which=_tmux)
        self.assertFalse(in_tmux)
        self.assertEqual(argv, [sys.executable, "-P", "-m", "omh.cli"])

    def test_session_without_tmux_warns_once_and_runs_the_tui(self) -> None:
        child = mock.Mock()
        child.wait.return_value = 0
        with mock.patch("shutil.which", return_value=None), \
                mock.patch.object(mobile_command.subprocess, "Popen", return_value=child) as popen:
            code, stdout, stderr = run_cli([*self.homes(), "mobile", "session"], output_json=False)
        self.assertEqual(code, 0)
        self.assertEqual(stderr.strip().splitlines(), [mobile_command.NO_TMUX_NOTE])
        popen.assert_called_once_with(
            [sys.executable, "-P", "-m", "omh.cli", "--omh-home", self.omh_home, "--hermes-home", self.hermes_home]
        )

    def test_session_with_tmux_runs_tmux_and_returns_its_code(self) -> None:
        child = mock.Mock()
        child.wait.side_effect = [KeyboardInterrupt(), 3]
        args = argparse.Namespace(omh_home=None, hermes_home=None, scope=None, print_command=False)
        with mock.patch.object(mobile_command.sys, "platform", "linux"), \
                mock.patch("shutil.which", side_effect=_tmux), \
                mock.patch.object(mobile_command.subprocess, "Popen", return_value=child) as popen, \
                mock.patch("sys.stderr") as stderr:
            code = mobile_command.cmd_mobile_session(args)
        self.assertEqual(code, 3)
        self.assertEqual(popen.call_args.args[0][:5], ["/usr/bin/tmux", "new-session", "-A", "-s", "omh-mobile"])
        stderr.write.assert_not_called()

    def test_session_that_cannot_start_reports_and_fails(self) -> None:
        with mock.patch("shutil.which", return_value=None), \
                mock.patch.object(mobile_command.subprocess, "Popen", side_effect=OSError("no such file")):
            code, _stdout, stderr = run_cli([*self.homes(), "mobile", "session"], output_json=False)
        self.assertEqual(code, 1)
        self.assertIn("could not start", stderr)


class FastDispatchRegistrationTests(unittest.TestCase):
    def test_mobile_has_its_own_registrar(self) -> None:
        self.assertEqual(SUBCOMMAND_REGISTRARS["mobile"], ("mobile", "_add_mobile_commands"))
        self.assertIs(registrar_for(["mobile", "status"]), mobile_command._add_mobile_commands)


if __name__ == "__main__":
    unittest.main()
