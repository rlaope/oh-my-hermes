"""Narrow repairs to a local model's proposed arguments, before host approval.

This module never writes a file. A later tool result, not a proposal, supplies
the evidence of a write. Each guard is bound to one interactive turn.
"""

from __future__ import annotations

import json
import os
import re
import threading
from typing import Any

from . import local_deliverable, local_preservation, local_references, local_regression
from .local_change_scope import Scope
from .host_observation import PLUGIN_HOST_SENSITIVE_PATTERNS
from .local_inventory import NetInventory, repair_report

_READ_ONLY = frozenset({"read_file", "search_files", "lsp_definition", "lsp_references",
                        "lsp_diagnostics", "omh_status", "web_search", "web_extract"})


def _root(context: dict[str, Any]) -> str:
    """A local model can be editing a different machine's files."""
    try:
        from tools.file_tools_paths import _resolve_base_dir, _terminal_env_type_for_task, _uses_container_paths

        task = str(context.get("task_id") or "default")
        if _terminal_env_type_for_task(task) != "local" or _uses_container_paths(task):
            raise ValueError("non-local workspace")
        root = os.fspath(_resolve_base_dir(task, container_paths=False))
    except (ImportError, AttributeError, TypeError, RuntimeError) as exc:
        raise ValueError("workspace not confirmed") from exc
    if not isinstance(root, str) or not os.path.isabs(root):
        raise ValueError("invalid workspace")
    return root


class EditGuard:
    def __init__(self, text: str, limits: Scope | None, report: local_deliverable.Deliverable | None,
                 turn_id: str) -> None:
        self.turn_id = turn_id
        self.limits = limits
        self.rename = (local_preservation.parse_rename(text)
                       if limits and (limits.keep_comments or limits.keep_strings) else None)
        self.comments, self.strings = local_preservation.preservation_flags(text) if self.rename else (False, False)
        self.report = report if report and report.changed_paths else None
        self.inventory = NetInventory() if self.report or (limits and limits.add_regression) else None
        self._reported = False
        self._matched_report = False
        self._lookup_path: str | None = None
        self._stale: set[frozenset[str]] = set()
        self._warnings: set[str] = set()
        self._lock = threading.Lock()

    def _report_args(self, args: dict, root: str) -> dict | None:
        if not self.inventory or not self.report or not isinstance(content := args.get("content"), str):
            return None
        paths = self.inventory.net_paths(root)
        if paths is None or len(content) > 65_536:
            return None
        # Never silently erase a claim about a file outside this ledger.
        repaired = repair_report(content, paths - {self.report.path},
                                 covers=lambda claimed: self.inventory.covers(root, claimed))
        return {**args, "content": repaired} if repaired is not None else None

    def prepare(self, name: str, args: dict, context: dict[str, Any]) -> tuple[dict, str] | None:
        """Capture the baseline and return only a justified, same-target replacement."""
        if name in _READ_ONLY:
            return None
        if (name not in ("patch", "write_file") or not isinstance(args.get("path"), str)
                or (name == "patch" and (args.get("mode", "replace") != "replace" or args.get("patch")
                                         or not isinstance(args.get("old_string"), str)))
                or (name == "write_file" and args.get("append"))):
            if self.inventory:
                self.inventory.invalidate()
            return None
        try:
            root = _root(context)
            path = local_deliverable.relative_path(root, args["path"])
            is_report = self.report and path == self.report.path
            updated = self._report_args(args, root) if is_report and name == "write_file" else None
            if self.inventory and not self.inventory.before(root, path):
                updated = None
            if updated:
                return updated, "net_changed_paths"
            if self.rename and (self.comments or self.strings) and path.endswith((".py", ".pyi")):
                before = local_deliverable.read_workspace_text(root, path)
                protected = local_preservation.protect_arguments(
                    name, args, before, self.rename,
                    comments=self.comments, strings=self.strings,
                )
                if protected:
                    return protected, "preserve_python_text"
        except (OSError, ValueError):
            if self.inventory:
                self.inventory.invalidate()
        return None

    def _once(self, codes: tuple[str, ...]) -> bool:
        with self._lock:
            if all(code in self._warnings for code in codes):
                return False
            self._warnings.update(codes)
            return True

    def report_hint(self, net: frozenset[str]) -> str:
        """Only echo safe tool-observed names in the current turn's feedback."""
        if not self.report:
            return ""
        paths = net - {self.report.path}
        names = paths | {self.report.path}
        if (len(paths) > 8 or sum(map(len, names)) > 480
                or any(not re.fullmatch(r"[\w./-]{1,140}", p, re.ASCII)
                       or re.search(r"sk-|hf_|github_pat_|[a-zA-Z0-9]{40,}", p, re.I)
                       or any(word in p.casefold() for word in PLUGIN_HOST_SENSITIVE_PATTERNS)
                       for p in names)):
            return ""
        if paths and self.report.path in net:
            # The earlier report is stale. Show only the observed field, never
            # copy arbitrary report content into a tool result.
            field = json.dumps({"changed_paths": sorted(paths)})
            return (f"Before stopping, call write_file again on `{self.report.path}`. "
                    f"Merge this update into the JSON and keep its other fields: {field}")
        return (f"Use write_file for `{self.report.path}` after the last edit. "
                f"Current changed_paths = {json.dumps(sorted(paths))}. Keep any other required fields.")

    def result(self, context: dict[str, Any], success: bool) -> str:
        """Advise on a new risk while the model still has the relevant edit in context."""
        args = context.get("args")
        if not self.inventory or not isinstance(args, dict):
            return ""
        try:
            root = _root(context)
            path = local_deliverable.relative_path(root, args.get("path"))
        except (OSError, ValueError):
            self.inventory.invalidate()
            return ""
        self.inventory.after(root, path, success=success)
        if not success:
            return ""
        notes = []
        if self.limits and self.limits.add_regression and path.endswith(".py"):
            lookups: set[str] = set()
            codes, hint = local_regression.inspect_regression(context.get("session_id"), root, lookup_paths=lookups)
            if path in lookups:
                with self._lock:
                    self._lookup_path = path
            if hint and self._once(codes):
                notes.append(hint)
        if self.report:
            with self._lock:
                first_report = not self._reported and path == self.report.path
                self._reported |= path == self.report.path
                if path == self.report.path:
                    self._matched_report = False
                reported = self._reported
                lost_lookup = self._lookup_path == path
            # The first report often ends a batch. Check here while a missed
            # caller can still be edited before the one host verification stop.
            if first_report and self.rename:
                _, hint = local_references.inspect_references(context.get("session_id"), root)
                if hint:
                    notes.append(hint)
            net = self.inventory.net_paths(root) if reported or lost_lookup else None
            if (lost_lookup and path.endswith(".py") and net is not None and path not in net
                    and self._once(("check_restored_calculation",))):
                notes.append("This file is back to its original bytes. Restoring the calculation alone can "
                             "bring back the reported bug. Check the affected table entry before finishing.")
                if not reported:
                    notes.append("Ensure the requested regression test covers the fix, then write the JSON report.")
            if reported and net is not None:
                issues = local_deliverable.inspect_deliverable(self.report, root, net | {self.report.path})
                # A report that claimed unobserved edits was never accurate.
                # A concrete replacement could turn that claim into a lost edit.
                if not issues and path == self.report.path:
                    with self._lock:
                        self._matched_report = True
                # Several tools can run in one model response. Only the last
                # inventory in that batch reflects all of its successful edits.
                if "scope_mismatch" in issues:
                    with self._lock:
                        warn = net not in self._stale and len(self._stale) < 3
                        refresh = self._matched_report
                        if warn:
                            self._stale.add(net)
                    if warn and refresh:
                        instruction = self.report_hint(net) or "Update it after the last edit."
                        notes.append("The requested JSON changed_paths list is stale. " + instruction)
                    elif warn:
                        notes.append("The reported changed_paths differ from observed edits. Check for unfinished "
                                     "edits before revising the report. Verify every listed file.")
        return " ".join(notes)

    def observed_paths(self, root: str | None, paths: list | tuple) -> object:
        """The report needs an observed write even if its contents did not change."""
        if root and self.inventory:
            net = self.inventory.net_paths(root, paths)
            if net is not None:
                if self.report and any(local_deliverable.relative_path(root, p) == self.report.path for p in paths):
                    return net | {self.report.path}
                return net
        return paths
