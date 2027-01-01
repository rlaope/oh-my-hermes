"""Exercise the foreground editor against actual JSON-RPC boundaries, without a login."""
from __future__ import annotations

import base64
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from omh.paths import OmhPaths
from omh.tui import antigravity_input as inputs
from omh.tui.agent_switch import Link
from omh.tui.antigravity_media import Attachment
from omh.tui.antigravity_session import Session
from omh.tui.antigravity_view import View
from omh.tui.keys import CHAR, ENTER, ESCAPE, Key, Paste
from omh.tui.theme import DEFAULT_THEME
from test_tui_antigravity import recording, rendered


class Editor:
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.sent = []
        paths = OmhPaths(self.root / 'omh', self.root / 'hermes')
        self.chat = Session(self.sent.append, paths, None, False)
        self.chat.transcript.cwd = str(self.root)
        self.view = View(self.chat, paths, DEFAULT_THEME, link=Link(paths, self.root))
        self.chat.start()
        for frame in recording('1-plain')[:2]:
            self.chat.receive(frame)

    def enter(self, text):
        self.view.key(Paste(text))
        self.view.key(Key(ENTER))

    def reply(self, **result):
        self.chat.receive({'jsonrpc': '2.0', 'id': self.chat.sequence, 'result': result})

    def prompts(self):
        return [f['params']['prompt'][0]['text'] for f in self.sent if f.get('method') == 'session/prompt']


class QueueTests(Editor, unittest.TestCase):
    def update(self, event, **fields):
        self.chat.receive({'jsonrpc': '2.0', 'method': 'session/update', 'params': {
            'sessionId': self.chat.session_id, 'update': {'sessionUpdate': event, **fields}}})

    def test_copy_uses_sealed_replay_until_a_live_reply_successfully_finishes(self):
        init, loaded = recording('2-resume')[:2]
        sid = loaded['result']['sessionId']
        paths = self.view.paths
        sent, writes = [], []
        self.chat = Session(sent.append, paths, sid, False)
        self.view = View(self.chat, paths, DEFAULT_THEME)
        self.view.browser.write = writes.append
        self.chat.start()
        self.chat.receive(init)
        for text in ('from ', 'history'):
            self.chat.receive({'jsonrpc': '2.0', 'method': 'session/update', 'params': {
                'sessionId': sid, 'update': {'sessionUpdate': 'agent_message_chunk',
                                             'content': {'type': 'text', 'text': text}}}})
        self.chat.receive(loaded)
        with patch('omh.tui.clipboard.copy_route', return_value='osc52'):
            for stop, expected in ((None, b'from history'), ('cancelled', b'from history'), ('end_turn', b'new')):
                if stop:
                    self.enter('question')
                    self.update('agent_message_chunk', content={'type': 'text', 'text': 'new'})
                    self.reply(stopReason=stop)
                self.enter('/copy')
                self.assertEqual(len(writes), 1)
                self.assertEqual(base64.b64decode(writes.pop().split(';')[-1][:-1]), expected)
        self.assertEqual([m['method'] for m in sent], ['initialize', 'session/load', 'session/prompt', 'session/prompt'])

    def test_copy_replay_uses_last_answer_even_if_the_final_request_went_unanswered(self):
        init, loaded = recording('2-resume')[:2]
        sid = loaded['result']['sessionId']
        chat = Session(self.sent.append, self.view.paths, sid, False)
        self.view = View(chat, self.view.paths, DEFAULT_THEME)
        writes = []
        self.view.browser.write = writes.append
        chat.start()
        chat.receive(init)
        for role, text in [('agent', 'recorded'), ('user', 'no answer')]:
            chat.receive({'jsonrpc': '2.0', 'method': 'session/update', 'params': {
                'sessionId': sid, 'update': {'sessionUpdate': role + '_message_chunk',
                                             'content': {'type': 'text', 'text': text}}}})
        chat.receive(loaded)
        with patch('omh.tui.clipboard.copy_route', return_value='osc52'):
            self.enter('/copy')
        self.assertEqual(len(writes), 1)
        self.assertEqual(base64.b64decode(writes[0].split(';')[-1][:-1]), b'recorded')

    def test_copy_ignores_interrupted_failed_and_incomplete_replies(self):
        writes = []
        self.view.browser.write = writes.append
        with patch('omh.tui.clipboard.copy_route', return_value='osc52'):
            for reason in ('cancelled', 'end_turn', 'cancelled', 'error', 'max_tokens'):
                self.enter('question')
                text = 'finished' if reason == 'end_turn' else 'unfinished'
                self.update('agent_message_chunk', content={'type': 'text', 'text': text})
                if reason == 'error':
                    self.chat.receive({'jsonrpc': '2.0', 'id': self.chat.sequence, 'error': {'code': -1}})
                else:
                    self.reply(stopReason=reason)
                self.enter('/copy')
                if self.prompts() == ['question']:
                    self.assertFalse(writes)
                else:
                    self.assertEqual(base64.b64decode(writes.pop().split(';')[-1][:-1]), b'finished')

    def test_queue_feedback_never_splits_a_streaming_reply(self):
        from omh.tui.transcript import AssistantBlock

        self.enter('first')
        self.update('agent_message_chunk', content={'type': 'text', 'text': 'whole '})
        self.enter('/queue second')
        self.enter('/queue')
        self.update('agent_message_chunk', content={'type': 'text', 'text': 'reply'})
        self.reply(stopReason='end_turn')
        answers = [b.text for b in self.chat.transcript.blocks if isinstance(b, AssistantBlock)]
        self.assertEqual(answers, ['whole reply'])
        self.assertEqual(self.prompts(), ['first', 'second'])

    def check_tool_warning(self, warning):
        self.assertTrue(self.chat.transcript.tool_running())
        screen = '\n'.join(''.join(span.text for span in row) for row in self.view.frame(100, 24).lines)
        self.assertIn(warning, screen)
        self.update('tool_call_update', toolCallId='running', status='completed')
        self.assertFalse(self.chat.transcript.tool_running())
        self.reply(stopReason='end_turn')
        # An aside is live until the next block writes it to scrollback.
        self.enter('next')
        self.assertEqual(rendered(self.chat.transcript).count(warning), 1)
        self.assertEqual(self.prompts(), ['first', 'next'])

    def test_paste_warning_does_not_interrupt_a_live_tool(self):
        self.enter('first')
        self.update('tool_call', toolCallId='running', kind='read', title='Inspect notes')
        self.assertTrue(self.chat.transcript.tool_running())
        with patch.dict('os.environ', {'SSH_CONNECTION': 'remote'}):
            self.view.key(Key(CHAR, 'v', ctrl=True))
        self.check_tool_warning('Remote screen')

    def test_cancelled_permission_warning_does_not_interrupt_a_live_tool(self):
        self.enter('first')
        self.update('tool_call', toolCallId='running', kind='read', title='Inspect notes')
        self.assertTrue(self.chat.transcript.tool_running())
        self.chat.receive({'jsonrpc': '2.0', 'id': 'bad', 'method': 'session/request_permission',
                           'params': {'sessionId': self.chat.session_id, 'toolCall': {}}})
        self.assertEqual(self.sent[-1]['result']['outcome'], {'outcome': 'cancelled'})
        self.check_tool_warning('Permission cancelled')

    def test_full_queue_rejects_overflow_and_clears_even_while_stopping(self):
        self.chat.supports_steer = False  # legacy stop-and-send path
        self.enter('first')
        self.enter('/queue ' + 'x' * 64001)
        self.assertFalse(self.view.queue)
        self.enter('/queue ' + 'x' * 64000)
        for i in range(15):
            self.enter(f'/queue item {i}')
        self.enter('/steer overflow')
        self.assertEqual(len(self.view.queue), 16)
        self.assertEqual(self.view.queue[-1], 'item 14')
        self.assertFalse(self.chat.stopping)
        self.enter('/queue clear')
        self.enter('/steer revised')
        self.assertTrue(self.chat.stopping)
        self.enter('/queue clear')
        self.reply(stopReason='cancelled')
        self.assertFalse(self.view.queue or self.view.steering)
        self.assertEqual(self.prompts(), ['first'])

    def test_end_turn_while_approval_is_open_cannot_publish_or_drain(self):
        completed = []
        self.chat.on_complete = completed.append
        self.enter('first')
        self.enter('/queue next')
        ask = next(f for f in recording('3-allow-once') if f.get('method') == 'session/request_permission')
        ask['params']['sessionId'] = self.chat.session_id
        self.chat.receive(ask)
        self.assertIsNotNone(self.chat.permission)
        self.reply(stopReason='end_turn')
        self.assertEqual(self.prompts(), ['first'])
        self.assertEqual(len(completed), 0)
        self.assertIn('1 failed', self.chat.stats.report())
        self.enter('/queue resume')
        self.reply(stopReason='end_turn')
        self.assertEqual(self.prompts(), ['first', 'next'])
        self.assertEqual(len(completed), 1)

    def test_explicit_queue_only_and_no_draft_replay(self):
        self.enter('first')
        self.enter('/queue second')
        self.assertFalse(self.view.composer.text)
        self.enter('/queue third')
        self.enter('draft')
        self.assertEqual(self.prompts(), ['first'])
        self.reply(stopReason='end_turn')
        self.assertEqual(self.prompts(), ['first', 'second'])
        self.chat.receive({'jsonrpc': '2.0', 'id': 3, 'result': {'stopReason': 'end_turn'}})
        self.assertEqual(len(self.prompts()), 2)
        self.reply(stopReason='end_turn')
        self.reply(stopReason='end_turn')
        self.assertEqual(self.prompts(), ['first', 'second', 'third'])
        self.assertEqual(self.view.composer.text, 'draft')

    def test_steer_waits_for_cancel_before_continuing(self):
        self.chat.supports_steer = False
        self.enter('first')
        self.enter('/queue later')
        self.enter('/steer change direction')
        self.assertEqual(self.sent[-1]['method'], 'session/cancel')
        self.assertEqual(self.prompts(), ['first'])
        self.reply(stopReason='cancelled')
        self.assertEqual(self.prompts(), ['first', 'change direction'])
        self.reply(stopReason='end_turn')
        self.assertEqual(self.prompts()[-1], 'later')

    def test_manual_cancellation_even_when_it_races_completion_pauses_queue(self):
        self.enter('first')
        self.enter('/queue later')
        self.view.key(Key(ESCAPE))
        self.reply(stopReason='end_turn')
        self.enter('manual')
        self.reply(stopReason='end_turn')
        self.assertEqual(self.prompts(), ['first', 'manual'])
        self.enter('/queue resume')
        self.assertEqual(self.prompts(), ['first', 'manual', 'later'])

    def test_failed_steer_never_retries_and_queue_can_be_cleared(self):
        self.chat.supports_steer = False
        self.enter('first')
        self.enter('/steer change')
        self.chat.receive({'jsonrpc': '2.0', 'id': self.chat.sequence, 'error': {'code': -1}})
        self.assertIn('paused', rendered(self.chat.transcript))
        self.enter('/queue clear')
        self.enter('/queue resume')
        self.assertEqual(self.prompts(), ['first'])

    def test_no_commands_in_queue(self):
        self.enter('first')
        self.enter('/queue /hermes')
        self.reply(stopReason='end_turn')
        self.assertIn('plain text', rendered(self.chat.transcript))
        self.assertFalse(self.view.done)
        self.assertEqual(self.prompts(), ['first'])


class AttachmentTests(Editor, unittest.TestCase):
    png = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=')
    mib = 1024 * 1024

    def test_full_size_image_and_audio_are_preflighted_together_without_encoding(self):
        path = self.root / 'large.png'
        path.write_bytes(self.png)
        with path.open('ab') as file:
            file.truncate(20 * self.mib)
        self.enter('/image large.png')
        editor = self.view.composer
        self.assertEqual(len(editor.images), 1)
        path.unlink()
        audio = Attachment('sample.mp3', 'audio/mpeg', 'file:///sample.mp3', b'ID3'.ljust(10 * self.mib, b'\0'))
        editor.insert_image('[File 2]', audio)
        with patch.object(inputs.Image, 'block') as image_block, patch.object(Attachment, 'block') as file_block:
            self.assertEqual(inputs.submission_error(editor), '')
            self.assertIn('Draft kept', inputs.submission_error(editor, audio=False))
            self.assertIn('Draft kept', inputs.submission_error(editor, image=False))
            # A repeated editor token is sent twice even though the dictionary holds it once.
            editor.text += next(iter(editor.images))
            self.assertIn('30 MiB', inputs.submission_error(editor))
            image_block.assert_not_called()
            file_block.assert_not_called()
        self.assertFalse(self.prompts())

    def test_aggregate_charges_each_occurrence_and_keeps_a_separate_resource_limit(self):
        image = inputs.Image('image/png', self.png.ljust(15 * self.mib, b'\0'))
        audio = Attachment('sample.mp3', 'audio/mpeg', 'file:///sample.mp3', b'ID3')
        note = Attachment('doc.txt', 'text/plain', 'file:///doc.txt', b'a' * (4 * self.mib))
        pdf = Attachment('doc.pdf', 'application/pdf', 'file:///doc.pdf', b'%PDF-')
        inputs.check_attachments([image, image, note])
        with self.assertRaisesRegex(ValueError, '30 MiB'):
            inputs.check_attachments([image, image, audio])
        with self.assertRaisesRegex(ValueError, '4 MiB'):
            inputs.check_attachments([audio, note, pdf])
        with self.assertRaisesRegex(ValueError, '20 MiB'):
            inputs.check_attachments([Attachment('s.mp3', 'audio/mpeg', 'file:///s.mp3',
                                                 b'ID3'.ljust(20 * self.mib + 1, b'\0'))])
        inputs.check_attachments([audio] * 8)
        with self.assertRaisesRegex(ValueError, 'eight'):
            inputs.check_attachments([audio] * 9)
        for invalid in (object(), inputs.Image('image/png', b'')):
            with self.assertRaises(ValueError):
                inputs.check_attachments([invalid])

    def test_mixed_inline_and_escaped_resource_share_one_envelope_reserve(self):
        from omh.tui.antigravity import Wire
        from omh.tui.agent_switch import MAX_CONTEXT

        self.chat.supports_embedded = True
        editor = self.view.composer
        self.view.key(Paste('inspect '))
        note = Attachment('a.txt', 'text/plain', 'file:///work/a.txt', 'é'.encode() * 1_354_380)
        editor.insert_image('[File 1]', note)
        editor.insert_image('[Image 1]', inputs.Image('image/png', self.png.ljust(self.mib, b'\0')))
        self.assertEqual(inputs.submission_error(editor), '')
        self.view.key(Key(ENTER))
        self.assertEqual(len(self.prompts()), 1)
        wire = Wire()
        wire.send(self.sent[-1])
        self.assertEqual(wire.outgoing.qsize(), 1)
        self.assertEqual(self.sent[-1]['params']['prompt'][-1], note.block())
        self.assertFalse(editor.images or editor.text)
        # A full Sync prefix can cost 12 JSON bytes per character.
        frame = self.sent[-1]
        blocks = frame['params']['prompt']
        prefix = dict(blocks[0], text='🌏' * MAX_CONTEXT + blocks[0]['text'])
        mixed = dict(frame, params=dict(frame['params'], prompt=[prefix, *blocks[1:]]))
        expanded = Wire()
        expanded.send(mixed)
        self.assertLess(len(expanded.outgoing.get_nowait()), 48 * self.mib)

    def test_local_envelope_refusal_restores_attachments_and_needs_fresh_submit(self):
        editor = self.view.composer
        self.view.key(Paste('inspect '))
        editor.insert_image('[Image 1]', inputs.Image('image/png', self.png))
        draft = editor.shown()
        self.assertEqual(inputs.submission_error(editor), '')
        with patch('omh.tui.antigravity.MAX_FRAME', 64):
            self.view.key(Key(ENTER))
        self.assertFalse(self.prompts() or self.chat.pending or self.chat.stats.turns or self.view.done)
        self.assertTrue(self.view.paused)
        self.assertEqual(editor.shown(), draft)
        self.assertEqual(len(editor.images), 1)
        self.view.key(Key(ENTER))
        self.assertEqual(len(self.prompts()), 1)
        self.assertEqual(base64.b64decode(self.sent[-1]['params']['prompt'][1]['data']), self.png)

    def test_escaped_text_and_embedded_resource_budgets_stay_small(self):
        editor = self.view.composer
        editor.text = 'é' * (self.mib // 6 + 1)
        self.assertIn('Draft kept', inputs.submission_error(editor))
        editor.text = 'explain '
        editor.insert_image('[File 1]', Attachment('a.txt', 'text/plain', 'file:///a.txt',
                                                   'é'.encode() * (2 * self.mib)))
        self.assertIn('too large after encoding', inputs.submission_error(editor))
        self.assertFalse(self.prompts())

    def test_eight_clipboard_images_accept_exactly_thirty_mib_and_reject_one_more_byte(self):
        data = self.png.ljust(30 * self.mib // 8, b'\0')
        with patch.dict('os.environ', {'WAYLAND_DISPLAY': 'test'}, clear=True), patch('sys.platform', 'linux'), \
                patch('omh.tui.clipboard.read_bounded', return_value=('ok', data)) as reader:
            for _ in range(7):
                self.view.key(Key(CHAR, 'v', ctrl=True))
            self.assertEqual(reader.call_args.args[-1], 20 * self.mib)
            reader.return_value = ('ok', data + b'!')
            self.view.key(Key(CHAR, 'v', ctrl=True))
            self.assertEqual(len(self.view.composer.images), 7)
            reader.return_value = ('ok', data)
            self.view.key(Key(CHAR, 'v', ctrl=True))
        self.assertEqual(len(self.view.composer.images), 8)
        self.assertEqual(inputs.submission_error(self.view.composer), '')
        self.assertFalse(self.prompts())

    def test_image_is_a_snapshot_held_in_the_editor_until_submit(self):
        path = self.root / 'one pixel.png'
        path.write_bytes(self.png)
        self.enter('/image one pixel.png')
        self.assertEqual(len(self.view.composer.images), 1)
        self.assertFalse(self.prompts())
        path.write_bytes(b'changed')
        self.enter('describe')
        text, image = self.sent[-1]['params']['prompt']
        self.assertIn('describe', text['text'])
        self.assertNotIn(str(path), text['text'])
        self.assertEqual(image, {'type': 'image', 'mimeType': 'image/png', 'data': base64.b64encode(self.png).decode()})
        self.assertNotIn(image['data'], rendered(self.chat.transcript))

    def test_capability_required_and_non_images_refused(self):
        (self.root / 'x.png').write_bytes(b'not a png')
        self.enter('/image x.png')
        self.assertIn('PNG', rendered(self.chat.transcript))
        self.chat.supports_images = False
        self.enter('/image x.png')
        self.assertIn('does not advertise', rendered(self.chat.transcript))
        self.assertFalse(self.view.composer.images)
        self.assertFalse(self.prompts())

    def test_paste_stages_clipboard_text_without_running_it(self):
        with patch.dict('os.environ', {}, clear=True), patch('omh.tui.clipboard.clipboard_text', return_value='/exit'):
            self.enter('/paste')
        self.assertEqual(self.view.composer.text, '/exit')
        self.assertFalse(self.view.done)
        self.assertFalse(self.prompts())

    def test_ctrl_v_adds_an_image_to_the_draft_but_not_over_ssh(self):
        with patch.dict('os.environ', {'WAYLAND_DISPLAY': 'test'}, clear=True), patch('sys.platform', 'linux'), \
                patch('omh.tui.clipboard.read_bounded', return_value=('ok', self.png)) as reader:
            self.view.key(Paste('inspect'))
            self.view.key(Key(CHAR, 'v', ctrl=True))
            self.assertEqual(len(self.view.composer.images), 1)
            with patch.dict('os.environ', {'SSH_CONNECTION': 'remote'}):
                self.view.key(Key(CHAR, 'v', ctrl=True))
            reader.assert_called_once()
        self.assertFalse(self.prompts())

    def test_slash_action_cannot_silently_strip_an_attachment(self):
        (self.root / 'x.png').write_bytes(self.png)
        self.enter('/image x.png')
        self.view.composer.replace(0, 0, '/hermes ')
        self.view.key(Key(ENTER))
        self.assertEqual(len(self.view.composer.images), 1)
        self.assertFalse(self.view.done)
        self.assertFalse(self.prompts())

    def check_ctrl_enter(self, busy):
        (self.root / 'x.png').write_bytes(self.png)
        self.enter('/image x.png')
        editor = self.view.composer
        editor.replace(0, 0, '/queue discard ')
        draft = editor.expanded()
        if busy:
            self.chat.submit('working')
        self.view.key(Key(ENTER, ctrl=True))
        self.assertEqual(editor.expanded(), draft)
        self.assertEqual(len(editor.images), 1)
        self.assertFalse(self.view.queue)
        self.assertEqual(self.prompts(), ['working'] if busy else [])

    def test_ctrl_enter_keeps_an_attached_command_idle(self):
        self.check_ctrl_enter(False)

    def test_ctrl_enter_keeps_an_attached_command_busy(self):
        self.check_ctrl_enter(True)

    def test_image_limits_and_timeout_preserve_the_edit_until_a_fresh_submit(self):
        self.view.key(Paste('explain'))
        data = self.png.ljust(4 * self.mib // 8, b'\0')
        with patch.dict('os.environ', {'WAYLAND_DISPLAY': 'test'}, clear=True), patch('sys.platform', 'linux'), \
                patch('omh.tui.clipboard.read_bounded') as reader:
            reader.return_value = ('ok', data)
            for _ in range(7):
                self.view.key(Key(CHAR, 'v', ctrl=True))
            reader.return_value = ('ok', self.png.ljust(20 * self.mib + 1, b'\0'))
            self.view.key(Key(CHAR, 'v', ctrl=True))
            self.assertEqual(len(self.view.composer.images), 7)
            self.assertIn('20 MiB', rendered(self.chat.transcript))
            reader.return_value = ('ok', data)
            self.view.key(Key(CHAR, 'v', ctrl=True))
            reader.return_value = ('timed-out', self.png)
            self.view.key(Key(CHAR, 'v', ctrl=True))
        self.assertIn('timed out', rendered(self.chat.transcript))
        self.assertFalse(self.prompts())
        self.view.key(Key(ENTER, ctrl=True))
        prompt = self.sent[-1]['params']['prompt']
        self.assertIn('explain', prompt[0]['text'])
        self.assertEqual([len(base64.b64decode(b['data'])) for b in prompt[1:]], [len(data)] * 8)
        self.assertFalse(self.view.composer.images)
