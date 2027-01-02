"""Measured marginal cost of the complete career feature, not general budget slack.

Baseline: 245d34d7135ba0fba18afbf7f4151d5c4f6a5f37 (integration main).
Legacy body hashes match main's producer-derived digest fixture after restoring
only the research lane cardinality; integration-1/merged-measurements.json
records the combined repeated-byte measurement. The index pin retains its
original 85673e100 measurement; the capability and registry pins are re-derived
for the ru trigger pack's sibling-row triggers. Hashes pin existing
content, not just its size, so removing a safeguard cannot finance this feature.
"""
from __future__ import annotations

import hashlib
import json
import unittest

import _load_local_omh  # noqa: F401
from omh.capabilities.skills import skill_capabilities
from omh.maintenance import release
from omh.plugin_bundle.omh.tools.capability_tool import standalone_skill_capability_items
from omh.skills.context_cost import _skill_context_cost_profile, _split_sections
from omh.skills.packaging import builtin_skill_reference_templates, builtin_skill_templates
from omh.skills.skill_index import full_profile_skill_index_lines


# No optional career duplication was found in the aggregate failures: registry
# growth is the intact retrieval vocabulary + role membership; repeated growth
# is only the mandatory Workflow Lane and Runtime Evidence sections. Do not
# rename headings, truncate triggers, hide the skill or remove these rails.
FEATURE = 'ai-job-search'
INDEX_DELTA_CAP = 86  # One 85-character line and its joining newline.
FULL_ROW_DELTA_CAP = 3072  # One 3070-character JSON row + comma/space.
STANDALONE_ROW_DELTA_CAP = 935  # One 933-character row + comma/space.
REGISTRY_DELTA_CAP = 244  # 227-character trigger row + 17-character role entry.
# 1943 -> 1627: the Runtime Evidence reply-voice paragraph became one line (1446 -> 1130).
# 1627 -> 1903: that line takes back the turn-ending rule (1130 -> 1406).
REPEATED_DELTA_CAP = 1903  # Workflow Lane 497 + Runtime Evidence 1406.


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class AiJobSearchContextBudgetTests(unittest.TestCase):
    def test_index_growth_is_only_the_new_visible_entry(self) -> None:
        lines = full_profile_skill_index_lines()
        added = [line for line in lines if line.startswith('    - omh-ai-job-search: ')]
        self.assertEqual(len(added), 1)
        legacy = [line for line in lines if line not in added]
        # 13157 -> 13241 and the digest re-derived: repro-audit adds its own
        # 84-character entry, which test_skill_context_cost pins.
        # Re-derived 2026-10-27: the sprite-forge skill adds one 84-character
        # index line (+85 with its newline); dropping only that line reproduces
        # the previous pin 08c0a6fc44b47bde948aee6ff427eb2e7312bffb627deeb31b32304747d754df / 13157.
        # Merged with main: 13241 + 85 = 13326 and the digest re-derived; dropping
        # the sprite-forge line reproduces main's cea493d3...aa33 / 13241.
        # Digest re-derived for show-reel's idea-video scope: its index line
        # now opens "Video to make from an idea..." at the same 57-character
        # cut, so the length stays 13326; restoring that one line reproduces
        # 7086c90b...06cd3.
        # Digest re-derived for architecture deepening: tech-debt-audit's index
        # line now opens "Accumulated tech debt or architecture deepening..."
        # at the same cut, so the length stays; restoring that one line
        # reproduces 4c6beb2a...076e.
        # 13326 -> 13416 and the digest re-derived: systematic-review adds one
        # index line (+90 with its newline); dropping only that line reproduces
        # 61fb0902...f7f9b / 13326.
        # 13416 -> 13506 and the digest re-derived: model-compression adds one
        # index line (+90 with its newline); dropping only that line reproduces
        # 4b82ff50...d5ca5 / 13416.
        # Digest re-derived at the same size: twenty situation clauses were
        # shortened to end inside the 57-character window, so those index lines
        # change text at the same cut; the pin before it was a1761286...05af.
        # 13506 -> 12894 and the digest re-derived: the producer cuts each line
        # at a word boundary the way Hermes' `clip_skill_description` does, not
        # at a fixed 57 characters; the pin before it was 7c4f6dc6...b33a.
        # skill-eval then adds one index line; dropping only that line
        # reproduces 40241e3b...ba76 / 12894.
        # 12975 -> 12978 and the digest re-derived: model-compression's clause says "smaller or cheaper" again
        # (+3 in its index line); the pin before it was c370d495...0d2c.
        # 12978 -> 13065 and the digest re-derived: app-work-intake adds one index line (+87 with its newline);
        # dropping only that line reproduces 934f2285...23b4 / 12978.
        # 13065 -> 13147 and the digest re-derived: bot-template then adds one index line (+82 with its newline);
        # dropping only that line reproduces 35e317fb...c6a2 / 13065.
        # 13147 -> 13217 and the digest re-derived: heretic adds one index line (+70 with its newline);
        # dropping only that line reproduces 75024fbf...f75f2f / 13147.
        # 13217 -> 13291 and the digest re-derived: mobile-pair then adds one index line (+74 with its newline);
        # dropping only that line reproduces a7f19d84...057cba / 13217.
        # 13291 -> 13034 and the digest re-derived: the index lines of the three design skills folded into
        # frontend and visual-qa leave (-257 with their newlines).
        # 13034 -> 13114 and the digest re-derived: terminal-theme adds one index line (+80 with its newline);
        # dropping only that line reproduces c9abe874...ee14 / 13034.
        self.assertEqual(_digest(legacy), 'd77261e0972e066db9fc1263aa4e21ce329ac31f5c1330142e2bf64cc0f68bcc')
        self.assertEqual(len('\n'.join(legacy)), 13114)
        delta = len('\n'.join(lines)) - 13114
        self.assertGreater(delta, 0)
        self.assertLessEqual(delta, INDEX_DELTA_CAP)
        # A catalog ratchet is exact; do not carry the old row's unused slack.
        self.assertEqual(release.SKILL_INDEX_CHAR_LIMIT, len('\n'.join(lines)))

    def test_capability_growth_is_one_bounded_row_without_sibling_edits(self) -> None:
        # Re-derived 2026-10-27 from both producers. Full: the sprite-forge row
        # (+3174 with separator) plus deliverable-package's `archived, and
        # published` states (+21): 522307 -> 525502. Standalone: the sprite-forge
        # summary (+960): 141700 -> 142660. Dropping the sprite-forge row and
        # reverting that one description reproduces the previous digests
        # 774f8789...982a and a108c8d1...6e20.
        for producer, base, cap, expected_hash, limit in (
            # 522307 -> 522331 and the sibling digest re-derived: the pi-family
            # runtime rename moved four sibling rows by +6 each, and the
            # executor-runtime-readiness row's trigger count went +35 -> +34
            # when its runtime names became scoring-only (same length).
            # 522331 -> 522328 and the digest re-derived again for the
            # model-setup row refresh (-3); no other row moved.
            # Then the promo postmortem's visual-qa quality-bar rule grows that
            # sibling row: 522328 -> 523199.
            # 523199 -> 523243 and the digest re-derived: the ru trigger pack,
            # after its review, moves sibling rows' trigger previews and `+N more`
            # counts (itemized at FULL_CAPABILITY_SKILL_SECTION_CHAR_LIMIT); the
            # career row is unchanged.
            # 523243 -> 526233 and the digest re-derived: repro-audit adds one
            # row to each producer (+2990 full, +929 standalone).
            # 526233 -> 526234 and the digest re-derived: the show-reel
            # row's trigger count went +5 -> +13 (+1); no other row moved.
            # Merged with main: 526234 + 3195 (sprite-forge row and the
            # deliverable-package states) = 529429 and 142629 + 960 = 143589,
            # both digests re-derived from the producers on the merged tree.
            # The rendered-scene lane moves only the frontend row (same length).
            # 529429 -> 529669 and the digest re-derived: show-reel's idea-video
            # scope widens its row (+240, itemized at
            # FULL_CAPABILITY_SKILL_SECTION_CHAR_LIMIT); no other row moved.
            # Digest re-derived, length unchanged: rules-distill's destination
            # input names a check (same 85 characters) and its candidate-set
            # expectation names the class (past the preview cut); only that row
            # moves, and main's producer gives the previous pin d946e521...2173.
            # 529669 -> 529956 and the digest re-derived: the app-debugging row
            # gains its record and redaction lines (+287, #2499); no other row
            # moved, and main's producer gives the previous digest d946e521...2173.
            # Merged with #2499 after #2497: both rows' changes; the digest is re-derived from
            # the producer (#2497's pin before the merge was 2c6ea588...fdd3, #2499's 509aec41...ecd8).
                        # 529669 -> 530006 and the digest re-derived: the llm-app-dev
            # (+307) and rust (+30) quality-bar lines (#2498, itemized at
            # FULL_CAPABILITY_SKILL_SECTION_CHAR_LIMIT). Merged with #2499 and #2497: both sides'
            # rows; the base and digest are re-derived from the producer (#2498's pin before the
            # merge was c409741a...73ca at 530006, #2497's 2f644f53...ec43 at 529956).
            # Architecture deepening (#2501) widens the refactor-plan row (+136) and the
            # tech-debt-audit row (-2), itemized at FULL_CAPABILITY_SKILL_SECTION_CHAR_LIMIT; its
            # review moves the tech-debt-audit "+N more triggers" count (same length). Merged with
            # main: base and digest re-derived from the producer (#2501's pin before the merge was
            # b073f4fb...eda7 at 529803, main's 83828030...e82a at 530293).
            # #2501's second review moves only tech-debt-audit's "+N more triggers"
            # count (same length); the digest before it was 3a45e62c...32d7.
            # 530427 -> 530439 and the digest re-derived: ralplan's node-prompt line names
            # `dag-ulw` nodes beside `ultrawork` board rows (+12, itemized at
            # FULL_CAPABILITY_SKILL_SECTION_CHAR_LIMIT); no other row moved, and the pin
            # before it was 93de88ac...c1c0.
            # 530439 -> 530686 and the digest re-derived: dag-ulw's category-ladder line sends a
            # `role=review` node to `review`, keeps `role=baseline` low and has `role=verify` climb
            # the ladder (+247, itemized at FULL_CAPABILITY_SKILL_SECTION_CHAR_LIMIT); no other row moved, and
            # the pin before it was b8552607...5e6b.
            # 530686 -> 533897 and 143589 -> 144536: systematic-review adds one row to each
            # producer (+3211 full, +947 standalone); dropping only that row reproduces
            # 2cb9a1ff...ca80 and 7971eca9...7617.
            # 533897 -> 533907 and the digest re-derived: the dag-ulw row's handoff policy
            # names choosing an owner by naming it in a dag-ulw request and the per-owner
            # `exports` list (+10); no other row moved, and the pin before it was e6484100...d8b.
            # Digest re-derived, length unchanged: meta-router's shortlist line names the
            # catalog index as a `skill_view` call into omh-routing (the file is not its
            # own), which moves that row past the preview cut; no other row moved, and the
            # pin before it was ad1e9c0a...4aa5.
            # 533907 -> 536196 and the digest re-derived: the skill audit round's rows, +2,289
            # (itemized by lane at FULL_CAPABILITY_SKILL_SECTION_CHAR_LIMIT); the sum of the lanes'
            # readings is exact on the merged tree, and the pin before it was d6dfefff...fc71.
            # 536196 -> 537857 and the digest re-derived: the code-quality skills fix round, +1,661 on the merged
            # tree (itemized at FULL_CAPABILITY_SKILL_SECTION_CHAR_LIMIT); the pin before it was a5d1c988...3e03.
            # 537857 -> 537954 and the digest re-derived: the cross-lane rail fix writes sibling hand-offs in
            # backticks or as labels in the rows that carry them (itemized at
            # FULL_CAPABILITY_SKILL_SECTION_CHAR_LIMIT); the pin before it was 41011a72...3bc7.
            # 537954 -> 537829 and the digest re-derived: the routing reach round, -125 (itemized at the same
            # limit); the pin before it was b1ad64a5...590b.
            # 537829 -> 538004 and the digest re-derived: a coding-owner choice counts only for the request it was
            # made in, in the dag-ulw and maestro rows (+175, itemized at the same limit); the pin before it was
            # c5c17f84...2eb0.
            # 538004 -> 538044 and the digest re-derived: no learned coding-owner default; the maestro and dag-ulw
            # rows say which choice stands (+40, itemized at the same limit); the pin before it was cbc66058...36bc.
            # model-compression adds one row to each producer (+3975 full, +947
            # standalone); dropping only that row reproduces c5c17f84...62eb0 and
            # 5f2c0396...52d48 at the old bases 537829 and 144536.
            # Merged with main: 538004 + 3975 = 541979; dropping only the
            # model-compression row reproduces main's cbc66058...36bc.
            # Merged with main again: 538044 + 3975 = 542019; dropping only the
            # model-compression row reproduces main's 3cb600bd...e829.
            # 542019 -> 542041 and the digest re-derived: ultrawork's handoff policy routes planning,
            # decomposition and hard-debugging lanes to ultrabrain and ideation to deep (+22, itemized at
            # FULL_CAPABILITY_SKILL_SECTION_CHAR_LIMIT); no other row moved, and the pin before it was
            # 4fff984f...c1d6.
            # 542041 -> 542159 and the digest re-derived: the dag-ulw row's ladder quality bar gives `ultrabrain` to
            # the one build node whose judgement decides the run and says the verify node is not it (+118, at
            # FULL_CAPABILITY_SKILL_SECTION_CHAR_LIMIT); no other row moved, and the pin before it was ad568c74...fce5.
            # 542159 -> 542186 and the digest re-derived: the same sentence gives `ultrabrain` only where the routes
            # serve it (+27); no other row moved.
            # Merged with the plain-words branch: release-cut's required inputs say "every file that carries
            # the version" instead of a version surface (+14); 542186 -> 542200. That branch's pin was
            # 628aade6...6717, and main's was 8f6fb238...69fa8.
            # 542200 -> 542510 and the digest re-derived: the dag-ulw row's split quality bar says to split for work
            # that can run side by side and keep a small follow-on step in the node it follows (+310, at
            # FULL_CAPABILITY_SKILL_SECTION_CHAR_LIMIT); no other row moved, and the pin before it was 935a86d2...a5b7.
            # 542510 -> 542640 and the digest re-derived: design-orchestration's new fourth quality-bar line (direction
            # options shown as rendered images) enters its row's first-four slice (+130, at
            # FULL_CAPABILITY_SKILL_SECTION_CHAR_LIMIT); no other row moved, and the pin before it was d09dd42e...786f.
            # Digest re-derived at the same size: agent-evaluation's row names paired_run_decision/v2 where it named
            # v1; no other row moved, and the pin before it was 2da9f59b...f6c9.
            # Digest re-derived: twenty rows' descriptions now end their situation clause inside the Hermes index
            # window (the detail moves after the colon), 542640 -> 542611; the pin before it was bc66d6c0...eb7d.
            # skill-eval then adds one row to each producer; dropping only that row reproduces
            # bc088218...5df4 at 542611 and 57ef3e89...0794e at 145483.
            # 546469 -> 546456 and the digest re-derived: model-compression's description says "smaller or
            # cheaper" again (-13); no other row moved, and the pin before it was db592e21...1ccc6.
            # 546456 -> 546679 and the digest re-derived: OpenAI's GPT-6.2 Codex guide lines move the dag-ulw row
            # (+161) and the agent-instructions row (+62, itemized at FULL_CAPABILITY_SKILL_SECTION_CHAR_LIMIT); no
            # other row moved, and the pin before it was 59c3f3d0...38b0.
            # 546679 -> 550928 and the digests re-derived: app-work-intake adds one row to each producer (+4249 and
            # +952 with separators); dropping only that row reproduces 8e3f5c83...d898 at 546679 and
            # 7bf53703...578d at 146420.
            # 550928 -> 551032: automation-blueprint keeps its scheduled-spend guardrail inline under universal
            # progressive disclosure (+104, itemized at FULL_CAPABILITY_SKILL_SECTION_CHAR_LIMIT); no other row
            # moved, and the digest became 7a56ace7...e763f.
            # 551032 -> 555442 and the digest re-derived: merged with the bot-template branch, bot-template adds
            # one row to each producer (+4410 and +943 with separators); dropping only that row reproduces
            # 7a56ace7...e763f at 551032 and adad03a4...9d4b at 147372.
            # 555442 -> 555537 and the digest re-derived: the review split moves the dag-ulw row's routing quality
            # bar (two review nodes, review-deep and review-wide, where it said one on `review`; +95, at
            # FULL_CAPABILITY_SKILL_SECTION_CHAR_LIMIT); no other row moved, and the pin before it was 9a07210f...d690.
            # 555537 -> 559962 and 148315 -> 149232, digests re-derived: heretic adds one row to each producer
            # (+4425 and +917 with separators); dropping only that row reproduces 1680cf56...95cb2 at 555537
            # and b8cefdf3...7fbf4 at 148315.
            # 559962 -> 558710 for the shorter design quality bars. The
            # standalone rows and the bounded job-search row are unchanged.
            # Digest re-derived for the omh-docs spec-based local recipe triggers (+1 at
            # FULL_CAPABILITY_SKILL_SECTION_CHAR_LIMIT); only the product-docs row moved, and the
            # pin before it was 663c2a9f...cce9; the base moves 558710 -> 558711 with it.
            # 558711 -> 561542 and 149232 -> 150172, digests re-derived: mobile-pair adds one row to each producer
            # (+2831 and +940 with separators); dropping only that row reproduces 5ba8cba6...30c4a at 558711
            # and 99123fd6...95c94 at 149232.
            # 561542 -> 561532 (F7): running-work-board reads the status board's worker rows instead of the
            # retired `omh_hud` (-8) and jev-route no longer records through the retired `omh_route_answer` (-2).
            # Main's visual-skill defect fixes (#4091) moved only frontend, img-summary, show-reel, sprite-forge
            # and visual-qa rows, sizes cancelling out. Digest re-derived from the merged producer.
            # Digest re-derived for the visual-skill defect fixes: only frontend, img-summary, show-reel,
            # sprite-forge and visual-qa rows moved, their sizes cancel out, and the pin before it was 15351bf6...6a88.
            # 561542 -> 550084 and 150172 -> 147238, digests re-derived: the three design skills folded into
            # frontend and visual-qa leave both producers (itemized at the two release limits).
            # Merged: both moves together, 561542 - 10 - 11458 = 550074. Digest re-derived from the merged producer.
            # Re-derived for heretic's uncensor runbook and config-generator lines: its capability row
            # grew by 245, so the base moves 550074 -> 550319; dropping only the ai-job-search row
            # reproduces 56d13b5c...08ab at 550319.
            # 550319 -> 553539 and 147238 -> 148204: terminal-theme adds one row to each producer (+3220 and +966
            # with separators); dropping only that row reproduces 56d13b5c...08ab and f20107ab...c211.
            # DirectSDK adds two model-setup cues. Restoring +19 more triggers reproduces b2959137...235f.
            (skill_capabilities, 553539, FULL_ROW_DELTA_CAP,
             '4a25628fdd36a22beb97a6b47275b76f1426a58c707a4dff1507eb976fd0d5cb',
             release.FULL_CAPABILITY_SKILL_SECTION_CHAR_LIMIT),
            (standalone_skill_capability_items, 148204, STANDALONE_ROW_DELTA_CAP,
             'b81eff87325bf0f09d68ee39ef930efe0d18c510f91de7da509e65d7e438239b',
             release.STANDALONE_CAPABILITY_SKILL_SECTION_CHAR_LIMIT),
        ):
            with self.subTest(producer=producer.__name__):
                items = producer()
                rows = {str(row['id']): row for row in items}
                self.assertEqual(len(items), len(rows))
                self.assertIn(FEATURE, rows)
                added = rows.pop(FEATURE)
                self.assertEqual(_digest(rows), expected_hash)
                cost = len(json.dumps(added, sort_keys=True, ensure_ascii=False)) + 2
                self.assertLessEqual(cost, cap)
                measured = len(json.dumps(items, sort_keys=True, ensure_ascii=False))
                self.assertEqual(measured - base, cost)
                self.assertEqual(limit, measured)

    def test_registry_growth_preserves_all_existing_rows_and_trigger_coverage(self) -> None:
        registry = next(t.content for t in builtin_skill_reference_templates()
                        if t.skill_name == 'oh-my-hermes'
                        and t.relative_path == 'references/workflow-registry.md')
        lines = registry.splitlines(keepends=True)
        added = [line for line in lines if line.startswith('- `ai-job-search`:')]
        self.assertEqual(len(added), 1)
        self.assertEqual(len(added[0].encode()), 227)
        # Remove only the new row and the explicit operator membership token.
        legacy = [line.replace(', `ai-job-search`', '') for line in lines if line not in added]
        # Re-derived for the ru trigger pack: `running-work-board` gains
        # `что сейчас делается` and `dag-ulw` three Cyrillic triggers (+123 bytes).
        # The pack review replaces `что сейчас делается` with `что делают
        # агенты` (-4 bytes).
        # 32993 -> 33096 and the digest re-derived: repro-audit adds its
        # trigger row and its researcher membership (+103).
        # Re-derived 2026-10-27: the sprite-forge trigger row (205 bytes) and its
        # `, `sprite-forge`` operator token (+16): 32874 -> 33095. Removing only
        # those reproduces the previous pin 6c130e8ecad1e2ea6fada96a8f3b555b3b80f40d63ec64ea6872c1c49bf941e4.
        # Merged with main: 33096 + 221 = 33317 and the digest re-derived.
        # 33317 -> 33593 and the digest re-derived: the systematic-review
        # trigger row (255 bytes) and its researcher token (+21); removing
        # only those reproduces 29ebe70f...7063.
        # Digest re-derived for the reach round: the registry rows of the triggers it drops.
        # 33564 -> 33802 and the digest re-derived: model-compression adds its
        # 217-byte trigger row and a 21-byte planner token (+238); dropping both
        # reproduces d32edf22...e34ea5 / 33564.
        # 33802 -> 34006 and the digest re-derived: skill-eval adds its 190-byte
        # trigger row and a 14-byte tracker token (+204); dropping both
        # reproduces 4be90d47...e2fa / 33802.
        # 34006 -> 34215 and the digest re-derived: app-work-intake adds its trigger row and token (+209);
        # dropping both reproduces 6f986a70...d8f7 / 34006.
        # 34215 -> 34364 and the digest re-derived: bot-template then adds its 133-byte trigger row and a 16-byte
        # operator token (+149); dropping both reproduces d76ce202...757e / 34215.
        # 34364 -> 34530 and the digest re-derived: heretic adds its 155-byte trigger row and an 11-byte
        # planner token (+166); dropping both reproduces ac1a88aa...6cef51 / 34364.
        # 34530 -> 34751 and the digest re-derived: mobile-pair adds its 206-byte trigger row and a 15-byte
        # role token (+221); dropping both reproduces f87480a4...4c2d611 / 34530.
        # 34751 -> 34011 and the digest re-derived: the trigger rows and role tokens of the three design
        # skills folded into frontend and visual-qa leave (-740).
        # 34011 -> 34255 and the digest re-derived: terminal-theme adds its trigger row and a role token (+244);
        # dropping both reproduces 274d12cd...fd86 / 34011.
        self.assertEqual(_digest(legacy), 'c03ee471b0c6b859c7ab5eaebb618c23379e4805229be4858027dc97d45e532f')
        baseline = len(''.join(legacy).encode())
        self.assertEqual(baseline, 34255)
        # 33_100 -> 33_318: main's ru pack and repro-audit (+222 over 32874) used
        # the gate's room and sprite-forge adds its 221-byte row and token; each
        # side alone fit, the merged tree measures 33317. The gate stays exact.
        # 33_318 -> 33_594: systematic-review's 276 bytes; the gate stays exact.
        # 33_594 -> 33_803: model-compression's 238 bytes; the gate stays exact.
        # 33_803 -> 34_007: skill-eval's 204 bytes; the gate stays exact.
        # 34_007 -> 34_216: app-work-intake's 209 bytes; the gate stays exact.
        # 34_216 -> 34_365: bot-template's 149 bytes; the gate stays exact.
        # 34_365 -> 34_531: heretic's 166 bytes; the gate stays exact.
        # 34_531 -> 34_752: mobile-pair's 221 bytes; the gate stays exact.
        # 34_012 -> 34_256: terminal-theme's 244 bytes; the gate stays exact.
        self.assertLess(baseline, 34_256)  # The existing content keeps its old gate.
        self.assertLessEqual(len(registry.encode()) - baseline, REGISTRY_DELTA_CAP)

    def test_repeated_growth_is_only_mandatory_rails_and_existing_bodies_survive(self) -> None:
        templates = builtin_skill_templates()
        refs = builtin_skill_reference_templates()
        feature = [t for t in templates if t.name == FEATURE]
        self.assertEqual(len(feature), 1)
        sections = dict(_split_sections(feature[0].content))
        # 497 -> 496: the hand-back line names the router by its loadable label,
        # `omh-routing`, one character shorter than `oh-my-hermes`.
        # 496 -> 341: the lane line drops its sample of member names, which did not load.
        self.assertEqual(len(sections['Workflow Lane']), 341)
        # 1130 -> 1406: the one reply line takes back the turn-ending rule.
        # 1406 -> 1180: the tail drops its second skill-common-rail pointer; the
        # Workflow Lane line already names the rail (measured).
        # 1180 -> 1159: the dynamic reply-language tail replaces the longer
        # SOUL-first reply-language wording (-21, measured).
        self.assertEqual(len(sections['Runtime Evidence']), 1159)
        self.assertLessEqual(len(feature[0].content.encode()), 5735)
        legacy_templates = [t for t in templates if t.name != FEATURE]
        legacy_hashes = {}
        for template in legacy_templates:
            # The lane line no longer carries a member count, so a new skill moves no sibling body.
            restored = ''.join(body for _heading, body in _split_sections(template.content))
            legacy_hashes[template.name] = hashlib.sha256(restored.encode()).hexdigest()
        # Re-derived from both sources: the vi rewordings above plus
        # model-setup's nine Kimi K3 -> Kimi K3.1 Pro mentions on main.
        # Re-derived from both main sources above plus the bounded dag-ulw
        # baseline-verification guidance, then the pi-family runtime rename in
        # model-setup, maestro, ultrawork, and executor-runtime-readiness.
        # Re-derived again for the model-setup body refresh (retired provider
        # and role-slot wording); only model-setup moves versus main.
        # Then the promo postmortem in content-operator, design-quality-gate,
        # show-reel, and visual-qa.
        # Re-derived for the ru trigger pack: the 49 bodies it covers gain
        # Cyrillic phrases on their routing-signal line; repeated bytes do not move.
        # Re-derived again for repro-audit: its own body joins the legacy set
        # (and again for its review's confirmation-wording fix).
        # Re-derived 2026-10-27: the new sprite-forge body plus the visual-qa /
        # show-reel / deliverable-package reinforcement rails, which move 15
        # sibling bodies; HEAD c532cd5c4 reproduces the previous pin
        # 5db03a78a37d515ad0f54df6fd2eab2533b9f80c800aed8619a9debd78bce9b3.
        # Re-derived again on the tree merged with main (both sides' bodies).
        # Then the rendered-scene lane in frontend and visual-qa; on the merged
        # tree both sides' bodies (tests/fixtures/agent_skills_hermes_digests.json).
        # Re-derived for the human-voice pass: the router body gains one
        # Progressive Disclosure pointer to `references/human-voice.md`;
        # removing that line alone restores main's digest (db2c9bd4...).
        # Re-derived for the plan-ambition lines: only plan and ralplan move.
        # Re-derived again on the tree merged with sprite-forge (both sides' bodies).
        # Then dag-ulw's delegation-backend guidance; only dag-ulw moves.
        # Then model-setup's chain sentence names the six routing-recipe
        # categories (2026-10-28); only model-setup moves.
        # Then model-setup names Gemini 4 Argon where it named Gemini 3.1 Pro
        # and lists 3.1 Pro as superseded (2026-10-28); reverting only that
        # edit reproduces the previous pin 48d98811b4a4c7ceea14d1b5995065c37420b6c46b1e16bb4b3081906cbc07d3.
        # Then show-reel's idea-video lane (its Idea Videos section and the
        # bundled `manim-video`/`ascii-video` boundary); only show-reel moves,
        # and reverting it reproduces c68f1cca2df78a15c4822345f421b1aab01c43d8f4ae0944accb41065bef384c.
        # Then frontend's observe-each-change quality-bar line; only frontend moves.
        # Then visual-qa's playable-check quality-bar line; only visual-qa moves, and its portable shadow pin is re-read.
        # Then show-reel's kinetic-type lane pointer (one opening-step line);
        # only show-reel moves, and main's producer gives the previous pin
        # 40cbc6d62e8eed6bf90ff03c3362ecf8bb6030ca055ceddc11150752cd84987f.
        # Then agent-debug's report line names silent turn ends and the
        # agent.log turn-exit read; only agent-debug moves, and main's
        # producer gives the previous pin
        # dea773e27e735e108611c1fe72c593375d3f70d89a79e0d3cd89bdef8b1f65e4.
        # Then plan's task shape and closing gate, and the shared follow-on
        # rule's `dag-ulw` clause; only plan and ralplan move, and main's
        # producer gives the previous pin
        # 19b756e55d0c861edce77c0d7c556a4aaa2bbfcc0104a691a3562ebb0bc0cbe9.
        # The review round (direct-edge write rule, dag-ulw conversion
        # wording, verification-task name) moves plan only.
        # Then dag-ulw names the node `role` field and reports the goal met only
        # on `verdict: verified`, and plan's closing gate becomes a `role: verify`
        # node in dag-ulw (Hermes projection only); only dag-ulw and plan move,
        # and main's producer gives the previous pin
        # 0e66028d94805874a359b8f53b05a866f8fb539893e78a615d09e83f8b0d9f77.
        # Then plan's done check is a command with the result that counts as passing, for a code task;
        # only plan moves, and main's producer gives the previous pin
        # 2f7f10cca0591d057e137b6a697cee02a77858695561d57043b0e26ed592b27c.
        # #2488 adds the short-promo line to show-reel's idea lane (only
        # show-reel moves); main's pin before it is
        # 52744725ec2b2ef602498d2da43ad02733857604efb0e28ea6686aa99e43f44c.
        # #2502 adds frontend's state-discipline, forms-and-input and
        # browser-support lines and frontend-refactor's visual-parity clause;
        # only frontend and frontend-refactor move, and main's producer gives
        # the previous pin
        # ede9f8f6bb352088bc25f14db195f47fd71070f98cd14cc2a18569b19296637b.
        # Its second review round (dialog Escape under closedby="none", the
        # close-watcher wording, the support-target wording) moves frontend
        # only; the round before gives
        # 99bdb5f2edb3a7fd2f2f79dd3b2f9fb96c9a8ee5b560b05f837fbc6b27fc0f84.
        # Then plan's vertical-slice line and checklist item, and
        # decision-prototype's artifact-shapes pointer (body and quality bar);
        # only plan and decision-prototype move, and main's producer gives the
        # previous pin ede9f8f6bb352088bc25f14db195f47fd71070f98cd14cc2a18569b19296637b.
        # The #2503 review round (the refactor-plan handoff named by its real
        # shape, every earlier same-file slice as a direct dependency, the
        # append-only file task, and the checklist matching the bar) moves
        # plan only; the round's first commit gives the previous pin
        # f0f941b8604a5e4680dad6819edb593cf59048d03d84c4567279dfad8908bf42.
        # Merged with main after #2502: both sides' bodies; main's pin before the
        # merge was e498851bd607d40942631386858a10c1ed1ea5ea8e3a17a033b866d2c1bbe956.
        # #2499 adds the debugging-record and regression-witness lines; only
        # app-debugging, native-debugging and verification-gate move, and
        # main's producer gives the previous pin
        # ede9f8f6bb352088bc25f14db195f47fd71070f98cd14cc2a18569b19296637b.
        # Merged with #2503's branch: both sides' bodies; #2503's pin before the merge was
        # e352ad0c1c3d64e7f0fa179df5e11f9637816c2f628a2dd2d6434efb2566b230.
        # Then code-review's standards-discovery loader line and the own-output
        # checklists of codebase-onboarding and rules-distill; only those three
        # move, and main's producer gives the previous pin
        # ede9f8f6bb352088bc25f14db195f47fd71070f98cd14cc2a18569b19296637b.
        # Merged with #2499's branch (carrying #2503): both sides' bodies; the pin before the merge was
        # 48c0ed82d69ebd2b692ed81fd74666257858f4e86a7ac384dabe8c685605f242.
        # #2498 adds the fake-adapter, stop-reason, and tool-argument rules to
        # llm-app-dev and names rust's binary and dependency sections; only
        # llm-app-dev and rust move, and main's producer gives the previous pin
        # ede9f8f6bb352088bc25f14db195f47fd71070f98cd14cc2a18569b19296637b.
        # Merged with #2497's branch (carrying #2503, #2499): both sides' bodies; the pin before the merge was
        # 18d2ace67bd082ee6a0acef68039dec1aafb0b3dc9f7590a08c26118436755db.
        # Then backend's integrity and inbound-delivery quality-bar lines and
        # relational-db's concurrency and non-transactional-DDL lines; only
        # backend and relational-db move, and main's pin before it is
        # ede9f8f6bb352088bc25f14db195f47fd71070f98cd14cc2a18569b19296637b.
        # Its review round (webhook receipt vs job transaction, the cursor
        # sections pointer) moves backend only.
        # Then backend, frontend, and app-debugging each gain one line loading
        # the shared test-authoring reference, and app-debugging's fix_handoff
        # gains the no-correct-seam expectation; only those three move, and
        # main's producer gives the previous pin
        # ede9f8f6bb352088bc25f14db195f47fd71070f98cd14cc2a18569b19296637b.
        # Its review round lets a none_correct regression seam pass
        # app-debugging's fix_handoff line and checklist, and names frontend's
        # fakes by the shared page's boundaries; only app-debugging and
        # frontend move again.
        # Then architecture deepening (#2501): only tech-debt-audit and
        # refactor-plan move, and main's producer gives the previous pin
        # e498851bd607d40942631386858a10c1ed1ea5ea8e3a17a033b866d2c1bbe956.
        # Merged with main after #2506 (the whole chain): both sides' bodies; main's pin before the merge was
        # 491fb471be66fac6154ef944b02563994a1ed46fbc59a89b79243c24d941fdff.
        # #2501's second review cuts tech-debt-audit's phrases to four and the
        # Korean ones to their request forms; only that body's routing-signal
        # line moves, and the pin before it was 81f862a9...97f5.
        # Merged with main after #2509: show-reel's launch-film lane pointer moves show-reel
        # only; main's pin before the merge was 8f5163156f133106895decf6e2a78fccd53eccc614e2e1025c86cfc0e3dee37a
        # and #2501's was 7a5aacd754cae58c4ef6c53739768abc1f4a323f0f53aaebd9e704b3b0d9ba1e.
        # omh/code-skills-round-followups: plan's append-only-file line and
        # verification-gate's none_correct clause move those two bodies only;
        # main's pin before it was fac0aeb1db64b01df8b9c2ed35c1e15c97d0ef4bcff316586c1f8d1b04e88048.
        # Its review round rewords verification-gate's none_correct clause
        # (reason recorded, intermittent rate kept); the pin before it was
        # 88077868a27032057348998ad1bd84d68b542c301010b45b6d2ac8fd3088c975.
        # Re-derived for scout-first, final-repair re-plan, loop re-plan and
        # outside-memory candidates: clean origin/main reproduces 098cb4a9...11f7d;
        # only dag-ulw (old 39dd80a2), loop (old dbfddeb5), and deep-interview
        # (old 00aff6d5) body digests move. Capability row digests are unchanged.
        # Planning skills offer dag-ulw after acceptance: oh-my-hermes (router lane map and
        # engine gate), ralplan (recovery note, node-prompt line), refactor-plan (whole-plan
        # go) and dag-ulw (graph from an accepted plan) move; nothing else. Re-derived on the
        # tree merged with main; the pin before it was 2050e228...df6b.
        # Its delta review rewords refactor-plan's dag-ulw line (fit condition back, no
        # rollback in STOP WHEN); only refactor-plan moves, and the pin before it was 354f7cf2...5e6b.
        # Research citation receipts: ulw-research, web-research and research-brief gain one receipts-verify
        # clause; only those three bodies move, and the pin before it was ab8d58ad...6258e7.
        # Bail points replace default Recovery Notes on the attributed skills; procedure bails and the shared rail move references only.
        # dag-ulw's category-ladder line sends a `role=review` node to `review`, keeps `role=baseline`
        # low and has `role=verify` climb the ladder; only dag-ulw moves. Re-derived on the tree merged
        # with main after the bail points; main's pin before it was fb4303cb...1fcf.
        # systematic-review joins the research lane (+27 -> +28 more) with its narrowed Korean pack;
        # restoring +28 -> +27 and dropping it reproduces 2b0982e6...8db3.
        # ulw-research's entity-match clause (answer only from a source on the exact named entity);
        # only ulw-research moves, and the pin before it was 5404bf98...ca32229.
        # dag-ulw's external-owner policy (per-owner choices named in a dag-ulw request, the node
        # `owner` field, `exports`); only dag-ulw moves, and the pin before it was 8ea92d7d...58d7.
        # Then the render rail: every body names its siblings by the label `skill_view`
        # loads, and the bodies that ended in a lost hand-back fragment gain the lane
        # section; the pin before it was 4f552dc5...a07a.
        # The skill audit round moves the bodies each lane edited and nothing else: the union of the
        # lanes' moved lists equals the merged tree's. Plan, ralplan and adversarial-consensus name
        # `--plan-file` / `--input-bundle`; the pin before it was 7e537e8d...4b2c. The code-quality skills fix round then moves
        # its lane's bodies (build-failure-triage, verification-gate, codebase-onboarding, codebase-uml, codegraph-refresh,
        # frontend-refactor, github-event-ops, github-issue-intake and ultraqa among them); the pin before it was 49189871...a29a. Its second review then reworded
        # the origin rerun rule, the lldb crash recipe's neighbours and a few sibling labels; the pin before that was 55b2226e...25eb. The third review's two command fixes (the codegraph reflog
        # time and the job-log endpoint) move build-failure-triage and codegraph-refresh only; the pin before it was 460133f6...abb.
        # The cross-lane rail fix then moves almost every body: the lane line drops its sample of member
        # names, and sibling hand-offs gain backticks or labels; the pin before it was ffca16e2...d704.
        # agent-instructions then names `ulw-context`, the label that loads, in place of `omh-context`
        # (same length); only that body moves, and the pin before it was 0ac3cd4c...17f7.
        # The routing reach round then moves the skills whose triggers or index text it narrows; the pin
        # before it was 0ae5f905...ebc5f.
        # memory-new's Reply then says a recapture retires the earlier held copy; only memory-new
        # moves, and the pin before it was d4eb4e54...7ed7.
        # ralplan's acceptance line says plan-accept refuses a scaffold-only file unless
        # `--allow-scaffold`; only ralplan moves, and the pin before it was b36ad311...1e91.
        # show-reel then sends its paid calls through spend-gate, and spend-gate counts subscription
        # credits as a spend; only those two move. Its review round (credits read from the provider's
        # own price, the credits receipt, the gate named at every paid run step) moves the same two.
        # Merged with main after #2652: both sides' bodies; main's pin before that merge was
        # b36ad311...1e91, and this branch's was f30c9ae0...ca61. Merged again after #2650: main's
        # pin was 51d4a5cf...9f51, and this branch's was a5bce194...90de.
        # A coding-owner choice then counts only for the request it was made in: only dag-ulw and maestro
        # move, and the pin before it was 62bebac1...bd0b.
        # Every body's reply-voice paragraph then becomes one line pointing at the shared rail, so every body
        # moves; the pin before it was c0b3ab76...df31.
        # No learned coding-owner default then: only dag-ulw and maestro move, and the pin before it was
        # 4da0a2a3...f96c. Its review then lists the shared rail among omh-routing's own references, which its
        # one-line reply rule names; only that body moves, and the pin before it was 8484c56d...21dd.
        # Re-derived for model-compression: its body joins the legacy set, and
        # inference-serving, model-finetuning, model-optimization and
        # rules-distill each gain one Do Not Use line naming it. Without the new
        # body the repeated bytes reproduce 92262; its Workflow Lane rail adds 341.
        # Merged with main: both sides' bodies; main's pin before that merge was
        # 62bebac1...7abd0b, and this branch's was a25a40f0...19bb2.
        # Merged with main again: main's pin was 4da0a2a3...f96c, and this
        # branch's was bdc90eb3...b8a4.
        # Merged with main a third time: main's pin was 15b8c2cd...9716, and this
        # branch's was 43186eb6...b987.
        # show-reel's checklist then names `codex exec` text runs beside codex images as paid calls;
        # only show-reel moves, and the pin before it was 758d8116...9152.
        # Its review round adds generated text and calls to spend-gate's credits rule; only
        # spend-gate moves, and the pin before it was 7cd26de4...73da.
        # Every body's one reply line then takes back the turn-ending rule, so every body moves; the pin
        # before it was ed82a2da...ba22.
        # Planning children then route to ultrabrain: plan and ralplan gain the child-route line and
        # ultrawork's handoff policy sends planning lanes to ultrabrain; only those three move, and the
        # pin before it was 18512bc6...beff. Its review then has the child-route line clear the route once
        # the planning children are dispatched; only plan and ralplan move, and the pin before it was
        # 52bbf25d...00ff.
        # Merged with the ultrabrain chain branch: model-setup's chain sentence names Fable 5.1 -> Astra
        # -> Opus 5.5; that branch's pin was b40a640d...731df, and this branch's was 88ddc8a4...71bf.
        # dag-ulw's ladder quality bar and run-loop lint then name the one judgement node that takes `ultrabrain`,
        # only where the routes serve it; only dag-ulw moves, and the pin before it was 0b3c71d9...1783.
        # Merged with the plain-words branch: build-failure-triage, code-review, commit-pr-authoring and
        # release-cut read verdicts and labels in plain words; that branch's pin was d76164cd...91a7, and
        # main's was 4713baa9...5447.
        # dag-ulw's goal criteria: First Steps passes each checkable outcome as `criteria`, the verify and completion
        # bars name the CRITERION line and the plain-words count, and run-loop gains a Goal criteria section; only
        # dag-ulw moves. Merged with main after #2697: main's pin was 60cd6ed2...a81b, and this branch's was
        # cc3217f7...8447.
        # dag-ulw's criteria then keep the request's own condition (First Steps, run-loop), the completion bar states
        # the result in plain words with the record words named, and run-loop says a failed or blocked check still
        # counts the criteria; only dag-ulw moves, and the pin before it was f04f3355...5f6b.
        # Its settle step then says when a verify node with criteria is accepted, failed or blocked, and run-loop
        # reads ids in lower case and tells unmet from unobserved; only dag-ulw moves, and the pin before it was
        # 4bae7a24...46bb.
        # A criterion then names the state the person asked for, not that a check ran or was reported (First Steps,
        # run-loop), and the completion bar names a criterion by what it says, not its id; only dag-ulw moves, and the
        # pin before it was 823b8374...bc51.
        # model-setup's chain sentence then names Fable 5.2 in every Fable 5.1 slot and lists Fable 5.1 among
        # the superseded generations; only model-setup moves, and the pin before it was 60cd6ed2...a81b (main after the plain-words merge).
        # Merged with main after #2718 (Fable 5.2): main's pin was 36307b12...69c2, and this branch's was
        # 9f18a8fc...c7db.
        # dag-ulw's split quality bar then splits for work that can run side by side and keeps a small follow-on step
        # in the node it follows; only dag-ulw moves, and the pin before it was 1f3c01fa...fbf4.
        # model-setup's chain sentence then names Fable 5.2 ahead of Opus 5.5 in visual-engineering; only
        # model-setup moves, and the pin before it was 5518142e...68d0.
        # The design-skills run then adds the mobile density and editorial layout lines to frontend, a capture line to
        # visual-qa and two direction lines to design-orchestration; only those three move, and the pin before it was
        # 3a23f506...27cf.
        # instinct-ledger's checklist then names the re-fixed-commits reference and code-review's quality bar
        # gains two rules (same shape everywhere; a failed read is unknown); only those two bodies move, and
        # the pin before it (with the design-skills lines) was 11dd6034...72d9.
        # agent-evaluation's body then names paired_run_decision/v2 and its speed-at-equal-quality verdict; only
        # agent-evaluation moves, and the pin before it was 9ec3df67...56b2.
        # automation-blueprint's quality bar then points at the channel-watch recipe; only automation-blueprint
        # moves, and the pin before it was e5dfad8f...8749.
        # dag-ulw's when-to-use then names a listed backlog of code changes and its run loop settles joined children
        # in the same turn; only dag-ulw moves, and the pin before it was b1141bcf...f0ee.
        # model-setup's chain sentence then names GPT-6.2 Astra and GPT-6.2 Sol in every GPT-6 Astra and GPT-6.1
        # Sol slot and lists both among the superseded generations; only model-setup moves, and the pin before
        # it was 9cecce5a...a605.
        # dag-ulw's when-to-use then drops the listed backlog of code changes, which is made in the session instead;
        # only dag-ulw moves, and the pin before it was 58106a4e...4542.
        # dag-ulw's run-loop then names the common built-in/custom identity directory, the `identity` node
        # field and its per-node retry position; only dag-ulw moves, and the pin before it was aa31d519...d31a1.
        # Then dag-ulw's settle step names `escalated` (an ESCALATE: line in the handoff); only dag-ulw moves, and
        # the pin before it was 26bd1012...f890.
        # model-setup's quality bar then gains the onboarding-mode line; only model-setup moves, and the pin
        # before it was ad310846...698b.
        # Twenty skills' frontmatter descriptions then end their situation clause inside the Hermes index window;
        # only those twenty bodies move, and the pin before it was 4eaeeb79...958f.
        # The seven other toolkit owners then name `toolkit/README.md` with its skill_view call; only those
        # bodies move, and the pin before it was 5bddd1d2...440d.
        # Re-derived for skill-eval: its body joins the legacy set; no existing body moves.
        # Merged with main: code-review, production-audit and verification-gate then end with a `Not checked`
        # list, and code-review's opening names the Hermes Bug Hunter discipline; only those three move. This
        # branch's pin was 9b9505bb...aad3, and main's was bd2eeb27...409b.
        # Merged with main again: show-reel then gains the cut-sheet lane pointer; only show-reel moves. This
        # branch's pin was fd5cef40...10fe, and main's was fbe730f4...88bf.
        # model-compression's description says "smaller or cheaper" again; only its body moves, and the pin
        # before it was 280bbdfb...7cee74.
        # Merged with main a third time: dag-ulw then gains the opt-in `carry_forward` quality-bar line; only
        # dag-ulw moves. This branch's pin was a92e709f...a555, and main's was 2d788500...c459.
        # OpenAI's GPT-6.2 Codex guide lines then reach visual-qa, frontend, app-debugging, agent-instructions
        # and dag-ulw; only those five bodies move, and the pin before it was 891b61cd...f061.
        # Merged with the OpenResearch references branch: loop and source-finder gain reference pointers
        # (experiment-tree, literature-retrieval); this branch's pin was 7c051fb0...7aaf, and main's was 66929abd...07a7.
        # github-event-ops then gains the PR watch recipe, the fix-round cap and the trigger guards, and
        # automation-blueprint points a PR wait at that recipe; only those two bodies move, and the pin before it
        # was a5576186...5b9c. Its review round then restates the fix-round count (per PR, never lower, an amend
        # included) and the guard's content-type and alert notes; only github-event-ops moves again. Its
        # verification round adds the state_unreadable recovery note; only github-event-ops moves, and the pin
        # before it was 64aaeb57...2733. Its final round puts the state file's path in that note; only
        # github-event-ops moves, and the pin before it was c839b0a3...23f3.
        # automation-blueprint then points platform triggers (Gmail, Calendar, Notion, Linear, Jira, Obsidian,
        # Sentry) at its monitor recipes; only automation-blueprint moves, and the pin before it was fe24412b...1dd4.
        # The PR delivery grant then names its one exception in the unattended rule (browser, command,
        # connector and workspace-file operators) and delivery with its evidence in github-event-ops; only
        # those five bodies move, and the pin before it was fe24412b...1dd4. Its review round names a cron
        # turn as held and one PR per run; only github-event-ops moves, and the pin before it was b45d33cc...8367.
        # Merged with the monitor-recipes branch: both moves together; re-derived from the producer.
        # The cross-platform workflows then add app-work-intake and move frontend (the Figma frame line),
        # operating-rhythm (meeting to issues) and wiki (vault as knowledge), merged with both branches above;
        # the pin before it was ba130d2d...7694.
        # Universal progressive disclosure for non-bespoke `omh-*` skills and upstream Hermes
        # bundled/optional deferrals update the legacy Hermes bodies (lowering total body size
        # from 1,549,057 -> 1,348,078 and repeated bytes from 93,533 -> 92,654); re-derived from producer.
        # Companion toolkit pointers in quality_bar for data-share-review, commit-pr-authoring, and
        # inference-serving update those three legacy bodies; re-derived from the producer.
        # Merged with the bot-template branch: bot-template's body, rendered under universal progressive
        # disclosure, joins the legacy set; no existing body moves, and dropping only that body reproduces
        # 47bcd46d...a50a. Re-derived from the producer.
        # The dag-ulw fast path adds one opening step (fast=true, batch settles) to dag-ulw's body; dropping only
        # that step reproduces 776c5e14...5fe5. Re-derived from the producer.
        # agent-board's checklist gains the Done means / unblock-reason line; dropping only that line reproduces
        # 04d155fc...7362. Re-derived from the producer.
        # dag-ulw's handed-back wait (the `PARKED:` settle step) and its call grouping line move dag-ulw's body
        # alone; the body before them reproduces 2fc7ddea...17f1. Re-derived from the producer.
        # Then the family-rail split: every generated tail loses its second rail pointer, and
        # the operator-surface bodies point at `skill-rail-operator-surface.md` for their
        # shared quality bar; 134 bodies move. Main's
        # producer gives the previous pin fcde1164c996837dfe594a39c7cc4a66097587139b289e8ec2e61f15b9359da8.
        # Natural-language memory workflow guidance (verbatim/wing/room capture & read, reflect --apply,
        # export-wiki) then updates memory-new and memory-sync only; the pin before it was
        # 5d3ad62b9b12989e0e08c5357386ba754ec251613342da4ae3f3e959b242d48d.
        # The Google AI Ultra plan models then move model-setup's chain list, its plan-pool sentence, and
        # its Gemini sign-in next action; only model-setup moves, and the pin before it was
        # f43650fa033e399b50b9a44d02a721c6730209db5643ff77b7d52d36474efda5. Re-derived from the producer.
        # The Google route choice (plan or Gemini API key, `omh model-chains provider gemini-route`) then
        # joins model-setup's provider next action; only model-setup moves, and the pin before it was
        # 703bced0b87a22eb47478193e7a38588b4d905517fa082d4d68114edda4e927d. Re-derived from the producer.
        # The review split then moves model-setup's chain list (review-deep, review-wide) and dag-ulw's review
        # guidance (two review nodes side by side); only those two move, and the pin before it was
        # 12b627209f873c4cd8319b33cb574c567bf07b32c3a2b5c07625f331499c200b. Re-derived from the producer.
        # Merged with the Google AI Ultra branch after its merge with main: automation-blueprint then names the
        # opt-in quiet_swe_watch preset, the watch-graduation card and read-only `omh hermes cron-proof`; only
        # automation-blueprint moves. This branch's pin was
        # cce44c59df59431addb3e36d2b291b25f449b30506b586fabf341494586c08ac, and the base branch's was
        # 2d41dd4504e81f43c5057c6da2534e15b350d1fd5820fadee507577336becdef. Re-derived from the producer.
        # The worktree-remediation guidance changes only the automation-blueprint body.
        # Restoring that body reproduces f164679c...9598; repeated bytes are unchanged.
        # Re-derived for heretic: its body joins the legacy set, and inference-serving, model-compression,
        # model-finetuning and model-optimization each gain one line naming it; the pin before it was
        # f164679c...e9598. Re-derived from the producer.
        # Merged the watch-controls carry (#3531) into the watch-remediation carry (#3534): both moves
        # together. This branch's pin was dd081478...4ced, and #3531's was f7d1bf6c...92ae. Re-derived
        # from the producer.
        # Re-derived for GPT-6.3 Astra placement and GPT-6.2 Astra retirement (2026-12-12):
        # only model-setup moved; the pin before it was de2c456c...11cd.
        # Re-derived for #3609. Only dag-ulw's joined-turn batching guidance moved.
        # Re-derived for the design study pointers and medium-specific quality bars.
        # Re-derived after editorial and research pointers and the shorter search opening.
        # Re-derived for the dedicated interaction checks pointer on participating roles.
        # Re-derived for the plan, ralplan and research evidence rules.
        # Re-derived for the verification-gate regression witness pointer.
        # Re-derived for the omh-docs spec-based local recipe pointer; only product-docs moved,
        # the pin before it was f5adad28...ee67.
        # Only agent-debug gained self-check guidance. Restoring its prior body reproduces 54bf711c...0601.
        # #3786 added mobile-pair alone (4adc2a62...7b5e -> d1a9b569...3c33).
        # Only dag-ulw changed for opt-in repair limits and bounded continuation (#3783).
        # Only dag-ulw changed for same-turn continuation and the profile repair cap (#3783, #3793).
        # Re-derived for dynamic reply-language guidance across skill tails and show-reel
        # (2026-12-19, 3996255e...9819 -> 888b9c1a...11ea); repeated bytes fall from 89388 to 88737.
        # Public titles and invocation guidance change only ultrawork, dag-ulw and loop.
        # Swapping those three bodies back restores the previous digest (888b9c1a...11ea).
        # Messenger reporting changes the same three skills. Restoring them reproduces 0686bdcb...17b0.
        # Only maestro and model-setup changed for Opus and Sonnet 5.6. Restoring both gives 3db7b4d0...b00e.
        # Only model-setup changed for the opt-in Antigravity ACP route. Restoring it gives 78a14289...bc3f.
        # F7: every skill outside the router and doctor gains one frontmatter line,
        # `fallback_for_tools: [skill_view]`, which hides its index row; no body text
        # moved. Dropping that line reproduces 3db7b4d0...b00e. Re-derived from the producer.
        # F7 review: bodies that still told the model to call a retired tool (omh_search, omh_document_plan,
        # omh_hud, omh_route_answer, omh_team, omh_interact/omh_recommend) now give the path that still
        # exists; only research, web-research, source-finder, paper-learning, long-document-reading,
        # running-work-board, jev-route and oh-my-hermes move, and the pin before it was 905bbd5e...2285.
        # Merged with main: main's Opus/Sonnet 5.6 and Antigravity ACP text in maestro and model-setup plus
        # every F7 change above. Re-derived from the merged producer.
        # The visual-skill defect fixes (#4091) change only frontend, img-summary, show-reel, sprite-forge and
        # visual-qa; merged over every F7 change above and re-derived from the merged producer.
        # F7 fix 2: rules main's route block carried and no skill held move into dag-ulw, code-review,
        # plan, ultraperf, ultrawork and maestro (final review of 23f3f0596); only those six bodies move,
        # and the pin before it was 4fc7db75...a06e.
        # Last review of 08675b080: code-review's checklist line now lets a required last line follow the
        # Not checked list; only code-review moves, and the pin before it was 01fb6621...8fd8.
        # Then ultrawork's merge/continuity rule is reworded to fit the body ceiling (27,300 bytes); only
        # ultrawork moves, and the pin before it was d91c71da...9144.
        # The visual-skill defect fixes change only frontend, img-summary, show-reel, sprite-forge and
        # visual-qa. Restoring those five gives e8d6254c...199e.
        # Merged: main's bodies (the three design skills folded into two) plus every F7 change above; dropping the
        # `fallback_for_tools` line leaves only F7's fourteen edited bodies different from main's.
        # Re-derived from the merged producer.
        # `omh setup` asks nothing now: only model-setup's onboarding line moves. The pin before it was 06c3815a...42ab.
        # Only heretic's legacy body moved (the uncensor runbook and config-generator guidance);
        # Rebased on main: restoring heretic's body reproduces main's bb9a0a50...6a21.
        # repeated bytes stay at main's 86490.
        # terminal-theme's body joins the legacy set; dropping only that body reproduces ea859a68...8354.
        # Only terminal-theme names the themes that come with omher. Restoring its body reproduces 15b4be32...8792.
        # TypeScript coverage updates codegraph-refresh and codebase-uml only.
        # Restoring those bodies reproduces main's 0a213608...5a52.
        # The revised category recommendations move only model-setup.
        # Restoring its prior body reproduces 734990cb...8a2c.
        # Only codegraph-refresh and codebase-uml add JavaScript, Rust and Go (previously 6c5eae8c...3198).
        # Only lifecycle-growth and terminal-theme gained a local design reference.
        # Restoring those two bodies reproduces 0e234a3d...ca9b.
        # Only codegraph-refresh and codebase-uml add Dart, and the first names `omh codegraph status`.
        # Restoring those two bodies reproduces cc1cc7d3...d2ba.
        # DirectSDK setup changes only the model-setup body. Restoring it reproduces 3b6d2697...eb41.
        # Only codegraph-refresh and codebase-uml add C# and C/C++. Restoring them reproduces bbd237c5...873c.
        # Only codegraph-refresh and codebase-uml name tsconfig aliases and in-repository packages.
        # Restoring those two bodies reproduces 1406b6c0...8726.
        # Only model-setup adds Grok Build 0.1 to its superseded list. Restoring its prior body
        # reproduces 79d65129...73b9.
        self.assertEqual(_digest(legacy_hashes), '363bc6293bcc3fc1a5ff5ed31533a7eadb29ac31e5f1ad131d5dadc3fb0ae92a')
        legacy = _skill_context_cost_profile('full', legacy_templates, refs)
        current = _skill_context_cost_profile('full', templates, refs)
        # Main's search guidance adds 305; repro-audit's mandatory rails 1,943.
        # Main's search guidance adds 305. 124650 -> 126657: sprite-forge's
        # mandatory Workflow Lane (519) + Runtime Evidence (1446) = 1965, plus
        # 42 bytes of sibling reinforcement rails (+2007).
        # Merged with main: 126593 + 2007 = 128600, re-derived from the producer.
        # 128600 -> 128099: codebase-onboarding's own Completion Checklist and
        # Recovery Notes replace the planning-category defaults it repeated
        # (-501); swapping only that body back to main's restores 128600.
        # Skill-specific bail notes remove duplicate Recovery Notes; the measured count falls, with all ceilings unchanged.
        # 120488 -> 122431: systematic-review's mandatory Workflow Lane (497) + Runtime Evidence (1446) = 1943.
        # 122431 -> 124814: the render rail writes each sibling under its loadable label
        # (`omh-` or `ulw-` prefixed) in the sections bodies repeat; the ceilings keep their headroom.
        # 124814 -> 115494: the skill audit round's own Completion Checklist, Why and Recovery
        # lines replace the defaults those bodies repeated (itemized by lane at
        # FULL_PROFILE_SKILL_BODY_REPEATED_MEASURED_CHARS); the ceilings are re-derived there.
        # 115494 -> 114629: agent-debug states its own Why and Do Not Use When, and github-event-ops and
        # github-issue-intake their own Completion Checklists, in place of the feature-surface defaults those
        # bodies repeated (-865).
        # 114629 -> 92262: the lane line's sample of member names was the same text in every lane mate.
        # 92262 -> 83098: every body's reply-voice paragraph became one line pointing at the shared rail.
        # model-compression's Workflow Lane rail adds 341 to main's 83098.
        # 83439 -> 91443: the one reply line takes back the turn-ending rule (+276 in each repeated section).
        # 91443 -> 91785: skill-eval's Workflow Lane rail adds 342.
        # 91785 -> 93533: app-work-intake's Workflow Lane (342) and Runtime Evidence (1406) rails.
        # 93533 -> 92654: universal progressive disclosure for non-bespoke `omh-*` skills drops repeated
        # `Do Not Use When` defaults (-879).
        # 92654 -> 92996: merged with the bot-template branch, bot-template's Workflow Lane rail adds 342;
        # dropping only that body reproduces 92654.
        # 92996 -> 87572: the family-rail split drops the second skill-common-rail pointer from every
        # Runtime Evidence tail and the three shared operator-surface quality-bar lines; measured.
        # 87572 -> 87913: heretic's Workflow Lane rail adds 341; dropping only that body reproduces 87572.
        # 87913 -> 87866: the shorter shared search opening saves 47 repeated bytes.
        # 87866 -> 89388: mobile-pair's Workflow Lane (342) and Runtime Evidence (1180) rails; dropping only
        # that body reproduces 87866.
        # 89388 -> 88737: the tighter dynamic reply-language tail saves 651 repeated bytes.
        # 88737 -> 88729 (F7 review): the shared search opening says no `omh_search` helper ships instead of
        # offering it, 8 repeated bytes shorter; measured.
        # 88737 -> 86498: the shared rails of the three design skills folded into frontend and visual-qa.
        # Merged: both moves together, 88737 - 8 - 2239 = 86490; measured.
        # 86490 -> 88009: terminal-theme's Workflow Lane (360) and Runtime Evidence (1159) rails; dropping only
        # that body reproduces 86490.
        self.assertEqual(legacy['repeated']['bytes'], 88009)
        delta = current['repeated']['bytes'] - legacy['repeated']['bytes']
        self.assertEqual(delta, len(sections['Workflow Lane']) + len(sections['Runtime Evidence']))
        self.assertLessEqual(delta, REPEATED_DELTA_CAP)
        # 126,000 -> 127,943: repro-audit's 1,943 rails, bounded by its own test.
        # 126_000 -> 128_007: the same measured +2007 as above; no new headroom.
        # Merged with main: 126,000 + 1,943 + 2,007 = 129,950.
        # 129,950 -> 131,893: systematic-review's measured +1,943 rails.
        self.assertLess(current['repeated']['bytes'] - REPEATED_DELTA_CAP, 131_893)
        feature_refs = [t for t in refs if t.skill_name == FEATURE]
        self.assertEqual(len(feature_refs), 6)
        # 19397 -> 19800: the suspect-posting and interview-prep lines and real Korean questions
        # (measured 19,731 at the time; the cap keeps the headroom the other lines in this test carry).
        self.assertLessEqual(sum(len(t.content.encode()) for t in feature_refs), 19800)
        # 4039 -> 4164: procedure.md's Korean clarification questions were English text; real Korean
        # is three bytes a character (+125).
        self.assertLessEqual(max(len(t.content.encode()) for t in feature_refs), 4164)

    def test_hard_per_item_schema_and_injection_limits_do_not_move(self) -> None:
        # Career growth moves only the three catalog-total ratchets. Later
        # schema changes keep their own measured marginal caps; parked waits
        # are covered by test_per_turn_budgets, not funded from career slack.
        from omh.maintenance.drift import budget_metrics
        expected = {
            'skill_index_line_max_chars': 99,  # Word-boundary cut matching Hermes' clip_skill_description (-1).
            # DAG criteria disclose check, waived and the verification call (+284).
            # Paired checks (+94 for control, +268 for evidence), compact budget and todo guidance (-556).
            # The ultrabrain schema example now names the shorter Astra ID (-3).
            'plugin_tool_schema_chars': 41963,  # F7 retires twelve unused plugin tools (-23535). Before: dag strict_checks (+116), dag node contract forbidden/stop (+134), Parked DAG waits (+429), delegation backends (+245), six routing-recipe categories (+213), opt-in omh-lsp tools (+2187), opt-in lsp_diagnostics (+396), identity argument (+143), dag node role (+85), dag node owner (+70), dag node local (+37) less the route fallback sentence (-1), then the ultrabrain head in the route example (+5), then omh_dag goal criteria (+226), then the criteria parameter's keep-the-condition description (+95), said in the positive form (+8), then dag node read_only (+45), then the observation parameter's field descriptions and the home-override wording trimmed (-9616), then four tool descriptions said in fewer words (-1225), then unified identities: the omh_dag identity reference (+122), omh_delegate_route `attempt` and identity description (+303), omh_role directory and `identity` argument (+220), then omh_dag escalation (+224), then omh_dag carry_forward (+188), then omh_omher_terminal (+668), then the omh_dag node review_focus (+130), then omh_dag owner accepts a configured executor id (+65: pattern in place of the closed enum, on node and export owner), then the dag-ulw fast path: omh_dag define `fast` (+215) and batched settle `settles` (+379), then omh_memory consolidation `resolve` (+130). omh_ui (+531). Then omh_dag ready `node` for a parked node whose wait ended (+39). Then omh_memory verbatim/wing/room + tightened descriptions (-645). Then the review split: review-deep and review-wide in both category enums (+40). Then omh_dag local inference description (+145). Then omh_dag max_repair_cycles and strategy (+218).
            'pre_llm_call_context_chars_max': 4137,  # F7 fix 2 keeps the third lexical candidate (+61). F7 skill line names the decided route first (-11). F7 stops injecting the route hint (-1914). Before: The pi-family runtime rename (+6), the route-hint dedup (-154), then the console choices line (+409), then its ask-shape rule (+53), then tightened skill_candidate_line (-29).
            'pre_llm_call_context_fallback_chars_max': 5757,  # F7 fix 2 third lexical kept (+61). F7 decided-route-first skill line (-11). F7 route hint and retired-tool primer names (-1930). Before: The same rename (+6), the human-voice primer sentence (+116), the route-hint dedup (-154), then the console choices line (+409), then the mid-turn steer sentence (+117), then the ask-shape rule (+53), then tightened candidate line (-29) and primer scope (+4), then dynamic reply-language rule (-37).
            'awareness_primer_markdown_chars': 4170,  # Human-voice reply sentence (+110), full skill names in the checkpoint (+55), then loadable labels there (+49), on the card and cue lines (+239) and in the lane keys (+78), then the mid-turn steer line (+117).
            'awareness_primer_context_chars': 1677,  # The same sentence (+120), then the mid-turn steer line (+117).
            'awareness_workflow_context_chars_max': 1500,
            'role_context_chars_max': 2600,
            'full_capability_skill_item_chars_max': 9000,
            'standalone_capability_skill_item_chars_max': 2200,
            'full_profile_skill_body_chars': 1500000,  # Re-derived from 1348472 measured, +10%, up to the next 50,000 (itemized at FULL_PROFILE_SKILL_BODY_MEASURED_CHARS).
            'full_profile_skill_body_repeated_chars': 100000,  # Re-derived from 84569 measured, +10%, up to the next 10,000.
            'skill_density_filler_hits': 0,
        }
        metrics = {m.name: m for m in budget_metrics()}
        for name, limit in expected.items():
            with self.subTest(metric=name):
                self.assertEqual(metrics[name].limit, limit)
                self.assertLessEqual(metrics[name].live(), limit)


if __name__ == '__main__':
    unittest.main()
