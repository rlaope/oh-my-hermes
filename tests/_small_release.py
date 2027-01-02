"""A small OMH release for tests about what an install does to a home.

`omh setup` writes about 660 skill files and a 280-file plugin bundle, and
setup, update, doctor and uninstall read them all again. What those commands
decide about a home's config, profiles and registration does not depend on how
many files they carry, so such a test installs a dozen skills and an 11-file
bundle through the real installer. A test about the shipped files must not use
this, nor one about what an install refuses, protects or refreshes: a check
that stops early passes on a few files.
"""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import Any
from unittest import mock

from _local_package import load_local_package

load_local_package()

_REAL_BUNDLE = Path(__file__).resolve().parents[1] / "src" / "plugin_bundle" / "omh"
# Real files that the installer or a test reads.
_SMALL_BUNDLE_FILES = (
    "plugin.yaml", "config.yaml", "host_compat.py", "metadata.py", "test_expectation_check.py",
    "desktop/plugin.js", "dashboard/manifest.json",
)
# Registers what metadata.py declares, so the installer's import and register smoke runs for real.
_SMALL_BUNDLE_INIT = """from .metadata import PROVIDED_HOOKS, PROVIDED_TOOLS


def register(ctx):
    for name in PROVIDED_TOOLS:
        schema = {"name": name, "description": name, "parameters": {"type": "object", "properties": {}}}
        ctx.register_tool(name, "omh", schema, lambda args, **_: "{}", description=name)
    for name in PROVIDED_HOOKS:
        ctx.register_hook(name, lambda **_: None)
"""
# Decides by the rule file it is given, so doctor's enforcement probe gets a real
# answer. The shipped matcher imports 55 modules and is tested with the shipped bundle.
_SMALL_BUNDLE_RULES = """import json
from pathlib import Path


def toolcall_rule_directive(*, tool_name, tool_input, session_id, omh_home):
    for path in (Path(omh_home) / "rules").glob("*.json"):
        for rule in json.loads(path.read_text(encoding="utf-8"))["rules"]:
            if tool_name in rule["tools"] and rule["pattern"] in json.dumps(tool_input):
                return {"action": "block", "message": rule["message"]}
    return None
"""


@contextmanager
def small_catalog() -> Iterator[None]:
    """The core skills and one with references and support files, for installer, manifest and doctor alike."""
    from omh.install import guidance_projection, installer
    from omh.skills import packaging

    extra = "sprite-forge"
    # A test edits the installed `ultrawork`, which the core set does not carry.
    kept = {*installer.CORE_PROFILE_SKILLS, extra, "ultrawork"}
    bodies = tuple(item for item in packaging.builtin_skill_templates() if item.name in kept)
    references = tuple(item for item in packaging.builtin_skill_reference_templates() if item.skill_name == extra)
    support = [item for item in packaging.builtin_skill_support_templates() if item.skill_name == extra]
    with (
        mock.patch.object(packaging, "_builtin_skill_templates_cached", return_value=bodies),
        mock.patch.object(packaging, "_builtin_skill_reference_templates_cached", return_value=references),
        mock.patch.object(installer, "builtin_skill_support_templates", side_effect=lambda: list(support)),
        mock.patch.object(guidance_projection, "builtin_skill_support_templates", side_effect=lambda: list(support)),
    ):
        yield


@contextmanager
def small_release() -> Iterator[None]:
    """The small catalog and a small plugin bundle."""
    from omh.install import plugin_loader_observation, plugin_pack

    with TemporaryDirectory() as tmp, small_catalog():
        bundle = Path(tmp) / "omh"
        for relative in _SMALL_BUNDLE_FILES:
            (bundle / relative).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(_REAL_BUNDLE / relative, bundle / relative)
        written = {
            "__init__.py": _SMALL_BUNDLE_INIT,
            "toolcall_rules.py": _SMALL_BUNDLE_RULES,
            "memory_provider.py": "# the memory provider\n",
            "hooks/__init__.py": "# the hooks\n",
        }
        for relative, content in written.items():
            (bundle / relative).parent.mkdir(exist_ok=True)
            (bundle / relative).write_text(content, encoding="utf-8", newline="")
        records: list[Any] = []
        plugin_pack._collect_resource_records(bundle, Path("."), records)
        records.sort(key=lambda item: item.path)
        with (
            mock.patch.object(plugin_pack, "resources", SimpleNamespace(files=lambda _package: bundle)),
            mock.patch.object(plugin_pack, "_bundled_plugin_records_cached", return_value=tuple(records)),
            # The stub bundle registers nothing, so a packaged Hermes on this machine must not be asked about it.
            mock.patch.object(plugin_loader_observation, "_selected_package", return_value=None),
        ):
            yield
