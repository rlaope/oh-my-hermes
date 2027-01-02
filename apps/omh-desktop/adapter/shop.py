"""The Apps & plugins screen: what it may read and change for the connected profile.

The window names a plugin. It never supplies an address or a force flag, every
install is bound to the commit Hermes inspected, and Hermes stays the one that
checks, scans and installs.
"""

from __future__ import annotations

import re
import threading

import protocol as rpc
import shop_images
from omh.tui.gateway import GatewayCallError, GatewayTimeout
from plugin_shop import for_screen, plugin_shop

SHOP_READS = frozenset({"plugins.catalog", "plugins.images", "plugins.review"})
SHOP_WRITES = frozenset({"plugins.install", "plugins.toggle", "plugins.update", "plugins.remove"})
# A first install can clone a repository and resolve Python packages.
INSTALL_SECONDS = 600
REVIEW_SECONDS = 150

_OWNER = re.compile(r"https://github\.com/([A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))/")


def _only(params, *allowed):
    if set(params) - set(allowed):
        raise ValueError("Unsupported parameters for this action.")


def _refusal(exc):
    """One short reason for the card. Hermes' own first sentence carries the detail."""
    if isinstance(exc, GatewayTimeout):
        return {"ok": False, "reason": "timeout"}
    message = exc.message if isinstance(exc.message, str) else ""
    if "security scan" in message.lower():
        reason = "scan"
    elif exc.drift:
        reason = "unsupported"
    else:
        reason = {"exists": "exists", "source_moved": "moved"}.get(exc.data.get("reason"), "failed")
    first = message.strip().splitlines()[0] if message.strip() else ""
    return {"ok": False, "reason": reason, "detail": first[:200]}


def _lines(found, most=10):
    return [line.strip()[:300] for line in found or [] if isinstance(line, str) and line.strip()][:most]


def _result(answer):
    shown = {"ok": True, "missing_env": _lines(answer.get("missing_env")), "warnings": _lines(answer.get("warnings"))}
    if answer.get("restart_required") is True:
        shown["restart"] = True
    return shown


class Shop:
    def __init__(self, call, env):
        self.call, self.env = call, env
        self._lock = threading.Lock()
        self._catalog = {}
        self._installed = {}
        self._reviews = {}
        self._offers = {}

    def handle(self, method, params):
        return getattr(self, "_" + method.replace(".", "_"))(params)

    # Reads

    def _plugins_catalog(self, p):
        _only(p, "cached", "known")
        data = plugin_shop(self.env, cached=p.get("cached") is True)
        with self._lock:
            if data["plugins"]:
                self._catalog = {row["name"]: row for row in data["plugins"]}
        known = p.get("known")
        return for_screen(data, known if isinstance(known, str) else "")

    def _plugins_images(self, p):
        _only(p, "kind", "ids")
        kind, ids = p.get("kind"), p.get("ids")
        most = {"owner": shop_images.BATCH, "banner": shop_images.BANNER_BATCH}.get(kind, 0)
        if not most or not isinstance(ids, list) or len(ids) > most:
            raise ValueError("Choose a short list of pictures.")
        with self._lock:
            rows = {name: self._catalog[name] for name in ids if isinstance(name, str) and name in self._catalog}
        if kind == "banner":
            addresses = {name: row["image"] for name, row in rows.items() if row.get("image")}
        else:
            addresses = {name: f"https://github.com/{owner[1]}.png?size=96" for name, row in rows.items()
                         if (owner := _OWNER.match(row["repo"]))}
        return {"images": shop_images.images(self.env, ids, addresses, shop_images.PLUGIN_HOSTS)}

    def installed(self):
        result = rpc.plugins(self.call)
        with self._lock:
            self._installed = {row["key"]: row for row in result["plugins"] if row.get("key")}
        return result

    # Changes

    def _known(self, p, *, removable=False):
        with self._lock:
            row = self._installed.get(p.get("key")) if isinstance(p.get("key"), str) else None
        if not row or (removable and row.get("source") == "bundled"):
            raise ValueError("Choose an installed plugin from this profile.")
        return row["key"]

    def _listed(self, p):
        with self._lock:
            row = self._catalog.get(p.get("name")) if isinstance(p.get("name"), str) else None
        if not row:
            raise ValueError("Choose a plugin from the Hermes catalog.")
        return row

    def _review(self, name):
        answer = self.call("plugins.manage", {"action": "inspect", "catalog_name": name}, REVIEW_SECONDS)
        if answer.get("ok") is not True:
            detail = answer.get("error")
            return {"ok": False, "reason": "failed", "detail": detail[:200] if isinstance(detail, str) else ""}
        shown = answer.get("capabilities") if isinstance(answer.get("capabilities"), dict) else {}
        described = shown.get("descriptions") if isinstance(shown.get("descriptions"), dict) else {}
        declared = [name for name in shown.get("declared") or [] if isinstance(name, str)]
        review = {
            "ok": True, "sha": answer.get("sha"), "agent": answer.get("agent") is True,
            "capabilities": [str(described.get(name) or name)[:300] for name in declared],
            "warnings": _lines(answer.get("warnings")),
        }
        if declared:
            review["hash"] = shown.get("hash")
        with self._lock:
            self._reviews[name] = review
        return review

    def _plugins_review(self, p):
        _only(p, "name")
        try:
            return self._review(self._listed(p)["name"])
        except (GatewayCallError, GatewayTimeout) as exc:
            return _refusal(exc)

    def _plugins_install(self, p):
        """Install a catalog entry at its reviewed commit.

        `approved` is the commit of the review the person just confirmed. Without
        it, only a curated plugin that asks for nothing extra is installed; any
        other one comes back as `confirm` and nothing has changed.
        """
        _only(p, "name", "approved")
        row = self._listed(p)
        name = row["name"]
        try:
            with self._lock:
                review = self._reviews.get(name)
            if not review or p.get("approved") is None:
                review = self._review(name)
            if not review["ok"]:
                return review
            if not review["agent"]:
                return {"ok": False, "reason": "other_app"}
            confirmed = p.get("approved") is not None and p["approved"] == review["sha"]
            if not confirmed and (row["tier"] == "community" or review["capabilities"]):
                return {"ok": False, "reason": "confirm", "review": review}
            params = {"action": "install", "catalog_name": name, "enable": True, "inspected_sha": review["sha"]}
            if "hash" in review:
                params["capability_consent"] = {"sha": review["sha"], "hash": review["hash"]}
            return _result(self.call("plugins.manage", params, INSTALL_SECONDS))
        except (GatewayCallError, GatewayTimeout) as exc:
            with self._lock:
                self._reviews.pop(name, None)
            return _refusal(exc)

    def _change(self, params, seconds=REVIEW_SECONDS):
        try:
            return _result(self.call("plugins.manage", params, seconds))
        except (GatewayCallError, GatewayTimeout) as exc:
            return _refusal(exc)

    def _plugins_toggle(self, p):
        _only(p, "key", "enable")
        if not isinstance(p.get("enable"), bool):
            raise ValueError("Choose on or off.")
        return self._change({"action": "toggle", "key": self._known(p), "enable": p["enable"]})

    def _plugins_remove(self, p):
        _only(p, "key")
        return self._change({"action": "remove", "name": self._known(p, removable=True)})

    def _plugins_update(self, p):
        """`approved` is the commit whose added permissions the person just confirmed.

        Hermes accepts additions as a whole, not for one commit. So it is asked
        again without accepting first: that changes nothing when the update asks
        for more, and says which commit it is about now.
        """
        _only(p, "key", "approved")
        key = self._known(p, removable=True)
        params = {"action": "update", "name": key}
        if p.get("approved") is not None:
            with self._lock:
                offered = self._offers.pop(key, None)
            if not offered or offered != p["approved"]:
                raise ValueError("Review this update again before approving it.")
        try:
            answer = self.call("plugins.manage", params, INSTALL_SECONDS)
            if (answer.get("consent_required") is True and p.get("approved") is not None
                    and answer.get("sha") == p["approved"]):
                answer = self.call("plugins.manage", {**params, "accept_capabilities": True}, INSTALL_SECONDS)
        except (GatewayCallError, GatewayTimeout) as exc:
            return _refusal(exc)
        if answer.get("consent_required") is True:
            lines = _lines(answer.get("delta_lines"), 20)
            with self._lock:
                self._offers[key] = answer.get("sha")
            return {"ok": False, "reason": "confirm", "review": {"sha": answer.get("sha"), "capabilities": lines}}
        if answer.get("scan_blocked") is True:
            return {"ok": False, "reason": "scan"}
        return _result(answer)
