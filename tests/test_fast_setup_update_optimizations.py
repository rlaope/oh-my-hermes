"""Unit tests for the `omh setup` and `omh update` local speed optimizations."""

from __future__ import annotations

from argparse import Namespace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import _local_package  # noqa: F401
from omh.commands import setup as setup_commands
from omh.install import installer, plugin_pack, self_update
from omh.install.self_update_platform import SelfUpdatePlatform
from omh.system.paths import OmhPaths


class SkillPackSingleReadAndManifestTests(unittest.TestCase):
    def test_warm_unchanged_install_skips_rewriting_manifest_and_detects_edits(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            paths = OmhPaths(omh_home=root / "omh", hermes_home=root / "hermes")
            first = installer.install_skill_pack(paths, profile="core")
            self.assertEqual(first["skill_profile"], "core")
            self.assertTrue(first["skills"])
            manifest_path = paths.manifest_path
            self.assertTrue(manifest_path.is_file())
            before_bytes = manifest_path.read_bytes()

            with patch.object(installer, "write_manifest", wraps=installer.write_manifest) as write_spy:
                second = installer.install_skill_pack(paths, profile="core")
            self.assertEqual(second["skill_profile"], "core")
            write_spy.assert_not_called()
            self.assertEqual(manifest_path.read_bytes(), before_bytes)

            # A real user edit must still be detected accurately with the shared digest cache.
            target_skill = next(paths.skills_dir.rglob("SKILL.md"))
            target_skill.write_text(target_skill.read_text(encoding="utf-8") + "\n# local edit\n", encoding="utf-8")
            with self.assertRaisesRegex(installer.OmhError, "local modifications"):
                installer.install_skill_pack(paths, profile="core")


class PluginPackScandirAndSmokeCacheTests(unittest.TestCase):
    def test_scandir_unmanaged_entries_allows_real_bytecode_and_flags_counterfeit_and_strays(self) -> None:
        import py_compile

        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            paths = OmhPaths(omh_home=root / "omh", hermes_home=root / "hermes")
            paths.hermes_home.mkdir(parents=True)
            plugin_pack.install_plugin_bundle(paths)
            manifest = plugin_pack.read_plugin_manifest(paths.hermes_plugin_dir)
            assert manifest is not None
            self.assertEqual(plugin_pack._plugin_unmanaged_entries(manifest, paths.hermes_plugin_dir), [])

            # Real compiled bytecode for a managed module is ignored.
            py_compile.compile(str(paths.hermes_plugin_dir / "__init__.py"), doraise=True)
            self.assertEqual(plugin_pack._plugin_unmanaged_entries(manifest, paths.hermes_plugin_dir), [])

            # Counterfeit bytecode and extra files are still flagged.
            pycache = paths.hermes_plugin_dir / "__pycache__"
            (pycache / "stray.txt").write_text("stray", encoding="utf-8")
            (paths.hermes_plugin_dir / "custom.py").write_text("x = 1\n", encoding="utf-8")
            unmanaged = plugin_pack._plugin_unmanaged_entries(manifest, paths.hermes_plugin_dir)
            self.assertEqual(unmanaged, ["__pycache__/stray.txt", "custom.py"])


class ParallelProfileSyncTests(unittest.TestCase):
    def test_sync_hermes_profiles_preserves_sorted_order_across_parallel_workers(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            omh_home = root / "omh"
            hermes_home = root / "hermes"
            profiles_root = hermes_home / "profiles"
            names = ["zeta", "alpha", "gamma", "beta"]
            for name in names:
                pdir = profiles_root / name
                pdir.mkdir(parents=True)
                (pdir / "config.yaml").write_text("skills:\n  external_dirs: []\n", encoding="utf-8")
            args = Namespace(
                omh_home=str(omh_home),
                hermes_home=str(hermes_home),
                scope="user",
                dry_run=True,
                force=False,
            )
            rows = setup_commands._sync_hermes_profiles(args)
            self.assertEqual([row["profile"] for row in rows], sorted(names))
            self.assertTrue(all(row["status"] == "off" for row in rows))

    def test_sync_hermes_profiles_serializes_shared_state_writes_and_cold_smoke(self) -> None:
        import json

        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            omh_home = root / "omh"
            hermes_home = root / "hermes"
            hermes_home.mkdir(parents=True)
            names = ["gamma", "alpha", "beta"]
            for name in names:
                pdir = hermes_home / "profiles" / name
                pdir.mkdir(parents=True)
                profile_paths = OmhPaths(omh_home=omh_home, hermes_home=pdir)
                plugin_pack.install_plugin_bundle(profile_paths)
                (pdir / "config.yaml").write_text(
                    f"plugins:\n  enabled:\n    - omh\nskills:\n  external_dirs:\n    - {(omh_home / 'skills').as_posix()}\n",
                    encoding="utf-8",
                )
            args = Namespace(
                omh_home=str(omh_home),
                hermes_home=str(hermes_home),
                scope="user",
                dry_run=False,
                force=False,
            )
            with patch.object(
                plugin_pack, "inspect_plugin_bundle", wraps=plugin_pack.inspect_plugin_bundle
            ) as inspect_spy:
                rows = setup_commands._sync_hermes_profiles(args)
            self.assertEqual([row["profile"] for row in rows], sorted(names))
            self.assertTrue(all(row["status"] == "refreshed" for row in rows))
            self.assertEqual(inspect_spy.call_count, 1)
            state = json.loads((omh_home / "runtime" / "state.json").read_text(encoding="utf-8"))
            writes = state.get(setup_commands.MANAGED_CONFIG_WRITES_STATE_KEY) or {}
            for name in names:
                cfg = str((hermes_home / "profiles" / name / "config.yaml").resolve())
                self.assertIn(cfg, writes)
                self.assertIn("display_released_at", writes[cfg])


class HostPipDiscoveryTests(unittest.TestCase):
    def test_finds_bootstrap_pip_when_running_interpreter_lacks_pip(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            platform = SelfUpdatePlatform.host()
            bootstrap_venv = root / "generations" / "bootstrap" / "venv"
            scripts = platform.scripts_dir(bootstrap_venv)
            scripts.mkdir(parents=True)
            exe = scripts / ("python.exe" if platform.is_windows else "python")
            exe.write_text("", encoding="utf-8")
            site = (
                bootstrap_venv / "Lib" / "site-packages"
                if platform.is_windows
                else bootstrap_venv / "lib" / "python3.14" / "site-packages"
            )
            (site / "pip").mkdir(parents=True)
            (site / "pip" / "__init__.py").write_text("", encoding="utf-8")
            candidate = root / "generations" / "next"
            with patch.object(self_update.importlib.util, "find_spec", return_value=None):
                found = self_update._host_pip_python(candidate, "/nonexistent/python", root / "venv", platform)
            self.assertEqual(found, str(exe))


if __name__ == "__main__":
    unittest.main()
