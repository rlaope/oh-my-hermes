"""Tests for #4078: opt-in Hermes skills.disabled sync and reconcile savings hints."""

from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from _local_package import load_local_package

load_local_package()

from omh.cli import main as cli_main  # noqa: E402
from omh.install.config_adapter import (  # noqa: E402
    disabled_skills,
    ensure_disabled_skills,
    external_dirs,
    read_config,
    remove_disabled_skills,
)
from omh.install.installer import (  # noqa: E402
    install_skill_pack,
    reconcile_skill_profile,
    skill_footprint_reconcile_hint,
)
from omh.maintenance.advisory import check_skill_profile_reconcile_hint  # noqa: E402
from omh.maintenance.doctor import doctor_ok, run_doctor, run_doctor_advisories  # noqa: E402
from omh.paths import resolve_paths  # noqa: E402
from omh.skills.catalog import CORE_SKILLS  # noqa: E402
from omh.install.installer import skill_directory_name  # noqa: E402


MEMORY_HERMES_SKILLS = [
    "omh-decision-recall",
    "omh-memory-new",
    "omh-memory-sync",
    "omh-wiki",
]


def _run_cli(omh_home: Path, hermes_home: Path, *argv: str) -> tuple[int, str]:
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = cli_main(["--omh-home", str(omh_home), "--hermes-home", str(hermes_home), *argv])
    return code, buf.getvalue()


class DisabledSkillsConfigAdapterTests(unittest.TestCase):
    def test_round_trip_preserves_external_dirs_and_user_disabled_skills(self) -> None:
        initial = (
            "version: 1\n"
            "skills:\n"
            "  external_dirs:\n"
            "    - /tmp/omh/skills\n"
            "  disabled:\n"
            "    - custom-user-skill\n"
            "\n"
            "memory:\n"
            "  provider: omh\n"
        )
        added = ensure_disabled_skills(initial, ["omh-wiki", "omh-memory-new", "hermes-agent"])
        self.assertTrue(added.changed)
        self.assertEqual(external_dirs(added.text), ["/tmp/omh/skills"])
        self.assertEqual(
            disabled_skills(added.text),
            ["custom-user-skill", "omh-memory-new", "omh-wiki"],
        )
        self.assertNotIn("hermes-agent", added.text)
        self.assertIn("memory:\n  provider: omh\n", added.text)

        # Idempotent second call.
        repeat = ensure_disabled_skills(added.text, ["omh-memory-new", "omh-wiki"])
        self.assertFalse(repeat.changed)
        self.assertEqual(repeat.text, added.text)

        # Unhiding keeps user's own entry intact.
        removed = remove_disabled_skills(added.text, ["omh-memory-new", "omh-wiki"])
        self.assertTrue(removed.changed)
        self.assertEqual(disabled_skills(removed.text), ["custom-user-skill"])
        self.assertEqual(external_dirs(removed.text), ["/tmp/omh/skills"])

    def test_empty_and_inline_and_envelope_shapes(self) -> None:
        empty = ensure_disabled_skills("", ["omh-wiki"])
        self.assertTrue(empty.changed)
        self.assertEqual(disabled_skills(empty.text), ["omh-wiki"])

        emptied = remove_disabled_skills(empty.text, ["omh-wiki"])
        self.assertTrue(emptied.changed)
        self.assertEqual(disabled_skills(emptied.text), [])
        self.assertIn("disabled: []", emptied.text)

        readded = ensure_disabled_skills(emptied.text, ["omh-wiki"])
        self.assertTrue(readded.changed)
        self.assertEqual(disabled_skills(readded.text), ["omh-wiki"])

        inline = "skills:\n  disabled: [custom-a] # keep\n"
        expanded = ensure_disabled_skills(inline, ["omh-wiki"])
        self.assertTrue(expanded.changed)
        self.assertEqual(disabled_skills(expanded.text), ["custom-a", "omh-wiki"])
        self.assertIn("# keep", expanded.text)

        bom_envelope = "\ufeff---\nskills:\n  external_dirs:\n    - /a\n...\n"
        with_bom = ensure_disabled_skills(bom_envelope, ["omh-wiki"])
        self.assertTrue(with_bom.text.startswith("\ufeff---\n"))
        self.assertTrue(with_bom.text.endswith("...\n"))
        self.assertEqual(disabled_skills(with_bom.text), ["omh-wiki"])
        self.assertEqual(external_dirs(with_bom.text), ["/a"])

    def test_refuses_unsupported_or_duplicate_shapes(self) -> None:
        for bad in (
            "skills:\n  disabled: not-a-list\n",
            "skills:\n  disabled:\n    - a\n  disabled:\n    - b\n",
            "skills: {disabled: [a]}\n",
            "skills.disabled: [a]\n",
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    ensure_disabled_skills(bad, ["omh-wiki"])


class CapabilityPolicyHideInHermesTests(unittest.TestCase):
    def _make_home(self, tmp: str, *, profile: str = "full", packs: tuple[str, ...] = ()) -> tuple[Path, Path]:
        root = Path(tmp)
        omh_home = root / ".omh"
        hermes_home = root / ".hermes"
        hermes_home.mkdir(parents=True, exist_ok=True)
        paths = resolve_paths(omh_home, hermes_home)
        install_skill_pack(paths, profile=profile, packs=packs)
        (hermes_home / "config.yaml").write_text(
            f"version: 1\nskills:\n  external_dirs:\n    - {paths.skills_dir.as_posix()}\n  disabled:\n    - user-kept-skill\n",
            encoding="utf-8",
        )
        return omh_home, hermes_home

    def test_disable_without_flag_does_not_touch_hermes_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            omh_home, hermes_home = self._make_home(tmp)
            before = (hermes_home / "config.yaml").read_text(encoding="utf-8")
            code, out = _run_cli(omh_home, hermes_home, "capability-policy", "disable", "memory", "--json")
            self.assertEqual(code, 0)
            payload = json.loads(out)
            self.assertNotIn("hermes_skills_sync", payload)
            self.assertEqual((hermes_home / "config.yaml").read_text(encoding="utf-8"), before)
            self.assertEqual(payload["reverse_command"], "omh capability-policy enable retain_knowledge")

    def test_unhide_clears_the_names_of_skills_folded_into_the_family(self) -> None:
        retired = ("omh-award-bar-score", "omh-design-orchestration", "omh-design-quality-gate")
        with tempfile.TemporaryDirectory() as tmp:
            omh_home, hermes_home = self._make_home(tmp)
            config = hermes_home / "config.yaml"
            seeded = config.read_text(encoding="utf-8") + "".join(f"    - {name}\n" for name in retired)
            config.write_text(seeded, encoding="utf-8")

            code, _ = _run_cli(omh_home, hermes_home, "capability-policy", "enable", "retain_knowledge", "--unhide-in-hermes")
            self.assertEqual(code, 0)
            self.assertTrue(set(retired) <= set(disabled_skills(config.read_text(encoding="utf-8"))))

            code, _ = _run_cli(
                omh_home, hermes_home, "capability-policy", "enable", "create_materials_and_visuals", "--unhide-in-hermes"
            )
            self.assertEqual(code, 0)
            self.assertEqual(disabled_skills(config.read_text(encoding="utf-8")), ["user-kept-skill"])

    def test_disable_with_hide_in_hermes_and_enable_with_unhide_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            omh_home, hermes_home = self._make_home(tmp)
            config_path = hermes_home / "config.yaml"

            # Dry run writes neither policy nor config.yaml.
            code, dry_out = _run_cli(
                omh_home, hermes_home, "capability-policy", "disable", "memory", "--hide-in-hermes", "--dry-run", "--json"
            )
            self.assertEqual(code, 0)
            dry_payload = json.loads(dry_out)
            self.assertTrue(dry_payload["hermes_skills_sync"]["changed"])
            self.assertFalse(dry_payload["hermes_skills_sync"]["written"])
            self.assertEqual(disabled_skills(read_config(config_path)), ["user-kept-skill"])

            # Real disable + hide syncs skills.disabled without deleting files or core skills.
            code, out = _run_cli(
                omh_home, hermes_home, "capability-policy", "disable", "memory", "--hide-in-hermes", "--json"
            )
            self.assertEqual(code, 0)
            payload = json.loads(out)
            self.assertFalse(payload["policy_after"]["files_removed"])
            self.assertEqual(payload["reverse_command"], "omh capability-policy enable retain_knowledge --unhide-in-hermes")
            self.assertTrue(payload["hermes_skills_sync"]["written"])
            self.assertTrue(payload["hermes_skills_sync"]["update_safe"])
            hidden = disabled_skills(read_config(config_path))
            self.assertEqual(hidden, ["user-kept-skill", *MEMORY_HERMES_SKILLS])
            core_labels = {skill_directory_name(name) for name in CORE_SKILLS}
            self.assertTrue(core_labels.isdisjoint(hidden))

            # Enable without --unhide-in-hermes preserves config.yaml and surfaces a note.
            code, enable_only_out = _run_cli(
                omh_home, hermes_home, "capability-policy", "enable", "memory", "--json"
            )
            self.assertEqual(code, 0)
            enable_only = json.loads(enable_only_out)
            self.assertEqual(enable_only["still_hidden_in_hermes"], MEMORY_HERMES_SKILLS)
            self.assertEqual(disabled_skills(read_config(config_path)), ["user-kept-skill", *MEMORY_HERMES_SKILLS])

            # Enable with --unhide-in-hermes removes only memory skills even when already enabled in OMH policy.
            code, unhide_out = _run_cli(
                omh_home, hermes_home, "capability-policy", "enable", "memory", "--unhide-in-hermes", "--json"
            )
            self.assertEqual(code, 0)
            unhide_payload = json.loads(unhide_out)
            self.assertFalse(unhide_payload["already_in_state"])
            self.assertTrue(unhide_payload["hermes_skills_sync"]["written"])
            self.assertEqual(disabled_skills(read_config(config_path)), ["user-kept-skill"])

    def test_hide_in_hermes_works_even_when_family_was_already_disabled(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            omh_home, hermes_home = self._make_home(tmp)
            code1, _ = _run_cli(omh_home, hermes_home, "capability-policy", "disable", "memory", "--json")
            self.assertEqual(code1, 0)
            code2, out2 = _run_cli(
                omh_home, hermes_home, "capability-policy", "disable", "memory", "--hide-in-hermes", "--json"
            )
            self.assertEqual(code2, 0)
            payload = json.loads(out2)
            self.assertFalse(payload["already_in_state"])
            self.assertTrue(payload["hermes_skills_sync"]["written"])
            self.assertEqual(
                disabled_skills(read_config(hermes_home / "config.yaml")),
                ["user-kept-skill", *MEMORY_HERMES_SKILLS],
            )

    def test_symlinked_config_refuses_cleanly_without_mutating_policy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            omh_home, hermes_home = self._make_home(tmp)
            target = Path(tmp) / "other.yaml"
            target.write_text("version: 1\n", encoding="utf-8")
            config_path = hermes_home / "config.yaml"
            config_path.unlink()
            try:
                os.symlink(target, config_path)
            except OSError:
                self.skipTest("symlinks unavailable")
            code, out = _run_cli(
                omh_home, hermes_home, "capability-policy", "disable", "memory", "--hide-in-hermes"
            )
            self.assertEqual(code, 2)
            self.assertIn("symlink", out.lower())
            code_status, status_out = _run_cli(omh_home, hermes_home, "capability-policy", "status", "--json")
            self.assertEqual(code_status, 0)
            self.assertEqual(json.loads(status_out)["disabled_families"], [])


class ReconcileSavingsHintTests(unittest.TestCase):
    def _make_home(self, tmp: str, *, profile: str = "full", packs: tuple[str, ...] = ()) -> tuple[Path, Path]:
        root = Path(tmp)
        omh_home = root / ".omh"
        hermes_home = root / ".hermes"
        hermes_home.mkdir(parents=True, exist_ok=True)
        paths = resolve_paths(omh_home, hermes_home)
        install_skill_pack(paths, profile=profile, packs=packs)
        (hermes_home / "config.yaml").write_text(
            f"version: 1\nskills:\n  external_dirs:\n    - {paths.skills_dir.as_posix()}\n",
            encoding="utf-8",
        )
        return omh_home, hermes_home

    def test_no_hint_when_full_install_has_no_disabled_families_or_after_reconcile(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            omh_home, hermes_home = self._make_home(tmp, profile="full")
            paths = resolve_paths(omh_home, hermes_home)
            hint = skill_footprint_reconcile_hint(paths)
            self.assertEqual(hint["status"], "ok")
            self.assertFalse(hint["needs_hint"])
            self.assertEqual(hint["hint"], "")
            entry = check_skill_profile_reconcile_hint(hermes_home, omh_home=omh_home, skills_dir=paths.skills_dir)
            self.assertEqual(entry.status, "ok")

    def test_hint_fires_on_profile_divergence_with_pack_and_byte_savings_in_status_and_doctor(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            omh_home, hermes_home = self._make_home(tmp, profile="full")
            paths = resolve_paths(omh_home, hermes_home)
            # Re-installing as core + pack keeps full skills on disk (non-destructive default).
            install_skill_pack(paths, profile="core", packs=("jev",))

            hint = skill_footprint_reconcile_hint(paths)
            self.assertEqual(hint["status"], "advice")
            self.assertTrue(hint["needs_hint"])
            self.assertTrue(hint["profile_excess"])
            self.assertEqual(hint["evidence_status"], "prepared_estimate_not_host_observed")
            self.assertGreater(hint["reconcile_estimated_savings_bytes"], 0)
            self.assertEqual(hint["reconcile_command"], "omh skill-profile reconcile --to core --pack jev")
            self.assertIn("omh skill-profile reconcile --to core --pack jev", hint["hint"])

            # capability-policy status surfaces the one-line hint in both human and JSON output.
            code, text_out = _run_cli(omh_home, hermes_home, "capability-policy", "status")
            self.assertEqual(code, 0)
            self.assertIn("omh skill-profile reconcile --to core --pack jev", text_out)
            self.assertIn("estimated <available_skills> index savings", text_out)

            code, json_out = _run_cli(omh_home, hermes_home, "capability-policy", "status", "--json")
            self.assertEqual(code, 0)
            status_payload = json.loads(json_out)
            self.assertTrue(status_payload["reconcile_hint"]["needs_hint"])

            # omh doctor surfaces it in the read-only Advice lane without altering doctor_ok.
            checks = run_doctor(paths)
            advisories = {e.check_id: e for e in run_doctor_advisories(paths).entries}
            adv = advisories["skill_profile_reconcile_hint"]
            self.assertEqual(adv.status, "advice")
            self.assertIn("omh skill-profile reconcile --to core --pack jev", adv.remediation)
            self.assertIn("B estimated", adv.remediation)
            self.assertTrue(all(c.name != "skill_profile_reconcile_hint" for c in checks))

            # After reconciling, the hint clears cleanly.
            reconcile_skill_profile(paths, target_profile="core", packs=("jev",))
            after = skill_footprint_reconcile_hint(paths)
            self.assertEqual(after["status"], "ok")
            self.assertFalse(after["needs_hint"])

    def test_hint_fires_for_disabled_family_until_hidden_in_hermes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            omh_home, hermes_home = self._make_home(tmp, profile="full")
            paths = resolve_paths(omh_home, hermes_home)

            code, _ = _run_cli(omh_home, hermes_home, "capability-policy", "disable", "memory", "--json")
            self.assertEqual(code, 0)

            hint = skill_footprint_reconcile_hint(paths)
            self.assertTrue(hint["needs_hint"])
            self.assertTrue(hint["family_excess"])
            self.assertEqual(hint["unhidden_disabled_families"], ["retain_knowledge"])
            self.assertGreater(hint["unhidden_disabled_estimated_bytes"], 0)
            self.assertIn("--hide-in-hermes", hint["hint"])
            self.assertIn("omh skill-profile reconcile --to core", hint["hint"])

            code, doctor_out = _run_cli(omh_home, hermes_home, "doctor")
            self.assertIn("skill_profile_reconcile_hint", doctor_out)
            self.assertIn("omh skill-profile reconcile --to core", doctor_out)
            # Confirm advisory never turns doctor exit status into a failure on its own.
            self.assertEqual(doctor_ok(run_doctor(paths)), code == 0)

            # Hiding in Hermes clears the disabled-family hint.
            code, _ = _run_cli(
                omh_home, hermes_home, "capability-policy", "disable", "memory", "--hide-in-hermes", "--json"
            )
            self.assertEqual(code, 0)
            cleared = skill_footprint_reconcile_hint(paths)
            self.assertEqual(cleared["status"], "ok")
            self.assertFalse(cleared["needs_hint"])


if __name__ == "__main__":
    unittest.main()
