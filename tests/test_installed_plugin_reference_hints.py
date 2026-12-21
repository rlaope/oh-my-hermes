"""Reference-aware hints through a managed bundle with no importable core OMH."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from _cli_harness import run_cli
from omh.skills.catalog import routable_definitions
from test_routing_reference_regions import HINT_DIRECT_CONTROLS, protected_hint_forms


STANDALONE_PROBE = r'''
import importlib.util
import json
from pathlib import Path
import sys

plugin_dir = Path(sys.argv[1])
assert importlib.util.find_spec('omh') is None
spec = importlib.util.spec_from_file_location(
    '_reference_plugin', plugin_dir / '__init__.py',
    submodule_search_locations=[str(plugin_dir)],
)
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)

class Context:
    def __init__(self):
        self.tools = {}
    def register_tool(self, name, *args, **kwargs):
        self.tools[name] = args[2]
    def register_hook(self, name, handler):
        pass

context = Context()
module.register(context)
from _reference_plugin.awareness import awareness_route_hint
from _reference_plugin.context_brief import build_context_brief
results = []
for message in json.load(sys.stdin):
    brief = build_context_brief(message, source='hermes-agent')
    results.append({
        'awareness': awareness_route_hint(message),
        'tool_hint': brief['route_hint'],
        'message': brief['message'],
    })
assert not any(name == 'omh' or name.startswith('omh.') for name in sys.modules)
print(json.dumps(results))
'''
# The probe runs this many messages a subprocess, each under PROBE_TIMEOUT_S, so no one subprocess carries the whole
# batch. Measured on 2026-10-23 (macOS, b16fe58d6): 805 messages, about 29 ms each; the slowest 100-message chunk took
# 3.5 s, and a probe with no message 0.1 s. The whole batch in one subprocess timed out at 60 s on Windows CI (runs
# 39770637903 and #2232's), so a runner there is at least 2.6x slower; at that pace a chunk takes about 9 s, which
# leaves the 60 s timeout a margin of over 6x.
PROBE_CHUNK = 100
PROBE_TIMEOUT_S = 60


class InstalledPluginReferenceHintTests(unittest.TestCase):
    def test_managed_standalone_plugin_keeps_references_inert_and_controls_active(self) -> None:
        cases = []
        for definition in routable_definitions():
            text = f'{definition.name} {" ".join(definition.triggers)} {definition.description}'
            for reference in protected_hint_forms(text):
                cases.append(('For reference:\n' + reference, ''))
        for message, expected in HINT_DIRECT_CONTROLS:
            cases.append((message, expected))
            for reference in protected_hint_forms('research jit-learn workflow-learning $ulw-work'):
                cases.extend(((message + '\n' + reference, expected), (reference + '\n' + message, expected)))
        with TemporaryDirectory(prefix='omh-installed-reference-') as temporary:
            root = Path(temporary)
            plugin_dir = root / 'hermes' / 'plugins' / 'omh'
            status, _, stderr = run_cli([
                '--omh-home', str(root / 'omh'), '--hermes-home', str(root / 'hermes'),
                'setup', '--with-plugin',
            ])
            self.assertEqual(status, 0, stderr)
            rows = []
            for start in range(0, len(cases), PROBE_CHUNK):
                result = subprocess.run(
                    [sys.executable, '-I', '-S', '-B', '-c', STANDALONE_PROBE, str(plugin_dir)],
                    input=json.dumps([message for message, _ in cases[start:start + PROBE_CHUNK]]),
                    cwd=root, env={**os.environ, 'HOME': str(root / 'home'),
                                   'OMH_HOME': str(root / 'omh'), 'HERMES_HOME': str(root / 'hermes')},
                    text=True, capture_output=True, timeout=PROBE_TIMEOUT_S,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                rows += json.loads(result.stdout)
            self.assertEqual(len(rows), len(cases))
            for (message, expected), row in zip(cases, rows, strict=True):
                with self.subTest(message=message):
                    self.assertEqual(row['message']['length'], len(message))
                    self.assertEqual(row['message']['sha256'], hashlib.sha256(message.encode()).hexdigest())
                for surface in ('awareness', 'tool_hint'):
                    with self.subTest(message=message, surface=surface):
                        hint = row[surface]
                        self.assertEqual(hint['primary_workflow'], expected)
                        self.assertEqual(hint['message_length'], len(message))
                        self.assertEqual(hint['message_sha256'], hashlib.sha256(message.encode()).hexdigest())
                        if not expected:
                            self.assertEqual(hint['hints'], [])


if __name__ == '__main__':
    unittest.main()
