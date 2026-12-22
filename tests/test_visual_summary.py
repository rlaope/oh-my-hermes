from __future__ import annotations

from copy import deepcopy
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from _local_package import load_local_package

load_local_package()

from omh.paths import OmhPaths
from omh.visual_summary import (
    ASPECT_RATIOS,
    NOT_SPECIFIED,
    POSTER_ARCHETYPES,
    SOURCE_KINDS,
    build_visual_observation,
    build_visual_prompt_card,
    image_generation_setup_fallback,
    list_visual_observations,
    normalize_source_kind,
    parse_section_arg,
    resolve_aspect_ratio,
    resolve_poster_archetype,
    resolve_visual_format,
    validate_visual_observation,
    validate_visual_prompt_card,
    visual_card_identity_digest,
    visual_wrapper_actions,
    write_visual_observation,
)


class VisualSummaryTests(unittest.TestCase):
    def test_copy_words_never_choose_the_look(self) -> None:
        cases = (
            ("meeting", "Batch jobs keep running longer", "The team will club two queues together"),
            ("meeting", "New model fit results", "Error fell 4 percent"),
            ("issue", "Login risk", "Password reset fails on the checkout page"),
            ("pr", "Merge the repo test code", "Review the deploy branch"),
        )
        for kind, headline, text in cases:
            for minimal in (False, True):
                with self.subTest(headline=headline, minimal=minimal):
                    card = build_visual_prompt_card(
                        kind=kind,
                        headline=headline,
                        audience="platform leads",
                        minimal=minimal,
                        sections=[{"role": "decision", "title": "Decision", "image_text": text}],
                    )
                    prompt = card["generation_prompt"]
                    self.assertIn("platform leads", prompt)
                    self.assertTrue(prompt.endswith(f"\n{headline}\nDecision: {text}"))
                    for word in (
                        "archetype", "domain", "court", "scoreboard", "lookbook", "palette:", "camera",
                        "lighting", "not_specified",
                    ):
                        self.assertNotIn(word, prompt.lower())

    def test_unrequested_look_fields_are_marked_not_specified(self) -> None:
        card = build_visual_prompt_card(kind="meeting", headline="Running club", source_text="Team race day moved.")
        self.assertEqual(card["domain_key"], NOT_SPECIFIED)
        self.assertEqual(card["poster_archetype"], NOT_SPECIFIED)
        theme = card["visual_theme"]
        for field in ("domain_key", "label", "style_family", "background_scene", "palette", "camera_treatment"):
            self.assertEqual(theme[field], NOT_SPECIFIED)
        self.assertEqual(theme["motifs"], [])
        profile = card["poster_archetype_profile"]
        self.assertEqual((profile["id"], profile["visual_grammar"], profile["best_for"]), (NOT_SPECIFIED, NOT_SPECIFIED, []))
        self.assertEqual(card["layout"]["poster_archetype"], NOT_SPECIFIED)
        self.assertEqual(card["style_direction"]["mood"], NOT_SPECIFIED)
        self.assertEqual(card["style_direction"]["poster_type_treatment"], NOT_SPECIFIED)
        self.assertEqual(validate_visual_prompt_card(card), [])

    def test_operator_instructions_stay_out_of_the_image_prompt(self) -> None:
        for ratio in ASPECT_RATIOS:
            for archetype in ("auto", "swiss_grid"):
                for minimal in (False, True):
                    with self.subTest(ratio=ratio, archetype=archetype, minimal=minimal):
                        card = build_visual_prompt_card(
                            kind="meeting",
                            aspect_ratio=ratio,
                            poster_archetype=archetype,
                            minimal=minimal,
                            source_text="First fact.",
                        )
                        for phrase in ("proof", "before rendering", "approved", "poster_archetype/v1", "Source kind", "review"):
                            self.assertNotIn(phrase, card["generation_prompt"])
        fixed = build_visual_prompt_card(kind="meeting", source_text="First fact.")
        self.assertIn("shorter copy approved", fixed["layout"]["density_rule"])

    def test_brand_mark_is_added_only_on_request(self) -> None:
        for archetype in ("auto", "swiss_grid"):
            for minimal in (False, True):
                with self.subTest(archetype=archetype, minimal=minimal):
                    args = {
                        "kind": "meeting", "headline": "Hours", "poster_archetype": archetype, "minimal": minimal,
                        "sections": [{"role": "decision", "title": "Hours", "image_text": "Open until 21:00"}],
                    }
                    plain = build_visual_prompt_card(**args)
                    self.assertNotIn("OMH", str({key: plain[key] for key in (
                        "generation_prompt", "image_text", "layout", "visual_theme", "style_direction", "negative_prompt",
                    )}))
                    self.assertEqual((plain["layout"]["brand_mark"], plain["image_text"]["footer"]), ("", ""))
                    self.assertNotIn("credit", plain["generation_prompt"])
                    marked = build_visual_prompt_card(**args, brand_mark=True)
                    self.assertEqual(marked["layout"]["brand_mark"], "OMH generated")
                    self.assertEqual(marked["image_text"]["footer"], "OMH generated")
                    self.assertTrue(marked["generation_prompt"].endswith("Open until 21:00\nOMH generated"))
                    self.assertIn("final credit", marked["generation_prompt"])
                    self.assertNotEqual(plain["card_digest"], marked["card_digest"])

    def test_a_v1_card_saved_with_an_inferred_look_still_validates(self) -> None:
        # Written by the builder that still inferred a look from the copy.
        fixture = Path(__file__).parent / "fixtures" / "visual_prompt_card_v1_with_inferred_look.json"
        saved = json.loads(fixture.read_text(encoding="utf-8"))
        self.assertEqual((saved["domain_key"], saved["poster_archetype"]), ("sports", "sports_event"))
        self.assertEqual(validate_visual_prompt_card(saved), [])
        self.assertEqual(saved["card_digest"], visual_card_identity_digest(saved))
        for domain in ("security", "commerce", "fashion", "finance", "developer", "research", "operations", "space_opera"):
            with self.subTest(domain=domain):
                card = deepcopy(saved)
                for holder in (card, card["visual_theme"], card["style_direction"]):
                    holder["domain_key"] = domain
                self.assertEqual(len(validate_visual_prompt_card(card)), 1 if domain == "space_opera" else 0)

    def test_section_rejects_a_time_split_into_a_numeric_title(self) -> None:
        for value in ("decision:10:00 start:go", "decision:10:00 start", "decision:9:30", "decision:9:30 pm start"):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "decision:Start:10:00"):
                parse_section_arg(value)
        self.assertEqual(parse_section_arg("metric:2026:Revenue grew")["title"], "2026")
        self.assertEqual(parse_section_arg("metric:2026:12 launches")["title"], "2026")
        for value, title in (
            ("metric:2025:Open until 21:00", "2025"),
            ("rank:1:10 teams qualified", "1"),
            ("step:1:Doors open 10:00", "1"),
        ):
            with self.subTest(value=value):
                self.assertEqual(parse_section_arg(value)["title"], title)

    def test_section_copy_may_contain_colons(self) -> None:
        self.assertEqual(
            parse_section_arg("decision:Date:Saturday 10:00"),
            {"role": "decision", "title": "Date", "image_text": "Saturday 10:00"},
        )
        self.assertEqual(parse_section_arg("link:Docs:https://example.com/a:b")["image_text"], "https://example.com/a:b")
        for malformed in ("summary:Title", "summary:Title:", ":Title:Text", "summary::Text"):
            with self.subTest(malformed=malformed), self.assertRaisesRegex(ValueError, "role:title:text"):
                parse_section_arg(malformed)

    def test_minimal_prompt_names_only_the_requested_direction(self) -> None:
        args = {
            "kind": "report",
            "headline": "Winter league",
            "aspect_ratio": "portrait_4_5",
            "sections": [{"role": "metric", "title": "Basketball", "image_text": "−3.5 °C · 결승 연기"}],
        }
        full = build_visual_prompt_card(**args, poster_archetype="editorial_magazine")
        free = build_visual_prompt_card(**args, minimal=True)
        locked = build_visual_prompt_card(**args, minimal=True, poster_archetype=full["poster_archetype"])
        self.assertEqual(len({card["card_digest"] for card in (full, free, locked)}), 3)
        for card in (free, locked):
            self.assertEqual(validate_visual_prompt_card(card), [])
            self.assertEqual(card["card_digest"], visual_card_identity_digest(card))
            for key in ("negative_prompt", "quality_checks", "sections", "capability_detection", "not_evidence_until_observed"):
                self.assertEqual(card[key], full[key])
            prompt = card["generation_prompt"]
            self.assertIn("portrait_4_5", prompt)
            self.assertTrue(prompt.endswith("Winter league\nBasketball: −3.5 °C · 결승 연기"))
            for field in ("composition_principle", "image_strategy", "texture_finish", "visual_grammar"):
                self.assertNotIn(full["poster_archetype_profile"][field], prompt)
        self.assertIn(full["poster_archetype_profile"]["visual_grammar"], full["generation_prompt"])
        label = full["poster_archetype_profile"]["label"]
        self.assertNotIn(label, free["generation_prompt"])
        self.assertIn(label, locked["generation_prompt"])

    def test_structured_card_contains_required_prompt_contract(self) -> None:
        card = build_visual_prompt_card(
            kind="PR",
            headline="PR Review Card",
            audience="reviewers",
            language="bilingual",
            sections=[
                {"role": "summary", "title": "What changed", "image_text": "Setup copy is safer and clearer."},
                {"role": "risk", "title": "Review focus", "image_text": "Check install claims against tests."},
            ],
            capability_state="connected",
            poster_archetype="technical_brutalist",
            created_at="2026-06-18T01:13:25Z",
        )

        self.assertEqual(card["schema_version"], "visual_prompt_card/v1")
        self.assertEqual(card["source_kind"], "github_pr")
        self.assertEqual(card["copy_mode"], "structured")
        self.assertEqual(card["languages"], ["en", "ko"])
        self.assertFalse(card["requires_human_or_hermes_review"])
        self.assertEqual(card["aspect_ratio"], "square_1_1")
        self.assertEqual(card["visual_format"], "pr_review_infographic")
        self.assertEqual(card["domain_key"], NOT_SPECIFIED)
        self.assertEqual(card["visual_theme"]["domain_key"], NOT_SPECIFIED)
        self.assertEqual(card["poster_archetype"], "technical_brutalist")
        self.assertEqual(card["poster_archetype_profile"]["schema_version"], "poster_archetype/v1")
        self.assertEqual(card["poster_archetype_profile"]["id"], "technical_brutalist")
        self.assertEqual(card["layout"]["type"], "pr_review_infographic")
        self.assertEqual(card["layout"]["poster_archetype"], "technical_brutalist")
        self.assertEqual(card["style_direction"]["domain_key"], NOT_SPECIFIED)
        self.assertEqual(card["style_direction"]["poster_archetype"], "technical_brutalist")
        self.assertIn("Review focus", card["format_profile"]["structure"])
        self.assertEqual(card["layout"]["hierarchy"], "What changed, Review focus")
        self.assertIn("Requested direction: Technical brutalist systems poster", card["generation_prompt"])
        self.assertIn("Lead with the change and keep review questions separate", card["generation_prompt"])
        self.assertIn("raw systems panels", card["generation_prompt"])
        self.assertIn("format contract", card["visual_theme"]["format_contract"])
        self.assertIn("Premium image standard", card["layout"]["quality_rule"])
        self.assertIn("Source kind controls information structure", card["layout"]["poster_archetype_rule"])
        self.assertIn("Background plate requirement", card["layout"]["background_plate_rule"])
        self.assertIn("Material and texture direction", card["generation_prompt"])
        self.assertIn("Camera and rendering treatment", card["generation_prompt"])
        self.assertIn("generate_visual_image", card["available_actions"])
        self.assertEqual(card["capability_detection"]["state"], "connected")
        self.assertEqual(card["capability_setup"]["schema_version"], "image_generation_setup/v1")
        self.assertFalse(card["capability_setup"]["required"])
        self.assertEqual(card["capability_setup"]["next_action"], "generate_visual_image")
        self.assertIn("Do not invent facts", card["negative_prompt"])
        self.assertIn("PR review infographic", card["generation_prompt"])
        self.assertIn("hard rules between scopes", card["generation_prompt"])
        self.assertIn("image_generated", card["not_evidence_until_observed"])
        self.assertEqual(validate_visual_prompt_card(card), [])

    def test_prompt_card_defaults_are_deterministic(self) -> None:
        args = {
            "kind": "PR",
            "headline": "PR Review Card",
            "sections": [
                {"role": "summary", "title": "What changed", "image_text": "Setup copy is safer and clearer."},
                {"role": "risk", "title": "Review focus", "image_text": "Check install claims against tests."},
            ],
        }

        first = build_visual_prompt_card(**args)
        second = build_visual_prompt_card(**args)

        self.assertEqual(first, second)
        self.assertRegex(first["card_id"], r"^github-pr-[0-9a-f]{12}$")
        self.assertNotIn("created_at", first)

    def test_all_source_kind_templates_are_supported(self) -> None:
        for kind in SOURCE_KINDS:
            with self.subTest(kind=kind):
                card = build_visual_prompt_card(
                    kind=kind,
                    source_text="First supplied line.\nSecond supplied line.\nThird supplied line.",
                )

                self.assertEqual(card["source_kind"], kind)
                self.assertEqual(card["copy_mode"], "extractive_draft")
                self.assertTrue(card["requires_human_or_hermes_review"])
                self.assertGreaterEqual(len(card["sections"]), 3)
                self.assertIn("missing_structured_inputs", card)

    def test_horizontal_prompt_does_not_force_vertical_wording(self) -> None:
        card = build_visual_prompt_card(
            kind="release",
            aspect_ratio="horizontal_16_9",
            sections=[{"role": "summary", "title": "What is new", "image_text": "A safer visual card workflow."}],
        )

        self.assertIn("horizontal_16_9", card["generation_prompt"])
        self.assertNotIn("boxed vertical img summary card", card["generation_prompt"])

    def test_visual_formats_are_source_specific_and_support_long_scroll(self) -> None:
        self.assertEqual(resolve_visual_format("meeting"), "meeting_recap_card")
        self.assertEqual(resolve_visual_format("report"), "report_digest_card")
        self.assertEqual(resolve_visual_format("issue"), "issue_triage_card")
        self.assertEqual(resolve_aspect_ratio("auto", resolve_visual_format("github_pr")), "square_1_1")
        self.assertEqual(resolve_aspect_ratio("auto", resolve_visual_format("report")), "long_scroll")

        report = build_visual_prompt_card(
            kind="report",
            aspect_ratio="long_scroll",
            sections=[
                {"role": "summary", "title": "Executive summary", "image_text": "Revenue grew while support cost increased."},
                {"role": "metric", "title": "Metric", "image_text": "Activation improved after setup copy changes."},
            ],
        )

        self.assertEqual(report["source_kind"], "report_summary")
        self.assertEqual(report["visual_format"], "report_digest_card")
        self.assertEqual(report["aspect_ratio"], "long_scroll")
        self.assertIn("units, time periods and uncertainty", report["format_profile"]["theme_direction"])
        self.assertIn("long vertical document-style canvas", report["generation_prompt"])
        self.assertIn("uncertainty beside each measure", report["generation_prompt"])
        self.assertIn("Add no other text or invented data", report["generation_prompt"])
        self.assertNotIn("glass dashboard", report["generation_prompt"])
        self.assertNotIn("high-fidelity photographic", report["generation_prompt"])

    def test_poster_archetypes_are_explicit_visual_grammar_not_source_kind(self) -> None:
        self.assertEqual(resolve_poster_archetype(), NOT_SPECIFIED)
        for archetype in POSTER_ARCHETYPES:
            with self.subTest(archetype=archetype):
                card = build_visual_prompt_card(
                    kind="research",
                    headline="Market research briefing",
                    poster_archetype=archetype,
                    sections=[
                        {
                            "role": "finding",
                            "title": "Finding",
                            "image_text": "Customer research points to onboarding confusion and missing proof.",
                        }
                    ],
                )

                self.assertEqual(card["source_kind"], "research_briefing")
                self.assertEqual(card["domain_key"], NOT_SPECIFIED)
                self.assertEqual(card["poster_archetype"], archetype)
                self.assertEqual(card["poster_archetype_profile"]["id"], archetype)
                self.assertIn(card["poster_archetype_profile"]["label"], card["generation_prompt"])
                self.assertIn(card["poster_archetype_profile"]["visual_grammar"], card["generation_prompt"])
                self.assertNotIn("OMH", card["generation_prompt"])
                self.assertEqual(validate_visual_prompt_card(card), [])

    def test_rejects_invalid_poster_archetype_and_missing_archetype_contract(self) -> None:
        with self.assertRaisesRegex(ValueError, "unsupported poster archetype"):
            build_visual_prompt_card(
                kind="meeting",
                poster_archetype="bauhaus_space_opera",
                sections=[{"role": "summary", "title": "Summary", "image_text": "A short note."}],
            )

        card = build_visual_prompt_card(
            kind="meeting",
            sections=[{"role": "summary", "title": "Summary", "image_text": "A short note."}],
        )
        broken = dict(card)
        broken.pop("poster_archetype_profile")
        self.assertIn("poster_archetype_profile must be an object", validate_visual_prompt_card(broken))

        broken_theme_missing = dict(card)
        broken_theme_missing.pop("visual_theme")
        self.assertIn("visual_theme must be an object", validate_visual_prompt_card(broken_theme_missing))

        broken_layout = deepcopy(card)
        broken_layout["layout"]["poster_archetype"] = "swiss_grid"
        self.assertIn("layout.poster_archetype must match poster_archetype", validate_visual_prompt_card(broken_layout))

        broken_theme = deepcopy(card)
        broken_theme["visual_theme"]["domain_key"] = "security"
        self.assertIn("visual_theme.domain_key must match domain_key", validate_visual_prompt_card(broken_theme))

        broken_lists = deepcopy(card)
        broken_lists["visual_theme"]["motifs"] = ["court arcs"]
        broken_lists["poster_archetype_profile"]["best_for"] = ["reports"]
        self.assertEqual(len(validate_visual_prompt_card(broken_lists)), 2)

        broken_style = deepcopy(card)
        broken_style["style_direction"]["poster_archetype"] = "sports_event"
        self.assertIn("style_direction.poster_archetype must match poster_archetype", validate_visual_prompt_card(broken_style))

    def test_art_direction_changes_the_composition_and_technique_across_all_archetypes(self) -> None:
        techniques = {
            "swiss_grid": ("column deliberately empty", "optically aligned margins"),
            "cinematic_key_art": ("edge light", "foreground occluder"),
            "editorial_magazine": ("crop one subject across the gutter", "broad side light"),
            "constructivist_photomontage": ("shared diagonal", "matching black points"),
            "data_infographic": ("common scale", "direct labels and units"),
            "product_ad": ("silhouette", "contact shadows for weight"),
            "technical_brutalist": ("shared alignment rail", "fixed-width alignment"),
            "museum_exhibition": ("negative space", "sharp defining edge"),
            "sports_event": ("direction of travel", "freeze the point of contact"),
            "luxury_lookbook": ("defining fold or seam", "negative fill"),
        }
        self.assertEqual(set(techniques), set(POSTER_ARCHETYPES))
        for archetype, cues in techniques.items():
            with self.subTest(archetype=archetype):
                card = build_visual_prompt_card(
                    kind="release",
                    headline="Night Signals",
                    poster_archetype=archetype,
                    sections=[{"role": "place", "title": "Hall", "image_text": "Northern Lights, Reykjavík"}],
                )
                prompt = card["generation_prompt"]
                for cue in cues:
                    self.assertIn(cue, prompt)
                for text in (prompt, str(card["style_direction"]), str(card["visual_theme"])):
                    for unrelated in ("command board", "frosted glass", "release ribbon", "status rails", "update badge"):
                        self.assertNotIn(unrelated, text)
                self.assertNotIn("Migration note", prompt)
                self.assertTrue(prompt.endswith("Night Signals\nHall: Northern Lights, Reykjavík"))
                self.assertEqual(card["card_digest"], visual_card_identity_digest(card))

    def test_requested_archetype_ignores_the_words_in_the_copy(self) -> None:
        def look(headline: str) -> tuple:
            card = build_visual_prompt_card(
                kind="report",
                headline=headline,
                poster_archetype="sports_event",
                sections=[{"role": "metric", "title": "Total", "image_text": "12 items"}],
            )
            return card["visual_theme"], card["style_direction"], card["generation_prompt"].replace(headline, "")

        self.assertEqual(look("Winter basketball league"), look("Quarterly revenue"))

    def test_structured_copy_keeps_late_qualifiers_and_receipt_identity(self) -> None:
        headline = "The full list of dates at which a service change for route 31 begins"
        title = "Estimated northbound boarding window for weekday mornings during the December closure only"
        text = " ".join(["Change at the next stop."] * 6) + "  예외 −3.25 km"

        def card_for(value: str) -> dict:
            return build_visual_prompt_card(
                kind="meeting",
                headline=headline,
                sections=[{"role": "detail", "title": title, "image_text": value}],
            )

        card = card_for(text)
        self.assertEqual(card["image_text"]["headline"], headline)
        self.assertEqual(card["sections"][0]["image_text"], text)
        self.assertGreaterEqual(card["sections"][0]["max_words"], len(text.split()))
        self.assertIn(f"{headline}\n{title}: {text}", card["generation_prompt"])
        self.assertNotEqual(card["card_digest"], card_for(text.replace("−", "+"))["card_digest"])

    def test_fixed_ratios_respect_the_crop_and_do_not_extend_the_canvas(self) -> None:
        for ratio, expected in (
            ("horizontal_16_9", "16:9 landscape"),
            ("vertical_9_16", "9:16 mobile"),
            ("square_1_1", "1:1 square"),
            ("portrait_4_5", "4:5 portrait"),
        ):
            with self.subTest(ratio=ratio):
                card = build_visual_prompt_card(
                    kind="meeting", source_text="First fact. Second fact.", aspect_ratio=ratio,
                )
                self.assertEqual(len(card["sections"]), 2)
                self.assertTrue(card["requires_human_or_hermes_review"])
                self.assertTrue(card["missing_structured_inputs"])
                prompt = card["generation_prompt"]
                self.assertIn(expected, prompt)
                self.assertIn("Keep the fixed ratio", prompt)
                self.assertNotIn("extend the canvas", prompt)
                self.assertNotIn("Needs review:", prompt)
                self.assertEqual(prompt.count("First fact."), 1)

    def test_source_list_bullets_do_not_erase_numeric_signs_or_add_draft_copy(self) -> None:
        card = build_visual_prompt_card(kind="report", source_text="-2.5 °C at dawn\n- -7 °C at midnight")
        self.assertEqual(
            [section["image_text"] for section in card["sections"]],
            ["-2.5 °C at dawn", "-7 °C at midnight"],
        )
        self.assertNotIn("Needs review:", card["generation_prompt"])
        self.assertTrue(card["requires_human_or_hermes_review"])

    def test_visual_copy_can_be_denser_when_canvas_can_expand(self) -> None:
        long_text = (
            "A long research card should keep enough concrete source detail for the image generator "
            "to render a useful briefing without shrinking the text into unreadable poster copy."
        )
        card = build_visual_prompt_card(
            kind="research",
            aspect_ratio="long_scroll",
            sections=[{"role": "finding", "title": "Detailed finding", "image_text": long_text}],
        )

        self.assertGreater(card["sections"][0]["max_words"], 18)
        self.assertIn("extend the canvas", card["layout"]["density_rule"])
        self.assertIn("Visible text may be moderately dense", card["generation_prompt"])
        self.assertIn("long vertical document-style canvas", card["generation_prompt"])

    def test_extractive_draft_uses_bounded_source_without_fabricated_claims(self) -> None:
        source = "\n".join(f"Observed line {index} from the supplied notes." for index in range(1, 80))
        card = build_visual_prompt_card(kind="meeting", source_text=source)

        self.assertEqual(card["copy_mode"], "extractive_draft")
        self.assertLessEqual(len(card["source_excerpt"]), 1200)
        combined_copy = " ".join(section["image_text"] for section in card["sections"])
        self.assertIn("Observed line 1", combined_copy)
        self.assertNotIn("owner", combined_copy.lower())
        self.assertNotIn("tests passed", combined_copy.lower())
        self.assertTrue(card["requires_human_or_hermes_review"])

    def test_rejects_unsupported_kind_language_and_malformed_sections(self) -> None:
        with self.assertRaisesRegex(ValueError, "unsupported visual source kind"):
            normalize_source_kind("poster")
        with self.assertRaisesRegex(ValueError, "unsupported visual language"):
            build_visual_prompt_card(
                kind="meeting",
                language="fr",
                sections=[{"role": "summary", "title": "Summary", "image_text": "Text"}],
            )
        with self.assertRaisesRegex(ValueError, "provide at least one"):
            build_visual_prompt_card(kind="meeting")

    def test_generate_action_requires_connected_capability(self) -> None:
        self.assertNotIn("generate_visual_image", visual_wrapper_actions("unknown"))
        self.assertNotIn("generate_visual_image", visual_wrapper_actions("prompt_only"))
        self.assertIn("generate_visual_image", visual_wrapper_actions("connected"))
        self.assertIn("choose_image_generator", visual_wrapper_actions("unknown"))
        self.assertIn("setup_image_generator", visual_wrapper_actions("prompt_only"))
        self.assertNotIn("choose_image_generator", visual_wrapper_actions("connected"))

        setup = image_generation_setup_fallback("unknown")
        self.assertEqual(setup["schema_version"], "image_generation_setup/v1")
        self.assertTrue(setup["required"])
        self.assertEqual(setup["recommended_option"], "gpt-image")
        self.assertEqual(setup["next_action"], "choose_image_generator")
        self.assertIn("GPT image tool", {option["label"] for option in setup["options"]})
        self.assertIn("not generated image", setup["setup_boundary"])

    def test_visual_observation_validation_and_store_boundaries(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = OmhPaths(omh_home=root / ".omh", hermes_home=root / ".hermes")
            artifact = root / "card.png"
            card_id = "20260618T011325Z-github-pr-abc123"

            generated = build_visual_observation(
                card_id=card_id,
                observation_type="generated-image",
                path_or_uri=str(artifact),
                evidence_summary="Wrapper reported generated PNG file.",
                observed_at="2026-06-18T01:13:25Z",
            )

            self.assertEqual(generated["schema_version"], "visual_observation/v1")
            self.assertEqual(generated["observation_type"], "generated_image_observed")
            self.assertEqual(generated["artifact"]["mime_type"], "image/png")
            self.assertIn("visual_qa_passed", generated["does_not_prove"])
            self.assertEqual(validate_visual_observation(generated), [])

            file_uri = build_visual_observation(
                card_id=card_id,
                observation_type="generated-image",
                path_or_uri=artifact.as_uri(),
                evidence_summary="Wrapper reported generated PNG file URI.",
                observed_at="2026-06-18T01:13:26Z",
            )
            self.assertEqual(validate_visual_observation(file_uri), [])

            written = write_visual_observation(paths, generated)
            self.assertEqual(list_visual_observations(paths)[0]["observation_id"], written["observation_id"])
            self.assertTrue(paths.visual_observations_index_path.exists())

            with self.assertRaisesRegex(ValueError, "absolute local path or URI"):
                build_visual_observation(
                    card_id=card_id,
                    observation_type="visual-qa",
                    path_or_uri="relative/card.png",
                    evidence_summary="QA checked.",
                )
            with self.assertRaisesRegex(ValueError, "mime_type"):
                build_visual_observation(
                    card_id=card_id,
                    observation_type="delivery",
                    path_or_uri=str(root / "card.gif"),
                    evidence_summary="Posted to channel.",
                )
            with self.assertRaisesRegex(ValueError, "evidence_summary"):
                build_visual_observation(
                    card_id=card_id,
                    observation_type="generated-image",
                    path_or_uri=str(artifact),
                    evidence_summary="",
                )


if __name__ == "__main__":
    unittest.main()
