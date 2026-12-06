"""Tests for PR 4: Verbatim Drawer (Closet/Drawer split), Wing/Room spatial hierarchy,
and OMH Memory <-> Obsidian/Markdown Wiki Export Bridge.
"""

from __future__ import annotations

from contextlib import chdir
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import stat
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from _cli_harness import run_cli
from _credential_fixtures import AWS_ACCESS_KEY_ID, AWS_TEMPORARY_ACCESS_KEY_ID
from _local_package import load_local_package
from _platform_support import requires_posix_permissions, requires_symlinks

load_local_package()
from omh.paths import resolve_paths  # noqa: E402
from omh.plugin_bundle.omh.memory_admission import (  # noqa: E402
    capture_project_memory_candidate,
)
from omh.plugin_bundle.omh.memory_drawer import (  # noqa: E402
    DRAWER_MAX_CHARS,
    MEMORY_DRAWER_SCHEMA_VERSION,
    DrawerCredentialError,
    delete_drawer,
    drawer_path,
    memory_drawers_dir,
    read_drawer,
    write_drawer,
)
from omh.plugin_bundle.omh.memory_principals import build_principal_context  # noqa: E402
from omh.plugin_bundle.omh.memory_recall_support import (  # noqa: E402
    build_spatial_map,
    normalize_memory_room,
    normalize_memory_wing,
)
from omh.plugin_bundle.omh.memory_store_io import (  # noqa: E402
    memory_record_path,
    validate_project_memory_record,
)
from omh.plugin_bundle.omh.tools.memory_tool import omh_memory_handler  # noqa: E402
from omh.profiles.setup import write_setup_profile  # noqa: E402
from omh.workflows.memory import build_project_memory_status  # noqa: E402
from omh.workflows.memory_wiki_export import (  # noqa: E402
    MEMORY_WIKI_EXPORT_SCHEMA_VERSION,
    export_memory_wiki,
)
from project_identity_fixture import seed_project_identity  # noqa: E402
from test_memory_prefetch_canonical import SESSION, provider  # noqa: E402


class MemoryDrawerStorageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.omh_home = self.root / ".omh"
        self.memory_root = self.omh_home / "memory"

    def test_write_read_delete_round_trip_accepts_omh_home_and_memory_root(self) -> None:
        verbatim = "Exact meeting note: retry webhook deliveries with exponential backoff up to 5 attempts."
        written = write_drawer(
            self.omh_home,
            "mem_abc123",
            verbatim,
            source_label="design-doc",
            source_ref="hermes-session:sess-1",
            created_at="2026-12-06T05:00:00Z",
        )
        self.assertEqual(written["schema_version"], MEMORY_DRAWER_SCHEMA_VERSION)
        self.assertEqual(written["record_id"], "mem_abc123")
        self.assertEqual(written["text"], verbatim)
        self.assertEqual(written["char_count"], len(verbatim))
        self.assertEqual(written["content_sha256"], hashlib.sha256(verbatim.encode("utf-8")).hexdigest())
        self.assertEqual(written["source_label"], "design-doc")
        self.assertEqual(written["source_ref"], "hermes-session:sess-1")

        # Readable via either omh_home or memory_root.
        from_home = read_drawer(self.omh_home, "mem_abc123")
        from_mem = read_drawer(self.memory_root, "mem_abc123")
        self.assertEqual(from_home, written)
        self.assertEqual(from_mem, written)

        self.assertTrue(delete_drawer(self.memory_root, "mem_abc123"))
        self.assertIsNone(read_drawer(self.memory_root, "mem_abc123"))
        self.assertFalse(delete_drawer(self.memory_root, "mem_abc123"))

    @requires_posix_permissions
    def test_drawer_file_and_dir_use_private_permissions(self) -> None:
        write_drawer(self.omh_home, "mem_perm01", "Bounded verbatim evidence text.")
        path = drawer_path(self.omh_home, "mem_perm01")
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(memory_drawers_dir(self.omh_home)).st_mode), 0o700)

    def test_credential_material_rejected_without_echoing_secret(self) -> None:
        gh_sample = "ghp_" + "A1B2C3D4" * 4
        sk_sample = "sk-proj-" + "AbCd1234" * 4
        secrets = (
            f"Export AWS key {AWS_ACCESS_KEY_ID} before deploy",
            f"Temp STS key {AWS_TEMPORARY_ACCESS_KEY_ID}",
            f"Use GitHub token {gh_sample}",
            f"OpenAI key is {sk_sample}",
            "password=super-secret-value",
        )
        for index, secret in enumerate(secrets):
            record_id = f"mem_sec{index}"
            with self.subTest(index=index):
                with self.assertRaises(DrawerCredentialError) as raised:
                    write_drawer(self.omh_home, record_id, secret)
                self.assertNotIn(AWS_ACCESS_KEY_ID, str(raised.exception))
                self.assertNotIn(AWS_TEMPORARY_ACCESS_KEY_ID, str(raised.exception))
                self.assertNotIn(gh_sample, str(raised.exception))
                self.assertNotIn(sk_sample, str(raised.exception))
                self.assertNotIn("super-secret-value", str(raised.exception))
                self.assertFalse(drawer_path(self.omh_home, record_id).exists())

        # Metadata fields also reject credential-like material without echo.
        with self.assertRaises(DrawerCredentialError) as raised:
            write_drawer(self.omh_home, "mem_sec_meta", "Clean verbatim excerpt.", source_label=AWS_ACCESS_KEY_ID)
        self.assertNotIn(AWS_ACCESS_KEY_ID, str(raised.exception))

    def test_size_cap_and_invalid_inputs_rejected(self) -> None:
        exact = "a" * DRAWER_MAX_CHARS
        written = write_drawer(self.omh_home, "mem_cap_ok", exact)
        self.assertEqual(written["char_count"], DRAWER_MAX_CHARS)

        with self.assertRaises(ValueError):
            write_drawer(self.omh_home, "mem_cap_over", "a" * (DRAWER_MAX_CHARS + 1))
        with self.assertRaises(ValueError):
            write_drawer(self.omh_home, "mem_empty", "   \n  ")
        with self.assertRaises(ValueError):
            write_drawer(self.omh_home, "mem_nul", "hello\x00world")

    def test_record_id_traversal_rejected_on_all_operations(self) -> None:
        for bad_id in ("../escape", "..", ".", "a/b", "a\\b", "mem:ads", "mem_1:stream", "mem\x00bad", AWS_ACCESS_KEY_ID, ""):
            with self.subTest(bad_id=bad_id):
                with self.assertRaises(ValueError) as raised:
                    write_drawer(self.omh_home, bad_id, "clean text")
                if bad_id:
                    self.assertNotIn(bad_id, str(raised.exception))
                self.assertIsNone(read_drawer(self.omh_home, bad_id))
                with self.assertRaises(ValueError):
                    delete_drawer(self.omh_home, bad_id)

    def test_corrupt_or_tampered_drawer_returns_none_cleanly(self) -> None:
        write_drawer(self.omh_home, "mem_corrupt", "Valid text")
        path = drawer_path(self.omh_home, "mem_corrupt")

        # Tampered text without updating sha256.
        data = json.loads(path.read_text(encoding="utf-8"))
        data["text"] = "Tampered text"
        path.write_text(json.dumps(data), encoding="utf-8")
        self.assertIsNone(read_drawer(self.omh_home, "mem_corrupt"))

        # Corrupt JSON.
        path.write_text("{not-json", encoding="utf-8")
        self.assertIsNone(read_drawer(self.omh_home, "mem_corrupt"))

        # Hand-planted secret with matching sha256 still rejected on read.
        secret = f"leaked {AWS_ACCESS_KEY_ID}"
        path.write_text(
            json.dumps(
                {
                    "schema_version": MEMORY_DRAWER_SCHEMA_VERSION,
                    "record_id": "mem_corrupt",
                    "text": secret,
                    "char_count": len(secret),
                    "content_sha256": hashlib.sha256(secret.encode("utf-8")).hexdigest(),
                    "source_label": "",
                    "source_ref": "",
                    "created_at": "2026-12-06T05:00:00Z",
                }
            ),
            encoding="utf-8",
        )
        self.assertIsNone(read_drawer(self.omh_home, "mem_corrupt"))

    @requires_symlinks
    def test_symlinks_are_refused_on_write_read_and_delete(self) -> None:
        outside = self.root / "outside"
        outside.mkdir()
        victim = outside / "victim.json"
        victim_payload = json.dumps(
            {
                "schema_version": MEMORY_DRAWER_SCHEMA_VERSION,
                "record_id": "mem_link",
                "text": "outside secret note",
                "char_count": len("outside secret note"),
                "content_sha256": hashlib.sha256(b"outside secret note").hexdigest(),
                "source_label": "",
                "source_ref": "",
                "created_at": "2026-12-06T05:00:00Z",
            }
        )
        victim.write_text(victim_payload, encoding="utf-8")

        drawers = memory_drawers_dir(self.omh_home)
        drawers.mkdir(parents=True)
        link_file = drawers / "mem_link.json"
        link_file.symlink_to(victim)

        self.assertIsNone(read_drawer(self.omh_home, "mem_link"))
        with self.assertRaises(OSError):
            write_drawer(self.omh_home, "mem_link", "attempt overwrite")
        with self.assertRaises(OSError):
            delete_drawer(self.omh_home, "mem_link")
        self.assertEqual(victim.read_text(encoding="utf-8"), victim_payload)

        # Symlinked drawers/ directory itself.
        link_file.unlink()
        drawers.rmdir()
        drawers.symlink_to(outside, target_is_directory=True)
        self.assertIsNone(read_drawer(self.omh_home, "mem_link"))
        with self.assertRaises((OSError, ValueError)):
            write_drawer(self.omh_home, "mem_link", "attempt via linked dir")
        with self.assertRaises(OSError):
            delete_drawer(self.omh_home, "mem_link")
        self.assertEqual(victim.read_text(encoding="utf-8"), victim_payload)


class WingRoomAndToolIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.identity = seed_project_identity(self.root)
        (self.root / ".hermes").mkdir()
        self.store = self.root / ".omh"
        self.paths = resolve_paths(self.store, self.root / ".hermes")
        self.enterContext(patch.dict(os.environ, {"OMH_HOME": str(self.store), "HERMES_HOME": str(self.root / ".hermes")}))
        provider(self.root)

    def call(self, action: str, session_id: str = SESSION, **args) -> dict:
        return json.loads(omh_memory_handler({"action": action, **args}, cwd=str(self.root), session_id=session_id))

    def test_wing_and_room_normalization_and_validation(self) -> None:
        self.assertEqual(normalize_memory_wing("  Payments "), "payments")
        self.assertEqual(normalize_memory_room("Stripe_Webhook.v2"), "stripe_webhook.v2")
        self.assertEqual(normalize_memory_wing(None), "")
        self.assertEqual(normalize_memory_room(""), "")

        for bad in (
            "../escape",
            "bad/slash",
            "-leading",
            ".leading",
            "trailing.",
            "index",
            "index.md",
            "con",
            "con.v1",
            "prn",
            "aux",
            "nul",
            "com1",
            "com9",
            "lpt1",
            "lpt9.note",
            "a" * 49,
            "has space",
            AWS_ACCESS_KEY_ID,
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError) as raised:
                    normalize_memory_wing(bad)
                self.assertNotIn(AWS_ACCESS_KEY_ID, str(raised.exception))
                with self.assertRaises(ValueError):
                    normalize_memory_room(bad)

    def test_validate_project_memory_record_accepts_optional_spatial_fields_and_legacy_records(self) -> None:
        captured = self.call(
            "capture",
            summary="Stripe webhooks verify signatures before parsing JSON.",
            wing="payments",
            room="stripe-webhook",
            verbatim="Full excerpt: verify Stripe-Signature header using raw request body bytes.",
            source_label="webhook-spec",
        )
        self.assertEqual(captured["status"], "remembered", captured)
        self.assertTrue(captured["has_drawer"])
        self.assertEqual((captured["wing"], captured["room"]), ("payments", "stripe-webhook"))

        record_id = str(captured["record_id"])
        stored = json.loads(memory_record_path(self.store, record_id).read_text(encoding="utf-8"))
        self.assertEqual(validate_project_memory_record(stored), [])
        self.assertTrue(stored["has_drawer"])

        # Backwards compatibility: legacy record omitting wing, room, has_drawer passes.
        legacy = {k: v for k, v in stored.items() if k not in {"wing", "room", "has_drawer"}}
        self.assertEqual(validate_project_memory_record(legacy), [])

        # Explicit None for wing/room is allowed.
        nullable = {**legacy, "wing": None, "room": None}
        self.assertEqual(validate_project_memory_record(nullable), [])

        # Invalid or credential-like wing/room fails validation.
        self.assertTrue(validate_project_memory_record({**legacy, "wing": "../bad"}))
        self.assertTrue(validate_project_memory_record({**legacy, "room": AWS_ACCESS_KEY_ID}))
        self.assertTrue(validate_project_memory_record({**legacy, "has_drawer": "yes"}))

    def test_capture_refuses_credential_verbatim_without_writing_record_or_drawer(self) -> None:
        res = self.call(
            "capture",
            summary="Billing service runs on port 8080.",
            verbatim=f"Config excerpt with leaked key {AWS_ACCESS_KEY_ID}",
        )
        self.assertEqual(res["status"], "refused")
        self.assertEqual(res["reason"], "unsafe_verbatim_content")
        self.assertNotIn(AWS_ACCESS_KEY_ID, json.dumps(res))
        self.assertFalse((self.store / "memory" / "records").exists() and list((self.store / "memory" / "records").glob("*.json")))
        self.assertFalse(memory_drawers_dir(self.store).exists())

    def test_capture_pending_review_does_not_write_drawer(self) -> None:
        write_setup_profile(self.paths, [], memory_mode="review-first")
        res = self.call(
            "capture",
            summary="Billing retries wait 30 seconds between attempts.",
            verbatim="Full retry schedule excerpt.",
        )
        self.assertEqual(res["status"], "pending_review")
        self.assertNotIn("has_drawer", res)
        self.assertFalse(memory_drawers_dir(self.store).exists())

    def test_read_record_with_verbatim_enforces_approval_eligibility_scope_and_principal(self) -> None:
        # 1. Approved eligible record with drawer -> returns drawer.
        verbatim = "Exact ADR quote: Use Postgres advisory locks for webhook idempotency."
        cap = self.call(
            "capture",
            summary="Webhook idempotency uses Postgres advisory locks.",
            wing="payments",
            room="stripe-webhook",
            verbatim=verbatim,
            source_label="adr-014",
        )
        rec_id = str(cap["record_id"])
        read_with = self.call("read", record_id=rec_id, verbatim=True)
        self.assertEqual(read_with["status"], "found", read_with)
        self.assertTrue(read_with["eligible"])
        self.assertEqual(read_with["drawer"]["text"], verbatim)
        self.assertEqual(read_with["drawer"]["source_label"], "adr-014")
        self.assertEqual(read_with["drawer"]["content_sha256"], hashlib.sha256(verbatim.encode("utf-8")).hexdigest())

        # Record without drawer returns drawer=None when verbatim=True.
        cap_no_drawer = self.call("capture", summary="Frontend uses Vite for bundling.", wing="frontend", room="build")
        read_none = self.call("read", record_id=str(cap_no_drawer["record_id"]), verbatim=True)
        self.assertEqual(read_none["status"], "found")
        self.assertIsNone(read_none["drawer"])

        # 2. Expired (ineligible) record MUST withhold drawer even if drawer file exists.
        cap_exp = self.call(
            "capture",
            summary="Canary rollout flag is active for release v2.",
            retention_class="volatile",
            verbatim="Canary rollout details.",
        )
        self.assertEqual(cap_exp["status"], "remembered", cap_exp)
        exp_id = str(cap_exp["record_id"])
        exp_path = memory_record_path(self.store, exp_id)
        exp_record = json.loads(exp_path.read_text(encoding="utf-8"))
        past = (datetime.now(timezone.utc) - timedelta(days=2)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        exp_record["ttl"]["expires_at"] = past
        exp_record["retention"]["expires_at"] = past
        exp_path.write_text(json.dumps(exp_record), encoding="utf-8")

        read_exp = self.call("read", record_id=exp_id, verbatim=True)
        self.assertEqual(read_exp["status"], "refused")
        self.assertFalse(read_exp.get("eligible", False))
        self.assertNotIn("drawer", read_exp)
        self.assertNotIn("Canary rollout details", json.dumps(read_exp))

        # 3. Record belonging to another principal (v3) MUST withhold drawer!
        alice_ctx = build_principal_context(
            self.store,
            profile_ref="default",
            surface_ref="telegram",
            session_ref="sess-alice",
            turn_ref="turn-1",
            actor_kind="human",
            host_identity="alice-user-id",
        )
        alice_cap = capture_project_memory_candidate(
            self.store,
            "Alice prefers weekly billing digests on Fridays.",
            scope_kind="user",
            principal_context=alice_ctx,
            retention_class="durable",
        )
        self.assertTrue(alice_cap["auto_approved"], alice_cap)
        alice_id = str(alice_cap["record"]["record_id"])
        write_drawer(self.store, alice_id, "Alice private verbatim note.")

        # Current CLI session has no Alice principal -> must refuse and never expose drawer.
        read_alice = self.call("read", record_id=alice_id, verbatim=True)
        self.assertEqual(read_alice["status"], "refused")
        self.assertEqual(read_alice["reason"], "record_not_in_scope")
        self.assertNotIn("drawer", read_alice)
        self.assertNotIn("Alice private verbatim note", json.dumps(read_alice))

        # 4. Record in another project scope -> refused, no drawer exposed.
        other_cap = capture_project_memory_candidate(
            self.store,
            "Other repository deploys to eu-west-1.",
            scope_kind="project",
            scope_ref="prj:" + "9" * 64,
            retention_class="durable",
        )
        other_id = str(other_cap["record"]["record_id"])
        write_drawer(self.store, other_id, "Other repo private excerpt.")
        read_other = self.call("read", record_id=other_id, verbatim=True)
        self.assertEqual(read_other["status"], "refused")
        self.assertNotIn("drawer", read_other)
        self.assertNotIn("Other repo private excerpt", json.dumps(read_other))

    def test_recall_filters_by_wing_and_room_and_status_reports_spatial_map(self) -> None:
        r1 = str(self.call("capture", summary="Stripe webhooks retry five times.", wing="payments", room="stripe-webhook")["record_id"])
        r2 = str(self.call("capture", summary="Invoices export as PDF every Monday.", wing="payments", room="billing")["record_id"])
        r3 = str(self.call("capture", summary="Design tokens live in theme.css.", wing="frontend", room="design-mode")["record_id"])
        self.call("capture", summary="General project fact with no wing or room.")

        # Browse whole wing without query.
        pay_recall = self.call("recall", wing="payments")
        self.assertEqual(pay_recall["status"], "found", pay_recall)
        self.assertEqual({row["record_id"] for row in pay_recall["records"]}, {r1, r2})
        self.assertEqual(pay_recall["wing"], "payments")

        # Narrow by wing + room.
        hook_recall = self.call("recall", wing="payments", room="stripe-webhook")
        self.assertEqual(hook_recall["status"], "found", hook_recall)
        self.assertEqual([row["record_id"] for row in hook_recall["records"]], [r1])
        self.assertEqual(hook_recall["records"][0]["wing"], "payments")
        self.assertEqual(hook_recall["records"][0]["room"], "stripe-webhook")

        # Room filter with query.
        design_recall = self.call("recall", query="theme", room="design-mode")
        self.assertEqual([row["record_id"] for row in design_recall["records"]], [r3])

        # Non-matching wing returns nothing_found with a clear spatial-filter message.
        empty_recall = self.call("recall", wing="ops")
        self.assertEqual(empty_recall["status"], "nothing_found")
        self.assertEqual(empty_recall["records"], [])
        self.assertIn("wing='ops'", empty_recall["next_action"])

        # Status reports wing/room spatial map.
        tool_status = self.call("status")
        smap = tool_status["spatial_map"]
        self.assertEqual(smap["wing_count"], 2)
        self.assertEqual(smap["room_count"], 3)
        self.assertEqual(smap["unassigned_records"], 1)
        self.assertEqual(smap["wings"]["payments"], {"record_count": 2, "rooms": {"billing": 1, "stripe-webhook": 1}})
        self.assertEqual(smap["wings"]["frontend"], {"record_count": 1, "rooms": {"design-mode": 1}})

        cli_status = build_project_memory_status(self.paths)
        self.assertEqual(cli_status["spatial_map"], smap)

        # Direct helper sanity.
        self.assertEqual(build_spatial_map([{"room": "orphan"}])["wings"], {"general": {"record_count": 1, "rooms": {"orphan": 1}}})

    def test_wing_filter_does_not_resurrect_record_superseded_in_another_wing(self) -> None:
        old_id = str(
            self.call(
                "capture",
                summary="Releases deploy from the legacy release-v1 branch.",
                subject="deploy-branch",
                wing="ops",
                room="deploy",
            )["record_id"]
        )
        new_id = str(
            self.call(
                "capture",
                summary="Releases deploy from the main branch with tag promotion.",
                subject="deploy-branch",
                wing="platform",
                room="deploy",
            )["record_id"]
        )
        # Ensure deterministic ordering: new_id strictly newer than old_id.
        for rec_id, stamp in ((old_id, "2026-01-01T00:00:00Z"), (new_id, "2026-06-01T00:00:00Z")):
            path = memory_record_path(self.store, rec_id)
            data = json.loads(path.read_text(encoding="utf-8"))
            data["approved_at"] = stamp
            path.write_text(json.dumps(data), encoding="utf-8")

        # Filtering to wing="ops" MUST NOT resurrect old_id, because new_id in wing="platform" holds the subject!
        ops_res = self.call("recall", wing="ops")
        self.assertEqual(ops_res["status"], "nothing_found", ops_res)
        self.assertEqual(ops_res["records"], [])
        self.assertIn("wing='ops'", ops_res["next_action"])

        ops_queried = self.call("recall", query="release-v1", wing="ops")
        self.assertEqual(ops_queried["status"], "nothing_found", ops_queried)
        self.assertEqual(ops_queried["records"], [])

        # Filtering to wing="platform" returns the current holder.
        plat_res = self.call("recall", wing="platform")
        self.assertEqual(plat_res["status"], "found", plat_res)
        self.assertEqual([row["record_id"] for row in plat_res["records"]], [new_id])

    def test_read_record_returns_structured_error_when_locate_raises(self) -> None:
        with patch("omh.plugin_bundle.omh.tools.memory_tool._locate_in_session", side_effect=OSError("disk fault")):
            res = self.call("read", record_id="mem_any123", verbatim=True)
        self.assertEqual(res["status"], "error")
        self.assertFalse(res["found"])
        self.assertEqual(res["reason"], "OSError")
        self.assertNotIn("disk fault", json.dumps(res))


class MemoryWikiExportTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.repo_id = seed_project_identity(self.repo)
        self.omh_home = self.root / ".omh"
        self.hermes_home = self.root / ".hermes"
        self.hermes_home.mkdir()
        self.paths = resolve_paths(self.omh_home, self.hermes_home)

    def _seed(self, summary: str, **kwargs) -> str:
        payload = capture_project_memory_candidate(
            self.omh_home,
            summary,
            retention_class=kwargs.pop("retention_class", "durable"),
            **kwargs,
        )
        self.assertTrue(payload["auto_approved"], payload)
        return str(payload["record"]["record_id"])

    def test_export_builds_moc_wing_overviews_room_notes_frontmatter_and_drawers(self) -> None:
        r_pay = self._seed(
            "Stripe webhooks verify signatures on raw bytes.",
            scope_kind="project",
            scope_ref=self.repo_id,
            wing="payments",
            room="stripe-webhook",
            tags=["stripe", "security"],
        )
        write_drawer(
            self.omh_home,
            r_pay,
            "Verbatim excerpt with ```code``` fence inside.",
            source_label="stripe-adr",
        )
        self._seed(
            "Operator prefers concise release checklists.",
            scope_kind="user-global",
            record_type="decision",
        )

        # Records that MUST be excluded from export:
        # 1. Another project's record
        self._seed(
            "Other project secret architecture note.",
            scope_kind="project",
            scope_ref="prj:" + "f" * 64,
            wing="other",
            room="secret",
        )
        # 2. Principal-restricted (v3) record
        alice_ctx = build_principal_context(
            self.omh_home,
            profile_ref="default",
            surface_ref="telegram",
            session_ref="sess-1",
            turn_ref="turn-1",
            actor_kind="human",
            host_identity="alice-1",
        )
        self._seed(
            "Alice private personal reminder.",
            scope_kind="user",
            principal_context=alice_ctx,
            wing="private",
            room="alice",
        )
        # 3. Expired record
        r_exp = self._seed(
            "Expired sprint flag.",
            scope_kind="project",
            scope_ref=self.repo_id,
            retention_class="volatile",
            wing="payments",
            room="stripe-webhook",
        )
        exp_path = memory_record_path(self.omh_home, r_exp)
        exp_data = json.loads(exp_path.read_text(encoding="utf-8"))
        past = (datetime.now(timezone.utc) - timedelta(days=3)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        exp_data["ttl"]["expires_at"] = past
        exp_data["retention"]["expires_at"] = past
        exp_path.write_text(json.dumps(exp_data), encoding="utf-8")

        # Dry run writes nothing.
        dry_out = self.root / "dry-vault"
        dry = export_memory_wiki(self.paths, dry_out, repo_root=self.repo, include_drawers=True, dry_run=True)
        self.assertEqual(dry["schema_version"], MEMORY_WIKI_EXPORT_SCHEMA_VERSION)
        self.assertFalse(dry["exported"])
        self.assertTrue(dry["dry_run"])
        self.assertEqual(dry["record_count"], 2)
        self.assertEqual(dry["excluded_count"], 3)
        self.assertEqual(dry["drawer_count"], 1)
        self.assertFalse(dry_out.exists())

        # Real export without drawers.
        out_no_drawer = self.root / "vault-plain"
        res_plain = export_memory_wiki(self.paths, out_no_drawer, repo_root=self.repo, include_drawers=False)
        self.assertTrue(res_plain["exported"])
        self.assertEqual(res_plain["drawer_count"], 0)
        self.assertEqual(
            res_plain["files"],
            [
                "INDEX.md",
                "general/_overview.md",
                "general/decision.md",
                "payments/_overview.md",
                "payments/stripe-webhook.md",
            ],
        )
        index_md = (out_no_drawer / "INDEX.md").read_text(encoding="utf-8")
        self.assertIn('source: "oh-my-hermes"', index_md)
        self.assertIn("record_count: 2", index_md)
        self.assertIn("[[payments/_overview|payments]]", index_md)
        self.assertIn("[[payments/stripe-webhook|stripe-webhook]]", index_md)
        self.assertIn("[[general/decision|decision]]", index_md)
        self.assertNotIn("Other project", index_md)
        self.assertNotIn("Alice private", index_md)

        room_plain = (out_no_drawer / "payments" / "stripe-webhook.md").read_text(encoding="utf-8")
        self.assertIn('wing: "payments"', room_plain)
        self.assertIn('room: "stripe-webhook"', room_plain)
        self.assertIn("Stripe webhooks verify signatures on raw bytes.", room_plain)
        self.assertNotIn("<details>", room_plain)
        self.assertNotIn("Expired sprint flag", room_plain)

        # Real export WITH drawers.
        out_drawers = self.root / "vault-drawers"
        res_drawers = export_memory_wiki(self.paths, out_drawers, repo_root=self.repo, include_drawers=True)
        self.assertEqual(res_drawers["drawer_count"], 1)
        room_drawers = (out_drawers / "payments" / "stripe-webhook.md").read_text(encoding="utf-8")
        self.assertIn("<details>", room_drawers)
        self.assertIn("stripe-adr", room_drawers)
        self.assertIn("Verbatim excerpt with ```code``` fence inside.", room_drawers)
        self.assertIn("````text", room_drawers)

        # Global-only scope when repo_root=None excludes project records!
        out_global = self.root / "vault-global"
        res_global = export_memory_wiki(self.paths, out_global, repo_root=None)
        self.assertEqual(res_global["record_count"], 1)
        self.assertEqual(res_global["files"], ["INDEX.md", "general/_overview.md", "general/decision.md"])

    def test_export_rejects_blank_nul_and_non_dir_output_paths(self) -> None:
        for bad in ("", "   ", "bad\x00path"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    export_memory_wiki(self.paths, bad)

        existing_file = self.root / "not-a-dir.txt"
        existing_file.write_text("file", encoding="utf-8")
        with self.assertRaises(OSError):
            export_memory_wiki(self.paths, existing_file)

    @requires_symlinks
    def test_export_refuses_symlinked_output_dir_subdir_and_target_file(self) -> None:
        self._seed(
            "Global wiki fact.",
            scope_kind="user-global",
            wing="ops",
            room="deploy",
        )
        outside = self.root / "outside"
        outside.mkdir()
        victim = outside / "victim.md"
        victim.write_text("untouched", encoding="utf-8")

        # 1. Symlinked output_dir
        linked_out = self.root / "linked-vault"
        linked_out.symlink_to(outside, target_is_directory=True)
        with self.assertRaises(OSError):
            export_memory_wiki(self.paths, linked_out)
        self.assertEqual(victim.read_text(encoding="utf-8"), "untouched")

        # 2. Symlinked target file inside real output_dir
        real_out = self.root / "real-vault"
        real_out.mkdir()
        (real_out / "INDEX.md").symlink_to(victim)
        with self.assertRaises(OSError):
            export_memory_wiki(self.paths, real_out)
        self.assertEqual(victim.read_text(encoding="utf-8"), "untouched")
        (real_out / "INDEX.md").unlink()

        # 3. Symlinked wing subdirectory inside real output_dir
        (real_out / "ops").symlink_to(outside, target_is_directory=True)
        with self.assertRaises(OSError):
            export_memory_wiki(self.paths, real_out)
        self.assertEqual(victim.read_text(encoding="utf-8"), "untouched")

    def test_export_escapes_html_in_drawer_label_and_rejects_unsafe_planned_paths(self) -> None:
        from omh.workflows.memory_wiki_export import _validate_planned_paths

        rec_id = self._seed(
            "Webhook retries log structured audit events.",
            scope_kind="project",
            scope_ref=self.repo_id,
            wing="payments",
            room="audit",
        )
        write_drawer(
            self.omh_home,
            rec_id,
            "Audit event verbatim sample.",
            source_label='adr </summary><script>alert("x")</script> & note',
        )
        vault = self.root / "escaped-vault"
        export_memory_wiki(self.paths, vault, repo_root=self.repo, include_drawers=True)
        md = (vault / "payments" / "audit.md").read_text(encoding="utf-8")
        self.assertNotIn("<script>", md)
        self.assertNotIn("</summary><script>", md)
        self.assertIn("&lt;/summary&gt;&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt; &amp; note", md)

        for bad_map in (
            {"con/note.md": "x"},
            {"payments/nul.md": "x"},
            {"payments/com1.md": "x"},
            {"payments/lpt9.md": "x"},
            {"payments./note.md": "x"},
            {"payments/index.md": "x"},
            {"payments/A.md": "x", "payments/a.md": "y"},
        ):
            with self.subTest(bad_map=bad_map):
                with self.assertRaises(ValueError):
                    _validate_planned_paths(bad_map)

    def test_cli_export_wiki_command(self) -> None:
        rec_id = self._seed(
            "CLI wiki export renders project decisions.",
            scope_kind="project",
            scope_ref=self.repo_id,
            wing="ops",
            room="cli",
        )
        write_drawer(self.omh_home, rec_id, "CLI verbatim evidence excerpt.")
        vault = self.root / "cli-vault"
        env = {"OMH_HOME": str(self.omh_home), "HERMES_HOME": str(self.hermes_home)}
        with chdir(self.repo), patch.dict(os.environ, env):
            dry_code, dry_stdout, dry_stderr = run_cli(["memory", "export-wiki", str(vault), "--include-drawers", "--dry-run"])
            self.assertEqual(dry_code, 0, dry_stderr)
            dry_payload = json.loads(dry_stdout)
            self.assertTrue(dry_payload["dry_run"])
            self.assertFalse(vault.exists())

            code, stdout, stderr = run_cli(["memory", "export-wiki", str(vault), "--include-drawers"])
            self.assertEqual(code, 0, stderr)
            payload = json.loads(stdout)
            self.assertTrue(payload["exported"])
            self.assertEqual(payload["record_count"], 1)
            self.assertEqual(payload["drawer_count"], 1)
            self.assertTrue((vault / "INDEX.md").is_file())
            self.assertTrue((vault / "ops" / "cli.md").is_file())
            self.assertIn("CLI verbatim evidence excerpt.", (vault / "ops" / "cli.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
