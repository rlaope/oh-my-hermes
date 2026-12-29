"""Compare paired, explicitly requested unittest probes across a defect fix.

The caller validates every command, takes the workspace snapshots and runs the
existing allowlisted runner. No model-supplied result or handoff enters here.
One pair = the reported symptom and a nearby input that should stay green.
Only digests and closed observation labels survive the tool call.
"""

from __future__ import annotations

import ast
import builtins
from collections.abc import Mapping
import hashlib
import json
from pathlib import Path
import re
import shutil
import sys
from typing import Any

from .awareness_delivery import _awareness_delivery_lock, _write_delivery_record
from .completion_store import _read_metadata
from .todo_store import _reject_symlink_ancestry, todo_session_lineage

SCHEMA = "omh_behavior_evidence/v1"
_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
_CHECK = re.compile(r"python3? -m unittest -v ((?:[a-zA-Z_]\w*\.)*test\w*\.[a-zA-Z_]\w*\.test\w*)", re.ASCII)
_TREE = re.compile(r"tree:[0-9a-f]{64}")
_DIGEST = re.compile(r"[0-9a-f]{64}")
_MAX_BYTES = 128 * 1024

PARAMETER = {
    "type": "object", "additionalProperties": False, "required": ["phase", "ids"],
    "properties": {
        "phase": {"type": "string", "enum": ["before", "after", "status"]},
        "ids": {"type": "array", "items": {"type": "string"}, "maxItems": 4, "minItems": 1},
    },
    "description": (
        "Per defect id: symptom, passing control. Use python3 -m unittest -v test_x.C.test_y "
        "in one class on distinct inputs to one function with distinct expected values. Repeat before/after. "
        "Status checks freshness."
    ),
}


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _check_digest(commands: list[str]) -> str:
    return _digest(["paired-unittest-literal/v1", commands])


def valid_pair(check: object, control: object) -> bool:
    return (isinstance(check, str) and isinstance(control, str)
            and bool(_CHECK.fullmatch(check)) and bool(_CHECK.fullmatch(control))
            and check.rsplit(".", 1)[0] == control.rsplit(".", 1)[0] and check != control)


def observation(command: str, result: dict[str, Any]) -> str:
    """Require exactly the selected method, an actual assertion failure or an unqualified OK."""
    if result.get("evidence_type") != "observed_local_command" or result.get("truncated"):
        return "unobserved"
    selector = command.split()[-1]
    method = selector.split(".")[-1]
    # Versions of unittest print either module.Class or module.Class.method in parentheses.
    case = re.escape(selector.rsplit(".", 1)[0])
    label = rf"{method} \({case}(?:\.{method})?\)"
    output = str(result.get("output_tail", "")).rpartition("\n[unittest stderr]\n")[2].strip()
    if len(re.findall(r"(?m)^Ran \d+ tests?\b", output)) != 1:
        return "unobserved"
    tail = r"(?m)^Ran 1 test in [^\n]+\n\s*"
    if (result.get("exit_code") == 0 and result.get("passed") is True
            and re.search(rf"(?m)^{label} \.\.\. ok$", output) and re.search(tail + r"OK\Z", output)):
        return "passed"
    if (result.get("exit_code") == 1 and result.get("passed") is False
            and re.search(rf"(?m)^FAIL: {label}$", output)
            and re.search(rf'(?m)^  File "[^"\n]+", line [0-9]+, in {method}$', output)
            and re.search(r"(?m)^AssertionError(?::|$)", output)
            and re.search(tail + r"FAILED \(failures=1\)\Z", output)):
        return "assertion_failed"
    return "unobserved"


def _assertion(statement: ast.stmt) -> tuple[ast.expr, object] | None:
    """A literal expected result. In particular, comparing a call to itself is not a control."""
    if isinstance(statement, ast.Assert):
        expr = statement.test
        if (isinstance(expr, ast.Compare) and len(expr.ops) == 1 and isinstance(expr.ops[0], (ast.Eq, ast.Is))
                and isinstance(expr.comparators[0], ast.Constant)):
            return expr.left, expr.comparators[0].value
        if isinstance(expr, ast.UnaryOp) and isinstance(expr.op, ast.Not):
            return expr.operand, False
        return expr, True
    if not isinstance(statement, ast.Expr) or not isinstance(statement.value, ast.Call):
        return None
    call = statement.value
    if (not isinstance(call.func, ast.Attribute) or not isinstance(call.func.value, ast.Name)
            or call.func.value.id != "self" or not call.args):
        return None
    if call.func.attr in ("assertTrue", "assertFalse"):
        return call.args[0], call.func.attr == "assertTrue"
    if call.func.attr in ("assertEqual", "assertIs") and len(call.args) >= 2 and isinstance(call.args[1], ast.Constant):
        return call.args[0], call.args[1].value
    return None


def _asserted_input(data: bytes, command: str) -> tuple[tuple[str, ...], str, object] | None:
    """Match the innermost call, never a conversion shared by unrelated assertions."""
    case, method = command.split()[-1].split(".")[-2:]
    statements = [
        statement for cls in ast.parse(data).body if isinstance(cls, ast.ClassDef) and cls.name == case
        for fn in cls.body if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) and fn.name == method
        for statement in fn.body if not (isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Constant)
                                         and isinstance(statement.value.value, str))
    ]
    if len(statements) != 1 or (assertion := _assertion(statements[0])) is None:
        return None
    expr, expected = assertion
    conversions = []
    while (isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name)
           and expr.func.id in {"bool", "bytes", "float", "int", "len", "list", "repr", "str", "tuple"}
           and len(expr.args) == 1 and not expr.keywords):
        conversions.append(expr.func.id)
        expr = expr.args[0]
    if not isinstance(expr, ast.Call) or not expr.args or expr.keywords:
        return None
    if not all(isinstance(arg, ast.Constant) for arg in expr.args):
        return None
    name = expr.func
    while isinstance(name, ast.Attribute):
        name = name.value
    if not isinstance(name, ast.Name) or name.id in vars(builtins):
        return None
    return (*conversions, ast.dump(expr.func)), ast.dump(expr), expected


def _fingerprint(workdir: Path, commands: list[str], environment: dict[str, str], *,
                 require_control: bool = False) -> dict[str, str]:
    executable = shutil.which(commands[0].split()[0], path=environment["PATH"])
    if not executable or not Path(executable).is_absolute():
        raise ValueError("unbound interpreter")
    binary = Path(executable).resolve(strict=True)
    info = binary.stat()
    modules = []
    asserted = []
    for command in commands:
        path = workdir.joinpath(*command.split()[-1].split(".")[:-2]).with_suffix(".py")
        if not path.resolve(strict=True).is_relative_to(workdir) or not path.is_file():
            raise ValueError("unbound test module")
        with path.open("rb") as stream:
            data = stream.read(2**20 + 1)
        if len(data) > 2**20:
            raise ValueError("test module too large")
        if require_control:
            asserted.append(_asserted_input(data, command))
        modules.append(hashlib.sha256(data).hexdigest())
    if require_control:
        symptom, control = asserted
        if (not symptom or not control or symptom[0] != control[0] or symptom[1] == control[1]
                or symptom[2] == control[2]):
            raise ValueError("invalid behavior pair: assert one function on distinct inputs with distinct expected results")
    return {
        "checks": _check_digest(commands),
        "tests": _digest(modules),
        "environment": _digest([environment, sys.platform, str(binary), info.st_size, info.st_mtime_ns]),
    }


def _valid_trials(value: Any, count: int) -> bool:
    return (isinstance(value, list) and len(value) == count and all(
        isinstance(pair, list) and len(pair) == 2
        and all(outcome in ("passed", "assertion_failed", "unobserved") for outcome in pair)
        for pair in value))


def _verdict(row: dict[str, Any], fingerprint: dict[str, str], count: int, tree: str) -> str:
    if not row:
        return "missing_before"
    for key, digest in fingerprint.items():
        if row.get(key) != digest:
            return key + "_changed"
    before = row.get("before")
    if not _TREE.fullmatch(str(row.get("before_tree"))) or not _valid_trials(before, count):
        return "trial_mismatch"
    if any(control != "passed" for _, control in before):
        return "control_not_established"
    if any(symptom == "unobserved" for symptom, _ in before):
        return "unobserved"
    if not any(symptom == "assertion_failed" for symptom, _ in before):
        return "not_reproduced"
    if "after" not in row:
        return "reproduced"
    if tree != row.get("after_tree"):
        return "stale"
    if tree == row["before_tree"]:
        return "unchanged"
    after = row["after"]
    if not _valid_trials(after, count):
        return "trial_mismatch"
    if any("unobserved" in pair for pair in after):
        return "unobserved"
    if any(control != "passed" for _, control in after):
        return "control_failed"
    return "reproduced_to_fixed" if all(symptom == "passed" for symptom, _ in after) else "still_failing"


def verified_witness(item: dict[str, Any], row: object, tree: str, *, workspace: Path,
                     environment: dict[str, str]) -> bool:
    """Recheck an attempt's pair against its declared requirement, not its prose verdict."""
    if (not isinstance(row, dict) or row.get("id") != item["id"] or row.get("status") != "reproduced_to_fixed"
            or row.get("check") != item["check"] or row.get("control") != item["control"]
            or type(row.get("trials")) is not int or not 1 <= row["trials"] <= 4
            or row.get("checks") != _check_digest([item["check"], item["control"]])
            or not all(_DIGEST.fullmatch(str(row.get(k))) for k in ("tests", "environment"))):
        return False
    try:
        current = _fingerprint(workspace, [item["check"], item["control"]], environment)
    except (OSError, ValueError, RuntimeError):
        return False
    return _verdict(row, current, row["trials"], tree) == "reproduced_to_fixed"


def settled_pair(item: Mapping[str, str], entry: Mapping[str, Any]) -> bool:
    """Read only a complete pair summary populated by DAG settlement."""
    return (entry.get("source") == "omh_gather_evidence" and entry.get("control") == item["control"]
            and entry.get("behavior") == "reproduced_to_fixed"
            and bool(_TREE.fullmatch(str(entry.get("before_tree"))))
            and bool(_TREE.fullmatch(str(entry.get("tree_digest"))))
            and entry["before_tree"] != entry["tree_digest"]
            and bool(_DIGEST.fullmatch(str(entry.get("environment")))))


class Batch:
    """One bounded session ledger. Never hold a profile lock while a test runs."""

    def __init__(self, spec: object, commands: list[str], *, home: Path, hermes: Path,
                 owner: str, workdir: Path, environment: dict[str, str], tree: str):
        if (not isinstance(spec, dict) or set(spec) != {"phase", "ids"}
                or spec["phase"] not in ("before", "after", "status")
                or not isinstance(spec["ids"], list) or not 1 <= len(spec["ids"]) <= 4
                or 2 * len(spec["ids"]) != len(commands) or not owner or not _TREE.fullmatch(tree)):
            raise ValueError("invalid or unbound behavior probe")
        self.phase = spec["phase"]
        self.home = home
        self.tree = tree
        self.workdir = workdir
        self.environment = environment
        lineage = todo_session_lineage(owner, hermes_home=hermes)
        if not lineage:
            raise ValueError("missing conversation binding")
        self.scope = _digest([str(hermes), lineage[-1], str(workdir)])
        self.path = home / "runtime" / "kanban_dag_evidence" / "behavior" / f"{self.scope}.json"
        self.pairs: dict[str, list[str]] = {}
        self.indexes: dict[str, list[int]] = {}
        for i, cid in enumerate(spec["ids"]):
            pair = commands[2 * i:2 * i + 2]
            if (not isinstance(cid, str) or not _ID.fullmatch(cid) or not valid_pair(*pair)
                    or self.pairs.setdefault(cid, pair) != pair):
                raise ValueError("invalid behavior pair: select two distinct test methods in the same class")
            self.indexes.setdefault(cid, []).append(2 * i)
        self.fingerprints = {cid: _fingerprint(workdir, pair, environment, require_control=self.phase == "before")
                             for cid, pair in self.pairs.items()}
        self.original = self._read()

    def _guard_paths(self) -> None:
        _reject_symlink_ancestry(self.path, root=self.home)
        _reject_symlink_ancestry(self.path.with_name(f".{self.path.name}.lock"), root=self.home)

    def _read(self) -> dict[str, Any]:
        self._guard_paths()
        try:
            data = _read_metadata(self.path, _MAX_BYTES)
        except FileNotFoundError:
            return {}
        if (not isinstance(data, dict) or data.get("schema_version") != SCHEMA or data.get("scope") != self.scope
                or not isinstance(data.get("items"), dict) or len(data["items"]) > 128
                or not all(_DIGEST.fullmatch(k) and isinstance(v, dict) for k, v in data["items"].items())):
            raise ValueError("invalid behavior ledger")
        return data["items"]

    def finish(self, results: list[dict[str, Any]], tree: str) -> dict[str, Any]:
        if tree != self.tree:
            raise ValueError("workspace changed during probes")
        rows = []
        updates = {}
        for cid, pair in self.pairs.items():
            fingerprint = self.fingerprints[cid]
            if fingerprint != _fingerprint(self.workdir, pair, self.environment):
                raise ValueError("probe binding changed")
            indexes = self.indexes[cid]
            key = _digest(cid)
            row = dict(self.original.get(key, {}))
            if self.phase != "status":
                measured = [[observation(pair[j], results[i + j]) for j in (0, 1)] for i in indexes]
                if self.phase == "before":
                    row = {**fingerprint, "before_tree": tree, "before": measured}
                elif row and all(row.get(k) == v for k, v in fingerprint.items()):
                    row.update(after_tree=tree, after=measured)
                updates[key] = row
            status = _verdict(row, fingerprint, len(indexes), tree)
            report = {"id": cid, "status": status, "check": pair[0], "control": pair[1],
                      "trials": len(indexes), **fingerprint}
            if all(row.get(k) == v for k, v in fingerprint.items()):
                for phase in ("before", "after"):
                    if _valid_trials(row.get(phase), len(indexes)) and _TREE.fullmatch(str(row.get(phase + "_tree"))):
                        report[phase] = row[phase]
                        report[phase + "_tree"] = row[phase + "_tree"]
            rows.append(report)
        if updates:
            self._guard_paths()
            with _awareness_delivery_lock(self.path, timeout_seconds=2) as mechanism:
                current = self._read()
                if mechanism == "none" or any(current.get(k) != self.original.get(k) for k in updates):
                    raise ValueError("concurrent behavior update")
                current.update(updates)
                payload = {"schema_version": SCHEMA, "scope": self.scope, "items": current}
                if len(current) > 128 or len(json.dumps(payload).encode()) >= _MAX_BYTES:
                    raise ValueError("behavior ledger full")
                _write_delivery_record(self.path, payload, compact=True)
        rows.sort(key=lambda row: row["status"] == "reproduced_to_fixed")
        return {"schema_version": SCHEMA, "phase": self.phase, "items": rows, "tree_digest": tree,
                "verified": all(row["status"] == "reproduced_to_fixed" for row in rows)}
