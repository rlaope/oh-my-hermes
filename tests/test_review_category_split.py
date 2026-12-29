"""The model-chain category `review` split into `review-deep` and `review-wide` (owner decision, 2026-12-10).

`review-deep` holds the slot `review` held (diff-level correctness); `review-wide` reads the code around the diff.
`review` stays an accepted alias of `review-deep` for units, scripts, CLI arguments, DAG nodes and override
documents. An override document that still names `review` is migrated once, by `omh update` and by every
`omh model-chains` command: the person's chain becomes `review-deep` unchanged, `review-wide` starts at the shipped
chain ordered by the machine's providers, and the `review` key goes. The `review` ROLE is not touched.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import stat
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import test_dag_tool as dag_tests  # helpers only
from _cli_harness import run_cli
from _delegation_state import PARENT

from omh.coding.model_recommendations import (
    MODEL_RECOMMENDATION_OVERRIDE_SCHEMA_VERSION,
    SHIPPED_MODEL_RECOMMENDATIONS,
    load_recommendation_overrides,
)
from omh.coding.pi_family_interop import RUNTIME_CONFIG_FILES, RUNTIME_HOME
from omh.coding.model_routing import (
    BUILTIN_CATEGORY_MODELS,
    CATEGORY_ROLE_SOURCES,
    MODEL_CATEGORIES,
    canonical_model_category,
    category_from_text,
    resolve_model_route,
)
from omh.commands.model_chains import (
    REVIEW_SPLIT_BACKUP_SUFFIX,
    migrate_review_split,
    review_split_gate,
    review_split_line,
)
from omh.commands.model_setup_overrides import load_category_overrides
from omh.commands.update_change_note import _model_chain_changes
from omh.mcp.bridge import _build_dag_plan_payload
from omh.paths import OmhPaths
from omh.plugin_bundle.omh import dag_run
from omh.plugin_bundle.omh.hermes_delegation import (
    HERMES_MIXTURE_CATEGORY_CHAINS,
    delegation_route_provenance_path,
    load_delegation_route_provenance,
    MIXTURE_CATEGORY_ALIASES,
    canonical_mixture_category,
    load_mixture_chain_overrides,
    mixture_category_for,
    parse_mixture_chain_overrides,
)
from omh.plugin_bundle.omh.model_chain_picker import compose_override_document
from omh.plugin_bundle.omh.tools import dag_tool
from omh.plugin_bundle.omh.tools.delegate_route_tool import omh_delegate_route_handler

SCHEMA = "mixture_chain_overrides/v1"
# The owner's override on the machine this split was written on, before the update.
OLD_REVIEW = [
    {"model": "gpt-6.2-sol", "reasoning_effort": "xhigh"},
    {"model": "claude-opus-5-5", "reasoning_effort": "xhigh"},
    {"model": "gemini-4-neon", "reasoning_effort": "xhigh"},
]
SHIPPED_WIDE = [
    {"model": "gemini-4-neon", "reasoning_effort": "high"},
    {"model": "claude-opus-5-6", "reasoning_effort": "high"},
]
GOOGLE_FAMILY_MODELS = frozenset({"gemini-4-neon", "gemini-4-carbon", "gemini-4-hydrogen", "gemini-3.5-flash-lite",
                                  "gemini-4-argon"})


def _homes(root: Path) -> tuple[Path, Path]:
    omh_home, hermes_home = root / ".omh", root / ".hermes"
    hermes_home.mkdir(parents=True)
    return omh_home, hermes_home


def _base(root: Path) -> list[str]:
    return ["--omh-home", str(root / ".omh"), "--hermes-home", str(root / ".hermes")]


def _chains_path(omh_home: Path) -> Path:
    return omh_home / "routing" / "model-chains.json"


def _write(omh_home: Path, categories: dict[str, object] | str) -> Path:
    path = _chains_path(omh_home)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = categories if isinstance(categories, str) else json.dumps(
        {"schema_version": SCHEMA, "categories": categories}, indent=2, sort_keys=True) + "\n"
    path.write_text(text, encoding="utf-8")
    return path


def _install_plugin(hermes_home: Path, *, split_reader: bool) -> Path:
    """An installed OMH plugin bundle whose reader does or does not know the split categories."""
    plugin = hermes_home / "plugins" / "omh"
    plugin.mkdir(parents=True, exist_ok=True)
    marker = 'MIXTURE_CATEGORY_ALIASES = {"review": "review-deep"}\n' if split_reader else ""
    (plugin / "hermes_delegation.py").write_text("HERMES_MIXTURE_CATEGORY_CHAINS = {}\n" + marker, encoding="utf-8")
    return plugin


def _record_providers(omh_home: Path, providers: dict[str, str]) -> None:
    path = omh_home / "routing" / "providers.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"schema_version": "provider_entitlements/v1", "providers": providers,
                                "subscription_clis": []}), encoding="utf-8")


class _NoAmbientProviders(unittest.TestCase):
    """A provider key name in the environment counts as a linked provider; keep the runner's own out of these."""

    def setUp(self) -> None:
        environment = patch.dict(os.environ, {"PATH": os.environ.get("PATH", "")}, clear=True)
        environment.start()
        self.addCleanup(environment.stop)


class ShippedChainsTests(unittest.TestCase):
    def test_both_lanes_ship_the_owner_chains_in_every_table(self) -> None:
        self.assertEqual(HERMES_MIXTURE_CATEGORY_CHAINS["review-deep"],
                         (("gpt-6.2-sol", "xhigh"), ("claude-opus-5-6", "xhigh")))
        self.assertEqual(HERMES_MIXTURE_CATEGORY_CHAINS["review-wide"],
                         (("gemini-4-neon", "high"), ("claude-opus-5-6", "high")))
        categories = SHIPPED_MODEL_RECOMMENDATIONS["categories"]
        for name, chain in (("review-deep", HERMES_MIXTURE_CATEGORY_CHAINS["review-deep"]),
                            ("review-wide", HERMES_MIXTURE_CATEGORY_CHAINS["review-wide"])):
            with self.subTest(category=name):
                self.assertEqual(
                    tuple((row["model_alias"], row["reasoning_effort"]) for row in categories[name]), chain)
        self.assertNotIn("review", HERMES_MIXTURE_CATEGORY_CHAINS)
        self.assertNotIn("review", categories)

    def test_the_provider_lanes_name_their_own_models_at_the_same_efforts(self) -> None:
        codex, claude = BUILTIN_CATEGORY_MODELS["codex"], BUILTIN_CATEGORY_MODELS["claude-code"]
        self.assertEqual(codex["review-deep"], ({"model_id": "gpt-6.2-sol", "reasoning_effort": "xhigh"},))
        self.assertEqual(codex["review-wide"], ({"model_id": "gpt-6.2-sol", "reasoning_effort": "high"},))
        self.assertEqual({entry["reasoning_effort"] for entry in claude["review-deep"]}, {"xhigh"})
        self.assertEqual({entry["reasoning_effort"] for entry in claude["review-wide"]}, {"high"})
        self.assertEqual(claude["review-deep"][0]["model_id"], "claude-opus-5-6")

    def test_a_non_google_entry_follows_the_gemini_head_of_review_wide(self) -> None:
        chain = HERMES_MIXTURE_CATEGORY_CHAINS["review-wide"]
        self.assertIn(chain[0][0], GOOGLE_FAMILY_MODELS)
        self.assertTrue(any(model not in GOOGLE_FAMILY_MODELS for model, _effort in chain[1:]))

    def test_review_deep_keeps_the_slot_and_review_wide_is_appended(self) -> None:
        self.assertEqual(MODEL_CATEGORIES.index("review-deep"), MODEL_CATEGORIES.index("x-search") + 1)
        self.assertEqual(MODEL_CATEGORIES[-1], "review-wide")
        self.assertEqual(tuple(HERMES_MIXTURE_CATEGORY_CHAINS), MODEL_CATEGORIES)

    def test_projection_labels_record_the_accepted_collision(self) -> None:
        # Sol at xhigh labels the lane it heads; review-wide's head is deep's head, so deep keeps that label and
        # review-wide is carried only by a routed lane's provenance record; Kimi at xhigh, out of review-deep now,
        # projects to forensics (third there, fifth in architect).
        self.assertEqual(mixture_category_for("gpt-6.2-sol", "xhigh"), "review-deep")
        self.assertEqual(mixture_category_for("gemini-4-neon", "high"), "deep")
        self.assertEqual(mixture_category_for("claude-opus-5-6", "high"), "visual-engineering")
        self.assertEqual(mixture_category_for("kimi-k3.1-pro", "xhigh"), "forensics")

    def test_the_review_role_still_resolves_through_its_own_sources(self) -> None:
        self.assertEqual(CATEGORY_ROLE_SOURCES["review"], ("unspecified-high", "unspecified-low"))
        route = resolve_model_route("codex", role="review")
        self.assertEqual(route["provenance"], "role_chain_head")
        self.assertEqual(route["selected_reasoning_effort"], "medium")


class AliasTests(unittest.TestCase):
    def test_review_names_review_deep_everywhere_a_category_is_read(self) -> None:
        self.assertEqual(MIXTURE_CATEGORY_ALIASES, {"review": "review-deep"})
        self.assertEqual(canonical_mixture_category("review"), "review-deep")
        self.assertEqual(canonical_mixture_category("review-wide"), "review-wide")
        self.assertEqual(canonical_mixture_category("reviews"), "")
        self.assertEqual(canonical_model_category("review"), "review-deep")
        self.assertEqual(canonical_model_category("ulw-review"), "review-deep")
        self.assertEqual(category_from_text("run this as /ulw-review please"), "review-deep")
        for profile in BUILTIN_CATEGORY_MODELS:
            with self.subTest(profile=profile):
                route = resolve_model_route(profile, requested_category="review")
                self.assertEqual(route["category"], "review-deep")
                self.assertEqual(route["selected_model"], BUILTIN_CATEGORY_MODELS[profile]["review-deep"][0]["model_id"])

    def test_an_unmigrated_document_reads_review_as_review_deep(self) -> None:
        overrides, status = parse_mixture_chain_overrides({"schema_version": SCHEMA, "categories": {"review": OLD_REVIEW}})
        self.assertEqual(status, "applied")
        self.assertEqual(set(overrides), {"review-deep"})
        self.assertEqual(overrides["review-deep"][2], ("gemini-4-neon", "xhigh"))

    def test_a_key_spelled_the_new_way_wins_over_the_alias(self) -> None:
        overrides, status = parse_mixture_chain_overrides({"schema_version": SCHEMA, "categories": {
            "review": OLD_REVIEW, "review-deep": [{"model": "claude-opus-5-5", "reasoning_effort": "max"}]}})
        self.assertEqual(status, "applied")
        self.assertEqual(overrides, {"review-deep": (("claude-opus-5-5", "max"),)})

    def test_a_dag_node_on_review_is_defined_on_review_deep(self) -> None:
        record = dag_run.new_record(PARENT, "feat", "Feature", "", [
            dag_tests.node("rv", category="review", role="review", label="Review the diff")], 100.0)
        self.assertEqual(record["nodes"][0]["category"], "review-deep")
        self.assertNotIn("review_not_review_category:rv", dag_run.lint(record["nodes"]))

    def test_a_run_stored_before_the_split_keeps_going(self) -> None:
        record = dag_run.new_record(PARENT, "feat", "Feature", "", [
            dag_tests.node("rv", category="review-deep", role="review", label="Review the diff")], 100.0)
        record["nodes"][0]["category"] = "review"
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "run.json"
            path.write_text(json.dumps(record), encoding="utf-8")
            stored = dag_run.read_run(path)
        self.assertIsNotNone(stored)
        self.assertEqual(stored["nodes"][0]["category"], "review-deep")

    def test_a_review_node_on_another_category_is_asked_to_move_to_a_review_lane(self) -> None:
        nodes = [{"id": f"r{index}", "label": "Review", "category": category, "role": "review",
                  "prompt": "TASK DELIVERABLE SCOPE VERIFY STOP WHEN", "depends_on": [], "write_scope": []}
                 for index, category in enumerate(("review-deep", "review-wide", "unspecified-high"))]
        findings = [finding for finding in dag_run.lint(nodes) if finding.startswith("review_not_review_category")]
        self.assertEqual(findings, ["review_not_review_category:r2"])

    def test_served_lint_keeps_the_advice_while_either_review_lane_has_an_option(self) -> None:
        finding = ["review_not_review_category:r1"]
        for options, kept in (({"unspecified-high": ["a"], "review-wide": ["b"]}, True),
                              ({"unspecified-high": ["a"], "review-deep": ["b"]}, True),
                              ({"unspecified-high": ["a"]}, False)):
            with self.subTest(options=options), patch.object(dag_tool, "delegation_backend",
                                                             return_value={"options": options}):
                self.assertEqual(dag_tool.served_lint(finding, Path("/omh"), Path("/hermes")), finding if kept else [])


class RecommendationOverrideAliasTests(unittest.TestCase):
    SOL, OPUS = (dict(entry) for entry in SHIPPED_MODEL_RECOMMENDATIONS["categories"]["review-deep"])

    def _document(self, categories: dict[str, object]) -> dict[str, object]:
        return {"schema_version": MODEL_RECOMMENDATION_OVERRIDE_SCHEMA_VERSION, "categories": categories}

    def test_a_recommendations_file_naming_review_reads_as_review_deep(self) -> None:
        loaded = load_recommendation_overrides(self._document({"review": [self.OPUS]}))
        self.assertEqual(list(loaded["categories"]), ["review-deep"])
        self.assertEqual(loaded["categories"]["review-deep"][0]["model_alias"], "claude-opus-5-6")
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "recommendations.json"
            path.write_text(json.dumps(self._document({"review": [self.SOL]})), encoding="utf-8")
            status, stdout, stderr = run_cli(
                ["coding", "model-route", "--executor", "codex", "--recommendations", str(path), "--category", "review"])
        self.assertEqual((status, stderr), (0, ""), stdout)

    def test_a_canonical_key_wins_over_review_and_unknown_keys_still_fail(self) -> None:
        loaded = load_recommendation_overrides(self._document({
            "review": [self.SOL], "review-deep": [self.OPUS]}))
        self.assertEqual(loaded["categories"]["review-deep"][0]["model_alias"], "claude-opus-5-6")
        with self.assertRaises(ValueError):
            load_recommendation_overrides(self._document({"reviews": [self.SOL]}))

    def test_a_runtime_category_config_naming_review_imports_as_review_deep(self) -> None:
        for extra, expected in (({}, "gpt-6.2-sol"),
                                ({"review-deep": {"model": "anthropic/claude-opus-5-5"}}, "claude-opus-5-5")):
            with self.subTest(extra=sorted(extra)), TemporaryDirectory() as tmp:
                home = Path(tmp)
                config = home / RUNTIME_HOME / RUNTIME_CONFIG_FILES[0]
                config.parent.mkdir(parents=True)
                config.write_text(json.dumps({"categories": {"review": {"model": "openai/gpt-6.2-sol"}, **extra}}),
                                  encoding="utf-8")
                overrides, _source = load_category_overrides(home)
                self.assertIsNotNone(overrides)
                self.assertEqual(list(overrides["categories"]), ["review-deep"])
                self.assertEqual(overrides["categories"]["review-deep"][0]["model_alias"], expected)


class DelegateRouteAliasTests(_NoAmbientProviders):
    """`omh_delegate_route` takes `review` as review-deep, also from a route recorded before the split."""

    def _call(self, root: Path, **args: object) -> dict:
        return json.loads(omh_delegate_route_handler(
            {"hermes_home": str(root / ".hermes"), "omh_home": str(root / ".omh"), **args}, session_id="s1"))

    def test_set_and_fallback_on_review_route_review_deep(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            _homes(root)
            routed = self._call(root, action="set", category="review")
            self.assertEqual((routed["status"], routed["category"]), ("routed", "review-deep"))
            self.assertEqual(routed["applied"]["model"], "gpt-6.2-sol")
            fallen = self._call(root, action="fallback", category="review")
            self.assertEqual(fallen["category"], "review-deep")
            self.assertEqual(fallen["applied"]["model"], "claude-opus-5-6")

    def test_a_fallback_from_provenance_recorded_as_review_continues_review_deep(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            _homes(root)
            self._call(root, action="set", category="review-deep")
            path = delegation_route_provenance_path(root / ".omh")
            path.write_text(path.read_text(encoding="utf-8").replace('"review-deep"', '"review"'), encoding="utf-8")
            self.assertEqual(load_delegation_route_provenance(root / ".omh")[-1]["category"], "review")
            fallen = self._call(root, action="fallback")
            self.assertEqual(fallen["category"], "review-deep")
            self.assertEqual(fallen["applied"]["model"], "claude-opus-5-6")


class ReviewLanesFanOutTests(unittest.TestCase):
    def test_the_dag_plan_runs_both_review_lanes_before_verify_when_it_has_room(self) -> None:
        goal = "Build a backend API and a frontend dashboard with code review and tests"
        with TemporaryDirectory() as tmp:
            paths = OmhPaths(omh_home=Path(tmp) / ".omh", hermes_home=Path(tmp) / ".hermes")
            wide = _build_dag_plan_payload(paths, goal=goal, max_lanes=8)
            narrow = _build_dag_plan_payload(paths, goal=goal, max_lanes=4)
        lanes = {lane["id"]: lane for lane in wide["lanes"]}
        self.assertEqual(lanes["review-deep"]["category"], "review-deep")
        self.assertEqual(lanes["review-wide"]["category"], "review-wide")
        self.assertEqual(lanes["review-deep"]["depends_on"], lanes["review-wide"]["depends_on"])
        self.assertEqual(lanes["verify"]["depends_on"], ["review-deep", "review-wide"])
        narrow_ids = [lane["id"] for lane in narrow["lanes"]]
        self.assertLessEqual(len(narrow_ids), 4)
        self.assertNotIn("review-wide", narrow_ids)

    def test_one_implementation_lane_is_reviewed_by_review_deep_alone(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = OmhPaths(omh_home=Path(tmp) / ".omh", hermes_home=Path(tmp) / ".hermes")
            ids = [lane["id"] for lane in _build_dag_plan_payload(paths, goal="Rename a variable", max_lanes=10)["lanes"]]
        self.assertEqual([lane_id for lane_id in ids if lane_id.startswith("implement")], ["implement"])
        self.assertIn("review-deep", ids)
        self.assertNotIn("review-wide", ids)

    def test_review_wide_needs_two_implementation_slots_left(self) -> None:
        goal = "Build a backend API and a frontend dashboard with code review and tests"
        with TemporaryDirectory() as tmp:
            paths = OmhPaths(omh_home=Path(tmp) / ".omh", hermes_home=Path(tmp) / ".hermes")
            for max_lanes in range(4, 9):
                with self.subTest(max_lanes=max_lanes):
                    lanes = _build_dag_plan_payload(paths, goal=goal, max_lanes=max_lanes)["lanes"]
                    ids = [lane["id"] for lane in lanes]
                    implementations = [lane_id for lane_id in ids if lane_id.startswith("implement")]
                    if "review-wide" in ids:
                        self.assertGreaterEqual(len(implementations), 2)
                    self.assertLessEqual(len(ids), max_lanes)

    def test_a_local_only_machine_plans_no_cloud_review_lane(self) -> None:
        goal = "Build a backend API and a frontend dashboard with code review and tests"
        local = [{"model": "qwen3-coder:30b", "reasoning_effort": "high"}]
        with TemporaryDirectory() as tmp:
            paths = OmhPaths(omh_home=Path(tmp) / ".omh", hermes_home=Path(tmp) / ".hermes")
            _write(paths.omh_home, {"review": local, "deep": local})
            ids = [lane["id"] for lane in _build_dag_plan_payload(paths, goal=goal, max_lanes=8)["lanes"]]
            self.assertIn("review-deep", ids)
            self.assertNotIn("review-wide", ids)
            _write(paths.omh_home, {"review-deep": local, "review-wide": local, "deep": local})
            ids = [lane["id"] for lane in _build_dag_plan_payload(paths, goal=goal, max_lanes=8)["lanes"]]
            self.assertIn("review-wide", ids)


class MigrationTests(_NoAmbientProviders):
    def test_an_old_review_key_moves_once(self) -> None:
        with TemporaryDirectory() as tmp:
            omh_home, hermes_home = _homes(Path(tmp))
            path = _write(omh_home, {"review": OLD_REVIEW, "quick": [{"model": "deepseek-flash", "reasoning_effort": "low"}]})
            result = migrate_review_split(omh_home, hermes_home)
            self.assertEqual(result["status"], "migrated")
            document = json.loads(path.read_text(encoding="utf-8"))
            # No review-wide override for a cloud machine: the shipped chain keeps applying and following updates.
            self.assertEqual(set(document["categories"]), {"quick", "review-deep"})
            self.assertEqual(document["categories"]["review-deep"], OLD_REVIEW)
            self.assertEqual(result["review_wide"], "shipped")
            backup = Path(str(path) + REVIEW_SPLIT_BACKUP_SUFFIX)
            self.assertEqual(result["backup"], str(backup))
            self.assertEqual(json.loads(backup.read_text(encoding="utf-8"))["categories"]["review"], OLD_REVIEW)
            self.assertEqual(
                review_split_line(result),
                "Model chains: your `review` chain is now review-deep (gpt-6.2-sol:xhigh, claude-opus-5-5:xhigh, "
                "gemini-4-neon:xhigh); review-wide follows the shipped chain (gemini-4-neon:high, claude-opus-5-6:high) "
                "and keeps following updates; "
                f"the file before the split is kept as {backup}.",
            )
            before = path.read_bytes()
            again = migrate_review_split(omh_home, hermes_home)
            self.assertEqual(again["status"], "not_needed")
            self.assertEqual(review_split_line(again), "")
            self.assertEqual(path.read_bytes(), before)

    def test_the_line_names_review_wide_in_the_machine_provider_order(self) -> None:
        with TemporaryDirectory() as tmp:
            omh_home, hermes_home = _homes(Path(tmp))
            _record_providers(omh_home, {"ccapi": "anthropic"})
            path = _write(omh_home, {"review": OLD_REVIEW})
            result = migrate_review_split(omh_home, hermes_home)
            self.assertEqual(result["status"], "migrated")
            self.assertEqual(result["review_wide_chain"], "claude-opus-5-6:high, gemini-4-neon:high")
            self.assertNotIn("review-wide", json.loads(path.read_text(encoding="utf-8"))["categories"])

    def test_keys_already_spelled_the_new_way_are_never_overwritten(self) -> None:
        mine_deep = [{"model": "claude-opus-5-5", "reasoning_effort": "max"}]
        mine_wide = [{"model": "kimi-k3.1-pro", "reasoning_effort": "high"}]
        with TemporaryDirectory() as tmp:
            omh_home, hermes_home = _homes(Path(tmp))
            path = _write(omh_home, {"review": OLD_REVIEW, "review-deep": mine_deep, "review-wide": mine_wide})
            result = migrate_review_split(omh_home, hermes_home)
            self.assertEqual(result["status"], "migrated")
            document = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(document["categories"], {"review-deep": mine_deep, "review-wide": mine_wide})
            self.assertEqual(
                review_split_line(result),
                "Model chains: the old `review` key was removed (your review-deep chain was kept); "
                f"your review-wide chain was kept; the file before the split is kept as {result['backup']}.",
            )

    def test_a_review_wide_key_present_is_kept_beside_the_moved_chain(self) -> None:
        mine_wide = [{"model": "kimi-k3.1-pro", "reasoning_effort": "high"}]
        with TemporaryDirectory() as tmp:
            omh_home, hermes_home = _homes(Path(tmp))
            path = _write(omh_home, {"review": OLD_REVIEW, "review-wide": mine_wide})
            self.assertEqual(migrate_review_split(omh_home, hermes_home)["review_wide"], "kept")
            document = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(document["categories"], {"review-deep": OLD_REVIEW, "review-wide": mine_wide})

    def test_no_file_creates_nothing_and_a_document_without_review_is_left_alone(self) -> None:
        with TemporaryDirectory() as tmp:
            omh_home, hermes_home = _homes(Path(tmp))
            self.assertEqual(migrate_review_split(omh_home, hermes_home)["status"], "absent")
            self.assertFalse(_chains_path(omh_home).exists())
            path = _write(omh_home, {})
            before = path.read_bytes()
            self.assertEqual(migrate_review_split(omh_home, hermes_home)["status"], "not_needed")
            self.assertEqual(path.read_bytes(), before)

    def test_a_malformed_or_invalid_file_is_left_untouched_with_a_warning(self) -> None:
        for text in ('{"schema_version": "mixture_chain_overrides/v1", "categories": {"review": [',
                     json.dumps({"schema_version": SCHEMA, "categories": {"review": OLD_REVIEW, "nope": OLD_REVIEW}})):
            with self.subTest(text=text[:40]), TemporaryDirectory() as tmp:
                omh_home, hermes_home = _homes(Path(tmp))
                path = _write(omh_home, text)
                result = migrate_review_split(omh_home, hermes_home)
                self.assertEqual(result["status"], "invalid")
                self.assertEqual(path.read_text(encoding="utf-8"), text)
                line = review_split_line(result)
                self.assertIn("is not valid", line)
                self.assertIn("left unchanged", line)

    def test_a_write_that_fails_leaves_the_document_and_says_so(self) -> None:
        with TemporaryDirectory() as tmp:
            omh_home, hermes_home = _homes(Path(tmp))
            path = _write(omh_home, {"review": OLD_REVIEW})
            before = path.read_bytes()
            with patch("omh.commands.model_chains.atomic_replace_text", side_effect=PermissionError("read-only")):
                result = migrate_review_split(omh_home, hermes_home)
            self.assertEqual(result["status"], "write_failed")
            self.assertEqual(path.read_bytes(), before)
            self.assertIn("keeps meaning review-deep", review_split_line(result))
            overrides, _status = load_mixture_chain_overrides(omh_home)
            self.assertEqual(overrides["review-deep"], tuple((e["model"], e["reasoning_effort"]) for e in OLD_REVIEW))

    def test_an_invalid_file_without_review_says_nothing_about_the_split(self) -> None:
        for text in ('{"schema_version": "mixture_chain_overrides/v1", "categories": {"quick": [',
                     json.dumps({"schema_version": SCHEMA, "categories": {"nope": OLD_REVIEW}})):
            with self.subTest(text=text[:40]), TemporaryDirectory() as tmp:
                omh_home, hermes_home = _homes(Path(tmp))
                path = _write(omh_home, text)
                result = migrate_review_split(omh_home, hermes_home)
                self.assertEqual(result["status"], "not_needed")
                self.assertEqual(review_split_line(result), "")
                self.assertEqual(path.read_text(encoding="utf-8"), text)

    def test_a_symlinked_document_is_never_written_through_or_replaced(self) -> None:
        with TemporaryDirectory() as tmp:
            omh_home, hermes_home = _homes(Path(tmp))
            target = _write(omh_home, {"review": OLD_REVIEW}).rename(Path(tmp) / "dotfiles-chains.json")
            link = _chains_path(omh_home)
            link.symlink_to(target)
            before = target.read_bytes()
            result = migrate_review_split(omh_home, hermes_home)
            self.assertEqual(result["status"], "symlink")
            self.assertTrue(link.is_symlink())
            self.assertEqual(target.read_bytes(), before)
            self.assertFalse(Path(str(link) + REVIEW_SPLIT_BACKUP_SUFFIX).exists())
            self.assertIn("is a symbolic link", review_split_line(result))

    def test_a_symlink_to_a_document_without_review_says_nothing(self) -> None:
        with TemporaryDirectory() as tmp:
            omh_home, hermes_home = _homes(Path(tmp))
            target = _write(omh_home, {"quick": [{"model": "deepseek-flash"}]}).rename(Path(tmp) / "dotfiles.json")
            _chains_path(omh_home).symlink_to(target)
            result = migrate_review_split(omh_home, hermes_home)
            self.assertEqual((result["status"], review_split_line(result)), ("not_needed", ""))

    @unittest.skipIf(os.name == "nt", "POSIX file modes")
    def test_the_write_keeps_the_file_mode_and_the_backup_matches_it(self) -> None:
        with TemporaryDirectory() as tmp:
            omh_home, hermes_home = _homes(Path(tmp))
            path = _write(omh_home, {"review": OLD_REVIEW})
            path.chmod(0o600)
            self.assertEqual(migrate_review_split(omh_home, hermes_home)["status"], "migrated")
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(Path(str(path) + REVIEW_SPLIT_BACKUP_SUFFIX).stat().st_mode), 0o600)

    def test_an_existing_backup_is_the_older_original_and_is_kept(self) -> None:
        with TemporaryDirectory() as tmp:
            omh_home, hermes_home = _homes(Path(tmp))
            path = _write(omh_home, {"review": OLD_REVIEW})
            before = path.read_bytes()
            backup = Path(str(path) + REVIEW_SPLIT_BACKUP_SUFFIX)
            backup.write_text("older\n", encoding="utf-8")
            result = migrate_review_split(omh_home, hermes_home)
            self.assertEqual(result["status"], "migrated")
            self.assertEqual(backup.read_text(encoding="utf-8"), "older\n")
            extra = Path(result["backup"])
            self.assertNotEqual(extra, backup)
            self.assertTrue(extra.name.startswith(backup.name + "."))
            self.assertEqual(extra.read_bytes(), before)
            self.assertEqual([p.name for p in path.parent.iterdir() if p.name.endswith(".tmp")], [])

    def test_a_concurrent_write_is_not_lost(self) -> None:
        with TemporaryDirectory() as tmp:
            omh_home, hermes_home = _homes(Path(tmp))
            path = _write(omh_home, {"review": OLD_REVIEW})
            theirs = json.dumps({"schema_version": SCHEMA, "categories": {"review": OLD_REVIEW[:1]}}) + "\n"
            real_shaped = migrate_review_split.__globals__["entitlement_shaped_chain"]

            def write_meanwhile(*args, **kwargs):
                path.write_text(theirs, encoding="utf-8")
                return real_shaped(*args, **kwargs)

            _record_providers(omh_home, {"og": "gateway"})
            with patch("omh.commands.model_chains.entitlement_shaped_chain", side_effect=write_meanwhile):
                result = migrate_review_split(omh_home, hermes_home)
            self.assertEqual(result["status"], "write_failed")
            self.assertIn("changed while", result["reason"])
            self.assertEqual(path.read_text(encoding="utf-8"), theirs)

    def test_a_local_only_machine_gets_its_review_deep_chain_as_review_wide(self) -> None:
        local = [{"model": "qwen3-coder:30b", "reasoning_effort": "high"}]
        with TemporaryDirectory() as tmp:
            omh_home, hermes_home = _homes(Path(tmp))
            path = _write(omh_home, {"review": local, "quick": [{"model": "qwen3:8b"}]})
            result = migrate_review_split(omh_home, hermes_home)
            self.assertEqual(result["status"], "migrated")
            document = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(document["categories"]["review-deep"], local)
            self.assertEqual(document["categories"]["review-wide"], local)
            self.assertIn("every chain you set runs on a local model", review_split_line(result))

    def test_the_line_is_localized_on_request(self) -> None:
        result = {"status": "migrated", "path": "/x", "moved": {"review-deep": "a:high", "review-wide": "b:high"}}
        self.assertTrue(review_split_line(result, "ko").startswith("모델 체인: 기존 `review` 체인은 이제 review-deep입니다"))
        self.assertTrue(review_split_line(result, "ja").startswith("モデルチェーン:"))
        self.assertTrue(review_split_line(result, "zh").startswith("模型链:"))


class MigrationSurfaceTests(_NoAmbientProviders):
    def test_show_migrates_prints_one_line_then_the_chains(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            omh_home, _hermes_home = _homes(root)
            _write(omh_home, {"review": OLD_REVIEW})
            status, stdout, stderr = run_cli(_base(root) + ["model-chains", "show"], output_json=False)
            self.assertEqual((status, stderr), (0, ""))
            lines = stdout.splitlines()
            self.assertTrue(lines[0].startswith("Model chains: your `review` chain is now review-deep"))
            self.assertIn("  review-deep: gpt-6.2-sol:xhigh, claude-opus-5-5:xhigh, gemini-4-neon:xhigh (override)", lines)
            self.assertIn("  review-wide: gemini-4-neon:high, claude-opus-5-6:high", lines)
            status, stdout, _ = run_cli(_base(root) + ["model-chains", "show"], output_json=False)
            self.assertFalse(stdout.startswith("Model chains:"))

    def test_show_json_carries_the_migration_record(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            omh_home, _hermes_home = _homes(root)
            _write(omh_home, {"review": OLD_REVIEW})
            status, stdout, stderr = run_cli(_base(root) + ["model-chains", "show", "--json"], output_json=False)
            self.assertEqual((status, stderr), (0, ""))
            payload = json.loads(stdout)
            self.assertEqual(payload["migration"]["status"], "migrated")
            self.assertEqual(payload["migration"]["removed"], ["review"])
            status, stdout, _ = run_cli(_base(root) + ["model-chains", "show", "--json"], output_json=False)
            self.assertNotIn("migration", json.loads(stdout))

    def test_set_accepts_review_and_writes_review_deep(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            omh_home, _hermes_home = _homes(root)
            status, stdout, stderr = run_cli(
                _base(root) + ["model-chains", "set", "review", "claude-opus-5-5:max, gpt-6.2-sol:xhigh"],
                output_json=False)
            self.assertEqual((status, stderr), (0, ""))
            self.assertIn("review-deep: claude-opus-5-5:max, gpt-6.2-sol:xhigh (override)", stdout)
            document = json.loads(_chains_path(omh_home).read_text(encoding="utf-8"))
            self.assertEqual(set(document["categories"]), {"review-deep"})
            status, _stdout, stderr = run_cli(_base(root) + ["model-chains", "set", "review", "--clear"],
                                              output_json=False)
            self.assertEqual((status, stderr), (0, ""))
            self.assertEqual(json.loads(_chains_path(omh_home).read_text(encoding="utf-8"))["categories"], {})

    def test_set_on_an_unmigrated_document_migrates_first(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            omh_home, _hermes_home = _homes(root)
            _write(omh_home, {"review": OLD_REVIEW})
            status, stdout, stderr = run_cli(
                _base(root) + ["model-chains", "set", "review-wide", "kimi-k3.1-pro:high"], output_json=False)
            self.assertEqual((status, stderr), (0, ""))
            self.assertTrue(stdout.startswith("Model chains: your `review` chain is now review-deep"))
            document = json.loads(_chains_path(omh_home).read_text(encoding="utf-8"))
            self.assertEqual(document["categories"]["review-deep"], OLD_REVIEW)
            self.assertEqual(document["categories"]["review-wide"], [{"model": "kimi-k3.1-pro", "reasoning_effort": "high"}])
            self.assertNotIn("review", document["categories"])

    def test_the_interview_migrates_before_it_walks(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            omh_home, _hermes_home = _homes(root)
            _write(omh_home, {"review": OLD_REVIEW})
            with (patch("omh.commands.model_chains._stdin_is_tty", return_value=True),
                  patch("builtins.input", return_value="")):
                status, stdout, stderr = run_cli(_base(root) + ["model-chains", "interview"], output_json=False)
            self.assertEqual((status, stderr), (0, ""))
            self.assertIn("Model chains: your `review` chain is now review-deep", stdout)
            self.assertIn("[review-deep]", stdout)
            self.assertIn("[review-wide]", stdout)
            self.assertNotIn("[review]", stdout)
            document = json.loads(_chains_path(omh_home).read_text(encoding="utf-8"))
            self.assertEqual(set(document["categories"]), {"review-deep"})

    def _after_update(self, root: Path, stale: list[tuple[str, Path]], code: int = 0,
                      payload: dict | None = None) -> tuple[dict | None, str]:
        from omh.commands.setup import _migrate_review_split_after_restart

        args = argparse.Namespace(omh_home=str(root / ".omh"), hermes_home=str(root / ".hermes"), language=None)
        stdout = io.StringIO()
        with patch("omh.maintenance.hermes_gateway.stale_running_gateways", return_value=stale), redirect_stdout(stdout):
            migration = _migrate_review_split_after_restart(args, code=code, payload=payload or {}, profile_results=[])
        return migration, stdout.getvalue()

    def test_update_defers_the_write_while_a_gateway_runs_the_old_plugin(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            omh_home, _hermes_home = _homes(root)
            path = _write(omh_home, {"review": OLD_REVIEW})
            before = path.read_bytes()
            migration, printed = self._after_update(root, [("default", root / ".hermes")])
            self.assertEqual(migration["status"], "deferred")
            self.assertEqual(path.read_bytes(), before)
            self.assertFalse(Path(str(path) + REVIEW_SPLIT_BACKUP_SUFFIX).exists())
            self.assertEqual(printed.count("\n"), 1)
            self.assertIn("next `omh update` or `omh model-chains` run moves it", printed)
            overrides, status = load_mixture_chain_overrides(omh_home)
            self.assertEqual((status, set(overrides)), ("applied", {"review-deep"}))

    def test_update_writes_once_no_gateway_runs_the_old_plugin(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            omh_home, _hermes_home = _homes(root)
            path = _write(omh_home, {"review": OLD_REVIEW})
            migration, printed = self._after_update(root, [])
            self.assertEqual(migration["status"], "migrated")
            self.assertTrue(printed.startswith("Model chains: your `review` chain is now review-deep"))
            self.assertEqual(set(json.loads(path.read_text(encoding="utf-8"))["categories"]), {"review-deep"})
            self.assertTrue(Path(str(path) + REVIEW_SPLIT_BACKUP_SUFFIX).exists())
            again, printed = self._after_update(root, [])
            self.assertEqual((again["status"], printed), ("not_needed", ""))

    def test_set_json_carries_the_migration_record(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            omh_home, _hermes_home = _homes(root)
            _write(omh_home, {"review": OLD_REVIEW})
            status, stdout, stderr = run_cli(
                _base(root) + ["model-chains", "set", "quick", "deepseek-flash:low", "--json"], output_json=False)
            self.assertEqual((status, stderr), (0, ""))
            self.assertEqual(json.loads(stdout)["migration"]["status"], "migrated")

    def test_show_speaks_the_requested_language(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            omh_home, _hermes_home = _homes(root)
            _write(omh_home, {"review": OLD_REVIEW})
            with patch.dict(os.environ, {"OMH_LANG": "ko"}):
                status, stdout, _stderr = run_cli(_base(root) + ["model-chains", "show"], output_json=False)
            self.assertEqual(status, 0)
            self.assertTrue(stdout.startswith("모델 체인: 기존 `review` 체인은 이제 review-deep입니다"))

class ReviewSplitGateTests(_NoAmbientProviders):
    """`omh update` and every `omh model-chains` command share one gate: nothing is written a live plugin cannot read."""

    def test_the_gate_names_an_installed_plugin_without_the_split_reader(self) -> None:
        with TemporaryDirectory() as tmp:
            omh_home, hermes_home = _homes(Path(tmp))
            self.assertEqual(review_split_gate(omh_home, hermes_home), "")
            _install_plugin(hermes_home, split_reader=True)
            self.assertEqual(review_split_gate(omh_home, hermes_home), "")
            _install_plugin(hermes_home, split_reader=False)
            self.assertIn("older than the review split", review_split_gate(omh_home, hermes_home))
            with patch("omh.maintenance.hermes_gateway.stale_running_gateways",
                       return_value=[("default", hermes_home)]):
                _install_plugin(hermes_home, split_reader=True)
                self.assertIn("still runs the old OMH plugin", review_split_gate(omh_home, hermes_home))

    def test_the_gate_reads_every_bot_profile_plugin(self) -> None:
        with TemporaryDirectory() as tmp:
            omh_home, hermes_home = _homes(Path(tmp))
            _install_plugin(hermes_home, split_reader=True)
            profile = hermes_home / "profiles" / "bot"
            profile.mkdir(parents=True)
            (profile / "config.yaml").write_text("model: x\n", encoding="utf-8")
            _install_plugin(profile, split_reader=False)
            self.assertEqual(review_split_gate(omh_home, hermes_home),
                             "the OMH plugin in bot is older than the review split")

    def test_show_never_writes_while_an_old_plugin_is_installed(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            omh_home, hermes_home = _homes(root)
            _install_plugin(hermes_home, split_reader=False)
            path = _write(omh_home, {"review": OLD_REVIEW})
            before = path.read_bytes()
            status, stdout, stderr = run_cli(_base(root) + ["model-chains", "show"], output_json=False)
            self.assertEqual((status, stderr), (0, ""))
            self.assertTrue(stdout.startswith("Model chains: your `review` chain was not split yet: "))
            self.assertIn("  review-deep: gpt-6.2-sol:xhigh, claude-opus-5-5:xhigh, gemini-4-neon:xhigh (override)",
                          stdout.splitlines())
            self.assertEqual(path.read_bytes(), before)
            self.assertFalse(Path(str(path) + REVIEW_SPLIT_BACKUP_SUFFIX).exists())
            _install_plugin(hermes_home, split_reader=True)
            status, stdout, _stderr = run_cli(_base(root) + ["model-chains", "show"], output_json=False)
            self.assertTrue(stdout.startswith("Model chains: your `review` chain is now review-deep"))

    def test_set_writes_only_the_named_category_and_warns_while_an_old_plugin_is_installed(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            omh_home, hermes_home = _homes(root)
            _install_plugin(hermes_home, split_reader=False)
            path = _write(omh_home, {"review": OLD_REVIEW})
            status, _stdout, stderr = run_cli(
                _base(root) + ["model-chains", "set", "quick", "deepseek-flash:low"], output_json=False)
            self.assertEqual((status, stderr), (0, ""))
            self.assertEqual(set(json.loads(path.read_text(encoding="utf-8"))["categories"]), {"review", "quick"})
            status, _stdout, stderr = run_cli(
                _base(root) + ["model-chains", "set", "review-deep", "claude-opus-5-5:max"], output_json=False)
            self.assertEqual(status, 0)
            self.assertIn("warning: the OMH plugin in default is older than the review split", stderr)
            categories = json.loads(path.read_text(encoding="utf-8"))["categories"]
            self.assertEqual(set(categories), {"review-deep", "quick"})

    def test_set_clear_on_review_or_review_deep_removes_the_old_key_too(self) -> None:
        for name in ("review", "review-deep"):
            with self.subTest(name=name), TemporaryDirectory() as tmp:
                root = Path(tmp)
                omh_home, hermes_home = _homes(root)
                _install_plugin(hermes_home, split_reader=False)
                path = _write(omh_home, {"review": OLD_REVIEW, "review-deep": OLD_REVIEW[:1]})
                status, _stdout, _stderr = run_cli(_base(root) + ["model-chains", "set", name, "--clear"],
                                                   output_json=False)
                self.assertEqual(status, 0)
                self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["categories"], {})

    def test_update_defers_after_a_failed_run_or_a_hermes_managed_plugin(self) -> None:
        for code, payload in ((1, {}), (0, {"plugin_bundle": {"status": "host_managed"}})):
            with self.subTest(code=code, payload=payload), TemporaryDirectory() as tmp:
                root = Path(tmp)
                omh_home, _hermes_home = _homes(root)
                path = _write(omh_home, {"review": OLD_REVIEW})
                before = path.read_bytes()
                migration, printed = MigrationSurfaceTests._after_update(self, root, [], code=code, payload=payload)
                self.assertEqual(migration["status"], "deferred")
                self.assertEqual(path.read_bytes(), before)
                self.assertIn("was not split yet", printed)

    def test_the_picker_drops_the_old_name_of_a_category_it_changes(self) -> None:
        document = {"schema_version": SCHEMA, "categories": {"review": OLD_REVIEW}}
        composed = compose_override_document(document, {"review-deep": HERMES_MIXTURE_CATEGORY_CHAINS["review-deep"]})
        self.assertEqual(composed["categories"], {})
        composed = compose_override_document(document, {"review-deep": (("claude-opus-5-5", "max"),)})
        self.assertEqual(composed["categories"], {"review-deep": [{"model": "claude-opus-5-5", "reasoning_effort": "max"}]})


class UpdateChangeNoteTests(_NoAmbientProviders):
    def test_a_baseline_that_names_review_compares_as_review_deep(self) -> None:
        previous = {"model_chains": {"review": [["gpt-6.2-sol", "xhigh"], ["claude-opus-5-5", "xhigh"],
                                                ["kimi-k3.1-pro", "xhigh"]]}}
        current = {"model_chains": {"review-deep": [["gpt-6.2-sol", "xhigh"], ["claude-opus-5-5", "xhigh"]],
                                    "review-wide": [["gemini-4-neon", "high"], ["claude-opus-5-5", "high"]]}}
        with TemporaryDirectory() as tmp:
            omh_home, hermes_home = _homes(Path(tmp))
            paths = OmhPaths(omh_home=omh_home, hermes_home=hermes_home)
            rows = {row["category"]: row for row in _model_chain_changes(previous, current, paths)}
        self.assertEqual(set(rows), {"review-deep", "review-wide"})
        self.assertEqual(rows["review-deep"]["before"][-1], ["kimi-k3.1-pro", "xhigh"])
        self.assertEqual(rows["review-wide"]["before"], [])


if __name__ == "__main__":
    unittest.main()
