"""The launch looks and the launch card.

A fresh session's launch draws the logo and the banner in the launch look in use
(spectrum unless one is saved under the OMH home), and the launch card in the
live region under them: the session, the skills Hermes has (regrouped by OMH's
capability family) and the first keys, fitted to the rows above the composer.
The card grows as `session.info` and `session.list` answer (until Hermes names
its skills, the last launch's are drawn marked last-known), goes to scrollback
above the first prompt, and comes back with a full redraw of the whole session.
`/theme` alone opens a picker that previews each look on the logo and the card;
Enter keeps the highlighted one (saved beside the theme), Esc puts the one in
use back, a click moves the highlight, and `/theme <look>` keeps one at once.
"""

from __future__ import annotations

from dataclasses import replace
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from _tui_lines import line_text
from test_tui_app import FakePoller, ScriptedTerminal
from test_tui_modes import SID, RecordingClient
from test_tui_theme import contrast
from omh.skin_pack import (
    SKIN_THEMES,
    THEME_STORE_SCHEMA,
    default_theme,
    read_launch_choice,
    read_theme_choice,
    theme_for_name,
    theme_store_path,
    write_launch_choice,
    write_theme_choice,
)
from omh.tui.app import CARD_KEPT, CARD_LIVE, CARD_NONE, CLEAR_SCREEN_AND_SCROLLBACK, LAUNCH_UNKNOWN_NOTICE, App
from omh.tui.gateway import Event, Response
from omh.tui.keys import BUTTON_LEFT, CHAR, DOWN, ENTER, ESCAPE, UP, Key, Mouse
from omh.tui.launch_card import (
    KEYS,
    SNAPSHOT_LIMIT,
    SNAPSHOT_SCHEMA,
    TILES_STACK_BELOW,
    Facts,
    Paint,
    boxed,
    family_members,
    grid,
    launch_card,
    read_snapshot,
    skill_rows,
    snapshot_path,
    write_snapshot,
)
from omh.tui.shortcuts import SHORTCUTS
from omh.tui.style import NO_COLOR, Span
from omh.tui.theme import (
    DEFAULT_LAUNCH,
    LAUNCH_PALETTES,
    LAUNCH_PRESETS,
    build_theme,
    launch_palette,
    launch_styles,
    with_launch_look,
)
from omh.tui.width import line_width

MEMBERS = (("plan", ("omh-plan", "dag-ulw", "ulw-plan")), ("ship", ("omh-code-review", "omh-backend")))
SKILLS = {"general": ["omh-plan", "dag-ulw", "ulw-plan", "ulw-work", "omh-code-review", "omh-backend", "omh-lone"],
          "devops": ["docker"], "creative": ["poem", "omh-backend"]}
LAST = {"sessions": [{"id": "20261022_121251_cf45f40d", "title": "Check the proactive alerts", "message_count": 14}]}


def paint(look: str = DEFAULT_LAUNCH, background: str = "#0E151E") -> Paint:
    theme = build_theme(default_theme(), background)
    return Paint(theme, launch_styles(default_theme(), background, launch_palette(look, background)))


def texts(lines) -> list[str]:
    return [line_text(line) for line in lines]


class StartClient(RecordingClient):
    shared = False
    profile: str | None = None  # the `profile_name` session.create's info carries; None: no such key
    skills: dict | None = None  # the `skills` session.create's info carries (a shared gateway's names them all)

    def call(self, method: str, params: dict, timeout: float = 30.0) -> dict:
        self.calls.append((method, params))
        info = {"model": "openai/gpt-6.1-sol", "cwd": "/p"}
        if self.profile is not None:
            info["profile_name"] = self.profile
        if self.skills is not None:
            info["skills"] = self.skills
        return {"session_id": SID, "stored_session_id": "stored-1", "info": info,
                **({"subscription_id": "sub-1"} if self.shared else {})}


class Launched:
    """A launched app on a scripted terminal, its OMH home a temporary directory."""

    def __init__(self, rows: int = 42, cols: int = 150, look: str | None = None, env: dict | None = None,
                 profile: str | None = None, skills: dict | None = None, shared: bool = False) -> None:
        self.home = Path(tempfile.mkdtemp(prefix="omh-launch-test-")) / ".omh"
        if look is not None:
            write_launch_choice(self.home, look)
        self.client = StartClient()
        self.client.profile = profile
        self.client.skills = skills
        self.client.shared = shared
        # OMH_TUI_MOUSE=0: reports only while the /theme picker takes clicks (`tests/test_tui_main_mouse.py` has the rest).
        self.app = App(ScriptedTerminal(rows, cols), self.client,
                       {"OMH_HOME": str(self.home), "OMH_TUI_MOUSE": "0", **(env or {})},
                       poller=FakePoller())  # type: ignore[arg-type]
        now = self.app.clock()
        self.app.clock = lambda: now  # a slow machine does not run into the card's 5 seconds of waiting
        self.app.startup()  # as `_run` starts it: the session, then the background, then the cleared screen
        self.app.adopt_background("#0E151E", {})
        self.app.clear_launch_screen(1)

    def answer(self, method: str, result: dict) -> None:
        number = next(index for index, (name, _params) in enumerate(self.client.calls, 1) if name == method)
        self.app._on_response(Response(number, result, None))

    def info(self, skills: dict | None = None) -> None:
        """Hermes' full session info; it names the profile session.create named, when that named one."""
        named = {"profile_name": self.client.profile} if self.client.profile is not None else {}
        self.app._on_event(Event("session.info", SID, {"model": "openai/gpt-6.1-sol", "skills": SKILLS if skills is None else skills,
                                                       **named}))

    def screen(self) -> list[str]:
        self.app._render()
        return self.app.terminal.screen.lines()  # type: ignore[attr-defined]

    def everything(self) -> list[str]:
        self.app._render()
        screen = self.app.terminal.screen  # type: ignore[attr-defined]
        return screen.history() + screen.lines()

    def press(self, *keys) -> None:
        for key in keys:
            self.app._on_input(key if isinstance(key, Key | Mouse) else Key(CHAR, key))


class StoreTests(unittest.TestCase):
    def test_the_launch_look_is_saved_beside_the_theme_and_neither_write_drops_the_other(self) -> None:
        home = Path(tempfile.mkdtemp()) / ".omh"
        write_theme_choice(home, theme_for_name("amber"))
        write_launch_choice(home, "violet")
        self.assertEqual(read_launch_choice(home), "violet")
        self.assertEqual(read_theme_choice(home).short_name, "amber")
        write_theme_choice(home, theme_for_name("mono"))
        self.assertEqual(read_launch_choice(home), "violet")
        record = json.loads(theme_store_path(home).read_text(encoding="utf-8"))
        self.assertEqual(record, {"schema_version": THEME_STORE_SCHEMA, "theme": "mono", "launch": "violet"})

    def test_nothing_saved_or_another_schema_reads_as_no_launch_look(self) -> None:
        home = Path(tempfile.mkdtemp()) / ".omh"
        self.assertIsNone(read_launch_choice(home))
        theme_store_path(home).parent.mkdir(parents=True)
        theme_store_path(home).write_text(json.dumps({"schema_version": "other/v9", "launch": "gold"}), encoding="utf-8")
        self.assertIsNone(read_launch_choice(home))


class PaletteTests(unittest.TestCase):
    def test_every_looks_card_colours_reach_their_floors_on_dark_and_light(self) -> None:
        for look in LAUNCH_PRESETS:
            for background in ("#0E151E", "#0D1117", "#FFFFFF", "#F6F8FA"):
                with self.subTest(look=look, background=background):
                    styles = launch_styles(default_theme(), background, launch_palette(look, background))
                    self.assertGreaterEqual(contrast(styles.brand.fg, background), 4.5)
                    self.assertGreaterEqual(contrast(styles.label.fg, background), 4.5)
                    self.assertGreaterEqual(contrast(styles.edge.fg, background), 3.0)

    def test_spectrum_draws_the_composer_rules_in_a_muted_violet(self) -> None:
        # Owner, 2026-11-02: the rules above and below the composer in violet, not grey.
        skin = default_theme()
        theme = with_launch_look(build_theme(skin, "#0A0E14"), skin, "#0A0E14", "spectrum")
        self.assertEqual(theme.rule.fg, "#6E5A9E")
        light = with_launch_look(build_theme(skin, "#FFFFFF"), skin, "#FFFFFF", "spectrum")
        red, green, blue = (int(light.rule.fg[at:at + 2], 16) for at in (1, 3, 5))
        self.assertGreater(blue, green)  # still a violet once lifted for a light ground
        self.assertGreater(red, green)

    def test_spectrum_is_the_default_and_the_first_look(self) -> None:
        self.assertEqual(DEFAULT_LAUNCH, "spectrum")
        self.assertEqual(LAUNCH_PRESETS,
                         ("spectrum", "violet", "gold", "graphite", "sakura", "moonlit", "aurora", "ember", "kanagawa-wave",
                          "desktop-navy"))
        self.assertEqual(set(LAUNCH_PALETTES), set(LAUNCH_PRESETS))

    def test_no_theme_shares_a_name_with_a_look(self) -> None:
        # `/theme <name>` tries the looks first: a theme named as a look could never be applied to the session.
        names = {name for theme in SKIN_THEMES for name in (theme.short_name, theme.skin_name)}
        self.assertEqual(names & set(LAUNCH_PRESETS), set())


class SkillRowTests(unittest.TestCase):
    def test_omh_skills_regroup_by_family_with_the_ulw_lanes_first_and_hermes_own_by_category(self) -> None:
        rows = skill_rows(SKILLS, members=lambda: MEMBERS)
        self.assertEqual(rows.groups, (("ulw", ("dag-ulw", "ulw-plan")), ("plan", ("omh-plan",)),
                                       ("ship", ("omh-code-review", "omh-backend")),
                                       ("other", ("ulw-work", "omh-lone"))))
        self.assertEqual((rows.omh, rows.hermes, rows.hermes_categories), (7, 2, ("creative", "devops")))

    def test_an_installed_generation_s_role_directories_still_regroup_as_omh(self) -> None:
        # An installed generation files its skills under role directories (`guide/omh-plan/SKILL.md`), so Hermes
        # names them by those categories, not `general`. The card regroups them by name and keeps those categories
        # off the hermes row.
        installed = {"guide": ["omh-plan", "omh-lone"], "planner": ["dag-ulw", "ulw-plan"],
                     "reviewer": ["omh-code-review"], "devops": ["docker"], "creative": ["poem"]}
        rows = skill_rows(installed, members=lambda: MEMBERS)
        self.assertEqual(rows.groups, (("ulw", ("dag-ulw", "ulw-plan")), ("plan", ("omh-plan",)),
                                       ("ship", ("omh-code-review",)), ("other", ("omh-lone",))))
        self.assertEqual((rows.omh, rows.hermes, rows.hermes_categories), (5, 2, ("creative", "devops")))
        card = texts(launch_card(DEFAULT_LAUNCH, CardTests.FACTS, paint(), 150, 40, rows))
        self.assertTrue([row for row in card if "flows    DAG" in row], card)
        self.assertTrue([row for row in card if "hermes   creative" in row], card)

    def test_launch_names_are_public_but_the_cached_installation_ids_stay_intact(self) -> None:
        installed = ("dag-ulw", "ulw-work", "ulw-loop", "ulw-plan")
        rows = skill_rows({"guide": installed}, members=lambda: (("ship", installed),))
        self.assertEqual(rows.groups, (("ulw", installed),))
        line = " ".join(texts(grid(rows.groups, 140, 1, paint()))[0].split())
        self.assertEqual(line, "flows DAG Agents Persistent ulw-plan")

    def test_names_show_whole_in_columns_and_a_full_group_ends_with_how_many_more(self) -> None:
        names = ("omh-a-name-wider-than-one-column-x",) + tuple(f"omh-skill-number-{index}" for index in range(30))
        rows = texts(grid([("plan", names)], 120, 2, paint()))
        self.assertEqual(len(rows), 2)
        self.assertTrue(rows[0].startswith("plan     omh-a-name-wider-than-one-column-x  "))  # it spans two columns
        self.assertTrue(rows[1].rstrip().endswith("more"))
        self.assertNotIn("…", "".join(rows))
        self.assertEqual({line_width(line) for line in grid([("plan", names)], 120, 2, paint())}, {120})

    def test_every_family_is_named_as_the_catalog_names_it_and_every_look_draws_the_same_card(self) -> None:
        # The card names skills through `omh.catalogs.skill_display_names`, not the skill catalog's package: the
        # catalog's own path, over the families' producer rather than the sidecar, must give the same names and card.
        from omh.capabilities.families import capability_family_projection
        from omh.skills.catalog import omh_skill_display_name
        from omh.tui.launch_card import FAMILIES

        families = {family["id"]: family for family in capability_family_projection()["families"]}
        catalog = tuple((label, tuple(omh_skill_display_name(name) for name in families[family]["primary_workflows"]))
                        for family, label in FAMILIES)
        self.assertEqual(family_members(), catalog)
        self.assertTrue(all(names for _label, names in catalog))
        installed = {"general": [name for _label, names in catalog for name in names], "devops": ["docker"]}
        ours, theirs = skill_rows(installed), skill_rows(installed, members=lambda: catalog)
        self.assertEqual(ours, theirs)
        for look in LAUNCH_PRESETS:
            for width, room in ((150, 40), (120, 30), (100, 12)):
                with self.subTest(look=look, width=width, room=room):
                    self.assertEqual(launch_card(look, CardTests.FACTS, paint(look), width, room, ours),
                                     launch_card(look, CardTests.FACTS, paint(look), width, room, theirs))


class CardTests(unittest.TestCase):
    FACTS = Facts(model="openai/gpt-6.1-sol", effort="high", session="20261023_000000_aaaaaaaa",
                  last_title="Check the proactive alerts", last_id="20261022_121251_cf45f40d", last_count=14)

    def test_every_look_fits_the_rows_it_is_given_and_its_width(self) -> None:
        skills = skill_rows(SKILLS, members=lambda: MEMBERS)
        for look in LAUNCH_PRESETS:
            for width, room in ((150, 30), (100, 18), (100, 12), (60, 9)):
                with self.subTest(look=look, width=width, room=room):
                    card = launch_card(look, self.FACTS, paint(look), width, room, skills)
                    self.assertTrue(card)
                    self.assertLessEqual(len(card), room)
                    self.assertTrue(all(line_width(line) <= width for line in card))

    def test_past_every_boxed_form_the_last_session_keeps_its_row(self) -> None:
        (row,) = texts(launch_card("violet", self.FACTS, paint("violet"), 100, 1, None))
        self.assertIn("Check the proactive alerts", row)
        self.assertIn("/resume 20261022_121251_cf45f40d", row)
        self.assertEqual(launch_card("violet", Facts("m", "", ""), paint("violet"), 100, 1, None), [])

    def test_a_narrow_last_session_row_never_cuts_a_slash_command(self) -> None:
        for width in range(1, 40):
            with self.subTest(width=width):
                row, = launch_card("spectrum", self.FACTS, paint("spectrum"), width, 1)
                self.assertLessEqual(line_width(row), width)
                if "/" in line_text(row):
                    self.assertIn("/resume", line_text(row))

    def test_long_session_keys_never_turn_into_partial_resume_commands(self) -> None:
        facts = Facts("claude-opus-5-6", "high", "local-" + "a" * 64,
                      last_title="지난 그래픽 작업", last_id="local-" + "b" * 64, last_count=20)
        for look in LAUNCH_PRESETS:
            for cols, room in ((80, 25), (104, 3), (120, 26)):
                with self.subTest(look=look, cols=cols, room=room):
                    rows = texts(launch_card(look, facts, paint(look), cols, room))
                    rendered = "\n".join(rows)
                    self.assertIn(facts.last_title, rendered)
                    self.assertIn("/resume", rendered)
                    self.assertNotIn("/resume local-", rendered)
                    self.assertNotIn(facts.session, rendered)

    def test_each_look_has_its_own_layout(self) -> None:
        skills = skill_rows(SKILLS, members=lambda: MEMBERS)
        first = {look: texts(launch_card(look, self.FACTS, paint(look), 120, 30, skills))[0] for look in LAUNCH_PRESETS}
        self.assertTrue(first["spectrum"].startswith("╭─ session"))  # a box per section
        self.assertTrue(first["violet"].startswith("╭─ gpt-6.1-sol"))  # one box, the model in its edge
        self.assertTrue(first["gold"].startswith("╭─ gpt-6.1-sol"))
        self.assertTrue(first["graphite"].startswith("── gpt-6.1-sol"))  # rules, no side edges
        gold = texts(launch_card("gold", self.FACTS, paint("gold"), 120, 30, skills))
        self.assertTrue(any("│  skills" in line for line in gold))  # two columns, a rule between them
        self.assertFalse(any(line.startswith("│") for line in texts(launch_card("graphite", self.FACTS,
                                                                                 paint("graphite"), 120, 30, skills))))


class LaunchTests(unittest.TestCase):
    def test_the_card_is_drawn_under_the_banner_and_grows_when_the_skills_arrive_late(self) -> None:
        run = Launched()
        screen = run.screen()
        banner = next(index for index, line in enumerate(screen) if line.startswith("⚚ OH-MY-HERMES"))
        self.assertTrue(screen[banner + 2].startswith("╭─ session"), screen)
        self.assertIn("skills loading…", "\n".join(screen))
        run.info()
        screen = "\n".join(run.screen())
        self.assertNotIn("loading…", screen)
        self.assertIn("DAG", screen)
        self.assertIn("hermes   creative", screen)
        # Every skill is found by typing / (the completion menu); Hermes' /skills only prints its help here.
        self.assertIn("type / to find one", screen)
        self.assertNotIn("/skills", screen)
        self.assertEqual(run.app.card_state, CARD_LIVE)

    def test_a_shared_create_can_be_the_only_report_even_when_empty(self) -> None:
        run = Launched(skills={}, shared=True)
        screen = "\n".join(run.screen())
        self.assertIn("none reported", screen)
        self.assertNotIn("0 installed", screen)
        self.assertNotIn("stale path", screen)
        run.info()
        self.assertIn("DAG", "\n".join(run.screen()))

    def test_missing_or_malformed_skills_settle_in_every_look_and_late_info_still_works(self) -> None:
        run = Launched()
        for skills in (None, [], {"general": "bad"}, {"general": [None]}, {"general": [""]}):
            run.app._on_event(Event("session.info", SID, {"skills": skills}))
        due = run.app.skills_due
        self.assertIsNotNone(due)
        run.app.clock = lambda: due
        run.app.dirty = False
        run.app._expire_calls()
        self.assertTrue(run.app.dirty)
        for look in LAUNCH_PRESETS:
            with self.subTest(look=look):
                run.app.launch_look = look
                for room in (3, 30):
                    rows = run.app._card_lines(100, room)
                    self.assertIn("unavailable", "\n".join(texts(rows)))
                    self.assertTrue(all(line_width(line) <= 100 for line in rows))
                self.assertIn("unavailable", "\n".join(texts(run.app._launch_preview(100))))
        run.info()
        self.assertIn("DAG", "\n".join(run.screen()))

    def test_the_first_prompt_does_not_freeze_a_loading_message_in_scrollback(self) -> None:
        run = Launched()
        run.screen()
        run.app._submit_prompt("hello")
        self.assertNotIn("loading…", "\n".join(run.everything()))
        self.assertEqual(run.app.card_state, CARD_KEPT)

    def test_late_skills_and_catalog_update_the_preview_but_not_scrollback_on_resize(self) -> None:
        run = Launched(env={"HERMES_HOME": HERMES}, profile="default")
        run.screen()
        run.app._submit_prompt("hello")
        before = next(line for line in run.screen() if "skills unavailable" in line)
        for report, expected in (("empty", "none reported"), ("catalog", "2 commands"), ("list", "installed")):
            with self.subTest(report=report):
                if report == "catalog":
                    run.answer("commands.catalog", {"skill_count": 2})
                else:
                    run.info({} if report == "empty" else SKILLS)
                self.assertIn(expected, "\n".join(texts(run.app._launch_preview(100))))
                run.app._on_resize()
                settled = run.app.redraw_at
                run.app.clock = lambda: settled
                run.app._redraw_when_settled()
                self.assertIn(before, run.screen())
        self.assertEqual(kept(run.home), replace(skill_rows(SKILLS), last_known=True))
        narrower = run.app._card_lines(80, run.app.card_room)
        self.assertIn("skills unavailable", "\n".join(texts(narrower)))
        self.assertTrue(all(line_width(line) <= 80 for line in narrower))

    def test_the_catalog_can_report_commands_but_never_an_installed_count(self) -> None:
        for warning, expected in (("", "2 commands"), ("skill discovery unavailable", "unavailable")):
            with self.subTest(warning=warning):
                run = Launched(env={"HERMES_HOME": HERMES}, profile="default")
                run.answer("commands.catalog", {"skill_count": 2, "warning": warning})
                due = run.app.skills_due
                run.app.clock = lambda: due
                run.app._expire_calls()
                screen = "\n".join(run.screen())
                self.assertIn(expected, screen)
                self.assertNotIn("2 installed", screen)
                self.assertIsNone(kept(run.home))
                run.info({})
                self.assertIn("none reported" if warning else expected, "\n".join(run.screen()))
                run.info()
                self.assertIn("DAG", "\n".join(run.screen()))

    def test_the_last_session_goes_into_the_card_instead_of_a_notice(self) -> None:
        run = Launched()
        run.answer("session.list", LAST)
        screen = "\n".join(run.screen())
        self.assertIn("/resume 20261022_121251_cf45f40d", screen)
        self.assertNotIn("last session:", screen)  # the notice it replaces
        self.assertEqual(run.app.transcript.blocks, [])

    def test_the_card_never_reaches_the_composer(self) -> None:
        for look in LAUNCH_PRESETS:
            for rows, cols in ((42, 150), (30, 100)):
                with self.subTest(look=look, rows=rows, cols=cols):
                    run = Launched(rows, cols, look=look)
                    run.info({"general": [name for _label, names in family_members() for name in names],
                              **{key: value for key, value in SKILLS.items() if key != "general"}})
                    run.answer("session.list", LAST)
                    screen = run.screen()
                    prompt = next(index for index, line in enumerate(screen) if line.startswith("❯"))
                    rule = prompt - 1
                    self.assertTrue(screen[rule].startswith("────"), screen)
                    drawn = [index for index, line in enumerate(screen[:rule]) if line.strip()]
                    self.assertLess(max(drawn), rule - 1, screen)  # a blank row at least between the card and it
                    self.assertEqual(len(screen), rows)

    def test_the_first_prompt_keeps_the_card_above_it_and_a_full_redraw_prints_it_again(self) -> None:
        run = Launched()
        run.info()
        run.screen()
        run.app._submit_prompt("hello")
        for moment in ("sent", "redrawn"):
            screen = run.screen()
            with self.subTest(moment=moment):
                self.assertEqual(run.app.card_state, CARD_KEPT)
                self.assertEqual(sum(line.startswith("╭─ session") for line in screen), 1, screen)
                card = next(index for index, line in enumerate(screen) if line.startswith("╭─ session"))
                banner = next(index for index, line in enumerate(screen) if line.startswith("⚚ OH-MY-HERMES"))
                prompt = next(index for index, line in enumerate(screen) if "hello" in line)
                self.assertLess(banner, card)
                self.assertLess(card, prompt)
            run.app._full_redraw()

    def test_a_resumed_session_has_no_card(self) -> None:
        run = Launched(env={"HERMES_TUI_RESUME": "stored-1"})
        run.info()
        self.assertEqual(run.app.card_state, CARD_NONE)
        self.assertNotIn("╭─ session", "\n".join(run.screen()))

    def test_the_saved_look_draws_the_logo_and_the_card(self) -> None:
        run = Launched(look="violet")
        run.info()
        screen = run.screen()
        self.assertTrue(any(line.startswith("╭─ gpt-6.1-sol") for line in screen), screen)
        writes = "".join(run.app.terminal.writes)  # type: ignore[attr-defined]
        r, g, b = (int(LAUNCH_PALETTES["violet"][0].faces[2][i : i + 2], 16) for i in (1, 3, 5))
        self.assertIn(f"38;2;{r};{g};{b}", writes)  # the logo's third row in violet's ramp

    def test_a_saved_look_is_read_whatever_its_case(self) -> None:
        home = Path(tempfile.mkdtemp()) / ".omh"
        theme_store_path(home).parent.mkdir(parents=True)
        theme_store_path(home).write_text(json.dumps({"schema_version": THEME_STORE_SCHEMA, "launch": "GRAPHITE"}),
                                          encoding="utf-8")
        run = Launched(env={"OMH_HOME": str(home)})
        self.assertEqual(run.app.launch_look, "graphite")
        self.assertEqual(run.app.transcript.blocks, [])  # no unknown-look notice
        run.app._theme("graphite")
        self.assertEqual(json.loads(theme_store_path(home).read_text(encoding="utf-8"))["launch"], "graphite")

    def test_a_saved_look_omh_does_not_have_says_so_once_and_spectrum_is_used(self) -> None:
        run = Launched(look="neon")
        self.assertEqual(run.app.launch_look, "spectrum")
        said = [getattr(block, "text", "") for block in run.app.transcript.blocks]
        self.assertEqual(said, [LAUNCH_UNKNOWN_NOTICE.format(name="neon", path=theme_store_path(run.home))])

    def test_no_color_draws_the_logo_banner_and_card_without_colour(self) -> None:
        run = Launched(env={"NO_COLOR": "1"})
        run.info()
        run.screen()
        writes = "".join(run.app.terminal.writes)  # type: ignore[attr-defined]
        self.assertNotIn("38;2;", writes)
        self.assertNotIn("38;5;", writes)
        self.assertEqual(run.app._launch_paint().look.brand.depth, NO_COLOR)
        self.assertTrue(run.app._launch_paint().look.brand.bold)


HERMES = "/home/one/.hermes"  # the Hermes home a snapshot test launches on


def kept(home: Path, hermes_home: str = HERMES, profile: str = "default"):
    return read_snapshot(home, hermes_home, profile)


def relaunch(first: "Launched", hermes_home: str = HERMES, profile: str = "default") -> "Launched":
    return Launched(env={"OMH_HOME": str(first.home), "HERMES_HOME": hermes_home}, profile=profile)


class SnapshotTests(unittest.TestCase):
    """The skills the last launch drew, under the OMH home: drawn last-known until the session's own replace them."""

    def first(self) -> Launched:
        run = Launched(env={"HERMES_HOME": HERMES}, profile="default")
        run.info()
        return run

    def test_a_first_launch_says_loading_and_keeps_the_skills_for_the_next(self) -> None:
        run = Launched(env={"HERMES_HOME": HERMES}, profile="default")
        self.assertIn("skills loading…", "\n".join(run.screen()))
        self.assertIsNone(kept(run.home))
        run.info()
        self.assertEqual(kept(run.home), replace(skill_rows(SKILLS), last_known=True))
        record = json.loads(snapshot_path(run.home).read_text(encoding="utf-8"))
        self.assertEqual((record["schema_version"], record["hermes_home"], record["profile"]),
                         (SNAPSHOT_SCHEMA, HERMES, "default"))
        drawn = [[label, list(names)] for label, names in skill_rows(SKILLS).groups]
        self.assertEqual(record["groups"], drawn)  # the names as drawn: the first frame needs no catalog

    def test_the_next_launch_draws_them_last_known_and_the_sessions_own_replace_them(self) -> None:
        first = self.first()
        for look in LAUNCH_PRESETS:
            with self.subTest(look=look):
                run = relaunch(first)
                run.app.launch_look = look
                screen = "\n".join(run.screen())
                self.assertNotIn("loading…", screen)
                self.assertIn("last-known", screen)
                self.assertIn("omh-lone", screen)
                gone = {key: [name for name in names if name != "omh-lone"] for key, names in SKILLS.items()}
                run.info(gone)
                screen = "\n".join(run.screen())
                self.assertNotIn("last-known", screen)
                self.assertNotIn("omh-lone", screen)  # uninstalled since the snapshot: never shown once Hermes says
                self.assertIn("ulw-plan", screen)
                run.info()  # put back for the next look's launch
                self.assertEqual(kept(first.home), replace(skill_rows(SKILLS), last_known=True))

    def test_skills_the_create_answer_names_are_drawn_without_a_session_info(self) -> None:
        # A shared gateway's session.create answers with every skill and sends no session.info after it (#2285).
        first = self.first()
        gone = {key: [name for name in names if name != "omh-lone"] for key, names in SKILLS.items()}
        run = Launched(env={"OMH_HOME": str(first.home), "HERMES_HOME": HERMES}, profile="default", skills=gone)
        screen = "\n".join(run.screen())
        self.assertNotIn("loading…", screen)
        self.assertNotIn("last-known", screen)  # the session's own, not the snapshot the first launch kept
        self.assertNotIn("omh-lone", screen)
        self.assertIn("ulw-plan", screen)
        self.assertEqual(kept(first.home), replace(skill_rows(gone), last_known=True))
        for empty in ({}, None):  # a lazy create names none: the snapshot stays until the session.info
            with self.subTest(skills=empty):
                run = Launched(env={"OMH_HOME": str(first.home), "HERMES_HOME": HERMES}, profile="default",
                               skills=empty)
                self.assertIn("last-known", "\n".join(run.screen()))

    def test_only_a_full_empty_report_supersedes_the_last_known_list(self) -> None:
        first = self.first()
        run = relaunch(first)
        for info in ({"lazy": True, "skills": {}}, {"skills": {"general": "bad"}}, {"model": "m"}):
            run.app._on_event(Event("session.info", SID, info))
            self.assertIn("last-known", "\n".join(run.screen()))
        run.info({})
        screen = "\n".join(run.screen())
        self.assertIn("none reported", screen)
        self.assertNotIn("last-known", screen)
        self.assertNotIn("omh-lone", screen)
        self.assertEqual(kept(first.home), replace(skill_rows({}), last_known=True))
        self.assertIn("none reported", "\n".join(relaunch(first).screen()))

    def test_another_hermes_home_or_profile_never_draws_this_ones_skills(self) -> None:
        first = self.first()
        for hermes_home, profile in (("/home/two/.hermes", "default"), (HERMES, "work"), (HERMES + "/", "default")):
            with self.subTest(hermes_home=hermes_home, profile=profile):
                run = relaunch(first, hermes_home, profile)
                screen = "\n".join(run.screen())
                self.assertIn("skills loading…", screen)
                self.assertNotIn("last-known", screen)
        self.assertIsNotNone(kept(first.home))  # the control: its own home and profile still read it

    def test_a_session_info_for_another_profile_does_not_overwrite_the_launchs_snapshot(self) -> None:
        run = self.first()
        other = {"general": ["omh-plan"]}
        run.app._on_event(Event("session.info", SID, {"model": "m", "skills": other, "profile_name": "work"}))
        self.assertEqual(kept(run.home), replace(skill_rows(SKILLS), last_known=True))
        run.app._on_event(Event("session.info", SID, {"model": "m", "skills": other, "profile_name": "default"}))
        self.assertEqual(kept(run.home), replace(skill_rows(other), last_known=True))

    def test_no_profile_named_means_no_snapshot_read_or_written(self) -> None:
        first = self.first()
        for profile in (None, ""):  # session.create's info names no profile: the launch keys nothing
            with self.subTest(profile=profile):
                write_snapshot(first.home, HERMES, "", skill_rows(SKILLS))  # even one keyed to "" is not read
                run = Launched(env={"OMH_HOME": str(first.home), "HERMES_HOME": HERMES}, profile=profile)
                self.assertIn("skills loading…", "\n".join(run.screen()))
                before = snapshot_path(first.home).read_bytes()
                run.app._on_event(Event("session.info", SID, {"model": "m", "skills": {"general": ["omh-plan"]},
                                                              "profile_name": "default"}))
                self.assertEqual(snapshot_path(first.home).read_bytes(), before)  # nor written
        run = relaunch(first)  # the launch names one, a session.info names none: nothing is written either
        run.app._on_event(Event("session.info", SID, {"model": "m", "skills": {"general": ["omh-plan"]}}))
        self.assertIsNone(kept(first.home))  # still the "" one written above, not this launch's
        self.assertIsNotNone(read_snapshot(first.home, HERMES, ""))

    def test_an_unreadable_or_foreign_snapshot_is_ignored_and_replaced(self) -> None:
        good = {"schema_version": SNAPSHOT_SCHEMA, "hermes_home": HERMES, "profile": "default",
                "groups": [["plan", ["omh-plan"]]], "omh": 1, "hermes_categories": [], "hermes": 0}
        damaged = ["{not json", "\udcff", json.dumps([good]), json.dumps({**good, "schema_version": "other/v9"}),
                   json.dumps({**good, "groups": [["plan", "omh-plan"]]}), json.dumps({**good, "groups": [["plan"]]}),
                   json.dumps({**good, "groups": {"plan": ["omh-plan"]}}), json.dumps({**good, "omh": True}),
                   json.dumps({**good, "hermes": -1}), json.dumps({**good, "hermes_categories": [3]}),
                   json.dumps({key: value for key, value in good.items() if key != "profile"}),
                   "[" * 100000]
        for text in damaged:
            with self.subTest(text=text[:40]):
                home = Path(tempfile.mkdtemp()) / ".omh"
                snapshot_path(home).parent.mkdir(parents=True)
                snapshot_path(home).write_text(text, encoding="utf-8", errors="surrogateescape")
                self.assertIsNone(kept(home))
                run = Launched(env={"OMH_HOME": str(home), "HERMES_HOME": HERMES}, profile="default")
                self.assertIn("skills loading…", "\n".join(run.screen()))
                run.info()
                self.assertEqual(kept(home), replace(skill_rows(SKILLS), last_known=True))
        home = Path(tempfile.mkdtemp()) / ".omh"
        snapshot_path(home).parent.mkdir(parents=True)
        snapshot_path(home).write_text(json.dumps(good), encoding="utf-8")
        self.assertEqual(kept(home).groups, (("plan", ("omh-plan",)),))  # the control: this one reads

    def test_an_oversized_or_linked_snapshot_is_not_used_for_the_first_frame(self) -> None:
        first = self.first()
        path = snapshot_path(first.home)
        original = path.read_bytes()
        path.write_bytes(original.ljust(SNAPSHOT_LIMIT + 1))
        self.assertIsNone(kept(first.home))
        target = path.with_suffix(".saved")
        target.write_bytes(original)
        path.unlink()
        try:
            path.symlink_to(target)
        except OSError:  # Windows may not grant symlink creation.
            return
        self.assertIsNone(kept(first.home))

    @unittest.skipUnless(hasattr(os, "mkfifo"), "requires named pipes")
    def test_a_snapshot_pipe_cannot_hold_the_first_frame_waiting_for_a_writer(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = snapshot_path(Path(folder))
            path.parent.mkdir()
            os.mkfifo(path)
            # A blocking open would otherwise hang this test process as well as the TUI.
            code = (
                "from pathlib import Path; import sys; from omh.tui.launch_card import read_snapshot; "
                "print(read_snapshot(Path(sys.argv[1]), sys.argv[2], 'default'))"
            )
            result = subprocess.run([sys.executable, "-P", "-c", code, folder, HERMES], timeout=10,
                                    capture_output=True, text=True, check=True,
                                    env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1])})
            self.assertEqual(result.stdout.strip(), "None")

    def test_a_snapshot_that_cannot_be_written_costs_nothing_but_the_next_first_frame(self) -> None:
        home = Path(tempfile.mkdtemp()) / ".omh"
        home.mkdir(parents=True)
        (home / "tui").write_text("a file where the directory goes", encoding="utf-8")
        run = Launched(env={"OMH_HOME": str(home), "HERMES_HOME": HERMES}, profile="default")
        run.info()
        screen = "\n".join(run.screen())
        self.assertIn("DAG", screen)
        self.assertNotIn("last-known", screen)
        self.assertIsNone(kept(home))
        write_snapshot(home, HERMES, "default", skill_rows(SKILLS))  # called directly too: it never raises

    def test_the_mark_is_quiet_and_the_swap_keeps_the_cards_height(self) -> None:
        facts = CardTests.FACTS
        fresh = skill_rows(SKILLS, members=lambda: MEMBERS)
        sizes = [(150, 30), (120, 12), (100, 6), (60, 9)] + [(width, room) for width in range(40, 49) for room in (30, 9)]
        for look in LAUNCH_PRESETS:
            for (width, room), count in ((size, count) for size in sizes for count in (9, 99, 999)):
                with self.subTest(look=look, width=width, room=room, count=count):
                    sized = replace(fresh, omh=count - fresh.hermes)  # 1, 2 and 3 digits in the count
                    known = launch_card(look, facts, paint(look), width, room, replace(sized, last_known=True))
                    final = launch_card(look, facts, paint(look), width, room, sized)
                    self.assertEqual(len(known), len(final))  # no extra row, and the swap moves nothing below
                    self.assertTrue(all(line_width(line) <= width for line in known), texts(known))
                    if look == "graphite":  # its foot drops the mark before it would cut the hint
                        self.assertIn("type / to find one ──", texts(known)[-1])
                    marked = "\n".join(texts(known))
                    if width >= 100:  # narrower, the title row cuts the mark like the count beside it
                        self.assertEqual("last-known" in marked, "skills" in marked or "installed" in marked, marked)
                    self.assertNotIn("last-known", "\n".join(texts(final)))
                    marks = [span for line in known for span in line if span.text == "last-known"]
                    self.assertTrue(all(span.style == paint(look).theme.faint for span in marks))

    def test_the_first_frame_from_a_snapshot_imports_no_skill_catalog(self) -> None:
        first = self.first()
        code = (
            "import sys; sys.path[:0] = [sys.argv[1]]\n"
            "from test_tui_launch_card import relaunch, Launched\n"
            "from pathlib import Path\n"
            "first = Launched.__new__(Launched); first.home = Path(sys.argv[2])\n"
            "before = 'omh.skills.catalog' in sys.modules\n"
            "run = relaunch(first); screen = '\\n'.join(run.screen())\n"
            "assert 'last-known' in screen, screen\n"
            "print(before, 'omh.skills.catalog' in sys.modules)\n"
        )
        tests = str(Path(__file__).resolve().parent)
        done = subprocess.run([sys.executable, "-P", "-c", code, tests, str(first.home)], capture_output=True,
                              text=True, timeout=120, env={**os.environ, "PYTHONPATH": tests})
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.split(), ["False", "False"])

    def test_the_first_frame_with_the_create_answer_s_skills_imports_no_skill_package(self) -> None:
        # A shared gateway's session.create names every skill, so the card regroups them before the first frame:
        # naming them must not import `omh.skills`, whose package `__init__` imports the whole catalog.
        code = (
            "import sys; sys.path[:0] = [sys.argv[1]]\n"
            "from test_tui_launch_card import Launched, SKILLS\n"
            "from omh.tui.launch_card import family_members\n"
            "def skill_modules(): return [m for m in sys.modules if m == 'omh.skills' or m.startswith('omh.skills.')]\n"
            "before = skill_modules()\n"
            "run = Launched(env={'HERMES_HOME': '/home/one/.hermes'}, profile='default', skills=SKILLS)\n"
            "screen = '\\n'.join(run.screen())\n"
            "assert 'ulw-plan' in screen and 'loading…' not in screen, screen\n"
            "assert len(family_members()) == 6 and all(names for _label, names in family_members())\n"
            "print(before, skill_modules())\n"
        )
        tests = Path(__file__).resolve().parent
        path = os.pathsep.join((str(tests), str(tests.parent)))  # the checkout's `omh` shim: this tree, not an install
        done = subprocess.run([sys.executable, "-P", "-c", code, str(tests)], capture_output=True,
                              text=True, timeout=120, env={**os.environ, "PYTHONPATH": path})
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.split(), ["[]", "[]"])


class SwitchTests(unittest.TestCase):
    def test_theme_alone_opens_the_picker_and_each_move_previews_the_look(self) -> None:
        run = Launched()
        run.info()
        run.screen()
        run.app._theme("")
        self.assertIsNotNone(run.app.launch_picker)
        screen = "\n".join(run.screen())
        self.assertIn("Launch look", screen)
        before = sum(CLEAR_SCREEN_AND_SCROLLBACK in write for write in run.app.terminal.writes)  # type: ignore[attr-defined]
        run.press(Key(DOWN))
        self.assertEqual(run.app._shown_look(), "violet")
        self.assertEqual(run.app.launch_look, "spectrum")  # previewed, not kept
        screen = run.screen()
        cleared = sum(CLEAR_SCREEN_AND_SCROLLBACK in write for write in run.app.terminal.writes)  # type: ignore[attr-defined]
        self.assertGreater(cleared, before)  # the logo printed again in the look under the highlight
        self.assertTrue(any(line.startswith("╭─ gpt-6.1-sol") for line in screen), screen)  # violet's one box
        run.press(Key(ESCAPE))
        self.assertIsNone(run.app.launch_picker)
        self.assertEqual(run.app._shown_look(), "spectrum")
        self.assertIsNone(read_launch_choice(run.home))

    def test_enter_keeps_the_highlighted_look_and_saves_it(self) -> None:
        run = Launched()
        run.app._theme("")
        run.press(Key(DOWN), Key(DOWN), Key(ENTER))
        self.assertIsNone(run.app.launch_picker)
        self.assertEqual(run.app.launch_look, "gold")
        self.assertEqual(read_launch_choice(run.home), "gold")

    def test_theme_with_a_look_keeps_it_at_once(self) -> None:
        run = Launched()
        run.app._theme("graphite")
        self.assertIsNone(run.app.launch_picker)
        self.assertEqual(run.app.launch_look, "graphite")
        self.assertEqual(read_launch_choice(run.home), "graphite")
        self.assertIn("── gpt-6.1-sol", "\n".join(run.screen()))

    def test_every_look_is_kept_by_name_saved_and_read_back_with_its_chrome(self) -> None:
        # Every look (eight by the owner, 2026-10-29, then kanagawa-wave and desktop-navy): `/theme <look>` keeps each, the saved `launch` key reads back as the same
        # look on the next launch, and the theme the app paints carries that look's rule and rail colours.
        for look in LAUNCH_PRESETS:
            with self.subTest(look=look):
                run = Launched()
                run.app._theme(look)
                self.assertEqual((run.app.launch_look, read_launch_choice(run.home)), (look, look))
                again = Launched(env={"OMH_HOME": str(run.home)})
                self.assertEqual((again.app.launch_look, again.app.theme.look), (look, look))
                self.assertEqual(again.app.transcript.blocks, [])  # no unknown-look notice
                skin = again.app._skin()
                looked = with_launch_look(build_theme(skin, "#0E151E"), skin, "#0E151E", look)
                self.assertEqual((again.app.theme.rule, again.app.theme.accent), (looked.rule, looked.accent))

    def test_the_picker_lists_every_look_and_the_arrows_reach_the_last(self) -> None:
        run = Launched()
        run.info()
        run.screen()
        run.app._theme("")
        screen = run.screen()
        listed = [name for name in LAUNCH_PRESETS
                  if any(line.lstrip("❯● ").startswith(f"{name} ") for line in screen)]
        self.assertEqual(listed, list(LAUNCH_PRESETS), screen)
        run.press(*[Key(DOWN)] * len(LAUNCH_PRESETS))  # one past the last: the highlight stays on it
        self.assertEqual(run.app._shown_look(), LAUNCH_PRESETS[-1])
        run.press(Key(ENTER))
        self.assertEqual(read_launch_choice(run.home), LAUNCH_PRESETS[-1])

    def test_on_a_short_terminal_the_list_scrolls_so_the_highlighted_look_shows_and_clicks_land(self) -> None:
        # A slot shorter than the list (14 rows shows six looks): a look past it was reachable but never drawn.
        def shown(screen: list[str]) -> list[str]:
            return [name for name in LAUNCH_PRESETS if any(line.lstrip("❯● ").startswith(f"{name} ") for line in screen)]

        run = Launched(rows=14)
        run.info()
        run.screen()
        run.app._theme("")
        room = len(shown(run.screen()))
        self.assertLess(room, len(LAUNCH_PRESETS))
        for name in LAUNCH_PRESETS:
            with self.subTest(highlighted=name):
                self.assertEqual(run.app._shown_look(), name)
                self.assertIn(name, shown(run.screen()))
                self.assertEqual(len(shown(run.screen())), room)
            run.press(Key(DOWN))
        screen = run.screen()
        self.assertEqual(shown(screen), list(LAUNCH_PRESETS[-room:]))  # scrolled to the end, never past it
        target = LAUNCH_PRESETS[-room]
        row = next(index for index, line in enumerate(screen) if line.lstrip("❯● ").startswith(f"{target} "))
        run.press(Mouse(BUTTON_LEFT, 4, row + 1))
        self.assertEqual(run.app._shown_look(), target)  # a click on a scrolled row picks the look drawn there
        self.assertEqual(shown(run.screen()), list(LAUNCH_PRESETS[-room:]))  # inside the list: it does not move
        run.press(*[Key(UP)] * len(LAUNCH_PRESETS))
        self.assertEqual(shown(run.screen()), list(LAUNCH_PRESETS[:room]))

    def test_a_click_on_a_look_moves_the_highlight_and_reports_are_on_only_while_it_is_open(self) -> None:
        run = Launched()
        run.screen()
        self.assertFalse(run.app.terminal.mouse_reporting)  # type: ignore[attr-defined]
        run.app._theme("")
        screen = run.screen()
        self.assertTrue(run.app.terminal.mouse_reporting)  # type: ignore[attr-defined]
        row = next(index for index, line in enumerate(screen) if line.lstrip().startswith("graphite"))
        run.press(Mouse(BUTTON_LEFT, 4, row + 1))
        self.assertEqual(run.app._shown_look(), "graphite")
        run.press(Key(ENTER))
        run.screen()
        self.assertFalse(run.app.terminal.mouse_reporting)  # type: ignore[attr-defined]
        self.assertEqual(read_launch_choice(run.home), "graphite")

    def test_esc_and_ctrl_c_close_the_picker_put_the_look_back_and_turn_reports_off(self) -> None:
        for name, key in (("esc", Key(ESCAPE)), ("ctrl+c", Key(CHAR, "c", ctrl=True))):
            with self.subTest(key=name):
                run = Launched()
                run.screen()
                run.app._theme("")
                run.screen()
                self.assertTrue(run.app.terminal.mouse_reporting)  # type: ignore[attr-defined]
                run.press(Key(DOWN), Key(DOWN))  # gold, previewed
                self.assertEqual(run.app._shown_look(), "gold")
                run.press(key)
                self.assertIsNone(run.app.launch_picker)
                self.assertEqual(run.app._shown_look(), "spectrum")  # the look from before the picker opened
                run.screen()
                self.assertFalse(run.app.terminal.mouse_reporting)  # type: ignore[attr-defined]
                self.assertIsNone(read_launch_choice(run.home))

    def test_j_and_k_move_as_the_arrows_do(self) -> None:
        run = Launched()
        run.app._theme("")
        run.press("j", "j")
        self.assertEqual(run.app._shown_look(), "gold")
        run.press("k")
        self.assertEqual(run.app._shown_look(), "violet")

    def test_past_the_launch_a_compact_preview_above_the_picker_follows_the_highlight_without_a_redraw(self) -> None:
        run = Launched()
        run.info()
        run.screen()
        run.app._submit_prompt("hello")
        run.screen()
        run.app._theme("")
        screen = run.screen()
        header = next(index for index, line in enumerate(screen) if line.strip() == "Launch look")
        self.assertTrue(screen[header - 4].startswith("⚚ OH-MY-HERMES"), screen)  # the wordmark, then the frame
        self.assertTrue(screen[header - 3].startswith("╭─ gpt-6.1-sol"), screen)
        before = sum(CLEAR_SCREEN_AND_SCROLLBACK in write for write in run.app.terminal.writes)  # type: ignore[attr-defined]
        run.press("k", Key(DOWN), Key(DOWN), Key(DOWN))
        screen = run.screen()
        header = next(index for index, line in enumerate(screen) if line.strip() == "Launch look")
        self.assertTrue(screen[header - 3].startswith("── gpt-6.1-sol"), screen)  # graphite's rules
        after = sum(CLEAR_SCREEN_AND_SCROLLBACK in write for write in run.app.terminal.writes)  # type: ignore[attr-defined]
        self.assertEqual(after, before)  # nothing on screen to repaint: the preview is the next frame's
        row = next(index for index, line in enumerate(screen) if line.lstrip().startswith("violet"))
        run.press(Mouse(BUTTON_LEFT, 4, row + 1))  # under the preview, a click still lands on its row
        self.assertEqual(run.app._shown_look(), "violet")

    def test_under_no_color_the_highlight_is_the_pointer_and_bold(self) -> None:
        # No menu has a fill since 2026-10-27, so NO_COLOR draws no reverse band either: the pointer and the bold
        # name say which row is highlighted.
        run = Launched(env={"NO_COLOR": "1"})
        run.app._theme("")
        rows = run.app.launch_picker.lines(150, run.app.theme, 10, run.app._launch_swatches())
        highlighted, other = rows[run.app.launch_picker.first_row], rows[run.app.launch_picker.first_row + 1]
        self.assertTrue(line_text(highlighted).startswith("❯ ● spectrum"), line_text(highlighted))
        self.assertTrue(line_text(other).startswith("    violet"), line_text(other))
        self.assertTrue(next(span for span in highlighted if "spectrum" in span.text).style.bold)
        self.assertFalse(next(span for span in other if "violet" in span.text).style.bold)
        self.assertFalse([span for row in rows for span in row if span.style.reverse])

    def test_palette_strips_fit_as_a_unit_and_keep_an_unbroken_margin(self) -> None:
        from omh.tui.launch_picker import CHIPS, LaunchPicker, PALETTES

        run = Launched()
        swatches = run.app._launch_swatches()
        self.assertEqual(set(PALETTES), set(LAUNCH_PRESETS))
        for cols in (19, 28, 32, 40, 80, 120):
            picker = LaunchPicker("gold")
            rows = picker.lines(cols, run.app.theme, 11, swatches)
            for name, line in zip(LAUNCH_PRESETS, rows[1:], strict=True):
                with self.subTest(name=name, cols=cols):
                    self.assertLessEqual(line_width(line), min(cols, 49))
                    chips = [span.style for span in line for char in span.text if char == "▬"]
                    self.assertEqual(len(chips), 2 * CHIPS if cols >= 32 else 0)
                    if chips:
                        self.assertEqual((chips[0], chips[-1]), (swatches[name][0], swatches[name][-1]))
                    if cols >= 80:
                        self.assertIn(PALETTES[name], line_text(line))

    def test_monochrome_rows_keep_palette_names_without_useless_swatches(self) -> None:
        from omh.tui.launch_picker import LaunchPicker, PALETTES

        run = Launched(env={"NO_COLOR": "1"})
        rows = LaunchPicker("violet").lines(80, run.app.theme, 11, run.app._launch_swatches())
        for name, row in zip(LAUNCH_PRESETS, rows[1:], strict=True):
            self.assertIn(PALETTES[name], line_text(row))
            self.assertNotIn("▬", line_text(row))

    def test_tab_completes_a_look_after_theme(self) -> None:
        run = Launched()
        run.app._set_composer("/theme gr")
        self.assertEqual([entry.name for entry in run.app._menu_entries()], ["theme graphite"])
        run.app._accept_completion()
        self.assertEqual(run.app.composer.text, "/theme graphite ")
        run.app._set_composer("/theme ")
        self.assertEqual([entry.name for entry in run.app._menu_entries()],
                         [f"theme {name}" for name in LAUNCH_PRESETS])
        run.app._set_composer("/theme graphite")
        self.assertEqual(run.app._menu_entries(), [])  # typed whole: Enter sends it
        for typed, offered in (("/theme sa", ["theme sakura"]), ("/theme moo", ["theme moonlit"]),
                               ("/theme au", ["theme aurora"]), ("/theme em", ["theme ember"])):
            with self.subTest(typed=typed):
                run.app._set_composer(typed)
                self.assertEqual([entry.name for entry in run.app._menu_entries()], offered)

    def test_the_shortcuts_name_the_picker(self) -> None:
        self.assertTrue(any("/theme picker" in does for _keys, does in SHORTCUTS))



class KeptPathTests(unittest.TestCase):
    """The look's file is named home-relative, so the notice fits a row instead of wrapping to three (audit B, 11)."""

    def kept(self, home: Path, omh_home: Path) -> str:
        from test_tui_modes import make_app, notices

        app, _client = make_app(environ={"HOME": str(home), "OMH_HOME": str(omh_home)})
        app._keep_launch_look("violet")
        return notices(app)[-1]

    def test_a_file_under_home_is_named_with_a_tilde_and_one_elsewhere_whole(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            home = Path(root) / "home"
            self.assertEqual(self.kept(home, home / ".omh"), "Launch look violet, kept in ~/.omh/tui/theme.json.")
            elsewhere = Path(root) / "elsewhere"
            self.assertEqual(self.kept(home, elsewhere),
                             f"Launch look violet, kept in {elsewhere / 'tui' / 'theme.json'}.")

    def test_a_home_spelled_another_way_still_reads_as_a_tilde(self) -> None:
        # Windows CI names the same temp home `RUNNER~1` on one side and `runneradmin` on the other; a link stands in.
        with tempfile.TemporaryDirectory() as root:
            home = Path(root) / "home"
            home.mkdir()
            alias = Path(root) / "alias"
            try:
                alias.symlink_to(home, target_is_directory=True)
            except OSError:
                self.skipTest("this platform cannot make a directory link here")
            self.assertEqual(self.kept(home, alias / ".omh"), "Launch look violet, kept in ~/.omh/tui/theme.json.")


class NarrowDiscoveryAndThemeDetailTests(unittest.TestCase):
    """D05: narrow launch views keep workflows/keys discoverable and /theme detail reveals full descriptions."""

    def test_narrow_launch_cards_keep_discovery_at_planned_sizes(self) -> None:
        facts = CardTests.FACTS
        skills = skill_rows(SKILLS, members=lambda: MEMBERS)
        for width, height in ((120, 30), (80, 24), (60, 20), (40, 15)):
            room = max(height - 11, 1)
            for look in ("spectrum", "graphite"):
                with self.subTest(look=look, width=width, height=height):
                    lines = launch_card(look, facts, paint(look), width, room, skills)
                    self.assertTrue(lines)
                    self.assertLessEqual(len(lines), room)
                    self.assertTrue(all(line_width(line) <= width for line in lines))
                    joined = "\n".join(texts(lines))
                    self.assertIn("type / to find one", joined)
                    if look == "graphite" or width != 60:
                        for key in ("/dag", "/resume", "/theme", "/bots", "?"):
                            self.assertIn(key, joined)
                    if width <= 60 and room >= 8:
                        self.assertIn("+1 more", joined)  # single-column shows first item + overflow count

    def test_a_box_top_edge_is_as_wide_as_its_rows_with_or_without_a_right_title(self) -> None:
        # Without a right title the top edge used to come out one cell short, so "╮" sat left of the "│" under it.
        p = paint()
        body = [(Span("row"),), ()]
        for width in (20, 40, 51, 54, 59, 60, 80, 100, 150):
            for right in ((), (Span("type / to find one"),)):
                with self.subTest(width=width, right=bool(right)):
                    lines = boxed((Span("session"),), right, body, width, p)
                    self.assertEqual([line_width(line) for line in lines], [width] * len(lines), texts(lines))
                    top = texts(lines)[0]
                    self.assertTrue(top.startswith("╭─ session ") and top.endswith("╮"), top)
        for look in LAUNCH_PRESETS:  # every look's card, at phone and desktop widths: one width for every row
            for width in (51, 54, 60, 100, 150):
                with self.subTest(look=look, width=width):
                    card = launch_card(look, CardTests.FACTS, paint(look), width, 40,
                                       skill_rows(SKILLS, members=lambda: MEMBERS))
                    self.assertEqual({line_width(line) for line in card}, {width}, texts(card))

    def test_tiles_stack_session_and_start_here_at_phone_width(self) -> None:
        # A phone's terminal (about 52-55 columns): side by side, both boxes cut every row ("run a go…"); stacked
        # at full width, each row is whole.
        facts = CardTests.FACTS
        skills = skill_rows(SKILLS, members=lambda: MEMBERS)
        for width in (52, 55, TILES_STACK_BELOW - 1):
            with self.subTest(width=width):
                card = launch_card("spectrum", facts, paint("spectrum"), width, 40, skills)
                self.assertTrue(all(line_width(line) <= width for line in card))
                rows = texts(card)
                self.assertTrue(rows[0].startswith("╭─ session "), rows)
                self.assertNotIn("start here", rows[0])
                start = next(i for i, row in enumerate(rows) if row.startswith("╭─ start here "))
                boxes = rows[: next(i for i, row in enumerate(rows) if row.startswith("╭─ skills"))]
                self.assertFalse([row for row in boxes if "…" in row], boxes)
                for key, words in KEYS:
                    self.assertTrue([row for row in rows[start:] if key in row and words in row], (key, rows))
                self.assertTrue([row for row in boxes if facts.last_title in row], boxes)
        # From the threshold up the two boxes stay side by side, as before.
        wide = texts(launch_card("spectrum", facts, paint("spectrum"), TILES_STACK_BELOW, 40, skills))
        self.assertIn("session", wide[0])
        self.assertIn("start here", wide[0])

    def test_compact_cards_do_not_pad_missing_shortcuts_into_empty_panels(self) -> None:
        skills = skill_rows(SKILLS, members=lambda: MEMBERS)
        for look in ("spectrum", "aurora", "gold", "ember"):
            with self.subTest(look=look):
                card = launch_card(look, CardTests.FACTS, paint(look), 104, 8, skills)
                rows = texts(card)
                self.assertIn("DAG", "\n".join(rows))
                self.assertNotIn("start here", rows[0])
                self.assertTrue(all(row.count("│") <= 2 for row in rows), rows)
                self.assertTrue(all(line_width(row) == 104 for row in card), rows)

    def test_tiles_keep_skill_status_and_hidden_group_counts_across_the_stacking_threshold(self) -> None:
        skills = skill_rows(SKILLS, members=lambda: MEMBERS)
        p = paint("spectrum")
        for width in (52, TILES_STACK_BELOW):
            with self.subTest(width=width):
                for facts, expected in ((Facts("m", "", "", skills_pending=False), "unavailable"),
                                        (Facts("m", "", "", skill_commands=2), "2 commands")):
                    rows = texts(launch_card("spectrum", facts, p, width, 40))
                    self.assertIn(f"skills {expected}", "\n".join(rows))
                short = "\n".join(texts(launch_card("spectrum", CardTests.FACTS, p, width, 8, skills)))
                self.assertIn("skills 9 installed · +2 groups", short)
                self.assertIn("DAG", short)
                self.assertNotIn("omh-code-review", short)

    def test_keys_line_retains_all_essential_keys_in_narrow_boxed_and_ruled_widths(self) -> None:
        from omh.tui.launch_card import keys_line

        for look in ("spectrum", "graphite"):
            p = paint(look)
            for width in (34, 38):
                with self.subTest(look=look, width=width):
                    line = keys_line(p, width)
                    text = line_text(line)
                    self.assertLessEqual(line_width(line), width)
                    for key in ("/dag", "/resume", "/theme", "/bots", "?"):
                        self.assertIn(key, text)
            self.assertEqual(line_text(keys_line(p, 34)), "/dag /resume /theme /bots ?")

    def test_launch_picker_detail_toggle_reveals_full_description_at_narrow_widths(self) -> None:
        from omh.tui.keys import CHAR, Key
        from omh.tui.launch_picker import DETAIL, LaunchPicker, SUMMARIES

        picker = LaunchPicker("spectrum")
        picker.move_to(LAUNCH_PRESETS.index("kanagawa-wave"))
        self.assertEqual(picker.handle_key(Key(CHAR, "d")), DETAIL)
        self.assertTrue(picker.detail)
        theme = paint("spectrum").theme
        swatches = {name: () for name in LAUNCH_PRESETS}
        for width, max_rows in ((60, 12), (40, 9)):
            with self.subTest(width=width, max_rows=max_rows):
                rows = picker.lines(width, theme, max_rows, swatches)
                self.assertLessEqual(len(rows), max_rows)
                self.assertTrue(all(line_width(row) <= width for row in rows))
                joined = " ".join(texts(rows))
                for word in SUMMARIES["kanagawa-wave"].split():
                    if word != "·":
                        self.assertIn(word, joined)
        self.assertEqual(picker.handle_key(Key(CHAR, "?")), DETAIL)
        self.assertFalse(picker.detail)


if __name__ == "__main__":
    unittest.main()
