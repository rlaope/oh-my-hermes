"""Gate: a JSON reader that means to survive bad input catches what `json` really raises.

`json.loads` / `json.load` raise more than `json.JSONDecodeError`:

* `RecursionError` on deeply nested input (`[` * depth): depth ~1000 is enough on
  Python 3.11, ~20000 on 3.12/3.13, ~100000 on 3.14. A 4 KB state file can hold
  a depth of 2048.
* a plain `ValueError` that is not a `JSONDecodeError`, e.g. `json.loads("1" * 5000)`
  (the int-string conversion limit) on every supported Python.

In the 30 days before 2026-12-22, OMH fixed this sixteen times, one reader at a
time (67f0bdf44, 5e423ed71, 1219e536b, dc276e9dd, 3bedc5e4e, e64ce4851, 12ea7dc21,
6820ab074, becb910e4, 2dde1d3e0, a13b1f8d8, bd546f263, 4e8663943, 623f1a73c,
44ce44799, e6a7b83a6). Each one was a reader wrapped in `try` to survive a bad
file, record or reply, whose handler named `JSONDecodeError` or `ValueError`, so
one deep or huge record still escaped as a traceback.

This module re-derives every such reader from source. A `json.load(s)` call
counts when the `try` blocks around it, inside its own function, catch any
parse-shaped error (`JSONDecodeError`, `ValueError`, `UnicodeError`, `TypeError`,
`RecursionError`, `Exception`). The guard is then complete only when it covers
both `ValueError` (or `Exception`) and `RecursionError` (or `RuntimeError` /
`Exception`). A call with no parse-shaped handler is not judged: letting the
error propagate is a decision this gate does not second-guess.

Sites that were already on main when the gate landed are pinned per file and
function in `tests/fixtures/json_reader_guard_sites.json` (a ratchet). A new site
fails; a fixed site must leave the list, so the list only shrinks.
"""

from __future__ import annotations

import ast
import json
import unittest
from collections import Counter
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOT = REPO_ROOT / "src"
KNOWN_SITES_PATH = REPO_ROOT / "tests" / "fixtures" / "json_reader_guard_sites.json"

_VALUE_COVER = frozenset({"ValueError", "Exception", "BaseException"})
_RECURSION_COVER = frozenset({"RecursionError", "RuntimeError", "Exception", "BaseException"})
_PARSE_SHAPED = frozenset({
    "JSONDecodeError", "ValueError", "UnicodeError", "UnicodeDecodeError", "TypeError",
    "RecursionError", "Exception", "BaseException",
})

LESSON = (
    "A JSON reader guards against bad input but its `except` misses what `json` raises.\n"
    "What goes wrong: json.loads raises RecursionError on deep nesting (depth ~1000 on 3.11) and a plain\n"
    "ValueError on a 5000-digit number, so one bad record escapes the handler as a traceback.\n"
    "Past fix: 67f0bdf44 'fix(kanban): tolerate deeply nested lifecycle records during board reads'\n"
    "(15 more like it in 30 days).\n"
    "Correct form:\n"
    "    try: data = json.loads(text)\n"
    "    except (ValueError, RecursionError): return <the reader's unreadable result>\n"
    "(`ValueError` already covers `json.JSONDecodeError`.)"
)


def _handler_names(handler: ast.ExceptHandler) -> set[str]:
    if handler.type is None:
        return {"BaseException"}
    nodes = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
    names = set()
    for node in nodes:
        if isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
    return names


def _is_json_load(call: ast.Call) -> bool:
    func = call.func
    return (isinstance(func, ast.Attribute) and func.attr in {"loads", "load"}
            and isinstance(func.value, ast.Name) and "json" in func.value.id.lower())


def unguarded_json_reads(source: str) -> list[tuple[int, str, str]]:
    """(line, enclosing function, missing exceptions) for every incomplete JSON read guard."""
    tree = ast.parse(source)
    parent = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    found = []
    for call in ast.walk(tree):
        if not (isinstance(call, ast.Call) and _is_json_load(call)):
            continue
        handled: set[str] = set()
        node = call
        while node in parent:
            up = parent[node]
            if isinstance(up, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                break
            if isinstance(up, ast.Try) and node in up.body:
                for handler in up.handlers:
                    handled |= _handler_names(handler)
            node = up
        if not handled & _PARSE_SHAPED:
            continue
        missing = [name for name, cover in (("ValueError", _VALUE_COVER), ("RecursionError", _RECURSION_COVER))
                   if not handled & cover]
        if not missing:
            continue
        scopes = []
        up = parent.get(call)
        while up is not None:
            if isinstance(up, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                scopes.append(up.name)
            up = parent.get(up)
        found.append((call.lineno, ".".join(reversed(scopes)) or "<module>", "+".join(missing)))
    return found


def live_sites() -> tuple[Counter[str], dict[str, list[str]]]:
    counts: Counter[str] = Counter()
    where: dict[str, list[str]] = {}
    for path in sorted(SOURCE_ROOT.rglob("*.py")):
        relative = path.relative_to(REPO_ROOT).as_posix()
        for line, scope, missing in unguarded_json_reads(path.read_text(encoding="utf-8")):
            key = f"{relative}::{scope}"
            counts[key] += 1
            where.setdefault(key, []).append(f"{relative}:{line} {scope} misses {missing}")
    return counts, where


def known_sites() -> Counter[str]:
    return Counter(json.loads(KNOWN_SITES_PATH.read_text(encoding="utf-8"))["sites"])


class JsonReaderGuardPolicyTests(unittest.TestCase):
    def test_no_new_json_reader_misses_recursion_or_value_errors(self) -> None:
        live, where = live_sites()
        known = known_sites()
        new = [line for key, count in sorted(live.items()) if count > known.get(key, 0) for line in where[key]]
        self.assertEqual(new, [], "\n" + LESSON + "\nNew sites:\n  " + "\n  ".join(new))

    def test_fixed_sites_leave_the_known_list(self) -> None:
        live, _where = live_sites()
        stale = sorted(f"{key}: pinned {count}, live {live.get(key, 0)}"
                       for key, count in known_sites().items() if live.get(key, 0) < count)
        self.assertEqual(stale, [], f"lower these counts (or drop the key) in {KNOWN_SITES_PATH.name}; "
                                    "the ratchet only shrinks")

    def test_scan_is_not_vacuous(self) -> None:
        live, _where = live_sites()
        # The fixed readers stay fixed and the scan still sees the pinned ones.
        self.assertGreater(sum(live.values()), 100)

    def test_scan_flags_the_real_pre_fix_shapes(self) -> None:
        # Reduced from the parent commits of three past fixes; each must be flagged.
        before_67f0bdf44 = (  # kanban_receipt_store
            "def read(path):\n    try:\n        return json.loads(path.read_text())\n"
            "    except (OSError, ValueError, TypeError):\n        return None\n")
        before_a13b1f8d8 = (  # routing_log_calibration._read_routing_record
            "def read(path):\n    try:\n        return json.loads(path.read_text())\n"
            "    except (OSError, json.JSONDecodeError):\n        return None\n")
        before_44ce44799 = (  # tui transcript
            "def read(text):\n    try:\n        return json.loads(text)\n    except ValueError:\n        return None\n")
        self.assertEqual([f[2] for f in unguarded_json_reads(before_67f0bdf44)], ["RecursionError"])
        self.assertEqual([f[2] for f in unguarded_json_reads(before_a13b1f8d8)], ["ValueError+RecursionError"])
        self.assertEqual([f[2] for f in unguarded_json_reads(before_44ce44799)], ["RecursionError"])

    def test_scan_passes_the_fixed_shapes_and_unjudged_calls(self) -> None:
        fixed = "def read(t):\n    try:\n        return json.loads(t)\n    except (ValueError, RecursionError):\n        return None\n"
        broad = "def read(t):\n    try:\n        return json.loads(t)\n    except Exception:\n        return None\n"
        propagates = "def read(t):\n    return json.loads(t)\n"
        os_only = "def read(p):\n    try:\n        return json.loads(p.read_text())\n    except OSError:\n        return None\n"
        nested = ("def read(t):\n    try:\n        try:\n            return json.loads(t)\n"
                  "        except ValueError:\n            return None\n    except RecursionError:\n        return None\n")
        for source in (fixed, broad, propagates, os_only, nested):
            with self.subTest(source=source):
                self.assertEqual(unguarded_json_reads(source), [])

    def test_the_failure_text_holds_the_lesson(self) -> None:
        # The message is the teaching surface: what breaks, a real commit, the correct form.
        for needed in ("RecursionError", "67f0bdf44", "except (ValueError, RecursionError)"):
            self.assertIn(needed, LESSON)
        self.assertTrue(isinstance(json.JSONDecodeError("x", "y", 0), ValueError))


if __name__ == "__main__":
    unittest.main()
