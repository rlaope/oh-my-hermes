"""Only valid inline media expands the outbound prompt allowance."""
from __future__ import annotations

import base64
import io
from unittest.mock import patch

from omh.tui import antigravity
from omh.tui.antigravity_session import AgentError, PROMPT
from test_tui_antigravity_native import NativeSession


def block(kind, size):
    return {'type': kind, 'mimeType': kind + ('/wav' if kind == 'audio' else '/png'),
            'data': base64.b64encode(b'x' * size).decode('ascii')}


class TransportTests(NativeSession):
    def test_large_audio_goes_through_both_checks_but_not_the_inbound_reader(self):
        self.open()
        self.chat.submit('Review', resources=(block('audio', 7 * 1024 * 1024),))
        wire = antigravity.Wire()
        wire.send(self.sent[-1])
        data = wire.outgoing.get_nowait()
        self.assertGreater(len(data), 8 * 1024 * 1024)
        wire.read(io.BytesIO(data))
        self.assertIsInstance(wire.incoming.get_nowait(), AgentError)
        with self.assertRaises(AgentError):
            wire.send(dict(self.sent[-1], method='initialize'))

    def test_attachment_and_aggregate_budgets_apply_before_start(self):
        self.open()
        with patch('omh.tui.antigravity_input.INLINE_LIMIT', 30), patch('omh.tui.antigravity_media.MEDIA_LIMIT', 20):
            for images, files in (((block('image', 20),), (block('audio', 11),)),
                                  ((), (block('audio', 21),)), ((block('image', 1),) * 9, ())):
                with self.assertRaises(AgentError):
                    self.chat.submit('x', images=images, resources=files)
                self.assertFalse(self.chat.pending or self.chat.transcript.blocks)
            self.chat.submit('ok', images=(block('image', 20),), resources=(block('audio', 10),))
            self.assertEqual(self.methods(), ['initialize', 'session/new', PROMPT])

    def test_no_bonus_for_invalid_media_or_for_another_message(self):
        self.open()
        with self.assertRaises(AgentError):
            self.chat.submit('bad', resources=({**block('audio', 4), 'data': '\n' * 8},))
        data = block('image', 7 * 1024 * 1024)
        self.chat.submit('ok', images=(data,))
        wire = antigravity.Wire()
        wire.send(self.sent[-1])
        with self.assertRaises(AgentError):
            wire.send(self.sent[-1])
        self.assertEqual(wire.outgoing.qsize(), 1)
        wire.outgoing.put_nowait(None)
        wire.write(io.BytesIO())
        wire.send(self.sent[-1])

    def test_full_pipe_queue_refuses_before_turn_and_releases_large_allowance(self):
        self.open()
        wire = antigravity.Wire()
        self.chat.send = wire.send
        for _ in range(wire.outgoing.maxsize):
            wire.outgoing.put_nowait(b'pending')
        with patch.object(antigravity, 'MAX_FRAME', 300000):
            media = (block('audio', 300000),)
            with self.assertRaisesRegex(AgentError, 'not reading'):
                self.chat.submit('inspect', resources=media)
            self.assertFalse(self.chat.pending or self.chat.transcript.blocks)
            self.assertIn('0 turns', self.chat.stats.report())
            wire.outgoing.get_nowait()
            self.chat.submit('retry by hand', resources=media)
            self.assertEqual(self.chat.pending, PROMPT)

    def test_broken_pipe_releases_large_allowance_without_resubmitting(self):
        class Broken(io.BytesIO):
            def write(self, data):
                raise BrokenPipeError

        wire = antigravity.Wire()
        self.open()
        self.chat.submit('one', resources=(block('audio', 300000),))
        with patch.object(antigravity, 'MAX_FRAME', 300000):
            wire.send(self.sent[-1])
            stream = Broken()
            wire.write(stream)
            self.assertTrue(stream.closed and wire.outgoing.empty())
            self.assertIsInstance(wire.incoming.get_nowait(), antigravity.Disconnected)
            self.assertTrue(wire._large.acquire(blocking=False))

    def test_regular_text_still_has_the_same_limit(self):
        self.open()
        with self.assertRaises(AgentError):
            self.chat.submit('x' * 2**23)
        self.assertFalse(self.chat.pending or self.chat.transcript.blocks)
