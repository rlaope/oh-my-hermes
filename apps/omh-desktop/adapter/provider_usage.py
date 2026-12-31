"""Project Hermes's profile-scoped usage RPCs onto a small, non-identifying desktop view.

Only the existing connection talks to Hermes. Neither login files nor raw /usage
text are a source of data here. The gateway owns credential selection and refresh.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import hashlib
import math
import re
import time

from omh.tui.gateway import GatewayCallError, GatewayTimeout, GatewayUnavailable

_MAX_PROVIDERS = 128
_MAX_ACCOUNTS = 128
_MAX_WINDOWS = 24
_GAUGES = {"day": "Today", "week": "Weekly", "month": "Monthly", "top_tier": "Large models (monthly)"}
# Native UI labels can instead be a provider-generated login, endpoint or arbitrary plugin text.
# Accept common display aliases. All other rows have a deterministic 1-based index.
_ALIAS = re.compile(r"(?:work|personal|home|team|primary|secondary|main|backup|business|default|office|"
                    r"company|shared|account|pro|plus|max|dev|test|production)(?:[ _-]?\d{1,2})?", re.I | re.ASCII)
_PLAN = re.compile(r"(?:(?:nous|hermes|claude|chatgpt|codex|portal) )?"
                   r"(?:free|basic|starter|standard|plus|pro|super|ultra|max|team|business|enterprise|"
                   r"premium|individual|go|edu|limited|scale)(?:[ -]?\d{1,3}x?)?\+?", re.I | re.ASCII)
_PERIOD = re.compile(r"(?:current )?(?:session|weekly|daily|monthly|hourly|today|day|week|month|"
                     r"opus week|sonnet week|api key quota|[0-9]{1,3}\s?(?:m|h|d|w|hours?|days?|weeks?))", re.I | re.ASCII)
# Antigravity OAuth plugins send either short group + period pairs or the CLI's
# full bucket names. Rebuild labels from known values, never arbitrary plugin text.
_AGY_BUCKET = re.compile(
    r"(gemini|claude/gpt|claude and gpt)(?: models)?(?: [-·] | )"
    r"(7d|weekly|5h|(?:5|five)[ -]hours?)(?: limit remaining)?", re.I | re.ASCII,
)


def _window_name(label, provider, index):
    if label in _GAUGES.values() or _PERIOD.fullmatch(label):
        return label
    if provider == "antigravity-oauth" and (bucket := _AGY_BUCKET.fullmatch(label)):
        group = "Gemini" if bucket[1].lower() == "gemini" else "Claude/GPT"
        period = "Weekly" if bucket[2].lower() in ("7d", "weekly") else "5 hours"
        return f"{group} · {period}"
    return f"Window {index}"


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _items(value):
    return value if isinstance(value, list) else []


def _text(value):
    return value.strip() if isinstance(value, str) and len(value) <= 128 else ""


def _slug(value):
    slug = _text(value).lower()
    if re.fullmatch(r"(?:custom:)?[a-z0-9][a-z0-9._-]{0,47}", slug) and not re.search(
            r"(?:^|:)(?:sk-|ghp_|xox[baprs]-|eyj)|[a-z0-9]{28,}", slug):
        return slug
    return ""


def _alias(value):
    value = _text(value)
    if _ALIAS.fullmatch(value):
        return value
    if re.fullmatch(r"[a-zA-Z0-9][\w.+-]*@[\w.-]+\.[a-zA-Z]{2,}", value):
        return value[0] + "•••@•••"
    return ""


def _number(value):
    if type(value) in (int, float) and abs(value) < 2**53 and math.isfinite(value):
        return value
    return None


def _time(value):
    numeric = _number(value)
    if numeric is not None and numeric > 0:
        seconds = numeric / 1000 if numeric >= 1_000_000_000_000 else numeric
        if 0 < seconds < 4_102_444_800:
            return int(seconds)
        return None
    try:
        stamp = datetime.fromisoformat(_text(value))
        return int((stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)).timestamp())
    except (ValueError, OverflowError, OSError):
        return None


def _windows(source, gauges, now, result, provider):
    windows = []
    seen = set()
    rows = _items(source)
    if len(rows) > _MAX_WINDOWS:
        result["truncated"] = True
    for raw in rows[:_MAX_WINDOWS]:
        row = _mapping(raw)
        title = _text(row.get("label"))
        scope = _text(row.get("scope"))
        if gauges:
            left = _number(row.get("left_fraction"))
            if left is None or not 0 <= left <= 1:
                continue
            used = round((1 - left) * 100, 6)
            reset_ms = _number(row.get("resets_at_ms"))
            reset = int(reset_ms / 1000) if reset_ms is not None else None
            label = _GAUGES.get(title, _text(row.get("title")))
            scope = "top_tier" if scope == "top_tier" or title == "top_tier" else "account"
        else:
            used = _number(row.get("used_percent"))
            if used is None or used < 0:
                continue
            reset = _time(row.get("resets_at"))
            label = title
            scope = "account" if scope in ("", "account") else "model"
        if reset is not None and reset <= now:
            continue
        key = title, scope, used, reset
        if key in seen:
            continue
        seen.add(key)
        label = _window_name(label, provider, len(windows) + 1)
        windows.append({"label": label, "used_percent": used, "resets_at": reset, "scope": scope})
    return windows


def _credits(bars):
    # usage.bars has exactly the gateway's $X,XXX.YY displays. session.account_usage
    # has structured USD numbers. Missing balances must never render as $0.
    credits = {}
    for field in ("subscription_remaining", "topup_remaining", "total_spendable"):
        amount = _number(bars.get(field + "_usd"))
        display = _text(bars.get(field + "_display"))
        if amount is None and re.fullmatch(r"\$-?\d{1,3}(?:,\d{3})*\.\d{2}", display):
            amount = _number(float(display[1:].replace(",", "")))
        if amount is not None:
            credits[field + "_usd"] = amount
    return credits


def _plan_window(bars, now):
    # The top-up bar has no denominator. Only a real monthly plan can have a usage percent.
    bar = _mapping(bars.get("plan_bar"))
    if bar.get("kind") != "plan":
        return []
    reset = _time(bars.get("renews_at"))
    if reset is not None and reset <= now:
        return []
    used = _number(bar.get("pct_used"))
    if used is None:
        total, spent = _number(bar.get("total_usd")), _number(bar.get("spent_usd"))
        if not total or total <= 0 or spent is None or spent < 0:
            return []
        used = round(min(1, spent / total) * 100, 6)
    if not 0 <= used <= 100:
        return []
    return [{"label": "Monthly", "used_percent": used, "resets_at": reset, "scope": "account"}]


def _account(provider, usage, index, pooled, active, bars, now, result):
    slug = provider["slug"]
    plan = _mapping(provider.get("plan_usage")) if not pooled else {}
    limit = _mapping(provider.get("limit")) if not pooled else {}
    raw_state = _text(usage.get("state"))
    state = "unknown"
    as_of = expires_at = None
    gauges = _items(plan.get("gauges"))
    windows = _windows(gauges or usage.get("windows"), bool(gauges), now, result, slug)
    limited = raw_state == "limited" or limit.get("scope") == "account"
    reset = _time(usage.get("resets_at") if pooled else limit.get("resets_at"))
    if reset is not None and reset <= now:
        limited, reset = False, None
    # A provider-level refresh failure describes the reading. Only an
    # unavailable pool entry or failed authentication disables the account.
    if usage.get("unavailable") is True and not gauges:
        windows = []
    if raw_state == "unavailable" or provider.get("authenticated") is False:
        state, windows, reset = "unavailable", [], None
    elif plan.get("paused_reason"):
        state = "paused"
    else:
        # Hermes's PickerUsage.blocks: a full Nous allowance can roll over to paid credits.
        # A separate account cooldown still applies and keeps its own recovery time.
        rolls_over = slug == "nous" and gauges and plan.get("credits_pay") is True
        blocking = [] if rolls_over else [
            w for w in windows if w["scope"] == "account" and w["used_percent"] >= 100]
        if limited or blocking or bars.get("status") == "depleted":
            state = "limited"
            reset = max((t for t in [reset, *(w["resets_at"] for w in blocking)] if t), default=None)
        elif windows or bars:
            state = "ready"
            # A spent grant can still run on top-ups. Hermes alone decides if this account is depleted.
            windows = windows or _plan_window(bars, now)
        elif not pooled:
            known = _mapping(usage.get("last_known"))
            start, end = _time(known.get("as_of")), _time(known.get("expires_at"))
            if start and end and start <= now < end:
                windows = _windows(known.get("windows"), False, now, result, slug)
                if windows:
                    state, as_of, expires_at = "stale", start, end
            if not windows and provider.get("usage_pending") is True:
                state = "pending"
            elif not windows and usage.get("unavailable") is True:
                state = "no_reading"
    name = _text(plan.get("plan")) or _text(bars.get("plan_name"))
    if not _PLAN.fullmatch(name):
        name = None
    kind = "unknown"
    if (name or plan.get("kind") == "usage_window" or bars.get("plan_bar")
            or slug in ("openai-codex", "claude-subscription-directsdk-experimental")
            or (slug == "anthropic" and windows)):
        kind = "subscription"
    elif provider.get("auth_type") == "api_key" or (slug == "openrouter" and windows):
        kind = "api"
    return {
        "provider": slug, "index": index, "label": _alias(usage.get("label")) if pooled else "",
        "active": active, "kind": kind, "state": state, "plan": name, "windows": windows,
        "resets_at": reset, "as_of": as_of, "expires_at": expires_at, "credits": _credits(bars),
        "renews_at": _time(bars.get("renews_at")),
        "credits_pay": plan["credits_pay"] if type(plan.get("credits_pay")) is bool else None,
    }


def _read(call, method, params):
    try:
        return _mapping(call(method, params))
    except (GatewayCallError, GatewayTimeout, GatewayUnavailable, ValueError):
        # Older gateways can lack individual views. Do not forward their raw error.
        return {}


def _nous_bars(call, sid, current):
    if sid and current == "nous":
        response = _read(call, "session.account_usage", {"session_id": sid})
        if response:
            return _mapping(response.get("nous_usage")) if response.get("nous_route") is True else {}
    return _read(call, "usage.bars", {})


def provider_usage(call, sid="", *, refresh=False, slot_key: bytes | None = None):
    """Read the current connection only. Explicit refresh never forces catalog probes."""
    params = {"session_id": sid} if sid else {}
    inventory = _read(call, "model.options", params)
    listed = inventory.get("providers")
    result = {"accounts": [], "truncated": False, "available": isinstance(listed, list)}
    providers = {}
    current = _slug(_mapping(inventory.get("serving_fallback")).get("provider")) or _slug(inventory.get("provider"))
    if len(_items(listed)) > _MAX_PROVIDERS:
        result["truncated"] = True
    for raw in _items(listed)[:_MAX_PROVIDERS]:
        row = _mapping(raw)
        slug = _slug(row.get("slug"))
        if not slug or row.get("auth_type") in ("virtual", "local") or row.get("source") == "virtual":
            continue
        if row.get("authenticated") is False and not (row.get("is_current") or slug == current):
            continue
        # Preserve separate credentials on a pooled row. A second catalog row
        # for the same route must never create an additional single-login total.
        usage = _mapping(row.get("usage"))
        previous = providers.get(slug)
        if previous:
            previous_usage = _mapping(previous.get("usage"))
            if previous_usage.get("accounts"):
                if not usage.get("accounts"):
                    continue
                # Merge first, deduplicate by identity below. Bound growth even for malformed duplicate rows.
                accounts = _items(previous_usage.get("accounts"))[:_MAX_ACCOUNTS + 1]
                accounts += _items(usage.get("accounts"))[:_MAX_ACCOUNTS + 1]
                row = {**row, "usage": {"accounts": accounts}}
            if not usage and not row.get("plan_usage"):
                continue
        providers[slug] = {**row, "slug": slug}
    demand = {slug for slug, row in providers.items() if _mapping(row.get("usage")).get("on_demand") is True}
    if refresh and demand:
        details = _read(call, "model.options", {**params, "picker_usage": True})
        for raw in _items(details.get("providers"))[:_MAX_PROVIDERS]:
            row = _mapping(raw)
            slug = _slug(row.get("slug"))
            usage = _mapping(row.get("usage"))
            if slug in demand and usage.get("on_demand") is True:
                providers[slug]["usage"] = usage

    bars = {}
    nous = providers.get("nous")
    # Portal sign-in is independent of the inference catalog. usage.bars is
    # unavailable locally when signed out and must not invent a Nous account.
    needs_bars = not nous or (nous.get("authenticated") is not False and not nous.get("plan_usage")
                              and not _mapping(nous.get("usage")).get("accounts"))
    if refresh and result["available"] and needs_bars:
        view = _nous_bars(call, sid, current)
        if view.get("available") is True and view.get("ok") is not False:
            bars = view
            providers.setdefault("nous", {"slug": "nous"})
    now = time.time()
    for slug, row in providers.items():
        usage = _mapping(row.get("usage"))
        pool = _items(usage.get("accounts"))
        unique = {}
        if len(pool) > _MAX_ACCOUNTS:
            result["truncated"] = True
        for idx, entry in enumerate(pool[:_MAX_ACCOUNTS]):
            if not isinstance(entry, dict):
                continue
            # IDs can embed provider-specific identity information. Only compare
            # them within this one provider response, never emit or retain them.
            identifier = entry.get("id")
            key = identifier if isinstance(identifier, str) and identifier else idx
            rank = {"limited": 3, "ready": 2, "unknown": 1}
            if key not in unique or rank.get(_text(entry.get("state")), 0) > rank.get(
                    _text(unique[key].get("state")), 0):
                unique[key] = entry
        entries = unique.values() if pool else [usage]
        labels = Counter(_alias(item.get("label")).casefold() for item in entries)
        for index, item in enumerate(entries, 1):
            if len(result["accounts"]) >= _MAX_ACCOUNTS:
                result["truncated"] = True
                return result
            selected = slug == current if current else row.get("is_current") is True
            active = item.get("is_current") is True if pool else selected
            account = _account(row, item, index, bool(pool), active,
                               bars if slug == "nous" and not pool else {}, now, result)
            # Opaque only within this connection. No persistent identity or cross-provider link.
            identity = item.get("id")
            if pool and slot_key and isinstance(identity, str) and identity.strip():
                binding = (slug + "\0" + identity).encode("utf-8", "surrogatepass")
                account["slot"] = hashlib.blake2s(binding, key=slot_key, digest_size=16).hexdigest()
            label = account["label"]
            if label and labels[label.casefold()] > 1:
                account["label"] = f"{label} {index}"
            result["accounts"].append(account)
    return result
