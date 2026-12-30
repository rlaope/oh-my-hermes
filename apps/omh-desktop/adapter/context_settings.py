"""Read one Hermes context window and apply only an explicit, versioned profile edit."""

from __future__ import annotations

from contextlib import redirect_stdout
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

_UNAVAILABLE = "Hermes could not verify context settings for this profile."
_MANAGED = "This context setting is managed."
_PINNED = "A context length in the Hermes profile takes precedence."
_ALIAS = "Hermes resolves this model through an existing override alias."
_UNKNOWN = "Hermes has not confirmed a usable maximum for this model."
_LOCAL = "Context editing requires a local Hermes configuration."
_REASONS = ("", _UNAVAILABLE, _MANAGED, _PINNED, _ALIAS, _UNKNOWN, _LOCAL)
_REVISION = re.compile(r"[a-f0-9]{64}")


def _tokens(value):
    return type(value) is int and 0 < value < 2**53


def _validate(provider, model, change):
    if (not isinstance(provider, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_:.+-]{0,127}", provider)
            or not isinstance(model, str) or not re.fullmatch(
                r"[a-zA-Z0-9][a-zA-Z0-9_:@./+~-]{0,511}(?:\[[1-9]\d{0,5}[kKmM]\])?", model)
            or any(".." in item or item.endswith(".") for item in (provider, model))):
        raise ValueError("Choose an exact Hermes provider and model.")
    if change is not None and (
        type(change) is not dict or set(change) != {"tokens", "revision"}
        or type(change["tokens"]) is not int or not 0 <= change["tokens"] < 2**53
        or not isinstance(change["revision"], str) or not _REVISION.fullmatch(change["revision"])
    ):
        raise ValueError("Refresh the model and choose a valid context length.")


def _advertised(model, value):
    if _tokens(value):
        return value
    match = re.search(r"\[([1-9]\d{0,5})([km])\]$", model, re.I)
    return int(match[1]) * (1_000_000 if match[2].lower() == "m" else 1_000) if match else 0


def _offline_limit(provider, model):
    # Never let the current override become its own maximum. The offline
    # resolver records a fallback in the caller's context, not the global map.
    try:
        from agent import context_default_record, model_metadata, model_metadata_http

        if provider == "custom" or provider.startswith("custom:"):
            # No endpoint is passed to this helper. A name match in the
            # public catalog cannot establish a local server's capacity.
            return 0
        with model_metadata_http.offline(config={"model_overrides": {}}):
            limit = model_metadata.get_model_context_length(model, provider=provider, custom_providers=[])
            if context_default_record.last_defaulted_context_length() is not None:
                return 0
            if context_default_record.was_context_defaulted(limit, model):
                return 0
        return limit if _tokens(limit) else 0
    except (ImportError, AttributeError, TypeError, ValueError, OSError):
        return 0


def _local_profile(home):
    if not home.is_absolute() or ".." in home.parts or home.is_symlink() or home.parent.is_symlink():
        raise ValueError()
    status = (home / "config.yaml").lstat()
    if not stat.S_ISREG(status.st_mode) or status.st_nlink != 1 or status.st_size > 1024 * 1024:
        raise ValueError()


def _shared_parent(config, parts):
    # Hermes preserves YAML aliases when patching. A shared mapping on the
    # edited path would silently change every model that aliases the anchor.
    node = config
    parents = set()
    for part in parts[:-1]:
        node = node.get(part)
        if not isinstance(node, dict):
            break
        parents.add(id(node))
    stack, seen = [config], set()
    while parents and stack:
        node = stack.pop()
        if not isinstance(node, (dict, list)):
            continue
        if id(node) in seen:
            if id(node) in parents:
                return True
            continue
        seen.add(id(node))
        stack.extend(node.values() if isinstance(node, dict) else node)
    return False


def _override(config, parts):
    # ConfigStore also matches existing dotted literal keys greedily. Reject
    # ambiguous paths and scalar parents rather than changing a different key.
    current = config
    for i, key in enumerate(parts[:-1]):
        if not isinstance(current, dict) or any(
            ".".join(parts[i:end]) in current for end in range(i + 2, len(parts) + 1)
        ):
            raise ValueError()
        current = current.get(key, {})
    if not isinstance(current, dict):
        raise ValueError()
    if parts[-1] not in current:
        return 0
    value = current[parts[-1]]
    if not _tokens(value):
        raise ValueError()
    return value


def _pinned(config, provider, model):
    from hermes_cli.config import get_compatible_custom_providers, get_custom_provider_context_length, split_model_config_default

    route = config.get("model", {})
    default, owner = split_model_config_default(route.get("default"))
    owner = owner or route.get("provider")
    if route.get("context_length") and (not owner or owner in ("auto", provider)):
        if not default or default.rsplit("/", 1)[-1].casefold() == model.rsplit("/", 1)[-1].casefold():
            return True
    entries = get_compatible_custom_providers(config)
    for entry in entries:
        url = entry.get("base_url")
        if url and (provider.removeprefix("custom:") in (entry.get("name"), entry.get("provider_key"))
                    or (owner == provider and url == route.get("base_url"))):
            if get_custom_provider_context_length(model, url, custom_providers=entries):
                return True
    return False


def _blocked(config, provider, model, path):
    from agent.models_dev import _provider_override_section
    from hermes_cli.config import is_managed
    from hermes_cli.managed_scope import is_key_managed

    if is_managed() or is_key_managed(path) or is_key_managed(path.replace("\\.", ".")):
        return _MANAGED
    if _pinned(config, provider, model):
        return _PINNED
    section = _provider_override_section(provider, config=config)
    if section is not None and (provider not in config.get("model_overrides", {}) or any(
        isinstance(name, str) and name != model and name.lower() == model.lower() for name in section
    )):
        return _ALIAS
    return ""


def _state(maximum, minimum=0, override=0, reason="", revision=""):
    return {"maximum": maximum, "minimum": minimum, "override": override,
            "editable": bool(revision), "revision": revision, "reason": reason}


def _profile_settings(provider, model, maximum, change):
    """Only called under the installed Hermes interpreter."""
    home = Path(os.environ["HERMES_HOME"])
    _local_profile(home)
    from hermes_cli.config_backend_selection import selected_backend_name

    if selected_backend_name() != "file":
        return _state(maximum, reason=_LOCAL)
    from agent.model_metadata import MINIMUM_CONTEXT_LENGTH
    from hermes_cli.config_defaults import DEFAULT_CONFIG
    from hermes_cli.config_store import ConfigStore

    minimum = MINIMUM_CONTEXT_LENGTH
    if not _tokens(minimum) or "model_overrides" not in DEFAULT_CONFIG:
        return _state(maximum, reason=_UNAVAILABLE)
    maximum = maximum or _offline_limit(provider, model)
    parts = ("model_overrides", provider, model, "context_window")
    path = ".".join(part.replace(".", "\\.") for part in parts)
    store = ConfigStore.for_home(home)

    def snapshot():
        version = store.cas_version()
        raw = store.read("raw", on_error="raise", readonly=True, backup=False)
        config = store.read("merged", on_error="raise", readonly=True, backup=False)
        override = _override(config, parts)
        reason = _blocked(config, provider, model, path)
        if _shared_parent(raw, parts):
            reason = reason or _ALIAS
        if version is None or store.cas_version() != version or _override(raw, parts) != override:
            reason = reason or _UNAVAILABLE
        if not override and maximum < minimum:
            reason = reason or _UNKNOWN
        digest = hashlib.sha256(repr((str(home), version, parts, maximum, minimum, override)).encode()).hexdigest()
        return version, _state(maximum, minimum, override, reason, "" if reason else digest)

    version, result = snapshot()
    if change is not None:
        tokens = change["tokens"]
        if (not result["editable"] or change["revision"] != result["revision"]
                or tokens and not minimum <= tokens <= maximum):
            raise ValueError()
        if tokens != result["override"]:
            _local_profile(home)
            if tokens:
                store.patch_keys(set_keys={path: tokens}, expected_version=version)
            else:
                store.patch_keys(unset_keys=(path,), expected_version=version)
            _, result = snapshot()
            if result["override"] != tokens:
                raise ValueError()
    return result


_CHILD_ENV_KEYS = (
    "HOME", "PATH", "SYSTEMROOT", "WINDIR", "TMPDIR", "TEMP", "TMP", "LANG", "LC_CTYPE",
    "USERPROFILE", "LOCALAPPDATA", "APPDATA", "PROGRAMDATA", "XDG_DATA_HOME", "XDG_CONFIG_HOME",
    "HERMES_HOME", "HERMES_PYTHON_SRC_ROOT", "OMH_HOME", "HERMES_DISABLE_LAZY_INSTALLS",
    "PYTHONDONTWRITEBYTECODE", "PYTHONUTF8", "PYTHONIOENCODING",
)


def context_settings(env, provider, model, advertised, change=None):
    """Caller authorizes this exact route and supplies only gateway-advertised limits."""
    _validate(provider, model, change)
    maximum = _advertised(model, advertised)
    try:
        python, source = Path(env["HERMES_PYTHON"]), Path(env["HERMES_PYTHON_SRC_ROOT"])
        if not python.is_absolute() or not source.is_absolute():
            raise ValueError()
        child_env = {key: env[key] for key in _CHILD_ENV_KEYS if key in env}
        child = subprocess.run(
            [str(python), "-I", "-B", str(Path(__file__).resolve())],
            input=json.dumps([provider, model, maximum, change]), text=True,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=child_env, cwd=str(source), timeout=12, check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        data = json.loads(child.stdout)
        if (not isinstance(data, dict) or data.get("reason") not in _REASONS
                or not all(type(data[k]) is int and 0 <= data[k] < 2**53 for k in ("minimum", "maximum", "override"))
                or not isinstance(data["revision"], str) or data["revision"] and not _REVISION.fullmatch(data["revision"])
                or change is not None and (data["override"] != change["tokens"] or data["reason"] not in ("", _UNKNOWN))):
            raise ValueError()
        return _state(data["maximum"], data["minimum"], data["override"], data["reason"], data["revision"])
    except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError):
        if change is not None:
            raise ValueError("Hermes could not confirm this context length. Refresh the model and try again.") from None
        return _state(maximum, reason=_UNAVAILABLE)


if __name__ == "__main__":
    with redirect_stdout(sys.stderr):
        sys.path.insert(0, os.environ["HERMES_PYTHON_SRC_ROOT"])
        result = _profile_settings(*json.load(sys.stdin))
    print(json.dumps(result))
