"""Gate: a JSON reader that means to survive bad input catches what `json` really raises.

`json.loads` / `json.load` (and `JSONDecoder().decode` / `.raw_decode`) raise more
than `json.JSONDecodeError`:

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

What counts as a JSON read (names are resolved once per file, no data flow):
`json.load(s)` through `import json` or `import json as j`; `load`/`loads` taken
by `from json import ...` (any `as` name); a local or default-argument alias
`loads = json.loads`; and `.decode` / `.raw_decode` on `json.JSONDecoder(...)`,
on a name bound to one, or on a name bound to `json.JSONDecoder(...).decode`.

What counts as a guard: the `except` clauses of every `try` around the call inside
its own function, plus `with contextlib.suppress(...)` blocks. A handler whose body
is a bare `raise` (re-raises the same error) guards nothing. Exception names are
resolved through module-level tuple constants, including `*EXTRA` and nested
tuples. The call is judged only when some guard catches a parse-shaped error
(`JSONDecodeError`, `ValueError`, `UnicodeError`, `TypeError`, `RecursionError`,
`Exception`); letting the error propagate is a decision this gate leaves alone.
A guard is complete when it covers both `ValueError` (or `Exception`) and
`RecursionError` (or `RuntimeError` / `Exception`). A guard that catches only
`RecursionError` and turns it into `ValueError` (`except RecursionError: raise
ValueError(...)`) is complete as well: every other parse error is a `ValueError`
already, so the caller sees one closed type.

Known limits, by choice (this is the last round of shapes):
* `except*`, a `lambda` inside `try` (the walk stops at the lambda), exception
  classes renamed with `as` or assigned to a new name (no live site, 2026-12-22);
* a walrus alias of a reader (`(loads := json.loads)(s)`);
* a helper call: `json.loads` inside a function the `try` calls is judged in the
  helper, never against the caller's handler. Such readers are found by review
  and pinned by `test_json_reader_damaged_records.py` instead;
* a same-kind swap inside one function: the list keeps what each function's
  sites miss, not their lines, so fixing one site and adding another that misses
  the same exception in the same function passes.

Sites that were on main when the gate landed and are not fixed are pinned in
`tests/fixtures/json_reader_guard_sites.json`, one entry per `file::function`
with each site's missing exceptions and the reason it stays. A new site fails,
and so does a pinned site whose handler gets worse (misses more) or a second site
in a pinned function. A fixed site must leave the list, so it only shrinks.
"""

from __future__ import annotations

import ast
from functools import cache
import json
import unittest
from pathlib import Path

if __package__:
    from ._policy_ast import parse_source, policy_nodes
else:
    from _policy_ast import parse_source, policy_nodes

REPO_ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOT = REPO_ROOT / "src"
KNOWN_SITES_PATH = REPO_ROOT / "tests" / "fixtures" / "json_reader_guard_sites.json"

_VALUE_COVER = frozenset({"ValueError", "Exception", "BaseException"})
_RECURSION_COVER = frozenset({"RecursionError", "RuntimeError", "Exception", "BaseException"})
_PARSE_SHAPED = frozenset({
    "JSONDecodeError", "ValueError", "TypeError", "RecursionError", "Exception", "BaseException",
})  # UnicodeError/UnicodeDecodeError alone guard a text read (`read_text`, `.decode`), not the parse
_LOAD_NAMES = frozenset({"load", "loads"})
_DECODER_METHODS = frozenset({"decode", "raw_decode"})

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


class _FileNames:
    """Names resolved once per file: json modules, load aliases, decoders, tuple constants."""

    def __init__(self, tree: ast.Module, nodes: list[ast.AST]) -> None:
        self.json_modules: set[str] = set()
        self.loaders: set[str] = set()
        self.decoders: set[str] = set()
        self.decoder_methods: set[str] = set()
        self.tuples: dict[str, ast.expr] = {}
        self.value_errors: set[str] = {"ValueError"}
        for node in nodes:
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "json":
                        self.json_modules.add(alias.asname or "json")
            elif isinstance(node, ast.ImportFrom) and node.module == "json" and node.level == 0:
                for alias in node.names:
                    if alias.name in _LOAD_NAMES:
                        self.loaders.add(alias.asname or alias.name)
        for node in nodes:
            for target, value in _bindings(node):
                if isinstance(value, ast.Name) and value.id in self.json_modules:
                    self.json_modules.add(target)
                elif self.is_json_load_ref(value):
                    self.loaders.add(target)
                elif self._is_decoder_ctor(value):
                    self.decoders.add(target)
                elif (isinstance(value, ast.Attribute) and value.attr in _DECODER_METHODS
                      and self._is_decoder_ctor(value.value)):
                    self.decoder_methods.add(target)
        for node in nodes:
            if isinstance(node, ast.ClassDef) and any(
                    isinstance(base, ast.Name) and base.id in self.value_errors for base in node.bases):
                self.value_errors.add(node.name)
        self.class_tuples: dict[str, ast.expr] = {}
        for node in tree.body:
            self._collect_tuples(node, self.tuples)
            if isinstance(node, ast.ClassDef):
                for member in node.body:
                    self._collect_tuples(member, self.class_tuples)

    @staticmethod
    def _collect_tuples(node: ast.stmt, into: dict[str, ast.expr]) -> None:
        """`NAME = (...)` and `NAME: T = (...)` at module or class level."""
        for target, value in _bindings(node) if isinstance(node, (ast.Assign, ast.AnnAssign)) else ():
            if isinstance(value, ast.Tuple):
                into[target] = value

    def is_json_load_ref(self, node: ast.AST) -> bool:
        return (isinstance(node, ast.Attribute) and node.attr in _LOAD_NAMES
                and isinstance(node.value, ast.Name) and node.value.id in self.json_modules)

    def _is_decoder_ctor(self, node: ast.AST) -> bool:
        if not isinstance(node, ast.Call):
            return False
        func = node.func
        return ((isinstance(func, ast.Attribute) and func.attr == "JSONDecoder"
                 and isinstance(func.value, ast.Name) and func.value.id in self.json_modules)
                or (isinstance(func, ast.Name) and func.id == "JSONDecoder"))

    def is_json_read(self, call: ast.Call) -> bool:
        func = call.func
        if self.is_json_load_ref(func):
            return True
        if isinstance(func, ast.Name):
            return func.id in self.loaders or func.id in self.decoder_methods
        if isinstance(func, ast.Attribute) and func.attr in _DECODER_METHODS:
            target = func.value
            return self._is_decoder_ctor(target) or (isinstance(target, ast.Name) and target.id in self.decoders)
        return False

    def exception_names(self, node: ast.expr | None, seen: frozenset[str] = frozenset()) -> set[str]:
        if node is None:
            return {"BaseException"}
        if isinstance(node, ast.Tuple):
            names: set[str] = set()
            for element in node.elts:
                names |= self.exception_names(element.value if isinstance(element, ast.Starred) else element, seen)
            return names
        if isinstance(node, ast.Name):
            if node.id in self.tuples and node.id not in seen:
                return self.exception_names(self.tuples[node.id], seen | {node.id})
            return {node.id}
        if isinstance(node, ast.Attribute):
            # `self.ERRORS` / `Cls.ERRORS`: a tuple a class in this file binds; otherwise the attribute's own name.
            if node.attr in self.class_tuples and node.attr not in seen:
                return self.exception_names(self.class_tuples[node.attr], seen | {node.attr})
            return {node.attr}
        return set()


def _bindings(node: ast.AST):
    """(name, value) for `name = value`, `name: T = value` and parameter defaults."""
    if isinstance(node, ast.Assign):
        for target in node.targets:
            if isinstance(target, ast.Name):
                yield target.id, node.value
    elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
        yield node.target.id, node.value
    elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
        args = node.args
        positional = [*args.posonlyargs, *args.args]
        for arg, default in zip(positional[len(positional) - len(args.defaults):], args.defaults):
            yield arg.arg, default
        for arg, default in zip(args.kwonlyargs, args.kw_defaults):
            if default is not None:
                yield arg.arg, default


def _only_reraises(handler: ast.ExceptHandler) -> bool:
    """The handler ends by re-raising what it caught (`raise` or `raise <bound name>`), after logging or not.

    Such a handler lets the error out, so it guards nothing."""
    if not handler.body or not isinstance(handler.body[-1], ast.Raise):
        return False
    # Only plain statements (a log call, an assignment) may come before the raise. A handler that tries
    # another way first (a loop, an `if`, a `return`, a nested `try`) recovers some input, so it does guard.
    if not all(isinstance(stmt, (ast.Expr, ast.Assign, ast.AnnAssign, ast.AugAssign, ast.Pass))
               for stmt in handler.body[:-1]):
        return False
    raised = handler.body[-1]
    if raised.exc is None:
        return True
    return handler.name is not None and isinstance(raised.exc, ast.Name) and raised.exc.id == handler.name


def _converts_recursion_to_value_error(handler: ast.ExceptHandler, caught: set[str], names: _FileNames) -> bool:
    """`except RecursionError: raise ValueError(...)` (or a ValueError subclass the file defines).

    Every other parse error is a ValueError already, so the caller sees one closed type."""
    if "RecursionError" not in caught or not handler.body or not isinstance(handler.body[-1], ast.Raise):
        return False
    raised = handler.body[-1].exc
    target = raised.func if isinstance(raised, ast.Call) else raised
    return isinstance(target, ast.Name) and target.id in names.value_errors


def _guard_names(call: ast.Call, parent: dict[ast.AST, ast.AST], names: _FileNames) -> set[str]:
    handled: set[str] = set()
    node: ast.AST = call
    while node in parent:
        up = parent[node]
        if isinstance(up, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            break
        if isinstance(up, ast.Try) and node in up.body:
            for handler in up.handlers:
                if _only_reraises(handler):
                    continue
                caught = names.exception_names(handler.type)
                handled |= caught
                if _converts_recursion_to_value_error(handler, caught, names):
                    handled.add("ValueError")
        elif isinstance(up, (ast.With, ast.AsyncWith)) and node in up.body:
            for item in up.items:
                context = item.context_expr
                if (isinstance(context, ast.Call) and isinstance(context.func, (ast.Attribute, ast.Name))
                        and (getattr(context.func, "attr", None) or getattr(context.func, "id", None)) == "suppress"):
                    for argument in context.args:
                        handled |= names.exception_names(argument)
        node = up
    return handled


def _json_reads(source: str) -> tuple[int, list[tuple[int, str, str]]]:
    """Count and check the same calls, retaining the tree only while scanning this file."""
    tree = parse_source(source)
    nodes = list(policy_nodes(tree))
    # Imports, assignments, classes and named functions are statements.
    # Lambda defaults can bind loader aliases too.
    names = _FileNames(tree, [node for node in nodes if isinstance(node, (ast.stmt, ast.Lambda))])
    reads = [node for node in nodes if isinstance(node, ast.Call) and names.is_json_read(node)]
    if not reads:
        return 0, []
    parent = {child: node for node in nodes for child in ast.iter_child_nodes(node)}
    found = []
    for call in reads:
        handled = _guard_names(call, parent, names)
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
    return len(reads), found


def unguarded_json_reads(source: str) -> list[tuple[int, str, str]]:
    return _json_reads(source)[1]


@cache
def live_sites() -> tuple[dict[str, list[str]], dict[str, list[str]], dict[str, int]]:
    """(file::function -> sorted missing kinds, file::function -> report lines, scan totals)."""
    unittest.addModuleCleanup(live_sites.cache_clear)
    missing: dict[str, list[str]] = {}
    where: dict[str, list[str]] = {}
    totals = {"files": 0, "json_reads": 0}
    for path in sorted(SOURCE_ROOT.rglob("*.py")):
        relative = path.relative_to(REPO_ROOT).as_posix()
        source = path.read_text(encoding="utf-8")
        totals["files"] += 1
        count, findings = _json_reads(source)
        totals["json_reads"] += count
        for line, scope, kind in findings:
            key = f"{relative}::{scope}"
            missing.setdefault(key, []).append(kind)
            where.setdefault(key, []).append(f"{relative}:{line} {scope} misses {kind}")
    return {key: sorted(kinds) for key, kinds in missing.items()}, where, totals


def known_sites() -> dict[str, dict[str, object]]:
    return json.loads(KNOWN_SITES_PATH.read_text(encoding="utf-8"))["sites"]


def _covers(pinned: list[str], live: list[str]) -> bool:
    """Every live site matches a distinct pinned site that misses at least as much."""
    available = sorted(pinned, key=len)
    for kind in sorted(live, key=len, reverse=True):
        need = set(kind.split("+"))
        match = next((p for p in available if need <= set(p.split("+"))), None)
        if match is None:
            return False
        available.remove(match)
    return True


def ratchet_breaks(live: dict[str, list[str]], known: dict[str, dict[str, object]]) -> list[str]:
    """Live functions not covered by their pin: new, more sites, or a site that misses more."""
    return [key for key, kinds in sorted(live.items())
            if not _covers(list(known.get(key, {}).get("missing", [])), kinds)]


def ratchet_stale(live: dict[str, list[str]], known: dict[str, dict[str, object]]) -> list[str]:
    """Pins that claim more than the code has now: they must shrink."""
    return sorted(f"{key}: pinned {entry['missing']}, live {live.get(key, [])}"
                  for key, entry in known.items() if sorted(entry["missing"]) != live.get(key, []))


class JsonReaderGuardPolicyTests(unittest.TestCase):
    def test_no_new_json_reader_misses_recursion_or_value_errors(self) -> None:
        live, where, _totals = live_sites()
        known = known_sites()
        new = [f"{line} (pinned: {known.get(key, {}).get('missing', [])})"
               for key in ratchet_breaks(live, known) for line in where[key]]
        self.assertEqual(new, [], "\n" + LESSON + "\nNew or worse sites:\n  " + "\n  ".join(new))

    def test_fixed_sites_leave_the_known_list(self) -> None:
        live, _where, _totals = live_sites()
        self.assertEqual(ratchet_stale(live, known_sites()), [],
                         f"shrink these entries in {KNOWN_SITES_PATH.name}; the list only shrinks")

    def test_every_pinned_site_says_why_it_stays(self) -> None:
        for key, entry in known_sites().items():
            with self.subTest(site=key):
                self.assertTrue(str(entry.get("reason", "")).strip())

    def test_scan_is_not_vacuous(self) -> None:
        # The scan must still reach the source tree and its JSON reads, however few bugs remain.
        _live, _where, totals = live_sites()
        self.assertGreater(totals["files"], 1000)
        self.assertGreater(totals["json_reads"], 300)

    def test_the_ratchet_catches_a_worse_handler_and_a_swapped_site(self) -> None:
        pinned = {"src/a.py::f": {"missing": ["RecursionError"], "reason": "x"}}
        # A: the pinned handler narrows from ValueError to JSONDecodeError and now also misses ValueError.
        self.assertEqual(len(ratchet_breaks({"src/a.py::f": ["ValueError+RecursionError"]}, pinned)), 1)
        # B: the pinned site is fixed and a new one appears in the same function with a worse handler.
        self.assertEqual(len(ratchet_breaks({"src/a.py::f": ["ValueError"]}, pinned)), 1)
        # A second site in a pinned function is new as well.
        self.assertEqual(len(ratchet_breaks({"src/a.py::f": ["RecursionError", "RecursionError"]}, pinned)), 1)
        # The pin itself still passes, and a fix that only clears part of a pin must shrink it.
        self.assertEqual(ratchet_breaks({"src/a.py::f": ["RecursionError"]}, pinned), [])
        wide = {"src/a.py::f": {"missing": ["ValueError+RecursionError"], "reason": "x"}}
        self.assertEqual(ratchet_breaks({"src/a.py::f": ["RecursionError"]}, wide), [])
        self.assertEqual(len(ratchet_stale({"src/a.py::f": ["RecursionError"]}, wide)), 1)

    def test_scan_flags_the_real_pre_fix_shapes(self) -> None:
        # Reduced from the parent commits of past fixes; each must be flagged.
        before_67f0bdf44 = (  # kanban_receipt_store
            "def read(path):\n    try:\n        return json.loads(path.read_text())\n"
            "    except (OSError, ValueError, TypeError):\n        return None\n")
        before_a13b1f8d8 = (  # routing_log_calibration._read_routing_record
            "def read(path):\n    try:\n        return json.loads(path.read_text())\n"
            "    except (OSError, json.JSONDecodeError):\n        return None\n")
        before_44ce44799 = (  # tui transcript: a module decoder's raw_decode
            "import json\n_JSON = json.JSONDecoder()\n"
            "def read(text):\n    try:\n        return _JSON.raw_decode(text)\n    except ValueError:\n        return None\n")
        for source, expected in ((before_67f0bdf44, "RecursionError"), (before_a13b1f8d8, "ValueError+RecursionError"),
                                 (before_44ce44799, "RecursionError")):
            source = source if source.startswith("import json") else "import json\n" + source
            with self.subTest(source=source):
                self.assertEqual([f[2] for f in unguarded_json_reads(source)], [expected])

    def test_scan_resolves_aliases_constants_decoders_and_suppress(self) -> None:
        # Shapes four live bugs had (model_inventory/model_recommendations, fanout_journal,
        # session_file_activity) and the import spellings the review listed.
        cases = {
            "tuple constant": ("import json\nREAD_ERRORS = (OSError, json.JSONDecodeError)\n"
                               "def f(s):\n    try:\n        return json.loads(s)\n    except READ_ERRORS:\n        return None\n",
                               ["ValueError+RecursionError"]),
            "from json import loads": ("from json import loads\ndef f(s):\n    try:\n        return loads(s)\n"
                                       "    except ValueError:\n        return None\n", ["RecursionError"]),
            "from json import load": ("from json import load\ndef f(fh):\n    try:\n        return load(fh)\n"
                                      "    except ValueError:\n        return None\n", ["RecursionError"]),
            "import json as j": ("import json as j\ndef f(s):\n    try:\n        return j.loads(s)\n"
                                 "    except ValueError:\n        return None\n", ["RecursionError"]),
            "local alias": ("import json\ndef f(s):\n    try:\n        loads = json.loads\n        return loads(s)\n"
                            "    except (json.JSONDecodeError, RecursionError):\n        return None\n", ["ValueError"]),
            "default alias": ("import json\ndef f(s, loads=json.loads):\n    try:\n        return loads(s)\n"
                              "    except (json.JSONDecodeError, RecursionError):\n        return None\n", ["ValueError"]),
            "raw_decode": ("import json\ndef f(s):\n    try:\n        return json.JSONDecoder().raw_decode(s)\n"
                           "    except ValueError:\n        return None\n", ["RecursionError"]),
            "decode method": ("import json\ndef f(s):\n    try:\n        return json.JSONDecoder().decode(s)\n"
                              "    except ValueError:\n        return None\n", ["RecursionError"]),
            "suppress": ("import contextlib, json\ndef f(s):\n    with contextlib.suppress(ValueError):\n"
                         "        return json.loads(s)\n", ["RecursionError"]),
            "re-raising outer handler": ("import json\ndef f(s):\n    try:\n        try:\n            return json.loads(s)\n"
                                         "        except ValueError:\n            return None\n"
                                         "    except RecursionError:\n        raise\n", ["RecursionError"]),
            "fallback then re-raise (kanban_guards before its fix)": (
                "import json\ndef f(text):\n    try:\n        return json.loads(text)\n"
                "    except json.JSONDecodeError:\n        for line in text.split('\\n'):\n"
                "            try:\n                return json.loads(line)\n"
                "            except json.JSONDecodeError:\n                continue\n        raise\n",
                ["ValueError+RecursionError", "ValueError+RecursionError"]),
            "log and re-raise": ("import json, logging\ndef f(s):\n    try:\n        try:\n            return json.loads(s)\n"
                                 "        except ValueError:\n            return None\n"
                                 "    except RecursionError:\n        logging.warning('deep')\n        raise\n",
                                 ["RecursionError"]),
            "re-raise the bound error": ("import json\ndef f(s):\n    try:\n        try:\n            return json.loads(s)\n"
                                         "        except ValueError:\n            return None\n"
                                         "    except RecursionError as exc:\n        raise exc\n", ["RecursionError"]),
            "annotated tuple constant": ("import json\nREAD_ERRORS: tuple[type[Exception], ...] = (OSError, json.JSONDecodeError)\n"
                                         "def f(s):\n    try:\n        return json.loads(s)\n    except READ_ERRORS:\n        return None\n",
                                         ["ValueError+RecursionError"]),
            "class-level tuple constant": ("import json\nclass R:\n    ERRORS = (OSError, json.JSONDecodeError)\n"
                                           "    def f(self, s):\n        try:\n            return json.loads(s)\n"
                                           "        except self.ERRORS:\n            return None\n"
                                           "    def g(self, s):\n        try:\n            return json.loads(s)\n"
                                           "        except R.ERRORS:\n            return None\n",
                                           ["ValueError+RecursionError", "ValueError+RecursionError"]),
        }
        for name, (source, expected) in cases.items():
            with self.subTest(shape=name):
                self.assertEqual([f[2] for f in unguarded_json_reads(source)], expected)

    def test_scan_passes_the_fixed_shapes_and_unjudged_calls(self) -> None:
        cases = {
            "fixed": "import json\ndef read(t):\n    try:\n        return json.loads(t)\n    except (ValueError, RecursionError):\n        return None\n",
            "broad": "import json\ndef read(t):\n    try:\n        return json.loads(t)\n    except Exception:\n        return None\n",
            "propagates": "import json\ndef read(t):\n    return json.loads(t)\n",
            "os only": "import json\ndef read(p):\n    try:\n        return json.loads(p.read_text())\n    except OSError:\n        return None\n",
            "nested": ("import json\ndef read(t):\n    try:\n        try:\n            return json.loads(t)\n"
                       "        except ValueError:\n            return None\n    except RecursionError:\n        return None\n"),
            "recursion to ValueError": ("import json\ndef read(t):\n    try:\n        return json.loads(t)\n"
                                        "    except RecursionError as exc:\n        raise ValueError('too deep') from exc\n"),
            "starred constant": ("import json\nEXTRA = (RecursionError,)\ndef read(t):\n    try:\n        return json.loads(t)\n"
                                 "    except (ValueError, *EXTRA):\n        return None\n"),
            "nested tuple": ("import json\ndef read(t):\n    try:\n        return json.loads(t)\n"
                             "    except ((OSError, ValueError), RecursionError):\n        return None\n"),
            "suppress around try": ("import contextlib, json\ndef read(t):\n    with contextlib.suppress(RecursionError):\n"
                                    "        try:\n            return json.loads(t)\n        except ValueError:\n            return None\n"),
            "a variable named json_loader": ("def read(json_loader, p):\n    try:\n        return json_loader.load(p)\n"
                                             "    except ValueError:\n        return None\n"),
            "read_text under a UTF-8-only handler": ("import json\ndef read(p):\n    try:\n        text = p.read_text()\n"
                                                     "    except (OSError, UnicodeDecodeError):\n        return None\n"
                                                     "    try:\n        return json.loads(text)\n"
                                                     "    except (ValueError, RecursionError):\n        return None\n"),
            "UTF-8-only handler around an inline read": ("import json\ndef read(p):\n    try:\n        return json.loads(p.read_text())\n"
                                                         "    except (OSError, UnicodeDecodeError):\n        return None\n"),
            "annotated tuple constant, complete": ("import json\nERRS: tuple[type[Exception], ...] = (OSError, ValueError, RecursionError)\n"
                                                   "def read(s):\n    try:\n        return json.loads(s)\n    except ERRS:\n        return None\n"),
        }
        for name, source in cases.items():
            with self.subTest(shape=name):
                self.assertEqual(unguarded_json_reads(source), [])

    def test_the_failure_text_holds_the_lesson(self) -> None:
        # The message is the teaching surface: what breaks, a real commit, the correct form.
        for needed in ("RecursionError", "67f0bdf44", "except (ValueError, RecursionError)"):
            self.assertIn(needed, LESSON)
        self.assertTrue(isinstance(json.JSONDecodeError("x", "y", 0), ValueError))


if __name__ == "__main__":
    unittest.main()
