"""Single-use offline file transcriber. Importing this module does not run it."""
import json
import os
import sys


def _offline(event, args):
    if event in ('socket.connect', 'socket.getaddrinfo', 'subprocess.Popen', 'os.system'):
        raise PermissionError('offline')


def main():
    import ctypes

    sys.addaudithook(_offline)
    ctypes.windll.kernel32.SetErrorMode(3)
    site, model, audio, language = json.load(sys.stdin.buffer)
    sys.path.append(site)
    from faster_whisper import WhisperModel

    language = language.lower().replace('_', '-').split('-')[0] if language else None
    if language == 'auto':
        language = None
    with open(audio, 'rb') as recording:
        header = recording.read(12)
        if not (header.startswith(b'\x1a\x45\xdf\xa3') or (header.startswith(b'RIFF') and header[8:] == b'WAVE')):
            return 2
        recording.seek(0)
        engine = WhisperModel(model, device='cpu', compute_type='int8', cpu_threads=4, local_files_only=True)
        segments, info = engine.transcribe(recording, language=language, vad_filter=True)
        text = ''.join(s.text for s in segments).strip()
    data = json.dumps({'text': text, 'language': info.language, 'pid': os.getpid()})
    if len(data) > 262144:
        return 3
    print(data)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
