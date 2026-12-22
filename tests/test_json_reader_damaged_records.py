"""Table test: one representative JSON reader per source folder survives a damaged record.

Two inputs every guarded reader must survive (see `test_json_reader_guard_policy.py`):

* a record nested 200000 levels deep: `json.loads` raises `RecursionError` on every
  supported Python (depth ~1000 on 3.11, ~20000 on 3.12/3.13, ~100000 on 3.14);
* a 5000-digit number: a plain `ValueError` (the int-string conversion limit),
  not a `json.JSONDecodeError`.

Each row calls a public or module-level reader with one of them and checks the
reader's own "unreadable" answer (a value, a closed error type, or a status).
A reader whose input is capped below 200000 bytes gets its deepest input within
the cap; `sys.setrecursionlimit` is not touched, so the parser fails as it would
in production on this interpreter. Rows that can only fail on 3.11 inside a cap
patch nothing: they assert the answer for the inputs this Python really rejects.
"""

from __future__ import annotations

from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

from _local_package import load_local_package

load_local_package()

from omh.coding.fanout_journal import JOURNAL_CORRUPT, FanoutJournalError, read_fanout_run_journal  # noqa: E402
from omh.coding.model_discovery import discover_local_models  # noqa: E402
from omh.coding.model_inventory import local_model_inventory  # noqa: E402
from omh.coding.model_recommendations import load_recommendation_overrides  # noqa: E402
from omh.commands.pr_delivery import _previous  # noqa: E402
from omh.install.curator_ledger import _row_writes  # noqa: E402
from omh.maintenance.skill_source_closure import parse_ledger  # noqa: E402
from omh.plugin_bundle.omh.provider_detection import auth_store_provider_ids  # noqa: E402
from omh.profiles.pack import SetupProfilePackError, read_setup_profile_pack  # noqa: E402
from omh.quality.memory_evidence import _json_value  # noqa: E402
from omh.quality.session_file_activity import _leading_json_object  # noqa: E402
from omh.routing.trigger_language_packs import load_user_trigger_language_packs  # noqa: E402
from omh.skin_pack import _read_manifest_records  # noqa: E402
from omh.surfaces.mobile_pair import parse_tailscale_status  # noqa: E402
from omh.system.buzz_delivery import parse_buzz_delivery_receipt  # noqa: E402
from omh.tui.gateway import ProtocolError, _parse_frame  # noqa: E402
from omh.workflows.plugin_risk_audit import _source_manifest_status  # noqa: E402

DEEP = "[" * 200_000 + "]" * 200_000
DEEP_OBJECT = '{"a":' * 200_000 + "1" + "}" * 200_000
HUGE = "1" * 5000
DAMAGED = {"deep": DEEP, "huge": HUGE}

_SCRIPTS = Path(__file__).resolve().parents[1] / "src" / "skills" / "heretic_toolkit" / "scripts"


def _marker_rate_load_jsonl():
    sys.path.insert(0, str(_SCRIPTS))
    try:
        import marker_rate  # type: ignore[import-not-found]
    finally:
        sys.path.remove(str(_SCRIPTS))
    return marker_rate.load_jsonl


class DamagedRecordReaderTests(unittest.TestCase):
    """Each row: folder, reader, input -> the reader's own unreadable answer, never a traceback."""

    def _write(self, tmp: str, name: str, text: str) -> Path:
        path = Path(tmp) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def test_value_returning_readers_answer_unreadable(self) -> None:
        rows = [
            ("coding/model_inventory (tuple-constant handler)", lambda text: _inventory_status(text), "unreadable"),
            ("commands/pr_delivery._previous", lambda text: _with_file(text, _previous), None),
            ("install/curator_ledger._row_writes", lambda text: _row_writes(text, "ledger"), None),
            ("install/skill_registration.manifest_owned_skill_entries (arrived with main)",
             lambda text: _manifest_owned(text), []),
            ("maintenance/skill_source_closure.parse_ledger",
             lambda text: parse_ledger(text)[1][0]["failure_class"], "ledger_unreadable"),
            ("omh/skin_pack._read_manifest_records", lambda text: _with_file(text, _read_manifest_records), {}),
            ("plugin_bundle/provider_detection.auth_store_provider_ids",
             lambda text: auth_store_provider_ids(text), []),
            ("quality/memory_evidence._json_value", _json_value, None),
            ("routing/trigger_language_packs.load_user_trigger_language_packs",
             lambda text: _trigger_pack_status(text), "invalid: unreadable JSON"),
            ("surfaces/mobile_pair.parse_tailscale_status", parse_tailscale_status, None),
            ("system/buzz_delivery.parse_buzz_delivery_receipt",
             lambda text: parse_buzz_delivery_receipt(text)["reason_code"], "receipt_not_json_object"),
            ("tui/gateway._parse_frame", lambda text: type(_parse_frame(text)), ProtocolError),
            ("workflows/plugin_risk_audit._source_manifest_status",
             lambda text: _source_manifest_status("plugin.json", True, text), "invalid_json"),
        ]
        for name, read, expected in rows:
            for kind, text in DAMAGED.items():
                with self.subTest(reader=name, input=kind):
                    self.assertEqual(read(text), expected)

    def test_raw_decode_reader_survives_damaged_objects(self) -> None:
        # quality/session_file_activity: `JSONDecoder().raw_decode` raises like `json.loads`
        # (the shape fix 44ce44799 also had); this reader only looks at results that start with `{`.
        for kind, text in {"deep": DEEP_OBJECT, "huge": '{"a": ' + HUGE + "}"}.items():
            with self.subTest(input=kind):
                self.assertIsNone(_leading_json_object(text))

    def test_session_discovery_skips_a_damaged_record_and_keeps_scanning(self) -> None:
        # coding/model_discovery: records are capped at 64 KiB, so the deepest record that fits is
        # ~32000 levels (fails on 3.11-3.13); the 5000-digit number fails on every Python.
        deep_in_cap = "[" * 32_000 + "]" * 32_000
        for kind, record in {"deep": deep_in_cap, "huge": HUGE}.items():
            with self.subTest(input=kind), TemporaryDirectory() as tmp:
                sessions = Path(tmp) / ".codex" / "sessions"
                sessions.mkdir(parents=True)
                (sessions / "rollout.jsonl").write_text(record + "\n", encoding="utf-8")
                source = discover_local_models(Path(tmp))["sources"]["codex"]
                if kind == "huge" or sys.version_info < (3, 14):
                    self.assertEqual(source["rejected"], 1)

    def test_refusing_readers_raise_their_own_closed_error(self) -> None:
        with TemporaryDirectory() as tmp:
            for kind, text in DAMAGED.items():
                with self.subTest(reader="coding/fanout_journal.read_fanout_run_journal", input=kind):
                    path = self._write(tmp, f"journal-{kind}.json", text)
                    with self.assertRaises(FanoutJournalError) as caught:
                        read_fanout_run_journal(path)
                    self.assertEqual(caught.exception.reason_code, JOURNAL_CORRUPT)
                with self.subTest(reader="coding/model_recommendations.load_recommendation_overrides", input=kind):
                    path = self._write(tmp, f"recommendations-{kind}.json", text)
                    with self.assertRaisesRegex(ValueError, "not readable JSON"):
                        load_recommendation_overrides(path)
                with self.subTest(reader="profiles/pack.read_setup_profile_pack", input=kind):
                    path = self._write(tmp, f"pack-{kind}.json", text)
                    with self.assertRaises(SetupProfilePackError):
                        read_setup_profile_pack(path)
                with self.subTest(reader="skills/heretic marker_rate.load_jsonl", input=kind):
                    path = self._write(tmp, f"rows-{kind}.jsonl", text + "\n")
                    with self.assertRaisesRegex(ValueError, "not valid JSON"):
                        _marker_rate_load_jsonl()(str(path))


def _with_file(text: str, read):
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "record.json"
        path.write_text(text, encoding="utf-8")
        return read(path)


def _inventory_status(text: str) -> str:
    from omh.coding.pi_family_interop import OPENCODE_RUNTIME_CONFIG_FILE

    with TemporaryDirectory() as tmp:
        config_dir = Path(tmp) / ".config" / "opencode"
        config_dir.mkdir(parents=True)
        (config_dir / OPENCODE_RUNTIME_CONFIG_FILE).write_text(text, encoding="utf-8")
        return local_model_inventory(Path(tmp))["sources"]["runtime_agent_config"]["status"]


def _manifest_owned(text: str) -> list[str]:
    from omh.install.skill_registration import manifest_owned_skill_entries

    with TemporaryDirectory() as tmp:
        skills = Path(tmp).resolve() / "store" / "skills"
        skills.mkdir(parents=True)
        (skills.parent / "manifest.json").write_text(text, encoding="utf-8")
        config = f"skills:\n  external_dirs:\n    - {skills.as_posix()}\n"
        return manifest_owned_skill_entries(config, hermes_home=Path(tmp) / ".hermes")


def _trigger_pack_status(text: str) -> str:
    from omh.routing.trigger_language_packs import user_trigger_pack_dir

    with TemporaryDirectory() as tmp:
        directory = user_trigger_pack_dir(tmp)
        directory.mkdir(parents=True)
        (directory / "xx.json").write_text(text, encoding="utf-8")
        _packs, statuses = load_user_trigger_language_packs(tmp, frozenset())
        return dict(statuses)["xx"]


class SpecificRefusalsSurviveTheWideCatchTests(unittest.TestCase):
    """A reader that widened its JSON handler to ValueError must not rename its own ValueError-subclass refusals.

    The browser promotion readers raise symlink and size refusals from inside the `try`; both refusal
    classes subclass ValueError, so a bare `except ValueError` turned them into "malformed".
    """

    def _cases(self, tmp: Path):
        from omh.workflows import browser_skill_promotion as promotion
        from omh.workflows import browser_skill_promotion_approval as approval

        target = tmp / "real.json"
        target.write_text("{}", encoding="utf-8")
        link = tmp / "link.json"
        link.symlink_to(target)
        big = tmp / "big.json"
        big.write_bytes(b" " * 262145)
        return (
            (promotion._read_json, promotion.BrowserSkillPromotionError, link, "promotion path is a symlink"),
            (promotion._read_json, promotion.BrowserSkillPromotionError, big,
             "promotion input is not a bounded regular file"),
            (approval._read_json, approval.BrowserSkillPromotionApprovalError, link,
             "promotion receipt symlink escape refused"),
            (approval._read_json, approval.BrowserSkillPromotionApprovalError, big,
             "promotion input is not a bounded regular file"),
        )

    def test_symlink_and_size_refusals_keep_their_own_message(self) -> None:
        with TemporaryDirectory() as tmp:
            for read, error, path, message in self._cases(Path(tmp)):
                with self.subTest(reader=read.__module__, input=path.name):
                    with self.assertRaises(error) as caught:
                        read(path)
                    self.assertEqual(str(caught.exception), message)

    def test_damaged_json_still_reads_as_malformed(self) -> None:
        from omh.workflows import browser_skill_promotion as promotion
        from omh.workflows import browser_skill_promotion_approval as approval

        with TemporaryDirectory() as tmp:
            for kind, text in {"huge": HUGE, "deep": "[" * 100_000 + "]" * 100_000}.items():
                path = Path(tmp) / f"{kind}.json"
                path.write_text(text, encoding="utf-8")
                for read, error in ((promotion._read_json, promotion.BrowserSkillPromotionError),
                                    (approval._read_json, approval.BrowserSkillPromotionApprovalError)):
                    with self.subTest(reader=read.__module__, input=kind):
                        with self.assertRaisesRegex(error, "malformed"):
                            read(path)


class ConvertingReadersCoverPlainValueErrorTests(unittest.TestCase):
    """A reader that converts RecursionError into its own ValueError subclass must convert a plain ValueError too."""

    def test_mcp_tool_name_snapshot_refuses_a_huge_number_with_its_own_error(self) -> None:
        from omh.workflows.mcp_tool_name_compatibility import (
            McpToolNameCompatibilityError,
            audit_mcp_tool_name_compatibility,
        )

        with TemporaryDirectory() as tmp:
            for kind, text in DAMAGED.items():
                path = Path(tmp) / f"{kind}.json"
                path.write_text(text, encoding="utf-8")
                with self.subTest(input=kind):
                    with self.assertRaises(McpToolNameCompatibilityError):
                        audit_mcp_tool_name_compatibility((path,))


class HelperWrappedReadersTests(unittest.TestCase):
    """Readers whose json.loads sits in a helper, so the check cannot see the caller's handler (a known limit).

    Found by the second review; plus `cmd_runtime_todo_set`, which it judged a real bug on the kept list.
    """

    def test_route_provenance_reads_a_damaged_file_as_no_provenance(self) -> None:
        from omh.plugin_bundle.omh.hermes_delegation import (
            delegation_route_provenance_path,
            load_delegation_route_provenance,
        )

        with TemporaryDirectory() as tmp:
            path = delegation_route_provenance_path(tmp)
            path.parent.mkdir(parents=True)
            for kind, text in DAMAGED.items():
                path.write_text(text, encoding="utf-8")
                with self.subTest(input=kind):
                    self.assertEqual(load_delegation_route_provenance(tmp), [])

    def test_mcp_host_config_reads_a_damaged_file_as_absent(self) -> None:
        from omh.mcp.host_config import mcp_host_config_entry_present

        with TemporaryDirectory() as tmp:
            for host in ("opencode", "claude-code"):
                for kind, text in DAMAGED.items():
                    path = Path(tmp) / f"{host}-{kind}.json"
                    path.write_text(text, encoding="utf-8")
                    with self.subTest(host=host, input=kind):
                        self.assertIs(mcp_host_config_entry_present(host, path), False)

    def test_workflow_artifact_command_refuses_damaged_input_as_omh_error(self) -> None:
        from types import SimpleNamespace

        from omh.installer import OmhError
        from omh.commands.workflow_artifacts import cmd_runtime_workflow_artifact

        with TemporaryDirectory() as tmp:
            for kind, text in DAMAGED.items():
                path = Path(tmp) / f"{kind}.json"
                path.write_text(text, encoding="utf-8")
                args = SimpleNamespace(input=str(path), workflow="lifecycle-growth", operation="validate",
                                       omh_home=str(Path(tmp) / ".omh"), hermes_home=str(Path(tmp) / ".hermes"))
                with self.subTest(input=kind):
                    with self.assertRaises(OmhError):
                        cmd_runtime_workflow_artifact(args)

    def test_todo_set_answers_invalid_todo_for_damaged_items_json(self) -> None:
        from _cli_harness import run_cli

        with TemporaryDirectory() as tmp:
            omh_home = str(Path(tmp) / ".omh")
            for kind, text in DAMAGED.items():
                with self.subTest(input=kind):
                    status, stdout, _ = run_cli(["--omh-home", omh_home, "runtime", "todo", "set", "--items-json", text])
                    self.assertEqual(status, 1)
                    self.assertIn("\"invalid_todo\"", stdout)


if __name__ == "__main__":
    unittest.main()
