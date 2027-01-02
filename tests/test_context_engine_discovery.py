"""Installed Hermes must not list ``omh`` as a context engine, and ``omh_local`` must still load.

``plugins/context_engine/__init__.py`` in Hermes treats a user plugin as an engine
named after its directory when ``__init__.py`` mentions the engine contract. OMH
registers no engine called ``omh``, so selecting that entry fell back to the
built-in compressor.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from omh.install import plugin_loader_observation as loader

import _run_temp  # noqa: F401  (private temp directory for this run)

BUNDLE_DIR = Path(__file__).resolve().parents[1] / "src" / "plugin_bundle" / "omh"

# Runs under Hermes' own interpreter, against a disposable home holding this checkout's bundle.
PROBE = """
import json
from agent.agent_init import _select_context_engine
from plugins.context_engine import discover_context_engines
from plugins.memory import discover_memory_providers

engine = _select_context_engine({"context": {"engine": "omh_local"}})
print("RESULT " + json.dumps({
    "engines": [row[0] for row in discover_context_engines()],
    "memory": [row[0] for row in discover_memory_providers()],
    "selected": getattr(engine, "name", None),
}))
"""


class BundleEntrypointTests(unittest.TestCase):
    """Runs without Hermes, so CI catches the marker coming back."""

    def test_entrypoint_does_not_name_the_context_engine_contract(self) -> None:
        # The same window and markers Hermes' context engine discovery reads.
        head = (BUNDLE_DIR / "__init__.py").read_text(encoding="utf-8")[:8192]
        self.assertNotIn("register_context_engine", head)
        self.assertNotIn("ContextEngine", head)


@unittest.skipUnless(shutil.which("hermes") or loader._hermes_python_override(), "needs an installed Hermes")
class ContextEngineDiscoveryTests(unittest.TestCase):
    def test_omh_is_not_listed_and_omh_local_still_loads(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp).resolve()
            shutil.copytree(BUNDLE_DIR, home / "plugins" / "omh", ignore=shutil.ignore_patterns("__pycache__"))
            (home / "config.yaml").write_text(
                "context:\n  engine: omh_local\nplugins:\n  enabled:\n  - omh\n", encoding="utf-8"
            )
            code_root = loader.resolve_hermes_code_root(Path.home() / ".hermes")
            env = loader._probe_env(home, code_root)
            # Ask the launcher for its runtime under the real home: under an empty one it
            # rebuilds Hermes' dependency environment there, hundreds of MB per run.
            def resolve(argv, timeout, _env):
                return loader.subprocess_runner_exact_env(argv, timeout, dict(os.environ))

            command = loader._loader_command(None, code_root, resolve, env, 60, script=PROBE)
            result = subprocess.run(command, env=env, cwd=home, capture_output=True, text=True, timeout=120)

        lines = [line for line in result.stdout.splitlines() if line.startswith("RESULT ")]
        self.assertTrue(lines, result.stderr[-3000:])
        seen = json.loads(lines[-1].removeprefix("RESULT "))
        self.assertNotIn("omh", seen["engines"])
        self.assertEqual(seen["selected"], "omh_local")
        self.assertIn("omh", seen["memory"])


if __name__ == "__main__":
    unittest.main()
