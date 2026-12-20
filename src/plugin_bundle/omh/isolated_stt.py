"""Opt-in Windows dictation. The gateway never imports native inference modules."""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import sys
import sysconfig
import tempfile
import threading
from pathlib import Path

_WORKER = Path(__file__).with_name('isolated_worker.py')
_TIMEOUT = 60
_SLOT = threading.BoundedSemaphore(1)


def register_provider(ctx):
    if sysconfig.get_platform() != 'win-amd64':
        return
    try:
        from agent.transcription_provider import TranscriptionProvider

        class IsolatedBase(OfflineBase, TranscriptionProvider):
            pass

        ctx.register_transcription_provider(IsolatedBase())
    except (ImportError, AttributeError, TypeError, ValueError, RuntimeError):
        # Incompatible host APIs must not prevent unrelated plugin registrations.
        logging.getLogger(__name__).warning('Isolated speech provider registration failed')


def _local(path):
    return path.is_absolute() and not str(path).startswith('\\\\')


def _snapshot():
    home = os.environ.get('HF_HOME') or str(Path.home() / '.cache' / 'huggingface')
    cache = Path(os.environ.get('HF_HUB_CACHE') or Path(home) / 'hub')
    if not _local(cache):
        return None
    repo = cache / 'models--Systran--faster-whisper-base'
    try:
        with (repo / 'refs/main').open(encoding='ascii') as ref:
            revision = ref.read(64).strip()
        if not re.fullmatch('[0-9a-f]{40}', revision):
            return None
        snapshot = repo / 'snapshots' / revision
        for filename in ('config.json', 'model.bin', 'tokenizer.json', 'vocabulary.txt'):
            file = (snapshot / filename).resolve(strict=True)
            if not file.is_relative_to(repo.resolve()) or not file.is_file() or not file.stat().st_size:
                return None
        return snapshot
    except (OSError, ValueError, RuntimeError):
        return None


def _resources():
    try:
        if sys.platform != 'win32' or sysconfig.get_platform() != 'win-amd64' or not _WORKER.is_file():
            return None
        site = Path(sysconfig.get_path('purelib'))
        if not all((site / package / '__init__.py').is_file() for package in ('faster_whisper', 'ctranslate2', 'onnxruntime', 'av')):
            return None
        model = _snapshot()
        return (site, model) if model else None
    except (KeyError, OSError, RuntimeError, TypeError, ValueError):
        return None


class OfflineBase:
    name = 'omh_isolated_base'

    def is_available(self):
        return _resources() is not None

    def list_models(self):
        return [{'id': 'base', 'display': 'Whisper base (offline, isolated)'}]

    def transcribe(self, file_path, *, model=None, language=None, **extra):
        def failure(message):
            return dict(success=False, provider=self.name, transcript='', error=message)

        if not _SLOT.acquire(blocking=False):
            return failure('Local speech worker busy')
        try:
            resources = _resources()
            if not resources or model not in (None, 'base'):
                return failure('Offline model unavailable')
            audio = Path(file_path)
            if not _local(audio) or not _local(audio.resolve(strict=True)) or not audio.is_file():
                return failure('Expected local audio')
            site, snapshot = resources
            request = json.dumps([str(site), str(snapshot), str(audio), language or None])
            env = {k: os.environ[k] for k in ('SystemRoot', 'WINDIR', 'PROCESSOR_ARCHITECTURE') if k in os.environ}
            with tempfile.TemporaryDirectory(prefix='omh-stt-') as folder:
                env.update(TEMP=folder, TMP=folder, HF_HOME=folder, USERPROFILE=folder, HF_HUB_OFFLINE='1',
                           HF_HUB_DISABLE_TELEMETRY='1', PATH=os.path.join(env['SystemRoot'], 'System32'),
                           OMP_NUM_THREADS='4', OPENBLAS_NUM_THREADS='1')
                result = subprocess.run([sys.executable, '-I', '-S', '-B', str(_WORKER)],
                                        input=request.encode(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                        env=env, cwd=folder, timeout=_TIMEOUT, check=False,
                                        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            if result.returncode or len(result.stdout) > 262144:
                return failure('Local speech worker failed')
            text = json.loads(result.stdout)['text']
            if not isinstance(text, str):
                return failure('Invalid local result')
            return dict(success=True, provider=self.name, transcript=text)
        except subprocess.TimeoutExpired:
            return failure('Local speech worker timed out')
        except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError):
            return failure('Local speech worker unavailable')
        finally:
            _SLOT.release()
