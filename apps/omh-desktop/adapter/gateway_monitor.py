"""Machine-local messenger archive and gateway metadata. No RPC to a bot."""

from __future__ import annotations

from pathlib import Path
import secrets
import time


MONITOR_READS = frozenset({
    "gateway.snapshot", "gateway.status", "gateway.history", "gateway.document", "gateway.usage", "gateway.close",
})


class GatewayMonitor:
    """One serial reader per desktop adapter, independent of the attached chat."""

    def __init__(self, environment):
        self.environment = environment
        self._clear()

    def _clear(self):
        self._profiles = None
        self._archive = None
        self._next_scan = 0
        self._last = None
        self._revision = None
        self._sources = None

    def _discover(self, force):
        now = time.monotonic()
        if self._profiles is not None and not force and now < self._next_scan:
            return
        sources = self.environment().profiles
        if self._sources != sources:
            from gateway_archive import GatewayArchive
            from gateway_profiles import GatewayProfiles

            self._sources = sources
            self._archive = GatewayArchive({key: Path(row["home"]) for key, row in sources.items()})
            self._profiles = GatewayProfiles(sources)
        self._next_scan = now + 30

    def read(self, method, params):
        if method == "gateway.close":
            self._clear()
            return {}
        if method not in MONITOR_READS:
            raise ValueError("Unknown gateway view.")
        self._discover(params.get("refresh") is True)
        if method == "gateway.snapshot":
            result = {**self._archive.snapshot(), **self._profiles.snapshot()}
            if result != self._last:
                self._last, self._revision = result, secrets.token_hex(12)
            if params.get("revision") == self._revision:
                return {"unchanged": True}
            return {**result, "revision": self._revision}
        if method == "gateway.status":
            return self._profiles.snapshot()
        if method == "gateway.usage":
            return self._profiles.usage()
        if method == "gateway.document":
            profile, name = params.get("profile"), params.get("name")
            if not isinstance(profile, str) or profile not in self._sources or not isinstance(name, str):
                raise ValueError("Choose an available profile document.")
            return self._profiles.document(profile, name)
        key, before = params.get("id"), params.get("before")
        if not isinstance(key, str) or (before is not None and not isinstance(before, str)):
            raise ValueError("Choose a conversation in the local archive.")
        return self._archive.history(key, before)
