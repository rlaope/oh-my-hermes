from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from omh.plugin_bundle.omh import denial_schema, pr_delivery, pr_delivery_gate

TAG = "[omh_denial/v1] "


def record_of(directive: dict) -> dict:
    return json.loads(directive["message"].rpartition("\n")[2].removeprefix(TAG))


class StampTests(unittest.TestCase):
    def block(self, message: str, mode: str = "attended", gate: str = "tool_rules") -> dict:
        return denial_schema.stamp({"action": "block", "message": message}, gate=gate, session_mode=mode)

    def test_a_block_keeps_its_wire_shape_and_words_and_gains_one_account(self) -> None:
        stamped = self.block("OMH did not create this card: no body. Write one.", gate="kanban_policy")
        self.assertEqual(set(stamped), {"action", "message"})
        self.assertTrue(stamped["message"].startswith("OMH did not create this card: no body. Write one.\n" + TAG))
        self.assertEqual(record_of(stamped), {
            "schema_version": "omh_denial/v1", "gate": "kanban_policy", "applies_to": "attended",
            "session_mode": "attended", "unlock_command": "none", "reason": "OMH did not create this card: no body",
        })

    def test_stamping_twice_is_stamping_once(self) -> None:
        for message in ("BLOCKED: no", json.dumps({"error": "stale route"})):
            with self.subTest(message=message):
                once = self.block(message)
                self.assertEqual(denial_schema.stamp(once, gate="other", session_mode="unattended"), once)

    def test_a_json_message_stays_json(self) -> None:
        stamped = self.block(json.dumps({"error": "stale route. Retry.", "schema_version": "x/v1"}), gate="dispatch_policy")
        body = json.loads(stamped["message"])
        self.assertEqual((body["error"], body["schema_version"]), ("stale route. Retry.", "x/v1"))
        self.assertEqual((body["omh_denial"]["gate"], body["omh_denial"]["reason"]), ("dispatch_policy", "stale route"))

    def test_only_a_block_is_touched(self) -> None:
        for directive in ({"action": "approve", "message": "run it?", "rule_key": "k"},
                          {"action": "modify", "args": {"board": "b"}}, {"context": "note"}):
            with self.subTest(directive=directive):
                self.assertIs(denial_schema.stamp(directive, gate="tool_rules", session_mode="attended"), directive)

    def test_text_that_only_mentions_the_tag_is_still_stamped(self) -> None:
        stamped = self.block(f"Refused to write the line `{TAG}{{}}` into the store.")
        self.assertEqual(record_of(stamped)["gate"], "tool_rules")

    def test_a_grant_change_refusal_is_for_every_session_and_unlocks_nothing(self) -> None:
        refusal = pr_delivery_gate.grant_change_directive(
            tool_name="terminal", tool_input={"command": pr_delivery.TURN_ON_COMMAND})
        for mode in ("attended", "unattended"):
            with self.subTest(mode=mode):
                record = record_of(denial_schema.stamp(refusal, gate="delivery_policy", session_mode=mode))
                self.assertEqual((record["applies_to"], record["unlock_command"]), ("all", "none"))
                self.assertNotIn("pr-delivery on", json.dumps(record))

    def test_the_grant_command_unlocks_only_an_unattended_session(self) -> None:
        with tempfile.TemporaryDirectory() as home:
            message = pr_delivery_gate._refusal(pr_delivery_gate.OPEN_PR, pr_delivery.read_grant(Path(home), Path(home)), "bot/", False)
        unattended = record_of(self.block(message, "unattended", "delivery_policy"))
        self.assertEqual((unattended["applies_to"], unattended["unlock_command"]), ("unattended", pr_delivery.TURN_ON_COMMAND))
        for mode in ("attended", "", "unknown"):
            with self.subTest(mode=mode):
                record = record_of(self.block(message, mode, "delivery_policy"))
                self.assertEqual((record["session_mode"], record["unlock_command"]), ("attended", "none"))
                self.assertNotIn("pr-delivery on", json.dumps(record))


if __name__ == "__main__":
    unittest.main()
