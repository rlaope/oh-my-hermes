"""Run one small helper inside the connected Hermes installation.

A packaged install starts a bare interpreter and adds its dependency folder at
boot. A helper started with the same interpreter has to add that folder too, or
`import hermes_cli` stops at the first third-party module. This only reads which
folder Hermes selected. It never activates, repairs or switches an install, and
the gateway keeps the interpreter it was started with.
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

ADAPTER = Path(__file__).resolve().parent
NO_DEPENDENCIES = 3
_INHERITED = (
    "HOME", "PATH", "SYSTEMROOT", "WINDIR", "TMPDIR", "TEMP", "TMP", "LANG", "LC_CTYPE",
    "USERPROFILE", "LOCALAPPDATA", "APPDATA", "PROGRAMDATA",
    "HERMES_HOME", "HERMES_SHARED_AUTH_DIR", "HERMES_PYTHON_SRC_ROOT", "HERMES_DISABLE_LAZY_INSTALLS",
    "HERMES_PORTAL_BASE_URL", "NOUS_PORTAL_BASE_URL", "PYTHONUTF8", "PYTHONIOENCODING",
    "SSL_CERT_FILE", "SSL_CERT_DIR",
    "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "no_proxy",
)


def _python(venv):
    return venv / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")


def interpreters(env):
    """The gateway's interpreter first, then the virtual environments beside the source."""
    source = Path(env["HERMES_PYTHON_SRC_ROOT"])
    chosen = Path(env["HERMES_PYTHON"])
    if not all(path.is_absolute() for path in (source, chosen, Path(env["HERMES_HOME"]))):
        return []
    found = [chosen]
    for name in (".venv", "venv"):
        python = _python(source / name)
        if python not in found and python.is_file() and os.access(python, os.X_OK):
            found.append(python)
    return found


def options(env):
    """Process options shared by every helper: no project folder, no inherited secrets."""
    return {
        "env": {key: env[key] for key in _INHERITED if key in env},
        "cwd": Path(env["HERMES_PYTHON_SRC_ROOT"]),
        "stderr": subprocess.DEVNULL,
        "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0),
    }


def command(python, script, *arguments):
    return [str(python), "-I", "-B", str(ADAPTER / script), *arguments]


def enter():
    """Called first inside a helper: make the selected Hermes importable, or exit."""
    source = Path(os.environ["HERMES_PYTHON_SRC_ROOT"])
    sys.path.insert(0, str(source))
    if sys.prefix == sys.base_prefix and (source / "pm/environments.py").is_file():
        import site
        from pm import environments

        if hasattr(environments, "committed_venv"):
            selected = environments.committed_venv(source)
            if selected and environments.venv_python_version(selected) in (None, sys.version_info[:2]):
                site.addsitedir(str(environments.site_packages(selected)))
    try:
        import hermes_cli.auth  # noqa: F401 -- reaches the third-party modules every helper needs
    except ImportError:
        raise SystemExit(NO_DEPENDENCIES) from None
