"""Native Hermes usage wire shapes. No real account, profile or gateway required."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "adapter"))

import provider_usage as usage
from omh.tui.gateway import GatewayCallError, GatewayTimeout


NOW = 1_800_000_000
FUTURE = "2027-01-15T09:00:00+00:00"
RESET = 1_800_003_600


def window(used, label="Session", **extra):
    return {"label": label, "used_percent": used, "resets_at": FUTURE, **extra}


class Peer:
    def __init__(self, *providers, current="", **responses):
        self.responses = {"model.options": {"providers": list(providers), "provider": current},
                          **responses}
        self.calls = []

    def __call__(self, method, params):
        self.calls.append((method, params.copy()))
        key = "demand" if params.get("picker_usage") else method
        answer = self.responses.get(key, {})
        if isinstance(answer, Exception):
            raise answer
        return answer


@patch.object(usage.time, "time", lambda: NOW)
class TestProviderUsage(unittest.TestCase):
    def test_antigravity_quota_labels_follow_the_bucket_not_the_row_number(self):
        for labels in (
            ("Gemini 7d", "Gemini 5h", "Claude/GPT 7d", "Claude/GPT 5h"),
            ("Gemini Models - Weekly Limit Remaining", "Gemini Models - Five Hour Limit Remaining",
             "Claude and GPT models - Weekly Limit Remaining", "Claude and GPT models - Five Hour Limit Remaining"),
        ):
            with self.subTest(labels=labels):
                windows = [window(0.2, labels[0]), window(0, labels[1]),
                           window(0, labels[2], resets_at=None), window(0, labels[3], resets_at=None)]
                peer = Peer({"slug": "antigravity-oauth", "usage": {"windows": windows[::-1]}})
                account, = usage.provider_usage(peer)["accounts"]
                self.assertEqual([(w["label"], w["used_percent"], w["resets_at"]) for w in account["windows"]], [
                    ("Claude/GPT · 5 hours", 0, None), ("Claude/GPT · Weekly", 0, None),
                    ("Gemini · 5 hours", 0, RESET), ("Gemini · Weekly", 0.2, RESET),
                ])

    def test_antigravity_keeps_cached_and_pooled_labels_private(self):
        known = {"as_of": "2027-01-15T07:59:00Z", "expires_at": FUTURE, "windows": [
            window(0, "Gemini 5h"), window(0, "Claude/GPT 7d (private)"), window(0, "private 5h")]}
        for usage_data in ({"last_known": known}, {"accounts": [{"windows": known["windows"]}]}):
            peer = Peer({"slug": "antigravity-oauth", "usage": usage_data},
                        {"slug": "custom:demo", "usage": usage_data})
            result = usage.provider_usage(peer)
            agy, other = result["accounts"]
            self.assertEqual([w["label"] for w in agy["windows"]], ["Gemini · 5 hours", "Window 2", "Window 3"])
            self.assertEqual(other["windows"][0]["label"], "Window 1")
            self.assertNotIn("private", json.dumps(result))

    def test_pool_deduplicates_and_keeps_account_limits_separate(self):
        accounts = [
            {"id": "private-id", "label": "private-alias", "state": "unknown"},
            {"id": "private-id", "label": "Work", "state": "ready", "windows": [window(0), window(0)]},
            {"id": "second", "label": "a.private@example.invalid", "state": "limited",
             "windows": [window(100), window(0.2, "Weekly")]},
            {"id": "third", "label": "secret value", "state": "unavailable", "windows": [window(42)]},
        ]
        peer = Peer({"slug": "openai-codex", "is_current": True, "usage": {"accounts": accounts,
                     "windows": [window(77)]}}, {"slug": "openai-codex", "usage": {"windows": [window(77)]}})
        result = usage.provider_usage(peer, "bound")
        self.assertEqual(peer.calls, [("model.options", {"session_id": "bound"})])
        a, b, c = result["accounts"]
        self.assertEqual([r["index"] for r in (a, b, c)], [1, 2, 3])
        self.assertEqual([r["state"] for r in (a, b, c)], ["ready", "limited", "unavailable"])
        self.assertEqual([r["label"] for r in (a, b, c)], ["Work", "a•••@•••", ""])
        self.assertFalse(any(r["active"] for r in (a, b, c)))
        self.assertEqual(a["kind"], "subscription")
        self.assertEqual(a["windows"], [{"label": "Session", "used_percent": 0, "resets_at": RESET,
                                         "scope": "account"}])
        self.assertEqual((len(b["windows"]), b["resets_at"], c["windows"]), (2, RESET, []))
        for value in ("private", "secret", "example", "second", "third"):
            self.assertNotIn(value, json.dumps(result))

    def test_unavailable_provider_read_is_not_a_dead_login(self):
        usage_error = {"unavailable": True, "windows": [window(100)]}
        peer = Peer({"slug": "claude-subscription-directsdk-experimental", "is_current": True,
                     "authenticated": True, "usage": usage_error},
                    {"slug": "other", "usage": usage_error, "limit": {"scope": "account", "resets_at": FUTURE}})
        current, limited = usage.provider_usage(peer)["accounts"]
        self.assertEqual((current["state"], current["windows"], current["kind"]),
                         ("no_reading", [], "subscription"))
        self.assertEqual((limited["state"], limited["resets_at"]), ("limited", RESET))

    def test_model_limit_is_distinct_from_a_full_login(self):
        peer = Peer({"slug": "anthropic", "usage": {"windows": [
            window(0, "Current session"), window(100, "Opus week", scope="model")]}},
            {"slug": "openrouter", "usage": {"windows": [window(100, "API key quota")]}},
            {"slug": "custom:demo", "auth_type": "api_key", "limit": {"scope": "models"}},
            {"slug": "other", "limit": {"scope": "account", "resets_at": FUTURE}},
            {"slug": "new-provider", "authenticated": True}, current="anthropic")
        first, second, third, fourth, fifth = usage.provider_usage(peer)["accounts"]
        self.assertTrue(first["active"])
        self.assertEqual((first["state"], first["kind"], first["resets_at"]), ("ready", "subscription", None))
        self.assertEqual(first["windows"][1]["scope"], "model")
        self.assertEqual((second["state"], second["kind"]), ("limited", "api"))
        self.assertEqual((third["state"], third["kind"], third["credits"]), ("unknown", "api", {}))
        self.assertEqual((fourth["state"], fourth["resets_at"]), ("limited", RESET))
        self.assertEqual((fifth["kind"], fifth["windows"]), ("unknown", []))

    def test_pool_slots_survive_reordering_only_on_the_same_provider_and_connection(self):
        entries = [{"id": "private-one", "label": "Work"}, {"id": "private-two", "label": "Home"}]
        peer = Peer({"slug": "openai-codex", "usage": {"accounts": entries}},
                    {"slug": "another", "usage": {"accounts": [{"id": "private-one"}, {}]}},
                    {"slug": "single", "usage": {"id": "private-one"}})
        key = b"a" * 32
        rows = usage.provider_usage(peer, slot_key=key)["accounts"]
        first, second, other, unknown, single = rows
        self.assertRegex(first["slot"], r"^[0-9a-f]{32}$")
        self.assertEqual(len({a["slot"] for a in (first, second, other)}), 3)
        self.assertNotIn("slot", unknown)
        self.assertNotIn("slot", single)
        self.assertNotIn("private-", json.dumps(rows))
        self.assertFalse(any("slot" in a for a in usage.provider_usage(peer)["accounts"]))
        entries.reverse()
        fresh = usage.provider_usage(peer, slot_key=key)["accounts"]
        self.assertEqual([a["slot"] for a in fresh[:2]], [second["slot"], first["slot"]])
        self.assertNotEqual(usage.provider_usage(peer, slot_key=b"b" * 32)["accounts"][0]["slot"], second["slot"])

    def test_catalog_only_custom_provider_and_distinct_masked_pool_labels(self):
        first = {"id": "one", "label": "a1@example.invalid", "state": "unknown"}
        second = {"id": "two", "label": "a2@example.invalid", "state": "unknown"}
        peer = Peer({"slug": "custom:demo", "is_user_defined": True},
                    {"slug": "openrouter", "usage": {"accounts": [first]}},
                    {"slug": "openrouter", "usage": {"accounts": [first, second]}})
        custom, a, b = usage.provider_usage(peer)["accounts"]
        self.assertEqual((custom["provider"], custom["state"], custom["windows"]), ("custom:demo", "unknown", []))
        self.assertEqual((a["label"], b["label"]), ("a•••@••• 1", "a•••@••• 2"))
        self.assertEqual(peer.calls, [("model.options", {})])

    def test_nous_gauges_replace_duplicate_legacy_windows_and_keep_plan_state(self):
        plan = {"kind": "usage_window", "plan": "Super", "credits_pay": False,
                "gauges": [{"label": "day", "left_fraction": 1, "resets_at_ms": RESET * 1000},
                           {"label": "top_tier", "left_fraction": 0, "scope": "top_tier"}]}
        peer = Peer({"slug": "nous", "plan_usage": plan, "usage": {"windows": [window(22)]}})
        row, = usage.provider_usage(peer, refresh=True)["accounts"]
        self.assertEqual((row["state"], row["plan"], row["kind"]), ("ready", "Super", "subscription"))
        self.assertIs(row["credits_pay"], False)
        self.assertEqual([w["used_percent"] for w in row["windows"]], [0, 100])
        self.assertEqual((row["windows"][0]["resets_at"], row["windows"][1]["scope"]), (RESET, "top_tier"))
        self.assertNotIn("usage.bars", [call[0] for call in peer.calls])
        plan["paused_reason"] = "private account detail"
        self.assertEqual(usage.provider_usage(peer)["accounts"][0]["state"], "paused")
        self.assertNotIn("private", json.dumps(usage.provider_usage(peer)))

    def test_cached_reference_expires_and_does_not_exhaust_live_login(self):
        known = {"as_of": "2027-01-15T07:59:00Z", "expires_at": FUTURE,
                 "windows": [window(100), window(10, "Weekly", resets_at="2027-01-15T07:30:00Z")]}
        peer = Peer({"slug": "anthropic", "usage": {"last_known": known}})
        row, = usage.provider_usage(peer)["accounts"]
        self.assertEqual((row["state"], row["as_of"], row["expires_at"]), ("stale", NOW - 60, RESET))
        self.assertEqual(len(row["windows"]), 1)
        known["expires_at"] = "2027-01-15T08:00:00Z"
        row, = usage.provider_usage(peer)["accounts"]
        self.assertEqual((row["state"], row["windows"], row["as_of"]), ("unknown", [], None))

    def test_full_nous_plan_rolls_over_only_with_confirmed_credit_and_never_bypasses_cooldown(self):
        plan = {"kind": "usage_window", "gauges": [
            {"label": "week", "scope": "all", "left_fraction": 0, "resets_at_ms": RESET * 1000}]}
        provider = {"slug": "nous", "plan_usage": plan}
        peer = Peer(provider)
        for pay, state in ((None, "limited"), (False, "limited"), (True, "ready"), ("true", "limited")):
            with self.subTest(credits_pay=pay):
                plan["credits_pay"] = pay
                account, = usage.provider_usage(peer)["accounts"]
                self.assertEqual(account["state"], state)
                self.assertIs(account["credits_pay"], pay if type(pay) is bool else None)
                self.assertEqual(account["resets_at"], None if pay is True else RESET)
                self.assertEqual(account["windows"][0]["used_percent"], 100)
                self.assertEqual(account["windows"][0]["resets_at"], RESET)
        plan["credits_pay"] = True
        provider["limit"] = {"scope": "account", "resets_at": "2027-01-15T08:30:00Z"}
        account, = usage.provider_usage(peer)["accounts"]
        self.assertEqual((account["state"], account["resets_at"]), ("limited", NOW + 1800))

    def test_nous_profile_balance_without_a_current_session_or_a_provider_row(self):
        view = {"ok": True, "available": True, "status": "healthy", "plan_name": "Plus",
                "subscription_remaining_display": "$0.00", "topup_remaining_display": "$1,250.75",
                "total_spendable_display": None, "renews_at": FUTURE,
                "plan_bar": {"kind": "plan", "pct_used": 100}, "topup_bar": {"kind": "topup", "pct_used": 0}}
        peer = Peer(**{"usage.bars": view})
        self.assertEqual(usage.provider_usage(peer)["accounts"], [])
        row, = usage.provider_usage(peer, refresh=True)["accounts"]
        self.assertIn(("usage.bars", {}), peer.calls)
        self.assertEqual(row["credits"], {"subscription_remaining_usd": 0, "topup_remaining_usd": 1250.75})
        self.assertEqual((row["plan"], row["state"], row["renews_at"]), ("Plus", "ready", RESET))
        self.assertEqual([w["used_percent"] for w in row["windows"]], [100])
        view.update(available=False)
        self.assertEqual(usage.provider_usage(peer, refresh=True)["accounts"], [])

    def test_numeric_balances_use_live_nous_route_only_and_avoid_aggregate_on_pool(self):
        data = {"available": True, "status": "healthy", "total_spendable_usd": 15, "plan_name": "Plus",
                "plan_bar": {"kind": "plan", "spent_usd": 5, "total_usd": 20}}
        response = {"lines": ["private"], "nous_route": True, "nous_usage": data}
        row = {"slug": "nous"}
        peer = Peer(row, current="nous", **{"session.account_usage": response})
        account, = usage.provider_usage(peer, "bound", refresh=True)["accounts"]
        self.assertIn(("session.account_usage", {"session_id": "bound"}), peer.calls)
        self.assertNotIn(("usage.bars", {}), peer.calls)
        self.assertEqual(account["credits"], {"total_spendable_usd": 15})
        self.assertEqual(account["windows"][0]["used_percent"], 25)
        self.assertNotIn("private", json.dumps(account))
        response["nous_route"] = False
        self.assertEqual(usage.provider_usage(peer, "bound", refresh=True)["accounts"][0]["credits"], {})
        row["usage"] = {"accounts": [{"id": "one"}, {"id": "two"}]}
        peer.calls.clear()
        accounts = usage.provider_usage(peer, "bound", refresh=True)["accounts"]
        self.assertFalse(any(a["credits"] for a in accounts))
        self.assertFalse(any(method in ("usage.bars", "session.account_usage") for method, _ in peer.calls))

    def test_on_demand_only_on_explicit_request_and_only_for_advertised_rows(self):
        peer = Peer({"slug": "plugin", "usage": {"on_demand": True}}, {"slug": "other", "usage_pending": True},
                    demand={"providers": [
                        {"slug": slug, "usage": {"on_demand": True, "windows": [window(42)]}}
                        for slug in ("plugin", "other", "injected")]})
        initial = usage.provider_usage(peer, "live")
        self.assertEqual([r["state"] for r in initial["accounts"]], ["unknown", "pending"])
        self.assertEqual(peer.calls, [("model.options", {"session_id": "live"})])
        refreshed = usage.provider_usage(peer, "live", refresh=True)
        self.assertIn(("model.options", {"session_id": "live", "picker_usage": True}), peer.calls)
        self.assertEqual([r["state"] for r in refreshed["accounts"]], ["ready", "pending"])
        self.assertFalse(any("refresh" in params for _, params in peer.calls))

    def test_legacy_and_timeout_do_not_echo_gateway_errors(self):
        for err in (GatewayCallError("model.options", -32601, "private"), GatewayTimeout("private", 10)):
            peer = Peer(**{"model.options": err})
            result = usage.provider_usage(peer, refresh=True)
            self.assertEqual(result, {"accounts": [], "available": False, "truncated": False})
            self.assertEqual(peer.calls, [("model.options", {})])
        peer = Peer({"slug": "nous"}, current="nous", **{
            "session.account_usage": GatewayCallError("session.account_usage", -32601, "private"),
            "usage.bars": {"available": True, "total_spendable_display": "$0.00", "status": "depleted"}})
        row, = usage.provider_usage(peer, "live", refresh=True)["accounts"]
        self.assertEqual((row["state"], row["credits"]), ("limited", {"total_spendable_usd": 0}))

    def test_unstructured_data_missing_nonfinite_and_private_fields_are_not_relayed(self):
        peer = Peer({"slug": "custom:demo", "name": "private", "api_url": "private", "usage": {
            "accounts": [{"id": "private", "label": "internal-private", "windows": [
                window(5, "private"), window(float("nan")), window(float("inf")), window(True),
                window(10**1000), window(None), {}, "bad"]}]}},
            {"slug": "unconfigured", "authenticated": False}, {"slug": "sk-private"}, {"slug": "virtual", "source": "virtual"},
            {"slug": "local", "auth_type": "local"}, None,
            **{"usage.bars": {"available": True, "plan_name": "private", "total_spendable_usd": True,
                              "topup_remaining_display": "$5.00 private", "subscription_remaining_display": None}})
        result = usage.provider_usage(peer, refresh=True)
        a, b = result["accounts"]
        self.assertEqual([w["label"] for w in a["windows"]], ["Window 1"])
        self.assertEqual((b["credits"], b["plan"]), ({}, None))
        self.assertNotIn("private", json.dumps(result, allow_nan=False))

    def test_capped_rows_are_explicit(self):
        windows = [window(i) for i in range(usage._MAX_WINDOWS + 5)]
        peer = Peer({"slug": "demo", "usage": {"accounts": [
            {"id": str(i), "state": "ready", "windows": windows} for i in range(usage._MAX_ACCOUNTS + 1)]}})
        result = usage.provider_usage(peer)
        self.assertTrue(result["truncated"])
        self.assertEqual(len(result["accounts"]), usage._MAX_ACCOUNTS)
        self.assertEqual(len(result["accounts"][0]["windows"]), usage._MAX_WINDOWS)
