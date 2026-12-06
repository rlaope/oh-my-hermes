"""Public memory copy must distinguish read-only inspection from direct writes."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]


class SiteMemoryBoundaryCopyTests(unittest.TestCase):
    def test_readme_does_not_deny_implemented_read_only_inspection(self):
        readme = (ROOT / 'README.md').read_text(encoding='utf-8')
        self.assertNotIn("Hermes' own memory is never read or patched", readme)
        memory_intro = readme.split('**Long-term memory you can trust.**', 1)[1].split('- **', 1)[0]
        self.assertIn('read-only', memory_intro)
        self.assertIn('not directly modified', memory_intro)

    def test_each_locale_distinguishes_reading_from_writing(self):
        text = (ROOT / 'site/i18n.js').read_text(encoding='utf-8')
        block = text.split('"feat.memory.body": {', 1)[1].split('    },', 1)[0]
        markers = {'en': 'read-only', 'ko': '읽기 전용', 'ja': '読み取り専用', 'zh': '只读'}
        for locale, marker in markers.items():
            match = re.search(rf'\b{locale}: "([^\n]+)"', block)
            with self.subTest(locale=locale):
                self.assertIsNotNone(match)
                self.assertIn(marker, match.group(1) if match is not None else '')
        for misleading in ('never read or patched', '읽지도 고치지도', '読みも書き換えもしません', '从不被读取或修改'):
            self.assertNotIn(misleading, block)


if __name__ == '__main__':
    unittest.main()
