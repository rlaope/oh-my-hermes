# Opt-in isolated dictation on Windows x64

For recorded WebM/Opus or PCM WAV audio, the OMH plugin can run Whisper base in a fresh Python process per request. This is crash containment, not a fix for a missing Windows runtime. The gateway must itself start, load OMH, and expose `register_transcription_provider`. No change to omher or to the built-in `local` provider is required.

Prerequisites: a working Windows x64 CPython gateway environment with faster-whisper, CTranslate2, ONNX Runtime and PyAV in its site-packages, a compatible VC++ runtime and an existing local `Systran/faster-whisper-base` snapshot referenced by `refs/main` in the Hugging Face hub cache. The provider honors `HF_HUB_CACHE`, then `HF_HOME/hub`, then the default user cache. Use trusted local disks for the environment, cache and recordings. Availability checks files, not whether native dependencies will load.

Select explicitly in a test profile with OMH enabled:

```yaml
stt:
  enabled: true
  provider: omh_isolated_base
  streaming: false
  omh_isolated_base:
    model: base
    language: ko
```

Do not define a command provider with the same name: Hermes gives commands precedence. Restore the previous STT section to opt out. Do not enable this for profiles that need other formats, other models, prompt hints or streaming. The language hint is optional. The worker uses CPU int8, VAD and offline loading. No downloads, DLL overrides, auto-installs or fallback providers are configured. The Python audit hook is defense in depth, not a network sandbox. Use only trusted model and application files.

The lease does not preload Whisper. Expect model startup on every request. A second request on a busy provider module fails immediately. The worker has a 60-second timeout; long recordings can fail. If dependencies are missing or the worker fails, check the model cache and native runtime locally. The provider does not return worker diagnostics. It removes its own working directory; the caller retains ownership of the input recording. A failure outside the isolated inference call is not covered.
