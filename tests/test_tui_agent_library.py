"""Read-only library pages inside an already opened pair, with no model or gateway."""
from __future__ import annotations

from dataclasses import replace
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from omh.mcp.bridge import _call_tool
from omh.paths import OmhPaths
from omh.plugin_bundle.omh.memory_store_io import memory_candidate_path
from omh.plugin_bundle.omh.project_identity import mint_explicit_project_identity
from omh.profiles.setup import write_setup_profile
from omh.tui.agent_switch import Link
from omh.tui.agent_sync import ProjectMemory, Sync


class LibraryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.enterContext(patch.dict(os.environ, HOME=str(self.root)))
        self.cwd = self.root / 'workspace'
        self.cwd.mkdir()
        self.paths = OmhPaths(self.root / 'omh', self.root / 'hermes')
        self.paths.hermes_home.mkdir()
        self.link = Link(self.paths, self.cwd, sync=True)
        self.link.bind('first', 'second')
        self.sync = Sync(self.link, 'hermes')
        self.sync.open()
        self.addCleanup(self.sync.close)

    def files(self):
        return {p: (p.lstat().st_mode, p.lstat().st_mtime_ns,
                    p.read_bytes() if not p.is_symlink() and p.is_file() else None) for p in self.root.rglob('*')}

    def show(self, name, arg=''):
        from omh.tui.agent_library import report

        before = self.files()
        board = self.sync.current()
        lines = report(self.link, name, arg)
        self.assertIs(board, self.sync.current())
        self.assertEqual(before, self.files())
        self.assertIsInstance(lines, list)
        self.assertTrue(lines and all(line.isprintable() for line in lines))
        self.assertLessEqual(len(lines), 100)
        self.assertTrue(all(len(line) <= 600 for line in lines))
        return '\n'.join(lines)

    def memory(self):
        mint_explicit_project_identity(self.cwd)
        write_setup_profile(self.paths, memory_mode='auto-safe')

    def record(self, summary, *, root=None, scope='project', kind='decision', tags=None):
        payload = _call_tool(self.paths, 'omh_memory_capture', {
            'summary': summary, 'record_type': kind, 'scope': scope, 'tags': tags or [],
            'repo_root': str(root or self.cwd),
        })['payload']
        self.assertEqual(payload['capture_status'], 'remembered')
        return payload['record_id']

    def test_catalog_search_matches_descriptions_and_explains_how_to_use_each_projection(self):
        for query in ('OH-MY-HERMES', 'choosing among OMH skills', 'omh-routing'):
            result = self.show('/skills', query)
            for label in ('omh-routing', 'Choosing among OMH skills', 'Hermes only', 'SKILL.md', 'Ask Hermes'):
                self.assertIn(label, result)
            self.assertIn('not proof of installation', result)
        self.assertIn('portable', self.show('/skills', 'omh-web-research'))
        self.assertIn('requires OMH CLI', self.show('/skills', 'ulw-work'))
        self.assertIn('No matching', self.show('/skills', 'missing-skill-xyz'))
        self.assertIn('/skills', self.show('/skills', 'refresh'))

    def test_skill_metadata_is_bounded_not_a_body_or_a_catalog_identity(self):
        base = self.cwd / '.agents/skills'
        local = base / 'omh-routing/SKILL.md'
        local.parent.mkdir(parents=True)
        local.write_text('---\nname: omh-routing\ndescription: Check the cobalt build\n---\nnot-for-display\n')
        personal = self.root / '.gemini/config/skills/own/SKILL.md'
        personal.parent.mkdir(parents=True)
        personal.write_text('not-for-display')
        result = self.show('/skills', 'cobalt')
        self.assertIn('.agents/skills/omh-routing/SKILL.md', result)
        self.assertIn('Check the cobalt build', result)
        self.assertIn('compatibility unknown', result)
        self.assertNotIn('Hermes only', result)
        self.assertNotIn('not-for-display', result)
        self.assertIn('.gemini/config/skills/own/SKILL.md', self.show('/skills', 'own'))
        for desc in ('password=synthetic-private-value', 'unsafe\x1b[2J', 'unsafe\u202e', 'x' * 9000,
                     'duplicate\ndescription: repeated'):
            local.write_text(f'---\ndescription: {desc}\n---\nnot-for-display', encoding='utf-8')
            text = self.show('/skills', 'omh-routing')
            for forbidden in ('synthetic-private-value', 'unsafe', 'xxxxx', 'repeated', 'not-for-display'):
                self.assertNotIn(forbidden, text)

    @unittest.skipUnless(os.name == 'posix', 'POSIX file aliases')
    def test_linked_workspace_metadata_is_not_read(self):
        source = self.root / 'outside'
        source.write_text('---\ndescription: secret-alias\n---\n')
        path = self.cwd / '.agents/skills/alias/SKILL.md'
        path.parent.mkdir(parents=True)
        path.symlink_to(source)
        self.assertNotIn('secret-alias', self.show('/skills', 'alias'))
        path.unlink()
        os.link(source, path)
        self.assertNotIn('secret-alias', self.show('/skills', 'alias'))

    def test_named_accounts_do_not_inspect_personal_skills_or_hooks(self):
        from omh.tui.agent_library import report

        personal = self.root / '.gemini/config/skills/personal-only'
        personal.mkdir(parents=True)
        (personal / 'SKILL.md').write_text('---\ndescription: own skill\n---\n')
        self.enterContext(patch('omh.tui.agent_switch.root', return_value=self.root / 'accounts'))
        named = Link(self.paths, self.cwd, sync=True, account='work')
        named.bind('first', 'second')
        other = Sync(named, 'hermes')
        self.addCleanup(other.close)
        other.open()
        other.current()
        self.assertNotIn('personal-only', '\n'.join(report(named, '/skills', 'personal-only')))
        self.assertNotIn('personal:', '\n'.join(report(named, '/hooks', 'status')))
        other.current()

    def test_project_search_and_review_exclude_other_projects_global_and_unapproved_material(self):
        self.memory()
        other = self.root / 'other'
        mint_explicit_project_identity(other)
        wanted = self.record('Cobalt releases use the canary track.')
        foreign = self.record('Cobalt foreign project decision.', root=other)
        private = self.record('Cobalt personal preference.', scope='user-global')
        draft = ProjectMemory(self.sync.current()).propose('Cobalt release draft information.')
        self.assertTrue(draft.startswith('cand_'))
        for query in ('project', 'project COBALT', 'review ' + wanted):
            result = self.show('/memory', query)
            self.assertIn('canary track', result)
            self.assertIn(wanted, result)
            for hidden in (foreign, private, draft, 'draft information', 'personal preference', 'foreign project'):
                self.assertNotIn(hidden, result)
        review = self.show('/memory', 'review ' + wanted)
        self.assertIn('/memory capture', review)
        self.assertIn('does not replace', review)
        self.assertIn('omh memory correct', review)
        for item in (foreign, private, '../../anything', wanted + ' extra'):
            self.assertNotIn('Cobalt', self.show('/memory', 'review ' + item))
        self.assertNotIn('Cobalt', self.show('/memory', 'project unmatched-phrase-xyz'))
        write_setup_profile(self.paths, memory_mode='off')
        for item in ('project', 'review ' + wanted, 'review ' + draft):
            self.assertNotIn('Cobalt', self.show('/memory', item))

    def test_pending_review_is_explicit_local_only_and_never_approves_or_replaces(self):
        self.memory()
        draft = ProjectMemory(self.sync.current()).propose('Copper ships monthly.')
        review = self.show('/memory', 'review ' + draft)
        self.assertIn('pending review', review)
        self.assertIn('Copper ships monthly.', review)
        self.assertIn('not approved or shared', review)
        self.assertIn('omh memory review --candidate ' + draft, review)
        self.assertNotIn('Copper', self.show('/memory', 'project'))
        self.assertNotIn('Copper', self.show('/memory', 'approve ' + draft))
        path = memory_candidate_path(self.paths.omh_home, draft)
        saved = path.read_bytes()
        for old, new in ((b'pending_review', b'rejected'), (b'tui:workspace', b'another-source'),
                         (b'"safe"', b'"blocked"'), (draft.encode(), b'cand_1111111111111111'),
                         (b'Copper ships monthly.', b'password=synthetic-copper')):
            self.assertIn(old, saved)
            path.write_bytes(saved.replace(old, new))
            self.assertNotIn('copper', self.show('/memory', 'review ' + draft).casefold())
        path.write_bytes(saved)
        (self.cwd / '.omh/project-identity.json').unlink()
        mint_explicit_project_identity(self.cwd)
        self.assertNotIn('Copper', self.show('/memory', 'review ' + draft))

    def test_only_a_current_approved_project_convention_can_be_quoted(self):
        from omh.tui.agent_library import convention_draft

        self.memory()
        rule = self.record('Cobalt packages require review.')
        other = self.record('Cobalt meeting time.', kind='fact')
        personal = self.record('Cobalt private.', scope='user-global')
        before = self.files()
        draft = convention_draft(self.link, rule)
        self.assertIn('> Project convention: Cobalt packages require review.', draft)
        self.assertFalse(draft.startswith(('/', '!')))
        for ref in (other, personal, '../' + rule, rule.replace('mem_', 'cand_')):
            self.assertFalse(convention_draft(self.link, ref))
        self.assertEqual(before, self.files())
        write_setup_profile(self.paths, memory_mode='off')
        self.assertFalse(convention_draft(self.link, rule))

    def test_conventions_filter_approved_decisions_procedures_and_rule_tags_not_arbitrary_files(self):
        self.memory()
        self.record('Cobalt policy requires two reviewers.')
        self.record('Cobalt staging runs in a container.', kind='procedure')
        self.record('Cobalt exports use UTF-8.', kind='fact', tags=['convention'])
        self.record('Cobalt random trivia.', kind='fact')
        self.record('Cobalt private decision.', scope='user-global')
        (self.cwd / 'AGENTS.md').write_text('Cobalt untrusted project body.')
        result = self.show('/conventions', 'cobalt')
        for expected in ('two reviewers', 'container', 'UTF-8'):
            self.assertIn(expected, result)
        for hidden in ('trivia', 'private decision', 'untrusted project body'):
            self.assertNotIn(hidden, result)
        narrowed = self.show('/conventions', 'reviewers')
        self.assertIn('two reviewers', narrowed)
        self.assertNotIn('container', narrowed)
        write_setup_profile(self.paths, memory_mode='off')
        self.assertNotIn('Cobalt', self.show('/conventions'))

    def test_readers_do_not_issue_visits_or_use_a_stale_pair(self):
        from omh.tui.agent_library import report

        self.memory()
        self.record('Copper ships on Friday.')
        for stale in (replace(self.link, sync=False), replace(self.link, detached=True),
                      replace(self.link, agy='other'), replace(self.link, paths=replace(self.paths, hermes_home=self.root))):
            before = self.files()
            self.assertNotIn('Copper', '\n'.join(report(stale, '/memory', 'project')))
            self.assertEqual(before, self.files())
        for value in ('project password=invalid-demo', 'review bad\nvalue', 'project ' + 'x' * 501):
            self.assertNotIn('Copper', self.show('/memory', value))
        self.assertFalse((self.cwd / '.agents').exists())
        status = self.show('/hooks', 'status')
        self.assertIn('Enabled for this visit: no', status)
        self.assertIn('Invoked: unknown', status)
        self.assertIn('success/failure: unknown', status)
        self.assertFalse((self.cwd / '.agents').exists())
