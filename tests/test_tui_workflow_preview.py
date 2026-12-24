"""A workflow tint previews the visible request. It cannot authorize a turn."""
from __future__ import annotations

from dataclasses import replace
import unittest
from unittest.mock import patch

from _local_package import load_local_package

load_local_package()

from _delegation_state import PARENT, homes  # noqa: E402
from omh.tui.aura import AURA_RULE, PLAIN, DraftAura, draft_aura  # noqa: E402
from omh.tui.composer import Composer  # noqa: E402
from omh.tui.frame import RULE, build_frame  # noqa: E402
from omh.tui.style import COLOR_16, COLOR_256, NO_COLOR, TRUECOLOR  # noqa: E402
from omh.tui.theme import DEFAULT_THEME, without_colour, workflow_aura  # noqa: E402
from omh.tui.width import line_width  # noqa: E402
from test_dag_repair_budget_and_continuation import _write_settings  # noqa: E402
from test_tui_aura import frame_for, rows_of, styles_over, text_of  # noqa: E402
from test_tui_modes import make_app, type_text  # noqa: E402
from test_tui_muscle_memory import send  # noqa: E402


class WorkflowDraftTests(unittest.TestCase):
    def test_only_the_marker_is_painted_and_a_real_task_is_needed(self):
        for kind, marker, task in (
            ("agents", "/agents", "Review all three docs in parallel"),
            ("agents", "AGENTS:", "로그인 버그 고쳐줘"),
            ("agents", "agents", "Review the API and tests"),
            ("agents", "agents", "Review this"),
            ("agents", "agents", "API랑 테스트 병렬로 검토해줘"),
            ("agents", "/ulw-work", "Review the build"),
            ("agents", "ulw work", "Fix the tests"),
            ("dag", "DAG:", "Review the project"),
            ("persistent", "/persistent start", "Fix the build"),
            ("persistent", "/PERSISTENT background", "Test the login flow"),
            ("persistent", "/ulw-loop", "Fix the tests"),
        ):
            with self.subTest(marker=marker, task=task):
                text = f"  {marker} {task}"
                preview = draft_aura(text)
                self.assertEqual(preview.kind, kind)
                self.assertEqual(preview.ranges, ((2, 2 + len(marker)),))
                top, line, bottom = rows_of(frame_for(text))
                self.assertEqual(text_of(top), AURA_RULE * 80)
                self.assertEqual(text_of(bottom), AURA_RULE * 80)
                base, glint = workflow_aura(DEFAULT_THEME, kind)
                for rule in (top, bottom):
                    self.assertTrue(all(replace(span.style, gutter=False) in base + glint for span in rule))
                self.assertTrue(all(x in base + glint for x in styles_over(line, text_of(line), marker)))
                self.assertFalse(any(x in base + glint for x in styles_over(line, text_of(line), task)))

    def test_a_modes_slash_command_is_lit_as_soon_as_it_is_typed(self):
        # The owner (2026-12-24): `dag ulw` lit up alone while `/dag`, `/agents` and `/persistent` waited for a task.
        for kind, marker in (("dag", "/dag"), ("agents", "/agents"), ("persistent", "/persistent"),
                             ("dag", "/DAG"), ("persistent", "/persistent start"), ("persistent", "/persistent background")):
            for text in (marker, f"  {marker}", f"{marker}  "):
                for policy in ("natural", "explicit"):
                    with self.subTest(text=text, policy=policy):
                        at = text.index("/")
                        self.assertEqual(draft_aura(text, policy=policy), DraftAura(kind, ((at, at + len(marker)),)))
        for text in ("dag", "agents", "persistent", "/da", "/dags", "/agent", "/persisten", "/dag\n", "/agents\nx",
                     "say /dag", "docs/dag", "DAG:", "Agents:", "`/dag`"):
            with self.subTest(text=text):
                self.assertEqual(draft_aura(text), PLAIN)

    def test_it_stays_lit_letter_by_letter_into_a_task_and_goes_out_on_a_control(self):
        for text, first in (("/dag Fix the build", 4), ("/agents Fix the build", 7), ("/persistent start Fix the build", 11),
                            ("/persistent background Fix the build", 11)):
            for end in range(first, len(text) + 1):
                with self.subTest(text=text[:end]):
                    self.assertNotEqual(draft_aura(text[:end]), PLAIN)
        for text in ("/persistent stop", "/persistent status", "/persistent pause", "/persistent resume", "/persistent help",
                     "/dag status", "/agents list"):
            with self.subTest(text=text):
                self.assertEqual(draft_aura(text), PLAIN)

    def test_a_profile_with_persistent_mode_off_leaves_its_command_plain(self):
        for text in ("/persistent", "/persistent start"):
            self.assertEqual(draft_aura(text, policy="off"), PLAIN)
        self.assertEqual(draft_aura("/dag", policy="off").kind, "dag")

    def test_lookups_examples_negation_and_prose_are_quiet(self):
        for text in (
            "Agents:", "agents", "/agents list", "/agents 20261212_120000_a12b",
            "agents are helpful", "agents run in parallel", "Agents: what are you doing?",
            "Agents: why are these failing", "agents 사용법을 알려줘", "agents 실행하지 말아줘",
            "agents please", "agents please explain how this works", "Agents: can you explain the difference",
            "agents review docs by default", "Agents: 설명 좀 해줘", "agents run in the background",
            "Agents: vs persistent", "agents review the tests, not now", "agents run status", "/agents start",
            "agents 설정을 설명해줘", "agents 설정을 알려 주세요", "agents 검토하되 아직 시작하지 마",
            "agents review the docs, but do not start yet", "Agents: Review the code, don’t run it yet",
            "agents 실행 상태 보여줘", "Agents: do not run", "Agents: 이거 하지마",
            "/agents --help", "/agents\nFix the tests", "/agents status", "/agents stop",
            "/agents Review the API?", "agents.md", "src/agents/index", "my-agents review this",
            "How do I use agents to build this?", "Compare Agents and Persistent", "Use `/agents fix it`",
            "> Agents: Fix the test", "`Agents: Fix the test`", "Agents: `build the app`",
            "persistent",
            "/persistent help", "/persistent pause", "/persistent stop", "/persistent resume",
            "/persistent status t_ffff", "/persistent start What does this do?", "/persistent start help",
            "/persistent start 하지 마", "/persistent start `Fix the tests`", "/ulw-loop background Fix it",
            "persistent background fix the project", "persistent failures in the build", "persistent status",
            "I saw /persistent start Fix the tests", "persistent start what is the difference?",
            "persistent start 실행하지 마", "persistent start help", "persistent mode 설명해줘",
            "persistent 언제까지 해줘", "/persistent start show the status", "persistent start please",
            "persistent 작업 취소해줘", "persistent 상태 알려줘", "persistent 사용법을 알려줘",
            "persistent vs agents", "persistent start do not run", "끝날 때까지 계속해줘 라고 말해줘",
        ):
            for policy in ("natural", "explicit"):
                with self.subTest(text=text, policy=policy):
                    self.assertEqual(draft_aura(text, policy=policy), PLAIN)

    def test_persistent_requires_the_existing_opt_in_or_an_armed_objective(self):
        for text in ("persistent fix the build", "persistent start Fix the build", "persistent 테스트 수정해줘",
                     "Fix the build and keep working until all tests pass", "끝날 때까지 계속해줘",
                     "Don't stop until all tests pass", "最後まで続けて", "请一直执行直到完成"):
            with self.subTest(text=text):
                self.assertEqual(draft_aura(text, policy="natural").kind, "persistent")
                self.assertEqual(draft_aura(text), PLAIN)
                self.assertEqual(draft_aura(text, policy="off"), PLAIN)
        for text in ("/persistent start Fix tests", "/ulw-loop Fix tests", "/persistent background Fix tests"):
            self.assertEqual(draft_aura(text, policy="off"), PLAIN)
        self.assertEqual(draft_aura("Fix the build", armed=True).kind, "persistent")
        for text in ("", "/persistent stop", "!echo x", "What is the mode?", "/agents list", "please", "run failed", "안녕"):
            self.assertEqual(draft_aura(text, armed=True), PLAIN)

    def test_parallel_glints_and_continuous_return_path_survive_narrow_layouts(self):
        for text, kind in (("Agents: Fix the tests", "agents"), ("/persistent start Fix the tests", "persistent")):
            base, glint = workflow_aura(DEFAULT_THEME, kind)
            a, _, b = rows_of(frame_for(text, aura=0, cols=96))
            self.assertNotEqual(a, rows_of(frame_for(text, aura=2, cols=96))[0])
            if kind == "agents":
                self.assertEqual(a, b)
                self.assertEqual(sum(replace(s.style, gutter=False) in glint and
                                     (not i or replace(a[i-1].style, gutter=False) not in glint)
                                     for i, s in enumerate(a)), 3)
            else:
                self.assertNotEqual(a, b)
                self.assertTrue(all(replace(s.style, gutter=False) in base for s in b))
                later = rows_of(frame_for(text, aura=24, cols=96))[2]
                self.assertTrue(any(replace(s.style, gutter=False) in glint for s in later))
            for width in (1, 12, 38, 80):
                comp = Composer(text=text + " 🧑‍💻 한글", caret=len(text))
                opts = dict(cols=width, rows=24, composer=comp, info=())
                tinted = build_frame(**opts)
                plain = build_frame(**opts, preview=PLAIN)
                self.assertEqual(tinted.cursor, plain.cursor)
                self.assertEqual([line_width(line) for line in tinted.lines], [line_width(line) for line in plain.lines])
                self.assertEqual([text_of(line).replace(AURA_RULE, RULE) for line in tinted.lines],
                                 [text_of(line) for line in plain.lines])

    def test_idle_ticks_and_visibility_follow_the_same_preview(self):
        app, client = make_app(environ={"COLORTERM": "truecolor"})
        app.motion, app.color_depth = True, TRUECOLOR
        type_text(app, "agents")
        self.assertFalse(app._aura_live())
        type_text(app, " Review the docs")
        self.assertTrue(app._aura_live())
        app._render()
        with patch("omh.tui.composer.draft_aura", side_effect=AssertionError("reparsed an idle draft")), \
                patch("omh.tui.persistent_mode.persistent_input.policy", side_effect=AssertionError("read config")):
            for _ in range(5):
                self.assertTrue(app._aura_live())
                app._render()
        self.assertEqual(client.calls, [])
        app.suggested_input = app.composer.text
        self.assertFalse(app._aura_live())
        app.suggested_input = ""
        app.list_selected = "main"
        self.assertFalse(app._aura_live())
        app.list_selected = None
        app.composer.masked = True
        self.assertFalse(app._aura_live())
        app.composer.masked = False
        app.composer.pastes["[Pasted text]"] = "work"
        self.assertFalse(app._aura_live())
        app.composer.pastes.clear()
        self.assertTrue(app._aura_live())
        app.composer.text = "agents status"
        self.assertFalse(app._aura_live())

    def test_colour_controls_keep_the_mark_and_disable_animation(self):
        for text in ("Agents: Review the changes", "/persistent start Fix the tests"):
            for depth in (COLOR_256, COLOR_16, NO_COLOR):
                theme = without_colour(DEFAULT_THEME) if depth == NO_COLOR else DEFAULT_THEME
                top = rows_of(frame_for(text, theme=theme, depth=depth))[0]
                self.assertTrue(all(x.style.bold and x.style.depth == depth for x in top))
                if depth == NO_COLOR:
                    self.assertTrue(all("38;" not in x.style.sgr() and "48;" not in x.style.sgr() for x in top))
                app, _ = make_app()
                app.color_depth = depth
                app.composer.text = text
                self.assertFalse(app._aura_live())
            app.motion, app.color_depth = False, TRUECOLOR
            self.assertFalse(app._aura_live())

    def test_arming_and_stopping_clear_the_same_natural_draft_without_dispatch(self):
        with homes() as home:
            app, client = make_app(environ={"OMH_HOME": str(home.omh), "HERMES_HOME": str(home.hermes),
                                            "COLORTERM": "truecolor"})
            app._adopt_stored(PARENT)
            send(app, "/persistent start")
            self.assertEqual(app.persistent.state, "armed")
            self.assertEqual(text_of(app._persistent_line(120)),
                             "○ Persistent armed  your next message is the objective · /persistent stop cancels")
            type_text(app, "Fix the failing tests and verify the build")
            self.assertEqual(app._composer_preview().kind, "persistent")
            app.composer.text = ""
            send(app, "/persistent stop")
            self.assertIsNone(app._persistent_line(120))
            type_text(app, "Fix the failing tests and verify the build")
            self.assertEqual(app._composer_preview(), PLAIN)
            self.assertEqual(client.calls, [])

    def test_natural_policy_is_loaded_outside_animation_and_rechecked_at_send(self):
        with homes() as home:
            _write_settings(home, persistent_mode="natural")
            app, _ = make_app(environ={"OMH_HOME": str(home.omh), "HERMES_HOME": str(home.hermes)})
            app._adopt_stored(PARENT)
            app.composer.text = "끝날 때까지 계속해줘"
            self.assertEqual(app._composer_preview().kind, "persistent")
            _write_settings(home, persistent_mode="off")
            app._submit(app.composer.text)
            self.assertIsNone(app.persistent)
            self.assertEqual(app._composer_preview(), PLAIN)
