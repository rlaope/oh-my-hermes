"""Connect outside apps (Gmail, Slack, Notion) for the connected profile.

Hermes owns the accounts, the tokens and the sign-in pages. This module lists
the apps, starts one connection at a time and reports how it is going.
"""

from __future__ import annotations

import contextlib
import re
import threading
import time
from urllib.parse import urlsplit

import shop_images
from nous_sign_in import SignIn
from omh.tui.gateway import GatewayCallError, GatewayTimeout
from plugin_shop import _line, for_screen
import protocol as rpc
from shop_cache import load, save

APP_READS = frozenset({"apps.catalog", "apps.images", "apps.state", "apps.accounts"})
APP_ACTIONS = frozenset({
    "apps.connect", "apps.status", "apps.wake", "apps.cancel", "apps.disconnect", "apps.allow",
    "nous.start", "nous.status", "nous.cancel",
})
_CACHE = "apps.json"
_UNFINISHED = "unfinished.json"
_ACCOUNT = {"type": "account"}
_ADDED = re.compile(r"account-\d+")
_READ_SECONDS = 20
_TRANSIENT = frozenset({"CONNECTOR_REQUEST_FAILED", "CATALOG_UNAVAILABLE", "ACCOUNTS_UNAVAILABLE",
                        "POLICY_UNAVAILABLE", "INVALID_CONNECTOR_RESPONSE"})
_REASONS = {
    "NEEDS_NOUS_AUTH": "sign_in", "CONNECTORS_UNAVAILABLE": "unsupported",
    "ORG_ACCESS_DENIED": "not_allowed", "FORBIDDEN_SCOPE": "not_allowed", "ORG_REQUIRED": "not_allowed",
}
# Shown only when neither Hermes nor an earlier visit can supply the list.
_BUNDLED = tuple({"slug": slug, "name": name, "description": about, "category": category} for slug, name, about, category in (
    ("gmail", "Gmail", "Read, search, draft, and send email", "Communication"),
    ("slack", "Slack", "Read and post messages, and search channels", "Communication"),
    ("notion", "Notion", "Search, read, and edit pages and databases", "Files and docs"),
    ("googlecalendar", "Google Calendar", "Read your schedule and create or change events", "Work management"),
    ("googledrive", "Google Drive", "Find, read, and organise files", "Files and docs"),
    ("googledocs", "Google Docs", "Read, write, and edit documents", "Files and docs"),
    ("googlesheets", "Google Sheets", "Read and edit spreadsheets", "Files and docs"),
    ("linear", "Linear", "Search, create, and update issues and projects", "Work management"),
    ("jira", "Jira", "Search, create, and update issues", "Work management"),
    ("airtable", "Airtable", "Read and edit bases, tables, and records", "Files and docs"),
))


def _only(params, *allowed):
    if set(params) - set(allowed):
        raise ValueError("Unsupported parameters for this action.")


def _refusal(exc):
    if isinstance(exc, GatewayTimeout):
        return {"ok": False, "reason": "timeout"}
    return {"ok": False, "reason": "unsupported" if exc.drift else _REASONS.get(exc.data.get("reason"), "failed")}


def _sign_in_page(value):
    """Only a plain public https address may be opened. It is never logged or kept."""
    if not isinstance(value, str) or len(value) > 8192 or re.search(r"[\s\\\x00-\x1f\x7f]", value):
        return ""
    try:
        parts = urlsplit(value)
        return value if parts.scheme == "https" and parts.hostname and parts.username is None else ""
    except ValueError:
        return ""


def _apps(found):
    shown = {}
    for row in rpc.rows(found)[:500]:
        slug, name = _line(row.get("slug"), 80), _line(row.get("name"), 80)
        if rpc.CONNECTOR.fullmatch(slug) and name:
            shown[slug] = {"slug": slug, "name": name, "description": _line(row.get("description"), 200),
                           "category": _line(row.get("category"), 40)}
            if shop_images.allowed(row.get("logo_url"), shop_images.APP_HOSTS):
                shown[slug]["logo_url"] = row["logo_url"]
    return list(shown.values())


class Apps:
    def __init__(self, call, env):
        self.call, self.env = call, env
        self._lock = threading.Lock()
        self._catalog = {}
        self._operations = {}
        self._ended = {}
        self._accounts = {}
        self.sign_in = SignIn(env)

    def close(self):
        self.sign_in.close()

    def handle(self, method, params):
        try:
            return getattr(self, "_" + method.replace(".", "_"))(params)
        except (GatewayCallError, GatewayTimeout) as exc:
            return _refusal(exc)

    def _read(self, method, params):
        """A read that failed on the way is asked once more before anyone hears about it."""
        try:
            return self.call(method, params, _READ_SECONDS)
        except GatewayTimeout:
            pass
        except GatewayCallError as exc:
            if exc.data.get("reason") not in _TRANSIENT:
                raise
        time.sleep(.5)
        return self.call(method, params, _READ_SECONDS)

    # The list

    def _apps_catalog(self, p):
        _only(p, "cached", "known")
        kept = load(self.env, _CACHE)
        rows, source = _apps(kept), "cache"
        if p.get("cached") is not True:
            try:
                fresh = _apps(self._read("connectors.catalog", {}).get("connectors"))
            except GatewayCallError as exc:
                if exc.drift:
                    return {"source": "unsupported", "apps": []}
                fresh = []
            except GatewayTimeout:
                fresh = []
            if fresh:
                save(self.env, _CACHE, fresh)
                rows, source = fresh, "live"
            elif not rows:
                rows, source = [dict(row) for row in _BUNDLED], "bundled"
        if rows:
            with self._lock:
                self._catalog = {row["slug"]: row for row in rows}
        known = p.get("known")
        return for_screen({"source": source if rows else "unavailable", "apps": rows},
                          known if isinstance(known, str) else "", "apps", "logo_url")

    def _apps_images(self, p):
        _only(p, "ids")
        ids = p.get("ids")
        if not isinstance(ids, list) or len(ids) > shop_images.BATCH:
            raise ValueError("Choose a short list of pictures.")
        with self._lock:
            addresses = {slug: self._catalog[slug]["logo_url"] for slug in ids
                         if isinstance(slug, str) and "logo_url" in self._catalog.get(slug, {})}
        return {"images": shop_images.images(self.env, ids, addresses, shop_images.APP_HOSTS)}

    def _slug(self, p):
        slug = p.get("slug")
        with self._lock:
            if not isinstance(slug, str) or slug not in self._catalog:
                raise ValueError("Choose an app from the list.")
        return slug

    # What is connected

    def _apps_state(self, p):
        _only(p)
        answer = self._read("connectors.list", {"owner": _ACCOUNT})
        rows = rpc.rows(answer.get("connectors"))
        # Hermes lists connections only for a signed-in account or an existing guest.
        identity = "known" if rows else self._guest()
        states = {}
        for row in rows:
            if isinstance(row.get("connector"), str) and (row.get("connection_status") or row.get("enabled") is False):
                states[row["connector"]] = {
                    "connected": row.get("connected") is True, "enabled": row.get("enabled") is not False,
                    "status": row.get("connection_status") or "",
                }
        return {"ok": True, "available": answer.get("available") is True, "identity": identity, "apps": states}

    def _guest(self):
        try:
            return "known" if self._read("free_tier.status", {}).get("has_guest") is True else "none"
        except GatewayCallError as exc:
            if exc.drift:
                return "none"
            raise

    def _rows(self, slug):
        return rpc.rows(self._read("connectors.accounts", {"connector": slug}).get("accounts"))

    def _apps_accounts(self, p):
        _only(p, "slug")
        slug = self._slug(p)
        shown, unfinished = [], self._unfinished()
        for row in self._rows(slug):
            identifier = row.get("connection_id")
            if identifier in unfinished:
                if row.get("status") != "active":
                    # Its link ran out before anyone signed in. There is nothing to repair.
                    continue
                self._unfinished(drop=identifier)
            # A pending row is a sign-in nobody finished, not an account.
            if (row.get("disabled") is True or row.get("status") == "pending"
                    or not isinstance(identifier, str) or not 0 < len(identifier) <= 200):
                continue
            # An account this screen added is called account-2. The app's own name for it says more.
            alias = row.get("alias")
            own = alias if isinstance(alias, str) and not _ADDED.fullmatch(alias) else ""
            shown.append({"id": identifier, "label": _line(own or row.get("label") or alias, 120),
                          "active": row.get("active") is True, "status": _line(row.get("status"), 20)})
        with self._lock:
            self._accounts[slug] = {row["id"] for row in shown}
        return {"ok": True, "accounts": shown}

    def _account(self, slug, identifier):
        with self._lock:
            if not isinstance(identifier, str) or identifier not in self._accounts.get(slug, ()):
                raise ValueError("Choose an account of this app.")
        return identifier

    # Connecting

    def update(self, payload):
        """`connection.update`: Hermes says how an operation ended once, and then forgets it.

        The news can arrive before the answer that names the operation does.
        """
        op = payload.get("op_id")
        if payload.get("owner") != _ACCOUNT or payload.get("settled") is not True or not isinstance(op, str):
            return
        with self._lock:
            self._ended[op] = {key: payload.get(key) for key in ("op_id", "settled", "settled_by", "targets")}
            while len(self._ended) > 50:
                del self._ended[next(iter(self._ended))]

    def _view(self, answer, slug):
        target = next((row for row in rpc.rows(answer.get("targets")) if row.get("name") == slug), {})
        state = target.get("state") if target.get("state") in (
            "pending", "initiated", "connected", "skipped", "failed", "expired", "not_connected") else "failed"
        if answer.get("settled") is True and state in ("pending", "initiated", "not_connected"):
            state = "expired" if answer.get("settled_by") == "deadline" else "failed"
        shown = {"ok": True, "op": answer.get("op_id"), "state": state}
        if state in ("pending", "initiated"):
            shown["url"] = _sign_in_page(target.get("connect_url"))
        return shown

    def _apps_connect(self, p):
        """Start, or pick up, one app's sign-in.

        Hermes creates a guest identity for the first connection made without a
        Nous account. That is the person's choice, so without `guest` an
        install that has neither gets `choose` back and nothing is created.
        """
        _only(p, "slug", "guest", "account", "another")
        slug = self._slug(p)
        if p.get("guest") is not True and self._apps_state({})["identity"] == "none":
            return {"ok": False, "reason": "choose"}
        params, before = {"owner": _ACCOUNT, "connectors": [slug]}, None
        if p.get("account") is not None:
            params.update(reconnect=True, connection_id=self._account(slug, p["account"]))
        elif p.get("another") is True:
            # Hermes answers a plain connect of a connected app with the account it has.
            # A name that is not taken asks for a new one.
            rows = self._rows(slug)
            taken, before = {row.get("alias") for row in rows}, {row.get("connection_id") for row in rows}
            params["alias"] = next(name for name in (f"account-{n}" for n in range(2, 1000)) if name not in taken)
        answer = self.call("connectors.connect", params)
        shown = self._view(answer, slug)
        if not isinstance(shown["op"], str) or not 0 < len(shown["op"]) <= 200:
            return {"ok": False, "reason": "failed"}
        job = {"slug": slug, "account": params.get("connection_id"), "alias": params.get("alias"), "deadline": None,
               "before": before, "listed": False}
        self._note(job, answer)
        with self._lock:
            self._operations[shown["op"]] = job
        return shown

    def _operation(self, p):
        _only(p, "op")
        with self._lock:
            job = self._operations.get(p.get("op")) if isinstance(p.get("op"), str) else None
        if job is None:
            raise ValueError("This connection is no longer open.")
        return job, {"owner": _ACCOUNT, "op_id": p["op"]}

    def _unfinished(self, *, add=None, drop=None):
        """Added accounts whose first sign-in has not worked yet, also after a restart."""
        with self._lock:
            kept = load(self.env, _UNFINISHED)
            kept = kept if isinstance(kept, list) else []
            now = [row for row in kept if row != drop] + ([add] if add and add not in kept else [])
            if now != kept:
                save(self.env, _UNFINISHED, now[-100:])
            return now

    @staticmethod
    def _added(job):
        """Whether this operation made the account it is about, rather than found it."""
        return bool(job["account"]) and job["before"] is not None and job["account"] not in job["before"]

    def _connected(self, job):
        if self._added(job):
            self._unfinished(drop=job["account"])

    def _note(self, job, answer):
        """Remember which account this operation makes or repairs. A repair may replace it with a new one."""
        target = next((row for row in rpc.rows(answer.get("targets")) if row.get("name") == job["slug"]), {})
        if isinstance(target.get("connection_id"), str):
            job["account"] = target["connection_id"]
        if isinstance(answer.get("deadline_at"), (int, float)):
            job["deadline"] = answer["deadline_at"]
        if target.get("state") == "connected":
            self._connected(job)
        elif self._added(job) and not job["listed"]:
            self._unfinished(add=job["account"])
            job["listed"] = True

    def _apps_status(self, p):
        job, params = self._operation(p)
        with self._lock:
            ended = self._ended.get(p["op"])
        if not ended:
            try:
                answer = self.call("connectors.operation.status", params, _READ_SECONDS)
                self._note(job, answer)
                return self._view(answer, job["slug"])
            except GatewayCallError as exc:
                if exc.data.get("reason") != "UNKNOWN_OPERATION":
                    raise
            with self._lock:
                ended = self._ended.get(p["op"])
        shown = self._view(ended, job["slug"]) if ended else {"ok": True, "op": p["op"], "state": self._outcome(job)}
        if shown["state"] == "connected":
            self._connected(job)
        return shown

    def _outcome(self, job):
        """Hermes no longer knows the operation and its last word was missed: the accounts tell."""
        slug, named = job["slug"], job["account"] or job["alias"]
        for row in self._rows(slug):
            if row.get("status") == "active" and row.get("disabled") is not True and (
                    not named or row.get("connection_id") == job["account"]
                    or (job["alias"] and row.get("alias") == job["alias"])):
                return "connected"
        if not named and self._apps_state({})["apps"].get(slug, {}).get("connected"):
            return "connected"
        return "expired" if job["deadline"] and time.time() >= job["deadline"] else "failed"

    def _apps_wake(self, p):
        params = self._operation(p)[1]
        try:
            self.call("connectors.operation.wake", params, _READ_SECONDS)
        except GatewayCallError as exc:
            # It ended already. The next status answer says how.
            if exc.data.get("reason") != "UNKNOWN_OPERATION":
                raise
        return {"ok": True}

    def _apps_cancel(self, p):
        job, params = self._operation(p)
        try:
            self.call("connection.respond", {
                **params, "result": {"targets": [{"name": job["slug"], "status": "skipped"}]}}, _READ_SECONDS)
        except GatewayCallError as exc:
            if exc.data.get("reason") != "UNKNOWN_OPERATION":
                raise
            return self._apps_status(p)
        # Hermes takes a cancel until it has read the account itself, also when the
        # sign-in has just worked. Only the account's own row says which it was.
        # Without that answer nothing is removed.
        with contextlib.suppress(GatewayCallError, GatewayTimeout):
            row = next((row for row in self._rows(job["slug"])
                        if job["account"] and row.get("connection_id") == job["account"]), {})
            if row.get("status") == "active" and row.get("disabled") is not True:
                self._connected(job)
                return {"ok": True, "op": p["op"], "state": "connected"}
            if row.get("status") == "pending" and self._added(job):
                # As in Hermes' own window: the unfinished extra account goes with its sign-in.
                self.call("connectors.accounts.remove", {"connection_id": job["account"]}, _READ_SECONDS)
        return {"ok": True}

    def _apps_disconnect(self, p):
        _only(p, "slug", "account")
        slug = self._slug(p)
        self.call("connectors.accounts.remove", {"connection_id": self._account(slug, p.get("account"))})
        return {"ok": True}

    def _apps_allow(self, p):
        """Let this profile use a connected app, or keep the app out of it."""
        _only(p, "slug", "enabled")
        slug = self._slug(p)
        if not isinstance(p.get("enabled"), bool):
            raise ValueError("Choose on or off.")
        try:
            self._allow(slug, p["enabled"])
        except GatewayCallError as exc:
            # Someone changed the rules in between. Read them again once.
            if exc.data.get("reason") != "POLICY_CONFLICT":
                raise
            self._allow(slug, p["enabled"])
        return {"ok": True}

    def _allow(self, slug, enabled):
        policy = self._read("connectors.policy.get", {})
        own = next((row for row in rpc.rows(policy.get("layers")) if row.get("kind") == "member"), None)
        self.call("connectors.policy.set", {
            "change": {"type": "connector", "connector": slug, "enabled": enabled},
            "expected_revision": (own or policy.get("effective") or {}).get("revision"),
        })

    # The Nous sign-in

    def _nous_start(self, p):
        _only(p)
        return self.sign_in.start()

    def _nous_status(self, p):
        _only(p, "id")
        shown = self.sign_in.status(p.get("id"))
        if "url" in shown:
            shown["url"] = _sign_in_page(shown["url"])
        return shown

    def _nous_cancel(self, p):
        _only(p, "id")
        return self.sign_in.cancel(p.get("id"))
