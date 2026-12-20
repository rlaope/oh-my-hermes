"""Offline dictation must fail locally, without damaging other provider choices."""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from omh.plugin_bundle.omh import isolated_stt as stt


class OfflineDictation(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.audio = self.root / '한국어 sample.wav'
        self.audio.write_bytes(b'not audio')
        self.provider = stt.OfflineBase()

    def test_cache_requires_local_complete_snapshot(self):
        folder = self.root / 'models--Systran--faster-whisper-base'
        ref = folder / 'refs/main'
        ref.parent.mkdir(parents=True)
        snapshot = folder / 'snapshots' / ('a' * 40)
        snapshot.mkdir(parents=True)
        with patch.dict(os.environ, {'HF_HUB_CACHE': str(self.root)}):
            for value in ['../escape', 'bad', 'a' * 40]:
                ref.write_text(value, encoding='ascii')
                self.assertIsNone(stt._snapshot())
            for name in ['model.bin', 'config.json', 'vocabulary.txt', 'tokenizer.json']:
                (snapshot / name).write_bytes(b'x')
            self.assertEqual(stt._snapshot(), snapshot)
            ref.write_text('../escape', encoding='ascii')
            self.assertIsNone(stt._snapshot())

    def test_no_launch_for_bad_input_or_busy_worker(self):
        with patch.object(stt, '_resources', return_value=(self.root, self.root)), patch.object(subprocess, 'run') as run:
            for path in [self.root, self.root / 'absent', 'https://example.invalid', r'\\host\share\speech.wav']:
                self.assertFalse(self.provider.transcribe(path)['success'])
            self.assertFalse(self.provider.transcribe(self.audio, model='large')['success'])
            with stt._SLOT:
                self.assertFalse(self.provider.transcribe(self.audio)['success'])
            run.assert_not_called()

    def test_worker_protocol_and_failure_redaction(self):
        with patch.object(stt, '_resources', return_value=(self.root, self.root)), patch.object(subprocess, 'run') as run:
            for code, out in [(7, b'private'), (0, b'not json'), (0, b'{}'), (0, b'{"text":false}'),
                              (0, b'[' * 1500), (0, b'x' * 262145)]:
                run.return_value = subprocess.CompletedProcess([], code, out)
                result = self.provider.transcribe(self.audio)
                self.assertFalse(result['success'])
                self.assertEqual(result['transcript'], '')
                self.assertNotIn('private', result['error'])
            run.side_effect = subprocess.TimeoutExpired('private', 1)
            self.assertIn('timed out', self.provider.transcribe(self.audio)['error'])
            run.side_effect = None
            run.return_value = subprocess.CompletedProcess([], 0, b'{"text":"ok"}')
            with patch.dict(os.environ, {'SECRET_EXAMPLE': 'private', 'SystemRoot': str(self.root)}):
                self.assertEqual(self.provider.transcribe(self.audio, language='ko-KR')['transcript'], 'ok')
            options = run.call_args.kwargs
            self.assertNotIn('SECRET_EXAMPLE', options['env'])
            self.assertEqual(json.loads(options['input'])[-1], 'ko-KR')
            self.assertFalse(Path(options['cwd']).exists())
            self.assertTrue(self.audio.exists())

    def test_unavailable_without_host_dependencies(self):
        with patch.object(stt, '_resources', return_value=None), patch.object(subprocess, 'run') as run:
            self.assertFalse(self.provider.is_available())
            self.assertFalse(self.provider.transcribe(self.audio)['success'])
            run.assert_not_called()
