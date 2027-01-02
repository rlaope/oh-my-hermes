"""Desktop projections and the small extension to the TUI's gateway vocabulary."""

from __future__ import annotations

import base64
from collections import Counter
from dataclasses import asdict
import json
import re
import unicodedata

from attachments import IMAGES, file_reference, preflight
from chat_media import scrub, visible_text
from prompt_hints import split_reply
from omh.tui import gateway_contract as contract
from omh.tui.gateway import GatewayClient, GatewayCallError, GatewayUnavailable
from omh.tui.session_picker import session_rows
from omh.tui.slash import catalog_pairs, catalog_skill_names

SESSION_READS = frozenset({
    "session.info", "session.usage", "session.context_breakdown", "process.list",
    "approval.pending", "subagent.list", "session.control.read",
})
EXTRA = {
    "usage.bars": set(), "session.account_usage": {"session_id"},
    **{method: {"session_id"} for method in SESSION_READS},
    "session.stats": {"session_id"}, "plugins.list": set(),
    "plugins.manage": {"action", "catalog_name", "enable", "inspected_sha", "capability_consent", "key", "name",
                       "accept_capabilities"},
    "cron.manage": {"action", "include_disabled", "name", "schedule", "prompt"},
    "connectors.catalog": set(), "connectors.list": {"owner"}, "connectors.accounts": {"connector"},
    "connectors.connect": {"owner", "connectors", "reconnect", "connection_id", "alias"},
    "connectors.operation.status": {"owner", "op_id"}, "connectors.operation.wake": {"owner", "op_id"},
    "connection.respond": {"owner", "op_id", "result"}, "connectors.accounts.remove": {"connection_id"},
    "connectors.policy.get": set(), "connectors.policy.set": {"change", "expected_revision"},
    "free_tier.status": set(),
    "prompt.btw": {"session_id", "text"},
    "file.attach": {"session_id", "path"},
    "message.react": {"session_id", "row_id", "emoji", "author"},
}


_ALIAS = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
_COMMIT = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
_CATALOG_NAME = re.compile(r"[a-z0-9_][a-z0-9_-]{0,63}")
# Required fields, then the optional one. Nothing here can name an address,
# another profile or a way past Hermes' checks. An install has to name the
# commit that was inspected: Hermes refuses it when the catalog has moved on.
_PLUGIN_ACTIONS = {
    "list": (set(), None), "inspect": ({"catalog_name"}, None),
    "install": ({"catalog_name", "enable", "inspected_sha"}, "capability_consent"), "toggle": ({"key", "enable"}, None),
    "update": ({"name"}, "accept_capabilities"), "remove": ({"name"}, None),
}


def _plugin_change(params):
    required, optional = _PLUGIN_ACTIONS.get(params.get("action"), (None, None))
    given = set(params) - {"action"}
    if required is None or given - {optional} != required:
        return False
    consent = params.get("capability_consent", {"sha": "-", "hash": "-"})
    return (
        ("catalog_name" not in params or _CATALOG_NAME.fullmatch(str(params["catalog_name"])) is not None)
        and all(isinstance(params[key], str) and 0 < len(params[key]) <= 200 and "\x00" not in params[key]
                for key in ("key", "name") if key in params)
        and ("inspected_sha" not in params or _COMMIT.fullmatch(str(params["inspected_sha"])) is not None)
        and type(params.get("enable", True)) is bool and params.get("accept_capabilities", True) is True
        and isinstance(consent, dict) and set(consent) == {"sha", "hash"}
        and all(isinstance(value, str) and 0 < len(value) <= 128 for value in consent.values())
    )


CONNECTOR = re.compile(r"[a-z0-9][a-z0-9_-]{0,79}")
_REVISION = re.compile(r"[0-7][0-9A-HJKMNP-TV-Z]{25}")


def _connector_change(method, params):
    """Only this person's own app connections, one app at a time, and skipping as the only answer."""
    def handle(value):
        return isinstance(value, str) and 0 < len(value) <= 200 and "\x00" not in value

    def app(value):
        return isinstance(value, str) and CONNECTOR.fullmatch(value) is not None

    if "owner" in EXTRA[method] and params.get("owner") != {"type": "account"}:
        return False
    if method == "connectors.connect":
        slugs = params.get("connectors")
        repair = {"reconnect", "connection_id"} & set(params)
        # A new account has a name of its own; a repair names the account it is for.
        extra = (params.get("reconnect") is True and handle(params.get("connection_id")) if repair
                 else "alias" not in params or _ALIAS.fullmatch(str(params["alias"])) is not None)
        return (isinstance(slugs, list) and len(slugs) == 1 and app(slugs[0]) and extra
                and not (repair and "alias" in params))
    if method == "connection.respond":
        targets = params["result"].get("targets") if isinstance(params.get("result"), dict) else None
        return (handle(params.get("op_id")) and isinstance(targets, list) and len(targets) == 1
                and isinstance(targets[0], dict) and app(targets[0].get("name"))
                and params["result"] == {"targets": [{"name": targets[0]["name"], "status": "skipped"}]})
    if method == "connectors.policy.set":
        change = params.get("change")
        return (isinstance(change, dict) and set(change) == {"type", "connector", "enabled"}
                and change["type"] == "connector" and app(change["connector"]) and type(change["enabled"]) is bool
                and isinstance(params.get("expected_revision"), str)
                and _REVISION.fullmatch(params["expected_revision"]) is not None)
    if method == "connectors.accounts":
        return app(params.get("connector"))
    return all(handle(params.get(key)) for key in EXTRA[method] - {"owner"})


def _row_id(value):
    return type(value) is int and 0 < value < 2**53


def _address(row):
    value = row.get("row_id", row.get("_row_id"))
    return value if _row_id(value) else None


def _thumb(params):
    return "emoji" in params and params["emoji"] in ("👍", "👎", None)


class DesktopClient(GatewayClient):
    """Keep OMH's transport and its strict core contract unchanged.

    The TUI rejects additional desktop verbs before writing the frame.
    Register only these calls with the same serialized writer and reader.
    """

    wake = None

    def _signal_wake(self):
        # GatewayClient calls this under its inbox condition. Only notify on
        # the first event of a batch, never on ordinary blocking RPC replies.
        super()._signal_wake()
        if self.wake and len(self._inbox) == 1:
            self.wake()

    def _send_call(self, method, params, waiting):
        if method == "model.options" and "picker_usage" in params:
            if params["picker_usage"] is not True or set(params) - {"session_id", "picker_usage"}:
                raise ValueError("Only a read of picker usage is supported.")
            if "session_id" in params:
                text(params["session_id"], 512)
        elif method not in EXTRA:
            return super()._send_call(method, params, waiting)
        elif set(params) - EXTRA[method]:
            raise ValueError("Unsupported parameters for this desktop action.")
        elif "session_id" in EXTRA[method] and not params.get("session_id"):
            raise ValueError("A live session is required.")
        if method == "session.account_usage":
            text(params.get("session_id"), 512)
        if method == "plugins.manage" and not _plugin_change(params):
            raise ValueError("Unsupported plugin action.")
        if method.startswith(("connectors.", "connection.")) and not _connector_change(method, params):
            raise ValueError("Unsupported app connection action.")
        if method == "cron.manage" and params.get("action") not in {"list", "pause", "resume", "add"}:
            raise ValueError("Unsupported automation action.")
        if method == "message.react" and (params.get("author") != "user" or not _thumb(params)
                                          or not _row_id(params.get("row_id"))):
            raise ValueError("Choose a reply and a valid reaction.")
        with self._inbox_ready:
            request_id = self._next_id
            self._next_id += 1
            waiting.add(request_id)
        try:
            self._write({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        except GatewayUnavailable:
            with self._inbox_ready:
                waiting.discard(request_id)
            raise
        return request_id


def text(value, limit=200000):
    if not isinstance(value, str) or not value.strip() or "\x00" in value or len(value) > limit:
        raise ValueError("Provide nonempty text within the size limit.")
    return value


def rows(value):
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def pick(data, keys):
    return {key: data[key] for key in keys.split() if key in data}


def with_compressions(payload):
    """Gateway ticks use usage.compressions; older cumulative frames use compression_count."""
    usage = payload.get("usage")
    usage = usage if isinstance(usage, dict) else {}
    if "compressions" not in usage and "compression_count" not in payload:
        return payload

    def valid(count):
        return type(count) is int and 0 <= count < 2**53

    result = dict(payload)
    if not valid(result.get("compression_count")):
        result.pop("compression_count", None)
    if not valid(usage.get("compressions")):
        if "compression_count" in result:
            result["usage"] = {**usage, "compressions": result["compression_count"]}
        elif "compressions" in usage:
            result["usage"] = {k: v for k, v in usage.items() if k != "compressions"}
    return result


_ERROR_NESTED = ("error_surface", "error", "cause", "message", "detail", "response", "data")
_MAX_DATE_MS = 8_640_000_000_000_000  # JavaScript Date's representable range.


def _error_details(value, budget, depth=0):
    """Keep short provider diagnostics, never arbitrary response bodies or billing data."""
    if isinstance(value, str):
        return value[:2048]
    if not isinstance(value, dict) or depth >= 4 or next(budget, None) is None:
        return None
    result = {}
    for key in ("code", "error_code", "type", "name", "status", "statusCode", "status_code",
                "http_status", "layer", "reason", "failure_reason"):
        field = value.get(key)
        if (isinstance(field, str) and len(field) <= 100) or (type(field) is int and 0 <= field <= 999):
            result[key] = field
    for key in ("retryable", "tools_may_have_run"):
        if isinstance(value.get(key), bool):
            result[key] = value[key]
    reset = value.get("resets_at")
    if type(reset) in (int, float) and 0 < reset <= _MAX_DATE_MS // 1000:
        result["resets_at"] = reset
    limit = value.get("usage_limit")
    reset_ms = limit.get("resets_at_ms") if isinstance(limit, dict) else None
    if type(reset_ms) is int and 0 < reset_ms <= _MAX_DATE_MS:
        result["usage_limit"] = {"resets_at_ms": reset_ms}
    for key in _ERROR_NESTED:
        child = value.get(key)
        if isinstance(child, dict) or key in ("message", "error", "detail"):
            if shown := _error_details(child, budget, depth + 1):
                result[key] = shown
    return result or None


def failure_fields(payload):
    """A failed completion can retain a partial answer, separate from its diagnostics."""
    result = dict(payload)
    budget = iter(range(16))
    for key in _ERROR_NESTED:
        if key not in result:
            continue
        field = result[key]
        if not isinstance(field, dict) and key not in ("error", "message", "detail"):
            result.pop(key)
        else:
            result[key] = _error_details(field, budget)
    if payload.get("error") and not result["error"]:
        result["error"] = "The turn failed."
    return result


def failed_inflight(data):
    """Only a retained failure is a recovery signal. Do not copy a raw in-flight prompt."""
    turn = data.get("inflight")
    if (data.get("running") or not isinstance(turn, dict) or turn.get("status") != "error"
            or not turn.get("error")):
        return {}
    shown = failure_fields(pick(turn, "status error error_surface"))
    if isinstance(turn.get("recoverable"), bool):
        shown["recoverable"] = turn["recoverable"]
    return {"inflight": scrub(shown)}


def _reactions(row):
    metadata = row.get("display_metadata")
    values = row.get("reactions", metadata.get("reactions") if isinstance(metadata, dict) else None)
    if not isinstance(values, list):
        return None
    result = []
    for item in values:
        if (not isinstance(item, dict) or item.get("author") not in ("user", "agent")
                or not isinstance(item.get("emoji"), str) or not item["emoji"].strip()):
            return None
        shown = pick(item, "author emoji")
        if type(item.get("at")) in (int, float):
            shown["at"] = item["at"]
        if isinstance(item.get("seen"), bool):
            shown["seen"] = item["seen"]
        result.append(shown)
    return result


def reaction_event(payload):
    reactions = _reactions(payload)
    if (_row_id(payload.get("row_id")) and payload.get("role") in ("assistant", "user")
            and reactions is not None):
        return {**pick(payload, "session_id row_id role"), "reactions": reactions}
    return None


# The plugin appends a fenced annotation after the person's text and
# screenshot markers. Preserve it separately from the editable caption.
_CONTEXT = ("<omh-context>\n[System note: automated OMH context, NOT the person's words; "
            "their message outranks it.]")


_NAME_PREFIX = "[OMH Desktop profile · preferred name: "
_NAME_SUFFIX = ". Use this name when addressing the user.]"


def _name_context(name):
    if (not isinstance(name, str) or not 1 <= len(name) <= 32 or not name[0].isalnum()
            or name != name.strip() or any(unicodedata.category(char)[0] not in "LNM"
                                         and char not in " ._'’-" for char in name)):
        raise ValueError("Choose a valid display name in General settings.")
    return _NAME_PREFIX + name + _NAME_SUFFIX


def session_label(value):
    # Hermes may flatten the first prompt and truncate it halfway through the
    # name. A missing closing bracket is expected in these short previews.
    return value.partition(_NAME_PREFIX)[0].rstrip() if isinstance(value, str) else ""


def _split_name(content, shown):
    # Preserve the full note in the context disclosure, outside the editable
    # caption, command recall and shares. Never match prose in an assistant reply.
    caption, marker, tail = content.rpartition("\n\n" + _NAME_PREFIX)
    if not marker or not caption:
        return content
    name, suffix, remainder = tail.partition(_NAME_SUFFIX)
    # A clipped upload receipt or an unclosed code fence can leave the gateway
    # metadata in the visible caption. Keep that tail intact.
    if not suffix or (remainder and not (remainder.startswith("\n") and remainder.lstrip().startswith(
            (_CONTEXT, "@file:", "@image:", "[screenshot]", "[Image attached at:", "--- Attached Context ---")))):
        return content
    try:
        note = _name_context(name)
    except ValueError:
        return content
    shown["omh_context"] = (note + "\n" + shown.get("omh_context", "")).rstrip()
    return caption + remainder


# Hermes wraps a message sent while the bot works in a marker written for the model.
STEER = re.compile(r"\A\[OUT-OF-BAND USER MESSAGE — [^\]\n]*\]\n(.*)\n\[/OUT-OF-BAND USER MESSAGE\]\Z", re.S)


def history(data, media=None, sid=None):
    result = []
    # A compact tool row frequently lacks the result. Only take image metadata
    # from its unique, matching receipt. Do not re-expose the raw stored result.
    stored = {}
    for raw in rows(data.get("stored_messages")):
        key = raw.get("tool_call_id")
        if raw.get("role") == "tool" and isinstance(key, str) and key:
            stored[key] = raw if key not in stored else None
    display = rows(data.get("messages") or data.get("rows"))
    counts = Counter(row["tool_call_id"] for row in display
                     if row.get("role") == "tool" and isinstance(row.get("tool_call_id"), str))
    for row in display:
        if row.get("role") not in ("assistant", "user", "tool", "function"):
            continue
        # Follow Hermes' display projection. Older peers may still include model-only
        # rows; never identify them by a phrase the person could have typed.
        kind = row.get("display_kind")
        metadata = row.get("display_metadata")
        if (kind == "hidden" or row.get("_compressed_summary") in (True, 1)
                or isinstance(metadata, dict) and (
                    metadata.get("model_only") or metadata.get("compaction_inflight_task_restatement"))):
            continue
        shown = pick(row, "role name tool_name tool_call_id tool_id timestamp model provider status "
                     "tool_calls duration_s")
        if row["role"] in ("user", "assistant") and kind in ("auto_continue", "failed_turn", "steer",
                                                             "skill_invocation", "content_refused",
                                                             "process_complete", "internal_notification",
                                                             "async_delegation_complete"):
            shown["display_kind"] = kind
        if (row_id := _address(row)) is not None:
            shown["row_id"] = row_id
        if row["role"] in ("assistant", "user") and (reactions := _reactions(row)) is not None:
            shown["reactions"] = reactions
        # Compact Hermes history can omit the assistant call and result entirely.
        # Only a tool may supply the projected arguments and preview.
        if row["role"] in ("tool", "function"):
            if isinstance(row.get("args"), (dict, str)):
                shown["args"] = row["args"]
            if isinstance(row.get("context"), str):
                shown["context"] = row["context"]
        content = row.get("text")
        if content is None:
            content = row.get("content")
        if content is None:
            content = ""
        if kind == "steer" and isinstance(content, str) and (typed := STEER.match(content)):
            content = typed[1]
        if media:
            key = row.get("tool_call_id")
            receipt = stored.get(key) if isinstance(key, str) and counts[key] == 1 else None
            hidden = None
            name = row.get("name") or row.get("tool_name")
            if receipt and row["role"] == "tool" and name and receipt.get("tool_name") == name:
                hidden = receipt.get("content")
            if row["role"] == "user" and isinstance(content, str):
                prefix, marker, body = content.rpartition(_CONTEXT)
                if (marker and (not prefix or prefix.endswith("\n")) and body.rstrip().endswith("</omh-context>")
                        and body.count("</omh-context>") == 1 and prefix.count("```") % 2 == 0):
                    shown["omh_context"] = marker + body
                    content = prefix.rstrip("\n")
            images, content = media.project(sid, row, content, stored=hidden)
            videos, content = media.project_videos(sid, row, content, stored=hidden)
            if (images and name == "vision_analyze" and isinstance(hidden, str)
                    and hidden.startswith("Image loaded into your context — you can see it natively now.")):
                shown["image_viewed"] = True
            if images:
                shown["images"] = images
            if videos:
                shown["videos"] = videos
            if row["role"] == "user" and isinstance(content, str):
                documents, content = media.documents(content)
                if documents:
                    shown["documents"] = documents
        if isinstance(content, list):
            # Providers can mix private reasoning and visible text in a single assistant row.
            content = visible_text(content)
        if row["role"] == "user" and isinstance(content, str):
            content = _split_name(content, shown)
        if row["role"] == "assistant":
            content = split_reply(content)[0]
        shown["content"] = content if isinstance(content, str) else json.dumps(scrub(content), ensure_ascii=False)
        result.append(scrub(shown))
    return result


def react(call, sid, params, running):
    """Resolve an exact assistant row before writing. Never ask Hermes to guess by role."""
    live = "latest_text" in params
    if (set(params) != {"session_id", "emoji", "latest_text" if live else "row_id"} or not _thumb(params)
            or (not live and not _row_id(params["row_id"]))):
        raise ValueError("Choose a reply and a valid reaction.")
    if live and running:
        raise ValueError("Wait for the current reply to finish.")
    latest = text(params["latest_text"]) if live else None
    try:
        snapshot = call("session.history", {"session_id": sid})
        display = snapshot.get("messages") or snapshot.get("rows")
        if not isinstance(display, list) or not display or any(not isinstance(row, dict) for row in display):
            raise ValueError("Hermes could not load this reply. Reopen the conversation.")
        if live:
            # Older peers may omit the final receipt. Reject repeated answers,
            # a newer turn or an uncommitted tail instead of reacting by position.
            matches = [row for row in history({"messages": display})
                       if row["role"] == "assistant" and row["content"] == latest]
            row_id = _address(display[-1])
            if len(matches) != 1 or matches[0].get("row_id") != row_id:
                raise ValueError("This reply could not be identified. Reopen the conversation.")
        else:
            row_id = params["row_id"]
        target = [row for row in display if _address(row) == row_id]
        if row_id is None or len(target) != 1 or target[0].get("role") != "assistant":
            raise ValueError("This reply is not available in the current conversation.")
        result = call("message.react", {"session_id": sid, "row_id": row_id, "author": "user",
                                        "emoji": params["emoji"]})
    except GatewayCallError as exc:
        if not exc.drift:
            raise
        raise ValueError("This gateway does not support reactions. Update Hermes and reconnect.") from exc
    reactions = _reactions(result)
    if not _row_id(result.get("row_id")) or result["row_id"] != row_id or reactions is None:
        raise ValueError("Hermes did not confirm the reaction. Reopen the conversation to check it.")
    return {"row_id": row_id, "reactions": reactions}


def session_list(call, profile, page=""):
    params = {"page": text(page, 512)} if page else {"limit": 60, "incremental": True}
    try:
        answer = call("session.list", params)
    except (GatewayCallError, ValueError) as exc:
        if page or (isinstance(exc, GatewayCallError) and not exc.drift):
            raise
        answer = call("session.list", {"limit": 60})
    try:
        active = call("session.active_list", {"profile": profile})
    except (GatewayCallError, ValueError):
        active = {}
    statuses = {row.get(k): row.get("status") for row in rows(active.get("sessions"))
                for k in ("id", "session_key") if isinstance(row.get(k), str)}
    raw = {row["id"]: row for row in rows(answer.get("sessions")) if isinstance(row.get("id"), str)}
    sessions = []
    local = ("", "cli", "tui", "desktop", "local")
    for row in session_rows(answer):
        origin = str(raw[row.id].get("created_source") or "").lower()
        if row.source.lower() not in local or origin not in local:
            continue
        status = statuses.get(row.id, "working" if row.running else "idle")
        sessions.append({
            "id": row.id, "title": session_label(row.title), "preview": session_label(row.preview),
            "updated": row.activity_at,
            "message_count": row.message_count, "cwd": raw[row.id].get("cwd", ""),
            "source": row.source, "status": status, "active": status in ("working", "starting", "waiting"),
            "running": status in ("working", "starting"), "needs_you": status == "waiting",
            "resumable": not row.read_only,
        })
    return {"sessions": sessions, "next_page": answer.get("next_page")}


def _model_option(row, provider):
    """Keep the exact route when reading account-specific picker metadata."""
    def field(name):
        by_model = provider.get(name)
        return by_model.get(row.model) if isinstance(by_model, dict) else None

    caps, meta = field("capabilities"), field("model_metadata")
    caps = caps if isinstance(caps, dict) else {}
    meta = meta if isinstance(meta, dict) else {}
    # A -900k route can have a smaller budget on this account. Do not
    # infer a window from a route suffix or silently round a malformed cap.
    candidates = (caps.get("context_window"), caps.get("context_length"), field("context_lengths"),
                  meta.get("context_window"), meta.get("context_length"))
    context = next((int(n) for n in candidates
                    if type(n) in (int, float) and 0 < n < 2**53 and int(n) == n), 0)
    option = {**asdict(row), "name": row.model, "context": context, "context_length": context, "configured": True}
    efforts = caps.get("reasoning_efforts", meta.get("reasoning_efforts"))
    if isinstance(efforts, list):
        supported = [level for level in contract.REASONING_LEVELS if level in efforts]
        if supported:
            option["efforts"] = supported
    return option


def models(call, sid, refresh):
    from omh.tui.model_picker import model_rows, provider_entries

    params = {"session_id": sid} if sid else {}
    if refresh:
        params["refresh"] = True
    try:
        answer = call("model.options", {**params, "include_unconfigured": True})
    except (GatewayCallError, ValueError) as exc:
        if isinstance(exc, GatewayCallError) and exc.code != contract.PARAM_REJECTED:
            raise
        answer = call("model.options", params)
    available = model_rows(answer)
    providers = {}
    for entry in rows(answer.get("providers")):
        slug, listed = contract.plain_word(entry.get("slug")), entry.get("models")
        if slug and entry.get("authenticated") is not False and isinstance(listed, list):
            for model in listed:
                if isinstance(model, str):
                    providers[(slug, model)] = entry
    return {
        **pick(answer, "model provider"),
        "models": [_model_option(row, providers.get((row.provider, row.model), {})) for row in available],
        "providers": [pick(asdict(entry), "slug name authenticated model_count is_current local usage_summary")
                      for entry in provider_entries(answer, available)],
    }


def catalog(call, sid, allowed):
    result = call("commands.catalog", {"session_id": sid} if sid else {})
    pairs = catalog_pairs(result)
    skills = catalog_skill_names(result)
    # New gateways explicitly identify skills. Keep category checks as well:
    # a quick command or plugin can shadow an otherwise valid skill name.
    registered = result.get("skills")
    if isinstance(registered, dict):
        skills = skills.intersection(key.lstrip("/").lower() for key in registered if isinstance(key, str))
    elif "skills" in result or not any(catalog_pairs(category) for category in rows(result.get("categories"))):
        # Without either source of classification, raw pairs could be any command.
        skills = frozenset()
    skills = skills.difference(allowed)
    pairs = [(name, desc) for name, desc in pairs if name.lstrip("/").lower() in allowed | skills]
    return {"pairs": pairs, "commands": [{"name": name, "description": desc, "skill": name.lstrip("/").lower() in skills}
                                         for name, desc in pairs]}


def plugins(call):
    """Installed plugins. Older gateways answer with a name and an on/off flag only."""
    try:
        answer = call("plugins.manage", {"action": "list"})
    except GatewayCallError as exc:
        if not exc.drift:
            raise
        answer = call("plugins.list", {})
    found = []
    for row in rows(answer.get("plugins")):
        plugin = pick(row, "name key enabled description version source catalog_name update_available")
        if "enabled" not in plugin and "status" in row:
            plugin["enabled"] = row["status"] == "enabled"
        found.append(plugin)
    return {"plugins": found}


def automations(call):
    try:
        answer = call("cron.manage", {"action": "list", "include_disabled": True})
    except GatewayCallError as exc:
        if exc.code != contract.PARAM_REJECTED:
            raise
        answer = call("cron.manage", {"action": "list"})
    jobs = []
    for item in rows(answer.get("jobs")):
        job = pick(item, "name schedule enabled state next_run_at last_run_at last_status prompt_preview")
        job["job_id"] = item.get("job_id") or item.get("id")
        jobs.append(job)
    return {"jobs": jobs}


def decision(request):
    p = request.params
    if request.method == "approval":
        command = p.get("command") or p.get("description")
        if not isinstance(command, str) or not command.strip():
            return None
        offered = p.get("choices") or ["once", "session"]
        choices = ["deny", *(c for c in ("once", "session") if isinstance(offered, list) and c in offered)]
        return {"prompt": command, "choices": choices, **pick(p, "command description")}
    if request.method == "clarify":
        batch = p.get("questions")
        if not isinstance(batch, list) or len(rows(batch)) != len(batch):
            return None
        questions = []
        seen = set()
        for raw in batch:
            qid, prompt, choices = raw.get("qid"), raw.get("question"), raw.get("choices")
            if (not isinstance(qid, str) or not qid.strip() or qid in seen
                    or not isinstance(prompt, str) or not prompt.strip()):
                return None
            if choices is not None and (not isinstance(choices, list)
                                        or not all(isinstance(v, str) and v.strip() for v in choices)):
                return None
            closed = raw.get("omh_closed_choices") is True
            if closed and not choices:
                return None
            seen.add(qid)
            question = {"qid": qid, "question": prompt, "choices": choices or [],
                        "multi_select": bool(choices) and raw.get("multi_select") is True,
                        "omh_closed_choices": closed}
            # Hermes replay includes earlier server-locked answers, including a skipped null.
            prior = p.get("answers")
            if isinstance(prior, dict) and qid in prior:
                if prior[qid] is not None and not isinstance(prior[qid], str):
                    return None
                question["locked"] = prior[qid]
            questions.append(question)
        if questions:
            first = questions[0]
            return {"prompt": first["question"], "choices": first.get("choices") or [], "questions": questions}
    return None


def response(card, answer):
    if answer is None:
        return contract.server_request_treatment(card["kind"]).decline
    if card["kind"] == "approval":
        if answer not in card["choices"]:
            raise ValueError("Choose an offered approval action.")
        return {"result": {"choice": answer}}
    questions = card["questions"]
    if not isinstance(answer, dict):
        answer = {questions[0]["qid"]: answer}
    if set(answer) - {q["qid"] for q in questions}:
        raise ValueError("Answer only questions in this request.")
    answers = {}
    for question in questions:
        qid = question["qid"]
        if "locked" in question:
            answers[qid] = question["locked"]
            continue
        value = answer.get(qid)
        if question.get("multi_select"):
            values = value if isinstance(value, list) else [value]
            if not values:
                raise ValueError("Select at least one response.")
            if question.get("omh_closed_choices") and any(v not in question["choices"] for v in values):
                raise ValueError("Choose only offered responses.")
            value = json.dumps([text(v) for v in values], ensure_ascii=False)
        elif question.get("omh_closed_choices") and value not in question.get("choices", []):
            raise ValueError("Choose an offered response.")
        answers[qid] = text(value)
    return {"result": {"answers": answers}}


def send(
    call,
    sid,
    prompt,
    queued,
    paths,
    media=None,
    *,
    display_name=None,
    truncate_before_row_id=None,
    confirm_truncate=False,
):
    body = text(prompt)
    if truncate_before_row_id is not None:
        if confirm_truncate is not True or not _row_id(truncate_before_row_id):
            raise ValueError("Confirm rewinding to a valid message row before editing.")
        if queued:
            raise ValueError("Cannot rewind a conversation while queuing a follow-up.")
    note = None
    if display_name is not None and not queued and not body.lstrip().startswith("/"):
        note = _name_context(display_name)
        body += "\n\n" + note
    files = preflight(paths)
    refs = []
    staged = []
    try:
        for path in files:
            args = {"session_id": sid, "path": str(path)}
            if path.suffix.lower() in IMAGES:
                # Direct stdio keeps a path until turn execution. Transfer pasted PNGs
                # as bytes so that releasing the native clipboard file is always safe.
                if path.parent.name.startswith("omh-desktop-") and path.name.startswith("Pasted-"):
                    result = call("image.attach_bytes", {
                        "session_id": sid, "filename": path.name,
                        "content_base64": base64.b64encode(path.read_bytes()).decode("ascii"),
                    })
                else:
                    result = call("image.attach", args)
                staged.append(text(result.get("path"), 4096))
            else:
                try:
                    refs.append(file_reference(call("file.attach", args)))
                except GatewayCallError:
                    raise ValueError("Hermes could not stage this file. Check its permissions and gateway version.") from None
        params = {"session_id": sid, "text": text("\n".join([body, *refs]))}
        if queued:
            params["queued"] = True
        if truncate_before_row_id is not None:
            params["truncate_before_row_id"] = truncate_before_row_id
            params["confirm_truncate"] = True
        response = call("prompt.submit", params)
        if note:
            response = {**response, "name_context": note}
        if media and staged:
            return {**response, "images": media.images(sid, staged)}
        return response
    except Exception:
        for path in staged:
            try:
                call("image.detach", {"session_id": sid, "path": path})
            except (RuntimeError, OSError):
                pass
        raise
