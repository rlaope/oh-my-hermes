"""Contract tests for per-family capability enable/disable.

The routing cases here are the point of the feature, not decoration. Before it
existed, "메모리 기능 꺼줘" dispatched into `memory-sync` -- the workflow that
WRITES memory -- at score 28. A confident wrong dispatch is worse than a miss,
so both the positive routes and the overroute guards are locked.
"""

from __future__ import annotations

from argparse import Namespace
from contextlib import redirect_stdout
import io
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from _platform_support import requires_enforced_file_lock
from omh.capabilities import toggles
from omh.capabilities.toggles import (
    CAPABILITY_POLICY_SCHEMA_VERSION,
    CapabilityPolicyError,
    build_capability_policy,
    disabled_family_ids,
    disabled_family_workflows,
    enabled_workflow_names,
    family_is_enabled,
    normalize_family_id,
    read_capability_policy,
    retained_core_skills,
    toggleable_family_ids,
    write_capability_policy,
)
from omh.capabilities.families import capability_family_projection
from omh.commands import capability_policy
from omh.install.config_adapter import disabled_skills, read_config
from omh.maintenance.auto_resume_state import read_auto_resume_mode, write_auto_resume_mode
from omh.maintenance.update_check_state import read_update_check_policy, write_update_check_policy
from omh.paths import resolve_paths
from omh.profiles.setup import write_setup_profile
from omh.routing.chat import route_chat_message
from omh.skills.catalog import CORE_SKILLS, installable_skill_names
from omh.system import local_store
from omh.workflows.memory import read_project_memory_policy
from _route_owner import route_owner


def save_while_another_saves(save, other) -> None:
    """Run `save`; when it is about to write, `other` saves too and gets a third of a second to finish.

    A thread stands for the second process: every `file_lock` opens its own handle, so the two exclude each other
    alike. With a lock around read and write `other` has to wait, so the hold ends by itself.
    """
    write = local_store.atomic_write_text
    second = threading.Thread(target=other)

    def held(*args, **kwargs):
        if second.ident is None:
            second.start()
            second.join(0.3)
        return write(*args, **kwargs)

    with mock.patch.object(local_store, "atomic_write_text", held):
        save()
        second.join(30)


class _PathsMixin:
    def _paths(self, root: Path):
        paths = resolve_paths(root / ".omh", root / ".hermes")
        paths.setup_profile_path.parent.mkdir(parents=True, exist_ok=True)
        return paths


class CapabilityFamilyIdentityTests(unittest.TestCase):
    def test_the_six_ids_are_derived_from_the_family_table(self) -> None:
        projection = capability_family_projection()
        self.assertEqual(list(toggleable_family_ids()), list(projection["family_order"]))

    def test_labels_and_short_aliases_resolve_to_canonical_ids(self) -> None:
        self.assertEqual(normalize_family_id("retain_knowledge"), "retain_knowledge")
        self.assertEqual(normalize_family_id("Retain knowledge"), "retain_knowledge")
        self.assertEqual(normalize_family_id("memory"), "retain_knowledge")
        self.assertEqual(normalize_family_id("coding"), "delegate_coding_and_ship")
        self.assertEqual(normalize_family_id("retain-knowledge"), "retain_knowledge")

    def test_an_unknown_family_names_every_valid_id_instead_of_guessing(self) -> None:
        with self.assertRaises(CapabilityPolicyError) as caught:
            normalize_family_id("memries")
        message = str(caught.exception)
        for family_id in toggleable_family_ids():
            self.assertIn(family_id, message)

    def test_an_empty_family_is_refused(self) -> None:
        with self.assertRaises(CapabilityPolicyError):
            normalize_family_id("")


class CapabilityPolicyShapeTests(unittest.TestCase):
    def test_absent_policy_means_every_family_is_offered(self) -> None:
        policy = build_capability_policy()
        self.assertEqual(policy["schema_version"], CAPABILITY_POLICY_SCHEMA_VERSION)
        self.assertEqual(policy["disabled_families"], [])
        self.assertEqual(sorted(policy["enabled_families"]), sorted(toggleable_family_ids()))

    def test_every_persisted_value_is_a_scalar_or_a_list_of_scalars(self) -> None:
        # A nested dict or a float here is dropped by the setup-profile
        # correct/restore path, which would silently lose the disable list.
        for key, value in build_capability_policy(["memory"]).items():
            with self.subTest(key=key):
                if isinstance(value, list):
                    self.assertTrue(all(isinstance(item, str) for item in value))
                else:
                    self.assertIsInstance(value, (str, bool, int))
                    self.assertNotIsInstance(value, float)

    def test_the_policy_is_deterministic_and_order_independent(self) -> None:
        first = build_capability_policy(["memory", "coding"])
        second = build_capability_policy(["coding", "memory"])
        self.assertEqual(first, second)
        self.assertEqual(first, build_capability_policy(["memory", "coding", "memory"]))

    def test_disabling_names_the_family_and_leaves_the_rest_enabled(self) -> None:
        policy = build_capability_policy(["memory"])
        self.assertEqual(disabled_family_ids(policy), ("retain_knowledge",))
        self.assertFalse(family_is_enabled(policy, "retain_knowledge"))
        self.assertTrue(family_is_enabled(policy, "delegate_coding_and_ship"))


class CapabilityPolicyEnforcementTests(unittest.TestCase):
    def test_disabling_memory_withholds_exactly_the_memory_workflows(self) -> None:
        policy = build_capability_policy(["retain_knowledge"])
        self.assertEqual(
            disabled_family_workflows(policy),
            ("decision-recall", "memory-new", "memory-sync", "wiki"),
        )

    def test_core_skills_survive_every_possible_disable(self) -> None:
        policy = build_capability_policy(toggleable_family_ids())
        enabled = set(enabled_workflow_names(policy))
        for skill in CORE_SKILLS:
            with self.subTest(skill=skill):
                self.assertIn(skill, enabled)
        self.assertEqual(set(retained_core_skills()), set(CORE_SKILLS))

    def test_disabling_nothing_offers_the_whole_catalog(self) -> None:
        self.assertEqual(
            set(enabled_workflow_names(build_capability_policy())),
            set(installable_skill_names()),
        )

    def test_a_withheld_workflow_is_never_also_offered(self) -> None:
        policy = build_capability_policy(["retain_knowledge"])
        offered = set(enabled_workflow_names(policy))
        for name in disabled_family_workflows(policy):
            with self.subTest(workflow=name):
                self.assertNotIn(name, offered)


class CapabilityPolicyPersistenceTests(_PathsMixin, unittest.TestCase):
    def test_round_trip_through_the_setup_profile(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._paths(Path(tmp))
            write_setup_profile(paths)
            self.assertEqual(disabled_family_ids(read_capability_policy(paths)), ())
            write_capability_policy(paths, ["memory"])
            self.assertEqual(disabled_family_ids(read_capability_policy(paths)), ("retain_knowledge",))

    def test_writing_the_policy_preserves_every_other_profile_field(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._paths(Path(tmp))
            before = write_setup_profile(paths)
            write_capability_policy(paths, ["memory"])
            after = json.loads(paths.setup_profile_path.read_text(encoding="utf-8"))
            for key, value in before.items():
                if key == "capability_policy":
                    continue
                with self.subTest(key=key):
                    self.assertEqual(after[key], value)

    def test_a_missing_profile_reads_as_all_enabled_rather_than_raising(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._paths(Path(tmp))
            self.assertEqual(disabled_family_ids(read_capability_policy(paths)), ())

    def test_a_hand_edited_contradiction_resolves_in_favour_of_the_disable_list(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._paths(Path(tmp))
            write_setup_profile(paths)
            profile = json.loads(paths.setup_profile_path.read_text(encoding="utf-8"))
            profile["capability_policy"] = {
                "schema_version": CAPABILITY_POLICY_SCHEMA_VERSION,
                "disabled_families": ["retain_knowledge"],
                # Contradicts the disable list on purpose.
                "enabled_families": list(toggleable_family_ids()),
            }
            paths.setup_profile_path.write_text(json.dumps(profile), encoding="utf-8")
            policy = read_capability_policy(paths)
            self.assertEqual(disabled_family_ids(policy), ("retain_knowledge",))
            self.assertNotIn("retain_knowledge", policy["enabled_families"])

    def test_an_unknown_family_in_a_hand_edited_file_is_ignored(self) -> None:
        self.assertEqual(disabled_family_ids({"disabled_families": ["not_a_family"]}), ())


@requires_enforced_file_lock
class SetupProfileWritersTests(_PathsMixin, unittest.TestCase):
    """Two OMH commands save another choice in setup-profile.json at once. Mutation: read before the lock."""

    def test_every_writer_keeps_what_another_saved_just_before_its_write(self) -> None:
        writers = {
            "auto_resume": lambda paths: write_auto_resume_mode(paths.omh_home, "off"),
            "update_check": lambda paths: write_update_check_policy(paths, mode="notify"),
            "capability_policy": lambda paths: write_capability_policy(paths, ["memory"]),
            "org_rule_source_policy": lambda paths: toggles.write_org_rule_source_policy(paths, enabled=True),
            "default_build_owner_policy": lambda paths: toggles.write_default_build_owner_policy(paths, "codex"),
            "memory_policy": lambda paths: write_setup_profile(paths, memory_mode="off"),
        }
        for key, save in writers.items():
            other_key = "auto_resume" if key != "auto_resume" else "org_rule_source_policy"
            for stored in (True, False):
                with self.subTest(writer=key, stored=stored), tempfile.TemporaryDirectory() as tmp:
                    paths, alone = self._paths(Path(tmp)), self._paths(Path(tmp) / "alone")
                    if stored:
                        write_setup_profile(paths)
                    save_while_another_saves(lambda: save(paths), lambda: writers[other_key](paths))
                    both = json.loads(paths.setup_profile_path.read_text(encoding="utf-8"))
                    save(alone)
                    writers[other_key](alone)
                    expected = json.loads(alone.setup_profile_path.read_text(encoding="utf-8"))
                    for name in (key, other_key):
                        self.assertEqual(both.get(name), expected[name], name)

    def test_on_an_empty_home_setup_and_a_choice_both_hold_in_either_order(self) -> None:
        steps = [write_setup_profile, lambda paths: write_auto_resume_mode(paths.omh_home, "off"),
                 lambda paths: write_update_check_policy(paths, mode="notify")]
        for order in (steps, steps[::-1]):
            with self.subTest(setup_first=order is steps), tempfile.TemporaryDirectory() as tmp:
                paths = self._paths(Path(tmp))
                for step in order:
                    step(paths)
                self.assertEqual(read_auto_resume_mode(paths.omh_home), "off")
                self.assertEqual(read_update_check_policy(paths)["mode"], "notify")
                stored = json.loads(paths.setup_profile_path.read_text(encoding="utf-8"))
                self.assertEqual(stored["schema_version"], "setup_profile/v1")

    def test_a_held_profile_leaves_the_hermes_config_alone_too(self) -> None:
        """Mutation: hide the skills in config.yaml before the profile is locked."""
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._paths(Path(tmp))
            paths.hermes_config_path.parent.mkdir(parents=True, exist_ok=True)
            paths.hermes_config_path.write_text("display:\n  skin: ares\n", encoding="utf-8")
            args = Namespace(omh_home=str(paths.omh_home), hermes_home=str(paths.hermes_home), family="retain_knowledge",
                             hide_in_hermes=True)
            said = io.StringIO()
            with (mock.patch.object(local_store, "_acquire_os_file_lock", side_effect=local_store.FileLockTimeout("held")),
                  redirect_stdout(said)):
                status = capability_policy.cmd_capability_policy_disable(args)
            self.assertEqual(paths.hermes_config_path.read_text(encoding="utf-8"), "display:\n  skin: ares\n")
            self.assertEqual((status, said.getvalue()), (2, "held\n"))

    def test_a_family_switched_both_ways_at_once_shows_what_the_profile_says(self) -> None:
        """Mutation: decide that nothing changes before the profile is locked: the skills follow one command, the setting the other."""
        switches = {
            "disable": (capability_policy.cmd_capability_policy_disable, {"hide_in_hermes": True}),
            "enable": (capability_policy.cmd_capability_policy_enable, {"unhide_in_hermes": True}),
        }
        for first, second in (("disable", "enable"), ("enable", "disable")):
            with self.subTest(first=first), tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()):
                paths, ended = self._paths(Path(tmp)), []

                def switch(name):
                    command, sync = switches[name]
                    ended.append(command(Namespace(omh_home=str(paths.omh_home), hermes_home=str(paths.hermes_home),
                                                   family="retain_knowledge", **sync)))

                switch(second)  # so the second command finds nothing to change
                save_while_another_saves(lambda: switch(first), lambda: switch(second))
                hidden = set(disabled_skills(read_config(paths.hermes_config_path)))
                enabled = family_is_enabled(read_capability_policy(paths), "retain_knowledge")
                self.assertEqual(ended, [0, 0, 0])
                self.assertEqual("omh-wiki" in hidden, not enabled)

    def test_a_setup_rerun_keeps_a_memory_mode_chosen_meanwhile(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._paths(Path(tmp))
            write_setup_profile(paths)
            save_while_another_saves(lambda: write_setup_profile(paths, memory_mode="off"),
                                     lambda: write_setup_profile(paths, default_executor="codex"))
            stored = json.loads(paths.setup_profile_path.read_text(encoding="utf-8"))
            self.assertEqual((stored["memory_mode"], stored["default_executor"]), ("off", "codex"))

    def test_mode_and_interval_saved_at_once_both_hold(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._paths(Path(tmp))
            save_while_another_saves(lambda: write_update_check_policy(paths, mode="notify"),
                                     lambda: write_update_check_policy(paths, interval_hours=6))
            policy = read_update_check_policy(paths)
            self.assertEqual((policy["mode"], policy["interval_hours"]), ("notify", 6.0))

    def test_two_families_switched_at_once_are_both_switched(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._paths(Path(tmp))
            write_capability_policy(paths, ["learn_and_gather"])

            def switch(command, family):
                args = Namespace(omh_home=str(paths.omh_home), hermes_home=str(paths.hermes_home), family=family)
                return lambda: command(args)

            with redirect_stdout(io.StringIO()):
                save_while_another_saves(switch(capability_policy.cmd_capability_policy_disable, "retain_knowledge"),
                                         switch(capability_policy.cmd_capability_policy_enable, "learn_and_gather"))
            self.assertEqual(disabled_family_ids(read_capability_policy(paths)), ("retain_knowledge",))


class MemoryFamilyEnforcementTests(_PathsMixin, unittest.TestCase):
    """Disabling `retain_knowledge` must stop memory, not just hide it."""

    def test_disabling_the_family_turns_capture_and_recall_off(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._paths(Path(tmp))
            write_setup_profile(paths)
            enabled = read_project_memory_policy(paths)
            self.assertTrue(enabled["capture_enabled"])
            self.assertTrue(enabled["recall_enabled"])

            write_capability_policy(paths, ["retain_knowledge"])
            disabled = read_project_memory_policy(paths)
            self.assertEqual(disabled["mode"], "off")
            self.assertFalse(disabled["capture_enabled"])
            self.assertFalse(disabled["recall_enabled"])

    def test_re_enabling_restores_the_previous_behaviour(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._paths(Path(tmp))
            write_setup_profile(paths)
            write_capability_policy(paths, ["retain_knowledge"])
            write_capability_policy(paths, [])
            restored = read_project_memory_policy(paths)
            # The profile named no mode, so re-enabling returns to the default.
            self.assertEqual(restored["mode"], "auto-safe")
            self.assertTrue(restored["capture_enabled"])

    def test_disabling_a_different_family_leaves_memory_alone(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._paths(Path(tmp))
            write_setup_profile(paths)
            write_capability_policy(paths, ["create_materials_and_visuals"])
            self.assertTrue(read_project_memory_policy(paths)["capture_enabled"])


class CapabilityToggleRoutingTests(unittest.TestCase):
    def test_turning_a_family_off_reaches_the_toggle_skill(self) -> None:
        for message in (
            "메모리 기능 꺼줘",
            "메모리 관리 비활성화해줘",
            "메모리 비활성화",
            "turn off memory",
            "disable memory",
            "disable coding orchestration",
            "코딩 오케스트레이션 비활성화",
            "turn off research",
        ):
            with self.subTest(message=message):
                self.assertEqual(route_chat_message(message)["selected_skill"], "capability-toggle")

    def test_turning_a_family_back_on_reaches_the_toggle_skill(self) -> None:
        for message in ("turn on memory", "enable memory", "메모리 기능 켜줘", "메모리 활성화"):
            with self.subTest(message=message):
                self.assertEqual(route_chat_message(message)["selected_skill"], "capability-toggle")

    def test_a_disable_request_is_not_read_as_an_enable_request(self) -> None:
        # `비활성화` contains `활성화`; without the containment fix both states
        # matched and the contradiction guard refused a perfectly clear message.
        route = route_chat_message("메모리 관리 비활성화해줘")
        self.assertEqual(route["selected_skill"], "capability-toggle")
        self.assertIn("disable", route["reason"])

    def test_the_memory_write_workflows_keep_their_own_requests(self) -> None:
        # The regression this feature exists to prevent, in both directions.
        # Shortlist-first: this asks, with memory-new leading the shortlist.
        self.assertEqual(route_owner(route_chat_message("capture this decision to memory"), allow_clarify=True), "memory-new")
        self.assertEqual(route_chat_message("memory-sync")["selected_skill"], "memory-sync")

    def test_a_toggle_in_the_users_own_product_is_not_a_capability_change(self) -> None:
        for message in (
            "add a dark mode toggle to my app",
            "내 앱에 다크모드 토글 추가해줘",
            "disable the feature flag in my product",
        ):
            with self.subTest(message=message):
                self.assertNotEqual(route_chat_message(message)["selected_skill"], "capability-toggle")

    def test_turning_off_something_that_is_not_a_capability_family_is_not_claimed(self) -> None:
        # These shared their scoring tokens with a "turn off memory" trigger and
        # dispatched here until that trigger was removed.
        for message in (
            "turn off the lights",
            "turn off my laptop",
            "turn off notifications",
            "turn off wifi",
        ):
            with self.subTest(message=message):
                self.assertNotEqual(route_chat_message(message)["selected_skill"], "capability-toggle")

    def test_a_bare_product_token_opens_the_product_itself(self) -> None:
        # This asserted `workflow-learning` while triggers matched in both
        # directions. That skill's only `omh` triggers are negative-usage
        # phrases - "did not use OMH", "OMH was not used", "OMH 안 썼어" - and the
        # bare word is a substring of all three, so it collected +6 apiece and
        # typing the product's own name opened "record a missed-route
        # improvement candidate". `oh-my-hermes` carries a real bare `omh`
        # trigger and is where the word belongs.
        self.assertEqual(route_chat_message("omh")["selected_skill"], "oh-my-hermes")


if __name__ == "__main__":
    unittest.main()
