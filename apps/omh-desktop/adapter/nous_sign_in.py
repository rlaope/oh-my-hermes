"""Sign in to Nous with Hermes' own sign-in, in the connected profile.

`hermes auth upgrade` runs the same generator: it asks Nous for a link, waits
for the person in the browser, saves the account in the profile and moves apps
a guest had connected. Running it in a helper keeps every credential inside
Hermes. This side only ever sees the link and how the wait ended.
"""

from __future__ import annotations

from contextlib import suppress
import json
import os
from pathlib import Path
import subprocess
import sys
import threading

# A helper starts with -I, which leaves this folder out of the search path.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import hermes_child  # noqa: E402

_ENDED = frozenset({"completed", "already_signed_in", "cancelled", "timed_out", "failed"})
_STOP_SECONDS = 20


class SignIn:
    """At most one sign-in per connection. A new one replaces an unfinished one."""

    def __init__(self, env):
        self.env = env
        self._lock = threading.Lock()
        self._id = 0
        self._state = {}
        self._child = None

    def start(self):
        self.close()
        with self._lock:
            self._id += 1
            self._state = {"state": "starting"}
            number = self._id
        threading.Thread(target=self._run, args=(number,), daemon=True).start()
        return {"ok": True, "id": number}

    def status(self, number):
        with self._lock:
            if number != self._id or not self._id:
                raise ValueError("This sign-in is no longer open.")
            return {"ok": True, **self._state}

    def cancel(self, number):
        with self._lock:
            current = number == self._id
        if current:
            self.close()
        return {"ok": True}

    def close(self):
        """Ask the helper to stop. It saves nothing once it has been asked."""
        with self._lock:
            child, self._child = self._child, None
            if self._state.get("state") not in _ENDED:
                self._state = {"state": "cancelled"}
        if child:
            with suppress(OSError):
                child.stdin.close()
            threading.Thread(target=self._reap, args=(child,), daemon=True).start()

    @staticmethod
    def _reap(child):
        try:
            child.wait(_STOP_SECONDS)
        except subprocess.TimeoutExpired:
            child.terminate()

    def _put(self, number, state):
        with self._lock:
            if number == self._id and self._state.get("state") not in _ENDED:
                self._state = state

    def _run(self, number):
        try:
            for python in hermes_child.interpreters(self.env):
                child = subprocess.Popen(
                    hermes_child.command(python, "nous_sign_in.py"), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    text=True, encoding="utf-8", **hermes_child.options(self.env))
                with self._lock:
                    wanted = number == self._id and self._state.get("state") not in _ENDED
                    if wanted:
                        self._child = child
                if not wanted:
                    child.stdin.close()
                    return self._reap(child)
                with child.stdout:
                    for line in child.stdout:
                        self._put(number, json.loads(line))
                if child.wait() != hermes_child.NO_DEPENDENCIES:
                    break
        except (KeyError, OSError, ValueError):
            pass
        # A helper that ended without saying how did not sign anyone in.
        self._put(number, {"state": "failed"})


def _main():
    asked_to_stop = threading.Event()

    def listen():
        # Unbuffered: a thread inside sys.stdin.read() can abort the interpreter on its way out.
        while os.read(0, 1):
            pass
        asked_to_stop.set()

    threading.Thread(target=listen, daemon=True).start()
    wire = sys.stdout
    sys.stdout = sys.stderr
    hermes_child.enter()
    from hermes_cli.anon_auth import run_sign_in
    from hermes_cli.guest_handoff import drain

    # As in `hermes auth upgrade`: a move an earlier sign-in left unfinished goes first.
    drain()
    for state in run_sign_in(timeout_seconds=15.0, cancelled=asked_to_stop.is_set):
        shown = {"state": state.kind}
        if state.kind == "code":
            shown.update(url=state.link, code=state.code)
        elif state.kind == "waiting":
            continue
        print(json.dumps(shown), file=wire, flush=True)


if __name__ == "__main__":
    _main()
