"""A record that OMH changes under its lock is written under that lock only, and from what is stored.

Mutation: write one of these records with `atomic_write_json` beside the locked change, or build the new record without
looking at the stored one. Both lose what another call saved in between, and no lock can tell.

It reads names, not data flow: a change that mentions the stored record and still returns an older copy passes here.
"""

from __future__ import annotations

import ast
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
CHANGES = {"locked_json_update", "guarded_record_update"}
WRITES = {"atomic_write_json", "atomic_write_text", "atomic_write_bytes", "atomic_replace_text", "write_text", "write_bytes"}
# Other files, each written whole by its one owner. `<module>: <function>`.
OTHER_FILES = {
    "coding/fanout_dispatch.py: dispatch_fanout",
    "maintenance/update_check_state.py: write_update_check_cache",
    "runtime/artifacts.py: *",
    "workflows/recurring_intents.py: _write_index_cache",
}
# It decides on the stored record before it is called, under a lock that covers the whole folder.
DECIDED_BEFORE = {"system/workflow_state.py: _write_workflow_state"}


def _name(func: ast.expr) -> str:
    return func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")


def _calls(tree: ast.Module):
    """Every call with the functions around it, innermost first."""
    def walk(node, around):
        if isinstance(node, ast.Call):
            yield node, around
        inner = [node, *around] if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) else around
        for child in ast.iter_child_nodes(node):
            yield from walk(child, inner)
    return walk(tree, [])


def _looks_at_the_record(change: ast.AST) -> bool:
    record = (change.args.posonlyargs + change.args.args)[0].arg
    body = change.body if isinstance(change.body, list) else [change.body]
    return any(isinstance(node, ast.Name) and node.id == record for part in body for node in ast.walk(part))


class LockedRecordTests(unittest.TestCase):
    def test_a_locked_record_is_changed_only_from_what_is_stored(self) -> None:
        beside, blind = [], []
        for path in sorted(SRC.rglob("*.py")):
            source = path.read_text(encoding="utf-8")
            module = path.relative_to(SRC).as_posix()
            if module in ("system/local_store.py", "system/record_revision.py") or not any(name in source for name in CHANGES):
                continue
            calls = list(_calls(ast.parse(source)))
            if not any(_name(call.func) in CHANGES for call, _around in calls):
                continue
            for call, around in calls:
                place = f"{module}: {around[-1].name if around else '<module>'}"
                if _name(call.func) in WRITES and not {place, f"{module}: *"} & OTHER_FILES:
                    beside.append(f"{place}:{call.lineno}")
                if _name(call.func) not in CHANGES or place in DECIDED_BEFORE:
                    continue
                change = next((item.value for item in call.keywords if item.arg == "mutate"), None) or call.args[1]
                if isinstance(change, ast.Name):
                    change = next((node for scope in around for node in ast.walk(scope)
                                   if isinstance(node, ast.FunctionDef) and node.name == change.id), change)
                # A name that is no function here came in as an argument: its own caller is read.
                if isinstance(change, (ast.Lambda, ast.FunctionDef)) and not _looks_at_the_record(change):
                    blind.append(f"{place}:{call.lineno}")
        self.assertEqual(beside, [], "written beside the lock: change it through the locked update, or name the other file")
        self.assertEqual(blind, [], "the change never looks at the stored record, so it overwrites what came in between")


if __name__ == "__main__":
    unittest.main()
