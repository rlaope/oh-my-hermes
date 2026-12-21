"""Large owner stores prepare a pack for the first reader while keeping session hooks live."""

from __future__ import annotations

from contextlib import chdir
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from _local_package import load_local_package

load_local_package()
from omh.plugin_bundle.omh import _memory_capture_origin as origin, _memory_capture_scan as scan, memory_provider, memory_records
from omh.plugin_bundle.omh.memory_blocks import approve_memory_block, build_memory_block, write_memory_block
from omh.plugin_bundle.omh.memory_dreaming import read_latest_consolidation
from omh.plugin_bundle.omh.memory_session_lens import read_session_lens
from omh.workflows.memory_multisession_bench import _bench_record, _seed_store
from project_identity_fixture import PROJECT_IDENTITY, seed_project_identity
from test_memory_prefetch_canonical import SESSION, approve, provider, rendered_ids
from test_memory_provider import _write_expiry_record


class InitialRenderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        seed_project_identity(self.root)
        self.home = self.root / ".omh"
        self.hermes = self.root / ".hermes"
        self.hermes.mkdir()
        self.enterContext(patch.dict(os.environ, {"OMH_HOME": str(self.home), "HERMES_HOME": str(self.hermes)}))
        self.enterContext(chdir(self.root))
        self.enterContext(patch.object(memory_provider, "_DEFER_INITIAL_RENDER_RECORDS", 1))
        self.snapshot = self.enterContext(patch.object(
            memory_provider, "read_record_store_snapshot", wraps=memory_provider.read_record_store_snapshot,
        ))

    def test_empty_prefetch_prepares_once_and_sees_block_written_after_initialize(self) -> None:
        approve(self.root, "Use the production checklist before shipping.")
        live = provider(self.root)
        self.assertIn("omh_remember", live.system_prompt_block())
        self.assertIsNotNone(read_session_lens(self.home, SESSION))
        self.assertIsNone(live.latest_prefetch_receipt())
        self.assertIsNone(live.recall_status())
        self.snapshot.assert_not_called()
        write_memory_block(self.home, approve_memory_block(build_memory_block("facts", "Shipping requires signoff.")))
        pack = live.prefetch("")
        self.assertIn("Shipping requires signoff.", pack)
        self.assertEqual(live.prefetch(""), pack)
        self.snapshot.assert_called_once()
        receipt = live.latest_prefetch_receipt()
        self.assertEqual(receipt["state"], "returned_to_host")
        self.assertFalse(receipt["lens"]["query_supplied"])
        self.assertEqual(live.recall_status().count, 1)

    def test_save_before_first_turn_uses_live_lens_and_appears_in_first_pack(self) -> None:
        _write_expiry_record(self.home, "seed", None)
        live = provider(self.root)
        saved = json.loads(live.handle_tool_call("omh_remember", {"summary": "Releases ship from the staging branch."}))
        self.assertEqual(saved["status"], "remembered", saved)
        self.snapshot.assert_not_called()
        live.on_turn_start(1, "staging branch")
        self.assertIsNone(live.latest_prefetch_receipt())
        self.assertEqual(rendered_ids(live.prefetch("staging branch")), [saved["record_id"]])
        self.snapshot.assert_called_once()

    def test_queued_first_pack_survives_until_served(self) -> None:
        record = approve(self.root, "Deploys use the canary cluster.")
        live = provider(self.root)
        live.queue_prefetch("canary cluster")
        self.assertIsNone(live.latest_prefetch_receipt())
        self.assertEqual(rendered_ids(live.prefetch("canary cluster")), [record["record_id"]])
        self.snapshot.assert_called_once()

    def test_large_project_with_empty_personal_store_also_defers(self) -> None:
        repo = self.root / "repo"
        (repo / ".git").mkdir(parents=True)
        record = approve(self.root, "Deploys use the canary cluster.", home="repo/.omh")
        with patch.object(memory_provider.RecordReadWindow, "prime_capture", autospec=True) as prime:
            live = provider(self.root, cwd=repo)
            prime.assert_not_called()
        self.snapshot.assert_not_called()
        self.assertEqual(rendered_ids(live.prefetch("canary cluster")), [record["record_id"]])
        self.snapshot.assert_called_once()

    def test_failed_refresh_never_serves_the_last_pack_under_a_different_query(self) -> None:
        approve(self.root, "Deploys use the canary cluster.")
        current = approve(self.root, "Design uses rounded corners.")
        live = provider(self.root)
        self.assertIn("canary cluster", live.prefetch("canary cluster"))
        with patch.object(live, "render_pack", side_effect=RuntimeError("unavailable")):
            with self.assertRaises(RuntimeError):
                live.prefetch("rounded corners")
        self.assertEqual(rendered_ids(live.prefetch("rounded corners")), [current["record_id"]])

    def test_rotation_before_first_read_uses_only_current_thread_and_current_records(self) -> None:
        old = approve(self.root, "Old thread checklist", scope_kind="thread", scope_ref=SESSION)
        current = approve(self.root, "New thread checklist", scope_kind="thread", scope_ref="session-b")
        removed = approve(self.root, "Deleted global checklist", scope_kind="user-global", scope_ref="default")
        live = provider(self.root)
        live.on_session_switch("session-b", reset=True)
        (self.home / "memory" / "records" / f"{removed['record_id']}.json").unlink()
        pack = live.prefetch("checklist")
        self.assertEqual(rendered_ids(pack), [current["record_id"]])
        receipt = live.latest_prefetch_receipt()
        self.assertEqual(receipt["session_id"], "session-b")
        self.assertNotIn(old["record_id"], json.dumps(receipt))
        self.snapshot.assert_called_once()

    def test_failed_first_turn_does_not_retry_a_suppressed_render_on_prefetch(self) -> None:
        approve(self.root, "Deploys use the canary cluster.")
        live = provider(self.root)
        with patch.object(live, "render_pack", side_effect=RuntimeError("unavailable")):
            with self.assertRaises(RuntimeError):
                live.on_turn_start(1, "canary cluster")
        self.assertEqual(live.prefetch("canary cluster"), "")
        self.assertIsNone(live.latest_prefetch_receipt())
        self.snapshot.assert_not_called()

    def test_session_switch_discards_a_queued_pack_bound_to_the_old_thread(self) -> None:
        old = approve(self.root, "Old thread checklist", scope_kind="thread", scope_ref=SESSION)
        current = approve(self.root, "New thread checklist", scope_kind="thread", scope_ref="session-b")
        for explicit in (True, False):
            with self.subTest(explicit=explicit):
                live = provider(self.root)
                live.queue_prefetch("checklist")
                if explicit:
                    live.on_session_switch("session-b", reset=True)
                pack = live.prefetch("checklist", session_id="session-b")
                self.assertEqual(rendered_ids(pack), [current["record_id"]])
                receipt = live.latest_prefetch_receipt()
                self.assertEqual(receipt["session_id"], "session-b")
                self.assertNotIn(old["record_id"], json.dumps(receipt))

    def test_expiry_alone_still_raises_a_brief_before_any_turn(self) -> None:
        _write_expiry_record(self.home, "expired", "2001-01-01T00:00:00Z")
        live = provider(self.root)
        brief = read_latest_consolidation(self.home, self.hermes)
        self.assertTrue(brief["due"])
        self.assertEqual(brief["record_expiry"], {"expired": 1, "expiring_soon": 0})
        self.assertIsNone(live.latest_prefetch_receipt())
        self.snapshot.assert_not_called()

    def test_only_owner_auto_recall_primes_the_personal_capture_window(self) -> None:
        approve(self.root, "Deploys use the canary cluster.")
        with patch.object(memory_provider.RecordReadWindow, "prime_capture", autospec=True) as prime:
            live = provider(self.root)
            prime.assert_called_once_with(live._read_window, self.home / "memory", live._expiry_window)
            prime.reset_mock()
            provider(self.root, session_id="shared-session", shared_surface=True)
            for mode in ("off", "on_demand"):
                (self.hermes / "config.yaml").write_text(
                    f"plugins:\n  entries:\n    omh:\n      settings:\n        recall_mode: {mode}\n", encoding="utf-8",
                )
                provider(self.root, session_id=f"session-{mode}")
            prime.assert_not_called()

    def test_restarted_owner_can_detect_a_duplicate_before_first_query(self) -> None:
        self.enterContext(patch.object(origin, "_MIN_FILES", 1))
        memos = (scan._records, scan._reviews)
        for memo in memos:
            self.enterContext(patch.object(memo, "entries", {}))
        _seed_store(self.home, [
            _bench_record(
                f"record_{i}", f"Warehouse {i} stores crates at aisle {i}.",
                approved_at="2031-06-09T09:00:00Z", scope_kind="project", scope_ref=PROJECT_IDENTITY,
            )
            for i in range(8)
        ])
        provider(self.root)
        # Some filesystems have only coarse timestamps and must fall back.
        reusable = all(memo.entries for memo in memos) and (self.home / "memory" / ".capture-cache.key").exists()
        for memo in memos:
            memo.entries = {}
        with patch.object(memory_records, "_reviewed_records", wraps=memory_records._reviewed_records) as read:
            live = provider(self.root, session_id="returning")
            if reusable:
                read.assert_not_called()
                self.assertTrue(all(memo.entries for memo in memos))
        saved = json.loads(live.handle_tool_call("omh_remember", {"summary": "Warehouse 4 stores crates at aisle 4."}))
        self.assertEqual((saved["status"], saved["record_id"]), ("already_remembered", "record_4"))
        self.snapshot.assert_not_called()

    def test_shutdown_before_first_read_withdraws_the_lens_and_cancels_preparation(self) -> None:
        approve(self.root, "Deploys use the canary cluster.")
        live = provider(self.root)
        live.shutdown()
        self.assertIsNone(read_session_lens(self.home, SESSION))
        # Shutdown may read a fresh snapshot for its scoped graph refresh.
        self.snapshot.reset_mock()
        self.assertEqual(live.prefetch(""), "")
        self.assertIsNone(live.latest_prefetch_receipt())
        self.snapshot.assert_not_called()

    def test_small_and_shared_stores_keep_the_eager_path(self) -> None:
        provider(self.root)
        self.snapshot.assert_called_once()
        approve(self.root, "Deploys use the canary cluster.")
        self.snapshot.reset_mock()
        provider(self.root, session_id="shared-session", shared_surface=True)
        self.snapshot.assert_called_once()
