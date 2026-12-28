"""Validate untrusted machine responses before handing anything to the WebView."""

import math
import re

from gateway_archive import _PLATFORMS, _platform_ids
from gateway_profiles import _DOCUMENTS


def _rows(data, key, limit):
    values = data[key]
    if not isinstance(values, list) or len(values) > limit:
        raise ValueError()
    return values


def _text(row, keys, limit=512):
    result = {}
    for key in keys.split():
        value = row.get(key, "")
        if not isinstance(value, str) or len(value) > limit or "\0" in value:
            raise ValueError()
        value.encode("utf-8")
        result[key] = value
    return result


def _numbers(row, keys):
    values = {k: row.get(k) for k in keys.split()}
    for value in values.values():
        if value is not None and (type(value) not in (int, float) or abs(value) > 1e30 or not math.isfinite(value)):
            raise ValueError()
    return values


def _handle(value):
    if not isinstance(value, str) or not re.fullmatch("[a-f0-9]{24,32}", value):
        raise ValueError()
    return value


def _bot(row):
    bot = _text(row, "name display host state model provider version")
    if bot["state"] not in {"unknown", "offline", "shared", "online"}:
        raise ValueError()
    return {**bot, **_numbers(row, "pid agents"), "omh": row.get("omh") is True,
            "files": [name for name in _rows(row, "files", 4) if name in _DOCUMENTS],
            "platforms": [_text(p, "name state", 128) for p in _rows(row, "platforms", 256)]}


def _thread(row):
    thread = _text(row, "profile platform kind channel title preview model url link_kind")
    if thread["platform"] not in _PLATFORMS:
        raise ValueError()
    return {**thread, **_platform_ids(thread["platform"], _text(row, "thread_id chat_id")),
            **_numbers(row, "updated count"), "id": _handle(row["id"]), "thread": row.get("thread") is True}


def project(method, data):
    if method == "gateway.snapshot":
        if data.get("unchanged") is True:
            return {"unchanged": True}
        return {"revision": _handle(data["revision"]), "truncated": data.get("truncated") is True,
                "bots": [_bot(row) for row in _rows(data, "bots", 1024)],
                "threads": [_thread(row) for row in _rows(data, "threads", 1500)], **_numbers(data, "issues")}
    if method == "gateway.history":
        return {"before": _handle(data["before"]) if data.get("before") else None,
                "messages": [{**_text(m, "id role author"), **_text(m, "text", 17000), **_numbers(m, "at")}
                             for m in _rows(data, "messages", 80)]}
    if method == "gateway.usage":
        counters = "calls input output cacheRead cacheWrite reasoning actual estimated"
        return {"rows": [{**_text(r, "profile model provider"), **_numbers(r, counters)}
                         for r in _rows(data, "rows", 20000)], **_numbers(data, "issues")}
    if method == "gateway.document":
        return {**_text(data, "text", 262144), "truncated": data.get("truncated") is True}
    raise ValueError()
