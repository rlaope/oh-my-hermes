"""Contracts for per-category execution protocols (`omh.category-protocol`)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from _local_package import load_local_package

load_local_package()

from omh.plugin_bundle.omh import (  # noqa: E402
    category_protocol,
    dag_run,
    delegation_ledger,
    hermes_delegation,
    register,
)


class _SectionCtx:
    def __init__(self) -> None:
        self.sections: dict[str, dict[str, object]] = {}

    def register_tool(self, *args, **kwargs) -> None:
        pass

    def register_hook(self, *args, **kwargs) -> None:
        pass

    def register_system_prompt_section(self, id, content, *, position="after_memory", max_chars=4000):
        self.sections[id] = {"content": content, "position": position, "max_chars": max_chars}


class CategoryProtocolCatalogTests(unittest.TestCase):
    def test_exact_parity_with_hermes_mixture_categories(self) -> None:
        self.assertEqual(
            set(category_protocol.CATEGORY_PROTOCOLS),
            set(hermes_delegation.HERMES_MIXTURE_CATEGORY_CHAINS),
        )
        for cat, text in category_protocol.CATEGORY_PROTOCOLS.items():
            self.assertTrue(text.startswith(f"Category protocol ({cat}):"), cat)
            self.assertLessEqual(len(text), 300, f"{cat} protocol grew too long: {len(text)} chars")

    def test_family_hints_reference_only_known_categories_and_fit_max_chars(self) -> None:
        sample_models = (
            "",
            "claude-opus-5-5",
            "gpt-6.2-sol",
            "gemini-4-neon",
            "grok-4.7",
            "kimi-k3.1-pro",
            "glm-5.3",
            "deepseek-flash",
            "unknown-model-x",
        )
        for (cat, _fam), hint in category_protocol.CATEGORY_FAMILY_HINTS.items():
            self.assertIn(cat, category_protocol.CATEGORY_PROTOCOLS)
            self.assertTrue(hint.strip())
        for cat in category_protocol.CATEGORY_PROTOCOLS:
            for model in sample_models:
                rendered = category_protocol.category_protocol_for(cat, model)
                self.assertTrue(rendered, (cat, model))
                self.assertLessEqual(
                    len(rendered),
                    category_protocol.CATEGORY_PROTOCOL_SECTION_MAX_CHARS,
                    (cat, model),
                )

    def test_alias_and_unknown_category_resolution(self) -> None:
        self.assertEqual(
            category_protocol.category_protocol_for("review", "claude-opus-5-5"),
            category_protocol.category_protocol_for("review-deep", "claude-opus-5-5"),
        )
        self.assertEqual(category_protocol.category_protocol_for("nonexistent", "claude-opus-5-5"), "")
        self.assertEqual(category_protocol.category_protocol_for("", "claude-opus-5-5"), "")

    def test_family_micro_hint_applies_only_to_matched_family(self) -> None:
        gemini_rev = category_protocol.category_protocol_for("review-deep", "gemini-4-neon")
        claude_rev = category_protocol.category_protocol_for("review-deep", "claude-opus-5-5")
        glm_rev = category_protocol.category_protocol_for("review-deep", "glm-5.3")
        self.assertIn("never infer a bug or path from memory", gemini_rev)
        self.assertIn("drop hypothetical edge cases", claude_rev)
        self.assertEqual(glm_rev, category_protocol.CATEGORY_PROTOCOLS["review-deep"])


class CategoryProtocolSectionDeliveryTests(unittest.TestCase):
    def setUp(self) -> None:
        delegation_ledger._child_categories.clear()
        delegation_ledger._roots.clear()
        delegation_ledger._titles.clear()
        delegation_ledger._LEDGER_CACHE.clear()

    def test_section_is_registered_and_empty_for_non_child_or_unrouted_sessions(self) -> None:
        ctx = _SectionCtx()
        register(ctx)
        self.assertIn(category_protocol.CATEGORY_PROTOCOL_SECTION_ID, ctx.sections)
        section = ctx.sections[category_protocol.CATEGORY_PROTOCOL_SECTION_ID]
        self.assertEqual(section["max_chars"], category_protocol.CATEGORY_PROTOCOL_SECTION_MAX_CHARS)
        render = section["content"]
        with tempfile.TemporaryDirectory() as tmp:
            for platform in ("cli", "discord", "cron", ""):
                self.assertEqual(
                    render({"platform": platform, "session_id": "s-parent", "model": "claude-opus-5-5", "omh_home": tmp}),
                    "",
                )
            self.assertEqual(
                render({"platform": "subagent", "session_id": "s-unrouted-child", "model": "claude-opus-5-5", "omh_home": tmp}),
                "",
            )

    def test_subagent_start_via_route_provenance_renders_protocol_and_recovers_after_restart(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            omh_home = Path(tmp) / "omh"
            hermes_home = Path(tmp) / "hermes"
            (omh_home / "runtime").mkdir(parents=True)
            hermes_home.mkdir(parents=True)
            # Write fresh route provenance as `omh_delegate_route` does.
            written = hermes_delegation.append_delegation_route_provenance(
                {
                    "origin": "head",
                    "written_at": 1_700_000_000.0,
                    "session_id": "parent-sess-1",
                    "category": "forensics",
                    "alias": "gpt-6.3-astra",
                    "wire_model": "gpt-6.3-astra",
                    "provider": "openai-codex",
                    "reasoning_effort": "xhigh",
                },
                omh_home=omh_home,
            )
            self.assertEqual(written, "recorded")
            ok = delegation_ledger.observe_subagent_start(
                {
                    "omh_home": str(omh_home),
                    "hermes_home": str(hermes_home),
                    "parent_session_id": "parent-sess-1",
                    "child_session_id": "child-sess-forensics",
                    "child_subagent_id": "sub-1",
                    "child_goal": "Investigate pool timeout",
                },
                now=1_700_000_010.0,
            )
            self.assertTrue(ok)
            rendered = category_protocol.category_protocol_section(
                {
                    "platform": "subagent",
                    "session_id": "child-sess-forensics",
                    "model": "gemini-4-neon",
                    "omh_home": str(omh_home),
                }
            )
            self.assertIn("Category protocol (forensics):", rendered)
            self.assertIn("never infer a root cause from memory", rendered)

            # Simulate process restart: clear in-memory cache; disk ledger fallback still recovers it.
            delegation_ledger._child_categories.clear()
            recovered = category_protocol.category_protocol_section(
                {
                    "platform": "subagent",
                    "session_id": "child-sess-forensics",
                    "model": "gemini-4-neon",
                    "omh_home": str(omh_home),
                }
            )
            self.assertEqual(recovered, rendered)

    def test_dag_node_category_binds_without_route_provenance_and_skips_custom_identity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            omh_home = Path(tmp) / "omh"
            hermes_home = Path(tmp) / "hermes"
            omh_home.mkdir(parents=True)
            hermes_home.mkdir(parents=True)
            record_path = dag_run.record_path(omh_home, "parent-dag", "feat")
            record_path.parent.mkdir(parents=True, exist_ok=True)
            record = dag_run.new_record(
                "parent-dag",
                "feat",
                "Feature run",
                "Ship feature",
                [
                    {
                        "id": "rev",
                        "label": "Review diff",
                        "category": "review-wide",
                        "prompt": "SCOPE: read-only\nVERIFY: inspect callers and docs",
                        "depends_on": [],
                        "write_scope": [],
                        "read_only": True,
                    },
                    {
                        "id": "custom",
                        "label": "Custom persona",
                        "category": "deep",
                        "identity": "custom:sec-auditor",
                        "prompt": "SCOPE: read-only\nVERIFY: audit auth boundary",
                        "depends_on": [],
                        "write_scope": [],
                        "read_only": True,
                    },
                ],
                now=1_700_000_000.0,
                named_roles=False,
            )
            for node in record["nodes"]:
                attempt = {"n": 1, "started_at": 1_700_000_005.0}
                if node.get("identity"):
                    attempt["identity_digest"] = "abc"
                node["attempts"].append(attempt)
            dag_run.write_run(record_path, record)

            # model_map DAG dispatch: no route_provenance file at all, only `[dag:feat/rev]`.
            delegation_ledger.observe_subagent_start(
                {
                    "omh_home": str(omh_home),
                    "hermes_home": str(hermes_home),
                    "parent_session_id": "parent-dag",
                    "child_session_id": "child-dag-rev",
                    "child_subagent_id": "sub-rev",
                    "child_goal": "Review diff [dag:feat/rev]",
                },
                now=1_700_000_010.0,
            )
            rendered = category_protocol.category_protocol_section(
                {
                    "platform": "subagent",
                    "session_id": "child-dag-rev",
                    "model": "claude-opus-5-5",
                    "omh_home": str(omh_home),
                }
            )
            self.assertIn("Category protocol (review-wide):", rendered)
            self.assertIn("concrete contract breaks", rendered)

            # Cross-process resume fallback for a DAG node (no route_provenance, only ledger + dag run).
            delegation_ledger._child_categories.clear()
            self.assertEqual(
                category_protocol.category_protocol_section(
                    {
                        "platform": "subagent",
                        "session_id": "child-dag-rev",
                        "model": "claude-opus-5-5",
                        "omh_home": str(omh_home),
                    }
                ),
                rendered,
            )

            # Custom identity node keeps its own identity prompt; category protocol stays empty.
            delegation_ledger.observe_subagent_start(
                {
                    "omh_home": str(omh_home),
                    "hermes_home": str(hermes_home),
                    "parent_session_id": "parent-dag",
                    "child_session_id": "child-dag-custom",
                    "child_subagent_id": "sub-custom",
                    "child_goal": "Custom persona [dag:feat/custom]",
                },
                now=1_700_000_011.0,
            )
            self.assertEqual(
                category_protocol.category_protocol_section(
                    {
                        "platform": "subagent",
                        "session_id": "child-dag-custom",
                        "model": "claude-opus-5-5",
                        "omh_home": str(omh_home),
                    }
                ),
                "",
            )


if __name__ == "__main__":
    unittest.main()
