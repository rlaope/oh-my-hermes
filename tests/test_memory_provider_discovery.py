"""Regression tests for Hermes provider discovery of the OMH plugin bundle (#3467).

Hermes discovers user-installed memory providers and context engines by scanning
only the first 8,192 characters of ``plugins/<name>/__init__.py`` (and for memory
providers, an AST fallback looking for a direct ``register_memory_provider(...)``
call or a ``MemoryProvider`` subclass). These tests prevent any future growth of
``src/plugin_bundle/omh/__init__.py`` from hiding OMH from Hermes again.
"""

from __future__ import annotations

import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUNDLE_DIR = ROOT / "src" / "plugin_bundle" / "omh"
INIT_FILE = BUNDLE_DIR / "__init__.py"
HERMES_SCAN_WINDOW = 8192
SAFE_BUDGET = 4096


def _hermes_ast_defines_memory_provider(bundle_dir: Path) -> bool:
    """Mirror Hermes `plugins/memory/__init__.py::_defines_memory_provider`."""
    for module in sorted(bundle_dir.glob("*.py")):
        tree = ast.parse(module.read_text(encoding="utf-8-sig"))
        bases = {"MemoryProvider"} | {
            a.asname
            for n in ast.walk(tree)
            if isinstance(n, ast.ImportFrom)
            for a in n.names
            if a.name == "MemoryProvider" and a.asname
        }
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and "register_memory_provider" in (
                getattr(node.func, "attr", None),
                getattr(node.func, "id", None),
            ):
                return True
            if isinstance(node, ast.ClassDef) and any(
                (getattr(b, "attr", None) or getattr(b, "id", None)) in bases
                for b in node.bases
            ):
                return True
    return False


class MemoryProviderDiscoveryTests(unittest.TestCase):
    def test_memory_and_context_engine_markers_within_hermes_8kb_window(self) -> None:
        raw = INIT_FILE.read_bytes()
        text = INIT_FILE.read_text(encoding="utf-8-sig")

        for marker in ("register_memory_provider", "register_context_engine"):
            char_idx = text.find(marker)
            byte_idx = raw.find(marker.encode("utf-8"))
            self.assertNotEqual(char_idx, -1, f"{marker} missing from {INIT_FILE}")
            self.assertLess(
                char_idx,
                SAFE_BUDGET,
                f"{marker} moved to char {char_idx} (Hermes scan window is {HERMES_SCAN_WINDOW})",
            )
            self.assertLess(
                byte_idx,
                SAFE_BUDGET,
                f"{marker} moved to byte {byte_idx} (Hermes scan window is {HERMES_SCAN_WINDOW})",
            )
            self.assertIn(marker, text[:HERMES_SCAN_WINDOW])

    def test_direct_ast_call_satisfies_hermes_ast_fallback(self) -> None:
        self.assertTrue(
            _hermes_ast_defines_memory_provider(BUNDLE_DIR),
            "Bundle must contain a direct AST register_memory_provider(...) call or MemoryProvider subclass",
        )


if __name__ == "__main__":
    unittest.main()
