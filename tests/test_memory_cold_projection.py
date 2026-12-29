"""First-render work must leave replay, evidence and lexical scores unchanged."""

from __future__ import annotations

import hashlib
import json
import unittest
from unittest.mock import patch

from memory_recall_fixture import NOW, PROJECT, reviewed
from omh.plugin_bundle.omh import memory_governance as governance
from omh.plugin_bundle.omh import memory_recall_selector as selector
from omh.plugin_bundle.omh import memory_recall_support as support


class ColdProjectionTests(unittest.TestCase):
    def test_memo_checks_a_rank_label_once_and_never_exposes_the_hint(self):
        record, review = reviewed("mem-release", revalidation={})
        options = dict(
            allowed_scopes=[PROJECT], now=NOW, _live_receipt=True,
            review_resolver={review["review_id"]: review},
        )
        expected = selector.select_memory_recall([record], "release", **options)
        for packed in (False, True):
            memo = selector.LiveReplayMemo(packed=packed)
            with self.subTest(packed=packed), patch.object(
                selector, "_redacted_metadata_label", wraps=selector._redacted_metadata_label,
            ) as redact:
                for _ in range(2):
                    actual = selector.select_memory_recall([record], "release", _replay_memo=memo, **options)
                    self.assertEqual(actual, expected)
                    self.assertNotIn("_checked_label", json.dumps(actual.pack))
                self.assertEqual(sum(call.args == ("mem-release",) for call in redact.call_args_list), 1)
                self.assertNotIn("_checked_label", record)

    def test_no_deadline_needs_no_parse_but_a_sibling_deadline_still_applies(self):
        record = {"ttl": {"expires_at": ""}, "staleness": {"review_due_at": "", "stale_after": ""}}
        with patch.object(support, "strict_fromisoformat", wraps=support.strict_fromisoformat) as parse:
            self.assertEqual(support._record_staleness(record, now=NOW)["state"], "fresh")
            parse.assert_not_called()
            record["staleness"]["stale_after"] = "2026-09-11T00:00:00"
            self.assertEqual(support._record_staleness(record, now=NOW)["reason"], "review_due")
            parse.assert_called()

    def test_short_cjk_runs_and_repeated_bigrams_keep_their_exact_frequency(self):
        self.assertEqual(
            support._memory_token_list("CI in CI 한 배포 배포 方式 デプロイ 가가가"),
            ["ci", "ci", "배포", "배포", "方式", "デプロイ", "デプ", "プロ", "ロイ", "가가가", "가가", "가가"],
        )

    def test_digest_observes_nested_edits_and_canonical_scope_rejects_replaced_keys(self):
        payload = {"record_id": "release", "scope": dict(PROJECT), "summary": "배포"}
        for ref in ("repo-a", "repo-b"):
            payload["scope"]["ref"] = ref
            encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
            self.assertEqual(governance.canonical_payload_digest(payload), hashlib.sha256(encoded).hexdigest())
        for scope in ({"kind": "project", "extra": "x"}, {"ref": "x"}, {**PROJECT, "extra": "x"}):
            with self.subTest(scope=scope), self.assertRaises(ValueError):
                governance.canonical_memory_scope(scope)
