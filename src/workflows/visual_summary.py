from __future__ import annotations

import json
import os
import re
import secrets
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import urlparse
from urllib.request import url2pathname

from ..hashutil import sha256_text
from ..local_store import atomic_write_json, ensure_dir, read_json_object_result, utc_now
from ..paths import OmhPaths
from ..plugin_bundle.omh.iso_datetime import strict_fromisoformat


VISUAL_PROMPT_CARD_SCHEMA_VERSION = "visual_prompt_card/v1"
VISUAL_OBSERVATION_SCHEMA_VERSION = "visual_observation/v1"
VISUAL_OBSERVATIONS_INDEX_SCHEMA_VERSION = "omh_visual_observations_index/v1"
IMAGE_GENERATION_CAPABILITY_SCHEMA_VERSION = "image_generation_capability/v1"
IMAGE_GENERATION_SETUP_SCHEMA_VERSION = "image_generation_setup/v1"
POSTER_ARCHETYPE_SCHEMA_VERSION = "poster_archetype/v1"

SOURCE_KINDS = (
    "meeting",
    "github_pr",
    "issue_feedback",
    "research_briefing",
    "report_summary",
    "release_announcement",
)
LANGUAGE_MODES = ("en", "ko", "bilingual", "source")
ASPECT_RATIOS = ("vertical_9_16", "long_scroll", "square_1_1", "portrait_4_5", "horizontal_16_9")
ASPECT_RATIO_CHOICES = ("auto",) + ASPECT_RATIOS
VISUAL_FORMATS = (
    "meeting_recap_card",
    "pr_review_infographic",
    "issue_triage_card",
    "research_briefing_board",
    "report_digest_card",
    "release_announcement_card",
)
VISUAL_FORMAT_CHOICES = ("auto",) + VISUAL_FORMATS
POSTER_ARCHETYPES = (
    "swiss_grid",
    "cinematic_key_art",
    "editorial_magazine",
    "constructivist_photomontage",
    "data_infographic",
    "product_ad",
    "technical_brutalist",
    "museum_exhibition",
    "sports_event",
    "luxury_lookbook",
)
POSTER_ARCHETYPE_CHOICES = ("auto",) + POSTER_ARCHETYPES
CAPABILITY_STATES = ("unknown", "prompt_only", "connected")
OBSERVATION_TYPES = ("generated_image_observed", "visual_qa_observed", "delivery_observed")
SUPPORTED_IMAGE_MIME_TYPES = ("image/png", "image/jpeg", "image/webp")

# What a generated-image observation carries when a `visual_generation_receipt/v1`
# backs it. Deliberately a reference plus the two facts a reader needs in order
# not to overclaim from the observation alone -- which attempt produced it, and
# the digest of the bytes it is about. The route is not among them: it lives on
# the receipt, where the attested set travels with it, so an observation can
# never carry a provider or model without the attestation that qualifies it.
VISUAL_GENERATION_BINDING_KEYS = (
    "action_id",
    "attempt_id",
    "byte_size",
    "card_digest",
    "content_sha256",
    "effect_id",
    "producer",
    "receipt_id",
)

SAFE_VISUAL_ACTIONS = (
    "show_visual_prompt_card",
    "copy_visual_prompt",
    "revise_visual_card",
    "change_visual_language",
    "record_visual_image",
    "record_visual_qa",
    "record_visual_delivery",
    "show_visual_status",
)
IMAGE_GENERATION_SETUP_OPTIONS = (
    {
        "id": "gpt-image",
        "label": "GPT image tool",
        "description": "Use an already available GPT/OpenAI-style image generator outside OMH.",
    },
    {
        "id": "hermes-image-connector",
        "label": "Existing Hermes connector",
        "description": "Use an image-capable connector that the active Hermes environment already exposes.",
    },
    {
        "id": "generic-image-tool",
        "label": "Generic image tool",
        "description": "Copy the prompt into Midjourney, Stable Diffusion, a design tool, or another external generator.",
    },
    {
        "id": "prompt-only",
        "label": "Prompt only",
        "description": "Keep the card prepared and let the user generate or attach an image later.",
    },
)

_SOURCE_KIND_ALIASES = {
    "meeting": "meeting",
    "conversation": "meeting",
    "minutes": "meeting",
    "회의": "meeting",
    "회의록": "meeting",
    "github_pr": "github_pr",
    "pr": "github_pr",
    "pull_request": "github_pr",
    "review_card": "github_pr",
    "issue_feedback": "issue_feedback",
    "issue": "issue_feedback",
    "bug": "issue_feedback",
    "feedback": "issue_feedback",
    "triage": "issue_feedback",
    "이슈": "issue_feedback",
    "버그": "issue_feedback",
    "피드백": "issue_feedback",
    "research_briefing": "research_briefing",
    "research": "research_briefing",
    "news": "research_briefing",
    "competitor": "research_briefing",
    "briefing": "research_briefing",
    "리서치": "research_briefing",
    "뉴스": "research_briefing",
    "경쟁사": "research_briefing",
    "브리핑": "research_briefing",
    "report_summary": "report_summary",
    "report": "report_summary",
    "digest": "report_summary",
    "status_report": "report_summary",
    "리포트": "report_summary",
    "보고서": "report_summary",
    "release_announcement": "release_announcement",
    "release": "release_announcement",
    "announcement": "release_announcement",
    "update": "release_announcement",
    "릴리즈": "release_announcement",
    "업데이트": "release_announcement",
    "공지": "release_announcement",
}
_OBSERVATION_TYPE_ALIASES = {
    "generated-image": "generated_image_observed",
    "generated_image": "generated_image_observed",
    "generated_image_observed": "generated_image_observed",
    "image": "generated_image_observed",
    "visual-qa": "visual_qa_observed",
    "visual_qa": "visual_qa_observed",
    "visual_qa_observed": "visual_qa_observed",
    "qa": "visual_qa_observed",
    "delivery": "delivery_observed",
    "delivered": "delivery_observed",
    "delivery_observed": "delivery_observed",
}
_DEFAULT_AUDIENCE = {
    "meeting": "meeting participants",
    "github_pr": "reviewers",
    "issue_feedback": "product and engineering triage",
    "research_briefing": "operators and decision makers",
    "report_summary": "operators and stakeholders",
    "release_announcement": "users and stakeholders",
}
_HEADLINES = {
    "meeting": "Meeting Image Summary",
    "github_pr": "PR Review Card",
    "issue_feedback": "Issue Triage Card",
    "research_briefing": "Research Briefing Card",
    "report_summary": "Report Digest Card",
    "release_announcement": "Release Announcement Card",
}
_SECTION_TEMPLATES = {
    "meeting": (
        ("summary", "Discussion focus"),
        ("decision", "Decision or open question"),
        ("action", "Next action"),
        ("risk", "Risk or missing evidence"),
    ),
    "github_pr": (
        ("summary", "What changed"),
        ("review_focus", "Review focus"),
        ("verification", "Verification status"),
        ("risk", "Risk note"),
    ),
    "issue_feedback": (
        ("signal", "User signal"),
        ("pain", "Pain point"),
        ("next_action", "Next triage step"),
        ("missing_evidence", "Missing evidence"),
    ),
    "research_briefing": (
        ("topic", "Topic"),
        ("finding", "Key finding"),
        ("implication", "Implication"),
        ("follow_up", "Follow-up"),
    ),
    "report_summary": (
        ("summary", "Executive summary"),
        ("metric", "Metric or signal"),
        ("insight", "Insight"),
        ("next_action", "Next action"),
    ),
    "release_announcement": (
        ("summary", "What is new"),
        ("benefit", "Who benefits"),
        ("migration", "Migration note"),
        ("call_to_action", "Next action"),
    ),
}
_MISSING_INPUTS = {
    "meeting": ("explicit decisions", "action owners", "risks or open questions"),
    "github_pr": ("changed scope", "review focus", "verification evidence", "risk notes"),
    "issue_feedback": ("source boundary", "severity", "suspected area", "next owner"),
    "research_briefing": ("source list", "freshness", "confidence", "follow-up decision"),
    "report_summary": ("report period", "source data", "metric definitions", "decision owner"),
    "release_announcement": ("audience", "new capabilities", "migration notes", "call to action"),
}
_FORMAT_BY_KIND = {
    "meeting": "meeting_recap_card",
    "github_pr": "pr_review_infographic",
    "issue_feedback": "issue_triage_card",
    "research_briefing": "research_briefing_board",
    "report_summary": "report_digest_card",
    "release_announcement": "release_announcement_card",
}
_POSTER_ARCHETYPE_BY_KIND = {
    "meeting": "editorial_magazine",
    "github_pr": "swiss_grid",
    "issue_feedback": "cinematic_key_art",
    "research_briefing": "data_infographic",
    "report_summary": "data_infographic",
    "release_announcement": "product_ad",
}
_POSTER_ARCHETYPE_BY_DOMAIN = {
    "security": "cinematic_key_art",
    "commerce": "product_ad",
    "sports": "sports_event",
    "fashion": "luxury_lookbook",
    "finance": "data_infographic",
    "developer": "technical_brutalist",
    "research": "editorial_magazine",
}
_FORMAT_PROFILES = {
    "meeting_recap_card": {
        "label": "meeting recap visual card",
        "layout_type": "meeting_recap_card",
        "default_aspect_ratio": "vertical_9_16",
        "structure": ("Context", "Decisions", "Owners", "Risks", "Next actions"),
        "theme_direction": "distinguish proposals from agreed decisions",
        "visual_metaphor": "pair each action with its supplied owner on the same line",
    },
    "pr_review_infographic": {
        "label": "PR review infographic",
        "layout_type": "pr_review_infographic",
        "default_aspect_ratio": "square_1_1",
        "structure": ("Summary", "Changed files or surface", "Review focus", "Validation", "Risk", "Conclusion"),
        "theme_direction": "lead with the change and keep review questions separate from results",
        "visual_metaphor": "align evidence beside the change it supports",
    },
    "issue_triage_card": {
        "label": "issue triage visual card",
        "layout_type": "issue_triage_card",
        "default_aspect_ratio": "vertical_9_16",
        "structure": ("Signal", "Impact", "Suspected area", "Next investigation", "Missing evidence"),
        "theme_direction": "separate observed impact from suspected causes",
        "visual_metaphor": "follow the symptom through the supplied investigation steps",
    },
    "research_briefing_board": {
        "label": "research briefing board",
        "layout_type": "research_briefing_board",
        "default_aspect_ratio": "long_scroll",
        "structure": ("Topic", "Findings", "Sources", "Contradictions", "Implications", "Next scan"),
        "theme_direction": "keep caveats close to findings",
        "visual_metaphor": "group claims with their sources",
    },
    "report_digest_card": {
        "label": "report digest card",
        "layout_type": "report_digest_card",
        "default_aspect_ratio": "long_scroll",
        "structure": ("Executive summary", "Metrics", "Trend", "Insight", "Decision", "Follow-up"),
        "theme_direction": "keep units, time periods and uncertainty beside each measure",
        "visual_metaphor": "align comparable values on a common axis",
    },
    "release_announcement_card": {
        "label": "release announcement card",
        "layout_type": "release_announcement_card",
        "default_aspect_ratio": "square_1_1",
        "structure": ("What is new", "Why it matters", "Who benefits", "Migration note", "Call to action"),
        "theme_direction": "lead with the subject of the announcement",
        "visual_metaphor": "group practical details into one secondary reading area",
    },
}
_POSTER_ARCHETYPE_PROFILES = {
    "swiss_grid": {
        "label": "Swiss grid information poster",
        "visual_grammar": "strict modular grid, asymmetric alignment, generous margins, precise hierarchy, minimal decoration",
        "composition_principle": "use a rational grid with clear columns, baseline rhythm, and one dominant information axis",
        "type_treatment": "clean grotesk typography, strong scale contrast, compact labels, no ornamental headline effects",
        "image_strategy": "set the title across the grid and align details to one edge of it, leaving a column deliberately empty",
        "light": "use solid ink values with contrast between type sizes and open paper",
        "camera": "straight-on flat artwork with optically aligned margins and no perspective",
        "texture_finish": "matte paper, quiet ink, crisp rule lines, subtle print grain, refined white or neutral negative space",
        "background_behavior": "keep the background disciplined and architectural; let structure and spacing carry the premium feel",
        "best_for": ("PR reviews", "release notes", "technical summaries", "operator checklists"),
        "avoid": "avoid decorative collage, noisy backgrounds, centered poster symmetry, and vague marketing composition",
    },
    "cinematic_key_art": {
        "label": "Cinematic key-art poster",
        "visual_grammar": "dramatic subject scene, foreground information panels, atmosphere, contrast, hero focal point",
        "composition_principle": "build a film-poster reading path: scene first, title second, evidence/status modules third",
        "type_treatment": "bold cinematic headline with controlled tracking, compact dossier labels, high-contrast support copy",
        "image_strategy": "pick the decisive moment in the supplied story and preserve a quiet title field opposite the subject",
        "light": "use a motivated edge light to separate the silhouette from the midground and let shadows fall away from the type",
        "camera": "use a foreground occluder to frame the action, with focus on the decisive detail",
        "texture_finish": "consistent grain across depth planes and contact shadows where objects meet",
        "background_behavior": "make the background feel like a premium still from the domain, not a plain wallpaper behind cards",
        "best_for": ("security incidents", "high-risk issue triage", "launch moments", "operator alerts"),
        "avoid": "avoid generic dark glass panels, empty gradients, stock cyber icons, and unreadable poster drama",
    },
    "editorial_magazine": {
        "label": "Editorial magazine spread",
        "visual_grammar": "magazine cover/spread hierarchy, pull quotes, captions, section gutters, editorial rhythm",
        "composition_principle": "combine a strong masthead-like title with feature blocks, callouts, and a paced reading flow",
        "type_treatment": "editorial serif or refined sans pairings, smart captions, compact deck copy, visible section labels",
        "image_strategy": "crop one subject across the gutter and let its edge set the alignment of the first caption",
        "light": "let broad side light model the subject against a low-detail text column",
        "camera": "choose an environmental portrait or documentary still life based on the named subject, keeping the focal detail clear of the gutter",
        "texture_finish": "matte paper with crisp type and a continuous photographic midtone range",
        "background_behavior": "let the scene feel published and curated while preserving the OMH evidence footer and modules",
        "best_for": ("meeting recaps", "research briefs", "strategy notes", "human-readable reports"),
        "avoid": "avoid rigid dashboard grids when the content needs narrative context or editorial pacing",
    },
    "constructivist_photomontage": {
        "label": "Constructivist photomontage",
        "visual_grammar": "diagonal force, layered photo fragments, bold blocks, arrows, stamps, urgency, propaganda-poster energy",
        "composition_principle": "activate diagonals and overlapping shapes while keeping each OMH content module readable",
        "type_treatment": "condensed bold labels, overprinted accents and level text blocks",
        "image_strategy": "cut one subject into large and small repeats along a shared diagonal, leaving a level strip for factual copy",
        "light": "unify fragments by matching black points and using a second ink for direction",
        "camera": "vary crop scale across the diagonal while holding body text horizontal",
        "texture_finish": "risograph ink, paper wear, halftone, torn-edge collage, rubber-stamp marks, tactile print layers",
        "background_behavior": "use motion and collision deliberately; do not let collage obscure factual copy or evidence states",
        "best_for": ("campaigns", "urgent internal alerts", "release announcements", "retrospective narratives"),
        "avoid": "avoid chaotic collage, unreadable rotated body text, or vintage styling unrelated to the subject",
    },
    "data_infographic": {
        "label": "Data infographic poster",
        "visual_grammar": "charts, ladders, timelines, evidence bands, metrics, annotations, source-to-insight flow",
        "composition_principle": "compare like units on a common scale, start magnitude bars at zero and keep uncertainty adjacent",
        "type_treatment": "metric-first numbers, concise labels, clear legends, short annotation copy, strong source citations",
        "image_strategy": "use a chart only for supplied comparable values, otherwise use a labeled sequence of findings without invented axes or trends",
        "light": "use uniform flat fills with redundant shape or text labels for distinctions carried by color",
        "camera": "orthographic plotting area with room outside the marks for direct labels and units",
        "texture_finish": "sharp ink edges, unobtrusive ticks and an even ground",
        "background_behavior": "support analysis and comparison; every visual element should explain structure, scale, trend, or caveat",
        "best_for": ("research scans", "reports", "finance metrics", "ops reviews", "market briefings"),
        "avoid": "avoid decorative charts without meaning, fake numbers, unlabeled axes, or infographic clutter",
    },
    "product_ad": {
        "label": "Product announcement ad",
        "visual_grammar": "one focal subject and a concise path from headline to supporting details",
        "composition_principle": "let one edge of the subject establish the spine for the supplied details",
        "type_treatment": "bold launch headline with a compact supporting line and a distinct action only if supplied",
        "image_strategy": "demonstrate one defining feature through scale or use, or set a type-led announcement for an abstract subject",
        "light": "use a broad reflection to describe gloss, grazing light for texture and contact shadows for weight",
        "camera": "choose the angle revealing the defining feature without distorting the silhouette or covering labels",
        "texture_finish": "keep edges sharp and retain detail in both highlights and shadow",
        "background_behavior": "make the subject feel launch-ready while retaining source facts and evidence boundaries",
        "best_for": ("release announcements", "commerce PRs", "feature launches", "customer-facing updates"),
        "avoid": "avoid generic SaaS gradient cards, overpromising claims, and fake customer proof",
    },
    "technical_brutalist": {
        "label": "Technical brutalist systems poster",
        "visual_grammar": "raw systems panels built from supplied identifiers, hard borders and monospace labels",
        "composition_principle": "set supplied identifiers and evidence on a shared alignment rail and leave a strong break before open questions",
        "type_treatment": "monospace or industrial sans labels, aligned values, compact technical copy and high-contrast separators",
        "image_strategy": "use the supplied text itself as the graphic, with hard rules between scopes and no invented logs, badges or UI",
        "light": "use stark ink contrast and reserve emphasis for the decisive line",
        "camera": "flat, front-facing print with fixed-width alignment and no skew",
        "texture_finish": "clean rule intersections and crisp monospaced glyphs",
        "background_behavior": "make it feel engineered and inspectable rather than glossy marketing; preserve technical evidence labels",
        "best_for": ("GitHub PR cards", "runtime status", "coding handoffs", "architecture or CI reviews"),
        "avoid": "avoid vague futuristic neon, fake code gibberish, and decorative circuits that do not support the workflow",
    },
    "museum_exhibition": {
        "label": "Museum exhibition placard",
        "visual_grammar": "a full-bleed exhibition print with a single sculptural focus, generous negative space and precise curatorial captions",
        "composition_principle": "let the subject's most distinctive contour cut across the frame and echo that shape in the empty space",
        "type_treatment": "set a distinct exhibition title directly in the open field and align the smaller details on a shared baseline",
        "image_strategy": "isolate one artifact drawn from the supplied subject, large enough to reveal how it was made, without a gallery mockup",
        "light": "rake a broad side light across the surface and retain detail in the deepest shadow and brightest edge",
        "camera": "use a close three-quarter view to reveal both profile and surface, with natural perspective and a sharp defining edge",
        "texture_finish": "resolve the actual material at close range against a seamless low-contrast ground",
        "background_behavior": "create trust through restraint and provenance; do not overdramatize routine context",
        "best_for": ("evidence reviews", "retrospectives", "research archives", "careful meeting summaries"),
        "avoid": "avoid busy dashboards, hype language, and cinematic effects when the card should feel archival",
    },
    "sports_event": {
        "label": "Sports event poster",
        "visual_grammar": "kinetic diagonal motion, scoreboard hierarchy, field/court texture, gear closeups, event energy",
        "composition_principle": "use movement and arena depth to guide the eye from headline to numbered modules to final status",
        "type_treatment": "bold condensed sports headline, scoreboard numerals, jersey-tag labels, short energetic section copy",
        "image_strategy": "use a line from the sport itself to carry the eye into the subject, leaving the direction of travel open",
        "light": "use directional light to pick out contact with the playing surface and keep critical details clear",
        "camera": "freeze the point of contact and confine motion streaks to the trailing edge",
        "texture_finish": "rubber grain, chalk lines, jersey knit, scoreboard LEDs, sweat/glare, shoe scuffs, arena haze",
        "background_behavior": "make the card feel athletic through motion, lens, material, and spatial cues rather than only changing colors",
        "best_for": ("sports research", "team updates", "sponsorship briefs", "gear or club announcements"),
        "avoid": "avoid corporate cards with sports icons pasted on top, static grids, and generic blue/orange palettes",
    },
    "luxury_lookbook": {
        "label": "Luxury lookbook poster",
        "visual_grammar": "fashion-editorial spacing, textile closeups, model/lookbook framing, refined annotations, seasonal mood",
        "composition_principle": "use negative space, tactile material detail, and editorial callouts around a hero garment or mood board",
        "type_treatment": "refined fashion typography, small garment-tag labels, understated headline, elegant section rhythm",
        "image_strategy": "frame a defining fold or seam against open space and use its angle to anchor a narrow caption column",
        "light": "use diffuse side light and negative fill to separate folds without clipping highlights",
        "camera": "keep the textile plane in focus and crop where construction and drape remain legible",
        "texture_finish": "woven fabric, satin sheen, paper grain, stitching, polished pins, glossy proof sheets, soft studio shadows",
        "background_behavior": "make the card feel like a premium editorial asset, not a software dashboard with fashion colors",
        "best_for": ("fashion reports", "lookbook releases", "style research", "brand announcements"),
        "avoid": "avoid oversized UI tiles, generic gradients, cheap stock runway imagery, and cluttered product grids",
    },
}
_SECTION_TEXT_MAX_WORDS = 28
_GRAPHIC_ARCHETYPES = frozenset({"swiss_grid", "data_infographic", "technical_brutalist", "constructivist_photomontage"})
_DEFAULT_VISUAL_MARK = "OMH generated"
_PREMIUM_IMAGE_QUALITY = (
    "Premium image standard: make one subject or comparison recognizable at thumbnail size "
    "and keep every label legible at delivery size."
)
_PREMIUM_BACKGROUND_PLATE_RULE = (
    "Background plate requirement: reserve low-detail space for type before placing the subject or plotting marks."
)
_PREMIUM_AVOID_STYLE = "Avoid color-swapped templates, generic glass cards and decorative details unrelated to the source."
_DOMAIN_PROFILES = {
    "security": {
        "label": "security operations",
        "keywords": (
            "security",
            "risk",
            "login",
            "auth",
            "mfa",
            "password",
            "breach",
            "injection",
            "prompt injection",
            "attack",
            "threat",
            "vulnerability",
            "anomaly",
            "containment",
        ),
        "style_family": "secure systems interface",
        "background_scene": "security operations center, auth-log streams, access-control grid, terminal diagnostics, shield/lock geometry",
        "motifs": ("auth log rows", "shield outline", "lock nodes", "red anomaly pulses", "network trace lines"),
        "palette": "deep graphite, alert red, electric cyan, muted violet, restrained warning highlights",
        "composition": "layer the content over a controlled security dashboard, with threat lanes and containment checkpoints instead of a generic card stack",
        "scene_quality": "cinematic security operations room with layered monitor glow, shallow depth, reflected glass, and a dark systems wall behind the content",
        "background_plate": "photo-real SOC analyst desk, multiple monitor walls, blurred incident map, access-control console, cable shadows, and red/cyan alert spill in the room",
        "material_texture": "matte graphite panels, translucent terminal glass, LED pixels, cable shadows, red alert bloom, and subtle fingerprint/noise grain",
        "depth_lighting": "low-key cinematic lighting with screen reflections, volumetric haze, rim-lit shield geometry, and crisp foreground text panels",
        "camera_treatment": "35mm cinematic close-up, shallow depth of field, anamorphic monitor highlights, realistic reflection falloff, and readable foreground overlays",
    },
    "commerce": {
        "label": "commerce and shopping",
        "keywords": (
            "shopping",
            "checkout",
            "cart",
            "coupon",
            "wishlist",
            "product",
            "inventory",
            "shipping",
            "payment",
            "price",
            "retail",
            "store",
            "customer",
            "purchase",
        ),
        "style_family": "retail product system",
        "background_scene": "product shelf, checkout receipt, cart flow, price tags, package labels, clean storefront interface",
        "motifs": ("product tiles", "receipt strips", "cart path", "price tags", "package labels"),
        "palette": "warm off-white, retail green, checkout teal, soft gold, product-photo neutrals",
        "composition": "make the reading path feel like a product journey from discovery to cart, with receipt and product-card details",
        "scene_quality": "premium retail product photo set with real checkout counter surfaces, soft product shadows, packaging props, and receipt paper depth",
        "background_plate": "editorial checkout countertop photo with tactile receipts, folded packaging, product labels, scanner glass, soft shadows, and a warm retail counter glow",
        "material_texture": "coated paper receipts, satin packaging, soft plastic labels, brushed counter surface, product-card embossing, and gentle studio grain",
        "depth_lighting": "bright editorial product lighting with softboxes, realistic contact shadows, warm highlights, and clean readable foreground modules",
        "camera_treatment": "premium product-photography angle, macro paper texture, softbox reflections, shallow prop depth, and clean overlay spacing",
    },
    "sports": {
        "label": "sports field and gear",
        "keywords": (
            "sports",
            "basketball",
            "running",
            "runner",
            "league",
            "club",
            "gear",
            "team",
            "race",
            "court",
            "track",
            "athlete",
            "sponsorship",
            "recovery",
            "compression",
            "shoes",
        ),
        "style_family": "kinetic sports editorial",
        "background_scene": "court markings, running-track lanes, jersey fabric, equipment silhouettes, scoreboard rhythm, motion streaks",
        "motifs": ("court arcs", "track lanes", "scoreboard blocks", "gear silhouettes", "motion arrows"),
        "palette": "stadium navy, court green, track orange, chalk white, energetic accent colors",
        "composition": "use diagonal motion, scoreboard callouts, and field/court spatial cues so the card feels athletic rather than corporate",
        "scene_quality": "sports editorial background with real court or track texture, equipment close-ups, motion blur, sweat/chalk detail, and stadium depth",
        "background_plate": "real court or running-track surface photographed at ground level, with chalk marks, shoe scuffs, gear close-ups, scoreboard glow, and crowd-depth bokeh",
        "material_texture": "rubber court grain, jersey knit, scuffed sneaker leather, chalk lines, scoreboard LEDs, and energetic motion streaks",
        "depth_lighting": "arena-style directional light with crisp shadows, kinetic depth, foreground gear silhouettes, and readable overlay panels",
        "camera_treatment": "sports editorial low-angle lens, motion blur on background action, sharp foreground callouts, rim light, and energetic diagonal composition",
    },
    "fashion": {
        "label": "fashion editorial",
        "keywords": (
            "fashion",
            "outfit",
            "lookbook",
            "runway",
            "wear",
            "apparel",
            "streetwear",
            "style",
            "fabric",
            "garment",
            "collection",
            "model",
            "fit",
            "sneaker",
            "jacket",
        ),
        "style_family": "editorial lookbook",
        "background_scene": "fashion editorial set, fabric swatches, runway light, garment tags, magazine spread, outfit annotations",
        "motifs": ("fabric texture", "lookbook frame", "garment tag", "runway strip", "annotation pins"),
        "palette": "soft studio white, ink black, muted blush, silver, one seasonal accent",
        "composition": "treat sections like editorial callouts around a lookbook spread, not like software dashboard cards",
        "scene_quality": "high-fashion editorial set with real fabric swatches, garment close-ups, magazine paper depth, runway light, and tasteful negative space",
        "background_plate": "fashion magazine editorial table with layered fabric swatches, garment tags, stitched details, runway-light spill, printed proof sheets, and tactile paper grain",
        "material_texture": "woven fabric, satin sheen, paper grain, garment tags, stitched seams, soft studio backdrop, and polished metal pins",
        "depth_lighting": "luxury studio lighting with soft shadows, shallow depth of field, glossy magazine highlights, and quiet readable callouts",
        "camera_treatment": "editorial still-life lens, shallow focus on textile detail, soft studio falloff, restrained luxury contrast, and magazine-layout negative space",
    },
    "finance": {
        "label": "finance and metrics",
        "keywords": ("finance", "revenue", "margin", "sales", "growth", "budget", "forecast", "roi", "metric", "kpi", "cost"),
        "palette": "midnight blue, paper white, measured green, amber warning, steel gray",
    },
    "developer": {
        "label": "developer workflow",
        "keywords": ("github", "pr", "pull request", "merge", "ci", "test", "code", "deploy", "repo", "review", "branch"),
        "palette": "dark slate, code blue, success green, review purple, CI amber",
    },
    "research": {
        "label": "research synthesis",
        "keywords": ("research", "source", "survey", "competitor", "news", "briefing", "scan", "market", "finding", "evidence"),
        "style_family": "research wall",
        "background_scene": "source cards, evidence pins, synthesis map, memo paper, citation strips, analyst workspace",
        "motifs": ("source pins", "citation strips", "synthesis nodes", "briefing memo", "confidence markers"),
        "palette": "warm paper, ink navy, evidence blue, muted green, caution amber",
        "composition": "show source-to-insight flow with clear caveats and next-scan space",
        "scene_quality": "research studio wall with pinned source clippings, paper scans, notebook texture, evidence strings, and analyst desk depth",
        "background_plate": "analyst research wall and desk with pinned clippings, notebook pages, citation strips, binder clips, scanned paper texture, and layered source piles",
        "material_texture": "archival paper grain, sticky notes, ink marks, cork board, translucent source cards, binder clips, and citation strips",
        "depth_lighting": "warm desk-lamp lighting with shallow depth, layered documents, soft shadows, and calm analytical focus",
        "camera_treatment": "documentary research-desk angle, warm lamp falloff, macro paper detail, soft background pins, and readable synthesis overlays",
    },
    "operations": {
        "label": "operations briefing",
        "keywords": (),
    },
}
_MIME_BY_SUFFIX = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}
_SLUG_RE = re.compile(r"[^a-z0-9]+")
_VISUAL_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,180}$")
_SHA256_RE = re.compile(r"^[a-f0-9]{64}$")


def new_visual_card_id(
    kind: str,
    *,
    payload: dict[str, Any] | None = None,
    now: datetime | str | None = None,
) -> str:
    basis = payload or {"source_kind": normalize_source_kind(kind), "created_at": _stamp(now) if now else "deterministic"}
    digest = sha256_text(_stable_json(basis))[:12]
    return f"{_slugify(normalize_source_kind(kind))}-{digest}"


def visual_card_identity_digest(card: dict[str, Any]) -> str:
    """The sha256 digest of one prompt card's identity payload.

    Exactly the fields `new_visual_card_id` already hashes, over the full digest
    rather than its first twelve characters. A receipt binds this rather than
    the card id because ids are short and revisions are what a stale-card warning
    is about: revise the copy, the language, the archetype, or the aspect ratio
    and the digest moves even when a caller reuses the id.
    """
    return sha256_text(_stable_json(_visual_card_identity_payload(card)))


def valid_visual_id(value: str) -> bool:
    """Whether a card or observation identifier is safe to put in a path.

    Public because the receipt contract binds card ids too, and a second
    spelling of this rule is how one surface starts accepting an id the other
    refuses.
    """
    return _valid_visual_id(str(value))


def normalize_source_kind(kind: str) -> str:
    value = str(kind).strip().lower()
    canonical = _SOURCE_KIND_ALIASES.get(value)
    if canonical is None:
        raise ValueError(f"unsupported visual source kind: {kind}; expected one of {', '.join(SOURCE_KINDS)}")
    return canonical


def parse_section_arg(value: str) -> dict[str, str]:
    parts = str(value).split(":")
    if len(parts) != 3 or not all(part.strip() for part in parts):
        raise ValueError("--section must use role:title:text with exactly three colon-separated fields")
    role, title, text = (part.strip() for part in parts)
    return {"role": role, "title": title, "image_text": text}


def build_visual_prompt_card(
    *,
    kind: str,
    headline: str = "",
    audience: str = "",
    language: str = "source",
    aspect_ratio: str = "auto",
    visual_format: str = "auto",
    poster_archetype: str = "auto",
    minimal: bool = False,
    sections: list[dict[str, str]] | None = None,
    source_text: str = "",
    capability_state: str = "unknown",
    card_id: str | None = None,
    created_at: str | None = None,
) -> dict[str, Any]:
    source_kind = normalize_source_kind(kind)
    if language not in LANGUAGE_MODES:
        raise ValueError(f"unsupported visual language: {language}; expected one of {', '.join(LANGUAGE_MODES)}")
    resolved_format = resolve_visual_format(source_kind, visual_format)
    format_profile = _FORMAT_PROFILES[resolved_format]
    resolved_aspect_ratio = resolve_aspect_ratio(aspect_ratio, resolved_format)
    if capability_state not in CAPABILITY_STATES:
        raise ValueError(f"unsupported visual capability state: {capability_state}; expected one of {', '.join(CAPABILITY_STATES)}")

    source_excerpt = _source_excerpt(source_text)
    structured_sections = [_normalize_section(item, index) for index, item in enumerate(sections or [], start=1)]
    if structured_sections:
        copy_mode = "structured"
        requires_review = False
        missing_inputs: list[str] = []
        visual_sections = structured_sections
    elif source_excerpt:
        copy_mode = "extractive_draft"
        requires_review = True
        missing_inputs = list(_MISSING_INPUTS[source_kind])
        visual_sections = _extractive_sections(source_kind, source_excerpt)
        if not visual_sections:
            raise ValueError("provide at least one source detail")
    else:
        raise ValueError("provide at least one --section, positional source text, or --from-file input")

    resolved_headline = str(headline).strip() or _HEADLINES[source_kind]
    # Generated headings and missing-input reminders are never subject evidence.
    domain_profile = _domain_profile_for_card(source_kind, headline, structured_sections, source_excerpt)
    domain_key = _domain_key_for_profile(domain_profile)
    resolved_poster_archetype = resolve_poster_archetype(source_kind, poster_archetype, domain_profile=domain_profile)
    poster_profile = _POSTER_ARCHETYPE_PROFILES[resolved_poster_archetype]
    theme = _art_direction(domain_key, resolved_poster_archetype)
    density_rule = (
        "Visible text may be moderately dense. Use more rows and extend the canvas rather than shrinking text."
        if resolved_aspect_ratio == "long_scroll"
        else "Keep the fixed ratio. If copy does not fit, simplify the artwork or request an edited proof before rendering."
    )
    record = {
        "schema_version": VISUAL_PROMPT_CARD_SCHEMA_VERSION,
        "card_id": "",
        "status": "prepared",
        "copy_mode": copy_mode,
        "requires_human_or_hermes_review": requires_review,
        "missing_structured_inputs": missing_inputs,
        "source_kind": source_kind,
        "audience": str(audience).strip() or _DEFAULT_AUDIENCE[source_kind],
        "languages": _languages(language),
        "aspect_ratio": resolved_aspect_ratio,
        "visual_format": resolved_format,
        "domain_key": domain_key,
        "poster_archetype": resolved_poster_archetype,
        "layout": {
            "type": format_profile["layout_type"],
            "sections": [section["role"] for section in visual_sections],
            "hierarchy": ", ".join(section["title"] for section in visual_sections),
            "recommended_aspect_ratio": format_profile["default_aspect_ratio"],
            "poster_archetype": resolved_poster_archetype,
            "brand_mark": _DEFAULT_VISUAL_MARK,
            "composition_rule": (
                "Preserve supplied source label, headline, readable section modules, evidence footer and a small OMH generated mark. "
                "Use the selected poster grammar to group the copy."
            ),
            "poster_archetype_rule": (
                "Keep source kind, domain scene, and poster archetype separate: source kind controls information structure, "
                "domain controls subject matter and material world, poster archetype controls the visual grammar."
            ),
            "quality_rule": _PREMIUM_IMAGE_QUALITY,
            "background_plate_rule": _PREMIUM_BACKGROUND_PLATE_RULE,
            "density_rule": density_rule,
        },
        "format_profile": {
            "label": format_profile["label"],
            "structure": list(format_profile["structure"]),
            "theme_direction": format_profile["theme_direction"],
            "visual_metaphor": format_profile["visual_metaphor"],
        },
        "visual_theme": theme,
        "poster_archetype_profile": _public_poster_archetype_profile(resolved_poster_archetype, poster_profile),
        "sections": visual_sections,
        "image_text": {
            "headline": resolved_headline,
            "footer": _DEFAULT_VISUAL_MARK,
            "evidence_footer": "prepared, not evidence",
        },
        "style_direction": {
            "mood": f"{theme['style_family']} with {format_profile['theme_direction']}",
            "domain_key": domain_key,
            "background": theme["background_scene"],
            "scene_quality": theme["scene_quality"],
            "background_plate": theme["background_plate"],
            "material_texture": theme["material_texture"],
            "depth_lighting": theme["depth_lighting"],
            "camera_treatment": theme["camera_treatment"],
            "motifs": list(theme["motifs"]),
            "composition": theme["composition"],
            "poster_archetype": resolved_poster_archetype,
            "poster_visual_grammar": poster_profile["visual_grammar"],
            "poster_composition_principle": poster_profile["composition_principle"],
            "poster_type_treatment": poster_profile["type_treatment"],
            "poster_image_strategy": poster_profile["image_strategy"],
            "poster_texture_finish": poster_profile["texture_finish"],
            "typography": "readable labels, medium-density copy, and enough canvas height for the selected format",
            "palette": theme["palette"],
            "avoid_style": _PREMIUM_AVOID_STYLE,
        },
        "generation_prompt": _generation_prompt(
            source_kind,
            resolved_headline,
            visual_sections,
            language,
            resolved_aspect_ratio,
            resolved_format,
            theme,
            resolved_poster_archetype,
            density_rule,
            minimal=minimal,
            requested_archetype=poster_archetype,
        ),
        "negative_prompt": (
            "Do not invent facts, owners, decisions, test results, approvals, or delivery claims. "
            "Do not render tiny unreadable paragraphs. Do not hide source uncertainty. "
            "Do not add logos or platform marks unless the user supplied them."
        ),
        "quality_checks": _quality_checks(),
        "capability_detection": {
            "schema_version": IMAGE_GENERATION_CAPABILITY_SCHEMA_VERSION,
            "state": capability_state,
            "meaning": "Wrapper-reported generator availability only; not generation evidence.",
        },
        "capability_setup": image_generation_setup_fallback(capability_state),
        "available_actions": visual_wrapper_actions(capability_state),
        "source_excerpt": source_excerpt,
        "not_evidence_until_observed": [
            "image_generated",
            "visual_qa_passed",
            "delivered",
        ],
    }
    if minimal:
        # Preserve the card's reference inventory for existing consumers. Only
        # the copy and explicit constraints travel to the image generator.
        record["style_direction"]["guidance"] = "minimal"
        record["layout"]["composition_rule"] = "Keep supplied text legible and use the supplied dimensions."
        record["layout"]["poster_archetype_rule"] = (
            "Use the requested archetype without copying the catalog examples."
            if poster_archetype != "auto" else
            "The inferred archetype and theme are metadata only. Compose freely from the brief."
        )
    if created_at is not None:
        record["created_at"] = created_at
    record["card_id"] = card_id or new_visual_card_id(source_kind, payload=_visual_card_identity_payload(record))
    # Published on the card because a receipt binds the revision, not the id, and
    # a caller that has to recompute a digest to file one will eventually file it
    # against the wrong revision. Derived from the identity payload alone, so
    # carrying it here cannot change it.
    record["card_digest"] = visual_card_identity_digest(record)
    errors = validate_visual_prompt_card(record)
    if errors:
        raise ValueError("; ".join(errors))
    return record


def resolve_visual_format(source_kind: str, visual_format: str = "auto") -> str:
    if visual_format not in VISUAL_FORMAT_CHOICES:
        raise ValueError(f"unsupported visual format: {visual_format}; expected one of {', '.join(VISUAL_FORMAT_CHOICES)}")
    if visual_format == "auto":
        return _FORMAT_BY_KIND[normalize_source_kind(source_kind)]
    return visual_format


def resolve_poster_archetype(
    source_kind: str,
    poster_archetype: str = "auto",
    *,
    domain_profile: dict[str, Any] | None = None,
) -> str:
    if poster_archetype not in POSTER_ARCHETYPE_CHOICES:
        raise ValueError(
            f"unsupported poster archetype: {poster_archetype}; expected one of {', '.join(POSTER_ARCHETYPE_CHOICES)}"
        )
    if poster_archetype != "auto":
        return poster_archetype
    domain_key = _domain_key_for_profile(domain_profile) if domain_profile else ""
    if domain_key in _POSTER_ARCHETYPE_BY_DOMAIN:
        return _POSTER_ARCHETYPE_BY_DOMAIN[domain_key]
    return _POSTER_ARCHETYPE_BY_KIND[normalize_source_kind(source_kind)]


def resolve_aspect_ratio(aspect_ratio: str, visual_format: str) -> str:
    if aspect_ratio not in ASPECT_RATIO_CHOICES:
        raise ValueError(f"unsupported visual aspect ratio: {aspect_ratio}; expected one of {', '.join(ASPECT_RATIO_CHOICES)}")
    if aspect_ratio == "auto":
        return str(_FORMAT_PROFILES[visual_format]["default_aspect_ratio"])
    return aspect_ratio


def validate_visual_prompt_card(record: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if record.get("schema_version") != VISUAL_PROMPT_CARD_SCHEMA_VERSION:
        errors.append("schema_version must be visual_prompt_card/v1")
    if not _valid_visual_id(str(record.get("card_id", ""))):
        errors.append("card_id must contain only letters, digits, and hyphens, and must not contain path separators")
    if "card_digest" in record and not _SHA256_RE.match(str(record.get("card_digest", ""))):
        errors.append("card_digest must be the sha256 hex digest of the card identity payload")
    if record.get("status") != "prepared":
        errors.append("status must be prepared")
    if record.get("copy_mode") not in {"structured", "extractive_draft"}:
        errors.append("copy_mode must be structured or extractive_draft")
    source_kind = str(record.get("source_kind", ""))
    if source_kind not in SOURCE_KINDS:
        errors.append(f"source_kind must be one of {', '.join(SOURCE_KINDS)}")
    if record.get("aspect_ratio") not in ASPECT_RATIOS:
        errors.append(f"aspect_ratio must be one of {', '.join(ASPECT_RATIOS)}")
    if not isinstance(record.get("languages"), list) or not record.get("languages"):
        errors.append("languages must be a non-empty list")
    if not isinstance(record.get("sections"), list) or not record.get("sections"):
        errors.append("sections must be a non-empty list")
    else:
        for index, section in enumerate(record["sections"], start=1):
            if not isinstance(section, dict):
                errors.append(f"sections[{index}] must be an object")
                continue
            if not str(section.get("role", "")).strip():
                errors.append(f"sections[{index}].role is required")
            if not str(section.get("title", "")).strip():
                errors.append(f"sections[{index}].title is required")
            if not str(section.get("image_text", "")).strip():
                errors.append(f"sections[{index}].image_text is required")
            if section.get("priority") not in {"primary", "secondary", "supporting"}:
                errors.append(f"sections[{index}].priority must be primary, secondary, or supporting")
            if int(section.get("max_words", 0) or 0) < 4:
                errors.append(f"sections[{index}].max_words must be at least 4")
    if record.get("visual_format") not in VISUAL_FORMATS:
        errors.append(f"visual_format must be one of {', '.join(VISUAL_FORMATS)}")
    domain_key = str(record.get("domain_key", ""))
    if domain_key not in _DOMAIN_PROFILES:
        errors.append(f"domain_key must be one of {', '.join(sorted(_DOMAIN_PROFILES))}")
    if record.get("poster_archetype") not in POSTER_ARCHETYPES:
        errors.append(f"poster_archetype must be one of {', '.join(POSTER_ARCHETYPES)}")
    layout = record.get("layout", {})
    allowed_layout_types = {str(profile["layout_type"]) for profile in _FORMAT_PROFILES.values()}
    if not isinstance(layout, dict) or layout.get("type") not in allowed_layout_types:
        errors.append(f"layout.type must be one of {', '.join(sorted(allowed_layout_types))}")
    elif layout.get("poster_archetype") != record.get("poster_archetype"):
        errors.append("layout.poster_archetype must match poster_archetype")
    profile = record.get("format_profile", {})
    if not isinstance(profile, dict) or not str(profile.get("theme_direction", "")).strip():
        errors.append("format_profile.theme_direction is required")
    visual_theme = record.get("visual_theme")
    if not isinstance(visual_theme, dict):
        errors.append("visual_theme must be an object")
    else:
        for field in (
            "domain_key",
            "label",
            "style_family",
            "background_scene",
            "palette",
            "composition",
            "scene_quality",
            "background_plate",
            "material_texture",
            "depth_lighting",
            "camera_treatment",
            "avoid_style",
        ):
            if not str(visual_theme.get(field, "")).strip():
                errors.append(f"visual_theme.{field} is required")
        if visual_theme.get("domain_key") != record.get("domain_key"):
            errors.append("visual_theme.domain_key must match domain_key")
        if not isinstance(visual_theme.get("motifs"), list) or not visual_theme.get("motifs"):
            errors.append("visual_theme.motifs must be a non-empty list")
    poster_profile = record.get("poster_archetype_profile")
    if not isinstance(poster_profile, dict):
        errors.append("poster_archetype_profile must be an object")
    else:
        if poster_profile.get("schema_version") != POSTER_ARCHETYPE_SCHEMA_VERSION:
            errors.append("poster_archetype_profile.schema_version must be poster_archetype/v1")
        if poster_profile.get("id") != record.get("poster_archetype"):
            errors.append("poster_archetype_profile.id must match poster_archetype")
        for field in (
            "label",
            "visual_grammar",
            "composition_principle",
            "type_treatment",
            "image_strategy",
            "texture_finish",
            "background_behavior",
            "avoid",
        ):
            if not str(poster_profile.get(field, "")).strip():
                errors.append(f"poster_archetype_profile.{field} is required")
        if not isinstance(poster_profile.get("best_for"), list) or not poster_profile.get("best_for"):
            errors.append("poster_archetype_profile.best_for must be a non-empty list")
    style_direction = record.get("style_direction", {})
    if isinstance(style_direction, dict):
        if style_direction.get("domain_key") != record.get("domain_key"):
            errors.append("style_direction.domain_key must match domain_key")
        if style_direction.get("poster_archetype") != record.get("poster_archetype"):
            errors.append("style_direction.poster_archetype must match poster_archetype")
        if isinstance(poster_profile, dict) and str(poster_profile.get("visual_grammar", "")).strip():
            if style_direction.get("poster_visual_grammar") != poster_profile.get("visual_grammar"):
                errors.append("style_direction.poster_visual_grammar must match poster_archetype_profile.visual_grammar")
    else:
        errors.append("style_direction must be an object")
    setup = record.get("capability_setup", {})
    if not isinstance(setup, dict) or setup.get("schema_version") != IMAGE_GENERATION_SETUP_SCHEMA_VERSION:
        errors.append("capability_setup.schema_version must be image_generation_setup/v1")
    else:
        if setup.get("required") not in {True, False}:
            errors.append("capability_setup.required must be boolean")
        if not isinstance(setup.get("options"), list) or not setup.get("options"):
            errors.append("capability_setup.options must be a non-empty list")
    image_text = record.get("image_text", {})
    if not isinstance(image_text, dict) or not str(image_text.get("headline", "")).strip():
        errors.append("image_text.headline is required")
    capability = record.get("capability_detection", {})
    if not isinstance(capability, dict) or capability.get("schema_version") != IMAGE_GENERATION_CAPABILITY_SCHEMA_VERSION:
        errors.append("capability_detection.schema_version must be image_generation_capability/v1")
    elif capability.get("state") not in CAPABILITY_STATES:
        errors.append(f"capability_detection.state must be one of {', '.join(CAPABILITY_STATES)}")
    if not isinstance(record.get("quality_checks"), list) or not record.get("quality_checks"):
        errors.append("quality_checks must be a non-empty list")
    if not isinstance(record.get("not_evidence_until_observed"), list):
        errors.append("not_evidence_until_observed must be a list")
    return errors


def visual_wrapper_actions(capability_state: str = "unknown") -> list[str]:
    if capability_state not in CAPABILITY_STATES:
        raise ValueError(f"unsupported visual capability state: {capability_state}")
    actions = list(SAFE_VISUAL_ACTIONS)
    if capability_state == "connected":
        actions.insert(4, "generate_visual_image")
    else:
        actions.insert(4, "setup_image_generator")
        actions.insert(4, "choose_image_generator")
    return actions


def image_generation_setup_fallback(capability_state: str = "unknown") -> dict[str, Any]:
    if capability_state not in CAPABILITY_STATES:
        raise ValueError(f"unsupported visual capability state: {capability_state}")
    needs_setup = capability_state != "connected"
    return {
        "schema_version": IMAGE_GENERATION_SETUP_SCHEMA_VERSION,
        "required": needs_setup,
        "state": "needed" if needs_setup else "not_needed",
        "question": "Which image generation tool should Hermes use for this card?" if needs_setup else "",
        "recommended_option": "gpt-image" if needs_setup else "",
        "options": [dict(option) for option in IMAGE_GENERATION_SETUP_OPTIONS],
        "next_action": "choose_image_generator" if needs_setup else "generate_visual_image",
        "setup_boundary": (
            "Choosing or setting up an image tool is capability preparation only; it is not generated image, visual QA, or delivery evidence."
        ),
    }


def normalize_observation_type(value: str) -> str:
    normalized = str(value).strip().lower()
    canonical = _OBSERVATION_TYPE_ALIASES.get(normalized)
    if canonical is None:
        raise ValueError(f"unsupported visual observation type: {value}; expected one of {', '.join(OBSERVATION_TYPES)}")
    return canonical


def build_visual_observation(
    *,
    card_id: str,
    observation_type: str,
    path_or_uri: str,
    evidence_summary: str,
    mime_type: str = "",
    observer: str = "wrapper_or_user",
    observed_at: str | None = None,
    observation_id: str | None = None,
) -> dict[str, Any]:
    canonical_type = normalize_observation_type(observation_type)
    record = {
        "schema_version": VISUAL_OBSERVATION_SCHEMA_VERSION,
        "observation_id": observation_id or new_visual_observation_id(card_id, canonical_type, observed_at),
        "visual_card_id": str(card_id).strip(),
        "observation_type": canonical_type,
        "status": "observed",
        "observed_at": observed_at or utc_now(),
        "observer": str(observer).strip() or "wrapper_or_user",
        "artifact": {
            "kind": "image",
            "path_or_uri": str(path_or_uri).strip(),
            "mime_type": _mime_type(path_or_uri, mime_type),
            "content_sha256": "",
            "byte_size": None,
        },
        # Always empty here. An observation is built from what a wrapper or user
        # reported about a file; binding it to an attempt and a route is a
        # separate step that requires a succeeded `visual_generation_receipt/v1`,
        # so this record starts out saying it proves no route at all.
        "generation_receipt": {},
        "evidence_summary": str(evidence_summary).strip(),
        "does_not_prove": _does_not_prove(canonical_type, receipt_bound=False),
    }
    errors = validate_visual_observation(record)
    if errors:
        raise ValueError("; ".join(errors))
    return record


def new_visual_observation_id(card_id: str, observation_type: str, now: datetime | str | None = None) -> str:
    if not _valid_visual_id(str(card_id)):
        raise ValueError("visual card id must contain only letters, digits, and hyphens")
    return f"{_stamp(now)}-{_slugify(card_id)}-{_slugify(normalize_observation_type(observation_type))}-{secrets.token_hex(3)}"


def validate_visual_observation(record: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if record.get("schema_version") != VISUAL_OBSERVATION_SCHEMA_VERSION:
        errors.append("schema_version must be visual_observation/v1")
    if not _valid_visual_id(str(record.get("observation_id", ""))):
        errors.append("observation_id must contain only letters, digits, and hyphens, and must not contain path separators")
    if not _valid_visual_id(str(record.get("visual_card_id", ""))):
        errors.append("visual_card_id must contain only letters, digits, and hyphens, and must not contain path separators")
    if record.get("observation_type") not in OBSERVATION_TYPES:
        errors.append(f"observation_type must be one of {', '.join(OBSERVATION_TYPES)}")
    if record.get("status") != "observed":
        errors.append("status must be observed")
    if not str(record.get("observer", "")).strip():
        errors.append("observer is required")
    if not str(record.get("evidence_summary", "")).strip():
        errors.append("evidence_summary is required")
    artifact = record.get("artifact", {})
    if not isinstance(artifact, dict):
        errors.append("artifact must be an object")
    else:
        path_or_uri = str(artifact.get("path_or_uri", "")).strip()
        if not _valid_path_or_uri(path_or_uri):
            errors.append("artifact.path_or_uri must be an absolute local path or URI")
        if artifact.get("kind") != "image":
            errors.append("artifact.kind must be image")
        if artifact.get("mime_type") not in SUPPORTED_IMAGE_MIME_TYPES:
            errors.append(f"artifact.mime_type must be one of {', '.join(SUPPORTED_IMAGE_MIME_TYPES)}")
        errors.extend(_artifact_digest_errors(artifact))
    if not isinstance(record.get("does_not_prove"), list):
        errors.append("does_not_prove must be a list")
    errors.extend(_generation_binding_errors(record))
    return errors


def _artifact_digest_errors(artifact: dict[str, Any]) -> list[str]:
    """The two artifact fields a receipt binding fills in, when they are present.

    Both are absent on a record written before receipts existed, and both stay
    empty on an unbound observation. Neither is ever derived from the file: a
    digest on this record means a producer reported those bytes.
    """
    errors: list[str] = []
    if "content_sha256" in artifact:
        digest = artifact.get("content_sha256")
        if not isinstance(digest, str) or (digest and not _SHA256_RE.match(digest)):
            errors.append("artifact.content_sha256 must be empty or a sha256 hex digest")
    if "byte_size" in artifact:
        size = artifact.get("byte_size")
        if size is not None and (not isinstance(size, int) or isinstance(size, bool) or size < 1):
            errors.append("artifact.byte_size must be null or a positive integer")
    return errors


def _generation_binding_errors(record: dict[str, Any]) -> list[str]:
    """Whether the receipt binding on an observation is the shape it must be.

    The key is absent on legacy records, which is why absence is not a fault:
    those records are read through the explicit projection in
    `workflows/visual_generation_receipts.py`, where every route field is
    unknown. When the key is present it is either empty or a complete binding,
    and a generated-image observation must say `generation_route_attested` in
    `does_not_prove` exactly when it carries no binding -- so a reader can never
    find a record that is silent about a route it also cannot name.
    """
    if "generation_receipt" not in record:
        return []
    binding = record.get("generation_receipt")
    if not isinstance(binding, dict):
        return ["generation_receipt must be an object"]
    errors: list[str] = []
    if binding and record.get("observation_type") != "generated_image_observed":
        errors.append(
            "generation_receipt binds a generated_image_observed observation only; "
            "visual QA and delivery are separate evidence states"
        )
    if binding:
        missing = sorted(set(VISUAL_GENERATION_BINDING_KEYS) - set(binding))
        if missing:
            errors.append(f"generation_receipt is missing keys: {missing}")
        extra = sorted(set(binding) - set(VISUAL_GENERATION_BINDING_KEYS))
        if extra:
            errors.append(f"generation_receipt has unsupported keys: {extra}")
        digest = binding.get("content_sha256")
        if not isinstance(digest, str) or not _SHA256_RE.match(digest):
            errors.append("generation_receipt.content_sha256 must be a sha256 hex digest")
        card_digest = binding.get("card_digest")
        if not isinstance(card_digest, str) or not _SHA256_RE.match(card_digest):
            errors.append("generation_receipt.card_digest must be a sha256 hex digest")
        artifact = record.get("artifact")
        if isinstance(artifact, dict) and isinstance(digest, str) and str(artifact.get("content_sha256", "")) != digest:
            errors.append("artifact.content_sha256 must match generation_receipt.content_sha256")
    claims = record.get("does_not_prove")
    if record.get("observation_type") == "generated_image_observed" and isinstance(claims, list):
        route_claimed = "generation_route_attested" in claims
        if binding and route_claimed:
            errors.append(
                "does_not_prove must drop generation_route_attested once a receipt binds the observation"
            )
        if not binding and not route_claimed:
            errors.append(
                "does_not_prove must include generation_route_attested when no receipt binds the observation"
            )
    return errors


def write_visual_observation(paths: OmhPaths, record: dict[str, Any]) -> dict[str, Any]:
    errors = validate_visual_observation(record)
    if errors:
        raise ValueError("; ".join(errors))
    observation_id = str(record["observation_id"])
    path = _observation_path(paths, observation_id)
    if path.exists():
        raise ValueError(f"visual observation already exists: {observation_id}")
    atomic_write_json(path, record, private=True)
    _write_observations_index(paths)
    return record


def list_visual_observations(paths: OmhPaths, *, card_id: str | None = None) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for observation_path in sorted(paths.visual_observations_dir.glob("*.json")):
        if observation_path.name == "index.json":
            continue
        record, error = read_json_object_result(observation_path)
        if error or not record:
            continue
        if card_id and record.get("visual_card_id") != card_id:
            continue
        records.append(record)
    records.sort(key=lambda item: str(item.get("observed_at", "")))
    return records


def summarize_visual_observation(record: dict[str, Any]) -> dict[str, str]:
    artifact = record.get("artifact", {}) if isinstance(record.get("artifact"), dict) else {}
    binding = record.get("generation_receipt", {}) if isinstance(record.get("generation_receipt"), dict) else {}
    return {
        "observation_id": str(record.get("observation_id", "")),
        "visual_card_id": str(record.get("visual_card_id", "")),
        "observation_type": str(record.get("observation_type", "")),
        "status": str(record.get("status", "")),
        "observed_at": str(record.get("observed_at", "")),
        "artifact": str(artifact.get("path_or_uri", "")),
        "mime_type": str(artifact.get("mime_type", "")),
        # Empty on a legacy or unbound record, which is the index saying the
        # route behind these bytes was never observed rather than that it
        # matched whatever was configured.
        "generation_receipt_id": str(binding.get("receipt_id", "")),
        "content_sha256": str(artifact.get("content_sha256", "")),
    }


def _normalize_section(item: dict[str, str], index: int) -> dict[str, Any]:
    role = str(item.get("role", "")).strip()
    title = str(item.get("title", "")).strip()
    text = str(item.get("image_text", "")).strip()
    if not role or not title or not text:
        raise ValueError("section role, title, and text are required")
    return {
        "role": _slugify(role),
        "title": title,
        "image_text": text,
        "priority": "primary" if index == 1 else ("secondary" if index <= 3 else "supporting"),
        "max_words": max(_SECTION_TEXT_MAX_WORDS, len(text.split())),
    }


def _extractive_sections(kind: str, source_excerpt: str) -> list[dict[str, Any]]:
    snippets = _source_snippets(source_excerpt)
    sections: list[dict[str, Any]] = []
    for index, ((role, title), text) in enumerate(zip(_SECTION_TEMPLATES[kind], snippets, strict=False), start=1):
        sections.append(
            {
                "role": role,
                "title": title,
                "image_text": _clip_words(text, _SECTION_TEXT_MAX_WORDS),
                "priority": "primary" if index == 1 else ("secondary" if index <= 3 else "supporting"),
                "max_words": _SECTION_TEXT_MAX_WORDS,
            }
        )
    return sections


def _source_snippets(source_excerpt: str) -> list[str]:
    # Remove a list bullet without changing the sign of a measurement.
    lines = [line.strip().removeprefix("- ") for line in source_excerpt.splitlines() if line.strip()]
    if len(lines) == 1:
        lines = re.split(r"(?<=[.!?])\s+", lines[0])
    seen: set[str] = set()
    snippets: list[str] = []
    for line in lines:
        text = _clip_words(" ".join(line.split()), _SECTION_TEXT_MAX_WORDS)
        if text and text not in seen:
            snippets.append(text)
            seen.add(text)
        if len(snippets) >= 8:
            break
    return snippets


def _source_excerpt(source_text: str, *, limit: int = 1200) -> str:
    text = str(source_text or "").strip()
    if not text:
        return ""
    normalized = "\n".join(line.strip() for line in text.splitlines() if line.strip())
    if len(normalized) <= limit:
        return normalized
    return normalized[: limit - 3].rstrip() + "..."


def _visual_card_identity_payload(record: dict[str, Any]) -> dict[str, Any]:
    keys = (
        "schema_version",
        "status",
        "copy_mode",
        "requires_human_or_hermes_review",
        "missing_structured_inputs",
        "source_kind",
        "audience",
        "languages",
        "aspect_ratio",
        "visual_format",
        "domain_key",
        "poster_archetype",
        "layout",
        "format_profile",
        "visual_theme",
        "poster_archetype_profile",
        "sections",
        "image_text",
        "style_direction",
        "generation_prompt",
        "negative_prompt",
        "quality_checks",
        "capability_detection",
        "capability_setup",
        "source_excerpt",
        "not_evidence_until_observed",
    )
    return {key: record[key] for key in keys if key in record}


def _stable_json(value: dict[str, Any]) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _languages(language: str) -> list[str]:
    if language == "bilingual":
        return ["en", "ko"]
    return [language]


def _domain_profile_for_card(
    source_kind: str,
    headline: str,
    sections: list[dict[str, Any]],
    source_excerpt: str,
) -> dict[str, Any]:
    text = " ".join(
        str(part)
        for part in (
            headline,
            source_excerpt,
            " ".join(f"{section.get('title', '')} {section.get('image_text', '')}" for section in sections),
        )
        if str(part).strip()
    ).lower()
    keyword_text = re.sub(r"[_/-]+", " ", text)
    scores: dict[str, int] = {}
    for domain, profile in _DOMAIN_PROFILES.items():
        score = 0
        for keyword in profile["keywords"]:
            if keyword and _keyword_matches(keyword, keyword_text):
                score += 2 if " " in keyword else 1
        if score:
            scores[domain] = score
    if scores:
        best = max(scores.items(), key=lambda item: (item[1], _domain_tiebreak_rank(item[0], source_kind)))[0]
        return _DOMAIN_PROFILES[best]
    fallback_by_kind = {
        "github_pr": "developer",
        "research_briefing": "research",
        "report_summary": "finance",
        "issue_feedback": "operations",
        "meeting": "operations",
        "release_announcement": "operations",
    }
    return _DOMAIN_PROFILES[fallback_by_kind.get(source_kind, "operations")]


def _keyword_matches(keyword: str, text: str) -> bool:
    keyword = str(keyword).strip().lower()
    if not keyword:
        return False
    if " " in keyword:
        return keyword in text
    return re.search(rf"\b{re.escape(keyword)}\b", text) is not None


def _domain_tiebreak_rank(domain: str, source_kind: str) -> int:
    if source_kind == "github_pr" and domain == "developer":
        return -1
    if source_kind == "research_briefing" and domain == "research":
        return -1
    return 0


def _domain_key_for_profile(profile: dict[str, Any] | None) -> str:
    if not profile:
        return ""
    for domain, candidate in _DOMAIN_PROFILES.items():
        if candidate is profile or candidate == profile:
            return domain
    return ""


def _uses_domain_scene(domain_key: str, archetype: str) -> bool:
    return archetype not in _GRAPHIC_ARCHETYPES and _POSTER_ARCHETYPE_BY_DOMAIN.get(domain_key) == archetype


def _art_direction(domain_key: str, archetype: str) -> dict[str, Any]:
    """A detected subject can suggest props, but cannot override the chosen medium."""
    profile = _DOMAIN_PROFILES[domain_key]
    poster = _POSTER_ARCHETYPE_PROFILES[archetype]
    if not _uses_domain_scene(domain_key, archetype):
        compatible = _POSTER_ARCHETYPE_BY_DOMAIN.get(domain_key) == archetype
        profile = {
            "label": profile["label"],
            "style_family": poster["label"],
            "background_scene": poster["background_behavior"],
            "motifs": (poster["image_strategy"],),
            "palette": profile["palette"] if compatible else "derive the palette from the supplied subject and keep type distinct",
            "composition": poster["composition_principle"],
            "scene_quality": poster["visual_grammar"],
            "background_plate": poster["image_strategy"],
            "material_texture": poster["texture_finish"],
            "depth_lighting": poster["light"],
            "camera_treatment": poster["camera"],
        }
    return {
        "domain_key": domain_key,
        "label": profile["label"],
        "style_family": profile["style_family"],
        "background_scene": profile["background_scene"],
        "motifs": list(profile["motifs"]),
        "palette": profile["palette"],
        "composition": profile["composition"],
        "scene_quality": profile["scene_quality"],
        "background_plate": profile["background_plate"],
        "material_texture": profile["material_texture"],
        "depth_lighting": profile["depth_lighting"],
        "camera_treatment": profile["camera_treatment"],
        "avoid_style": _PREMIUM_AVOID_STYLE,
        "format_contract": (
            "OMH format contract: keep source badge, headline, content modules, evidence footer, and small 'OMH generated' mark stable; "
            "use supplied labels only and let the selected poster grammar govern the medium and type placement."
        ),
    }


def _public_poster_archetype_profile(archetype: str, profile: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": POSTER_ARCHETYPE_SCHEMA_VERSION,
        "id": archetype,
        "label": profile["label"],
        "visual_grammar": profile["visual_grammar"],
        "composition_principle": profile["composition_principle"],
        "type_treatment": profile["type_treatment"],
        "image_strategy": profile["image_strategy"],
        "texture_finish": profile["texture_finish"],
        "background_behavior": profile["background_behavior"],
        "best_for": list(profile["best_for"]),
        "avoid": profile["avoid"],
    }


def _generation_prompt(
    kind: str,
    headline: str,
    sections: list[dict[str, Any]],
    language: str,
    aspect_ratio: str,
    visual_format: str,
    theme: dict[str, Any],
    archetype: str,
    density_rule: str,
    *,
    minimal: bool,
    requested_archetype: str,
) -> str:
    profile = _FORMAT_PROFILES[visual_format]
    poster = _POSTER_ARCHETYPE_PROFILES[archetype]
    copy = [
        "",
        headline,
        *(f"{section['title']}: {section['image_text']}" for section in sections),
        _DEFAULT_VISUAL_MARK,
    ]
    if minimal:
        directions = [f"Create a {aspect_ratio} {profile['label']}. Use language mode {language}."]
        if requested_archetype != "auto":
            directions.append(f"Requested direction: {poster['label']}.")
        return "\n".join([
            *directions,
            density_rule,
            "Choose a composition that serves the content. Typeset only the following lines. "
            "Preserve every name, number, unit, qualifier and glyph exactly. Keep the final credit small and legible.",
            *copy,
        ])
    directions = [
        f"Create a {aspect_ratio} {profile['label']} for {kind}. Use language mode {language}.",
        f"Poster archetype contract ({POSTER_ARCHETYPE_SCHEMA_VERSION}): {poster['label']}.",
        _aspect_guidance(aspect_ratio),
        f"Source kind controls information structure. {profile['theme_direction'].capitalize()} and {profile['visual_metaphor']}.",
        f"Poster visual grammar: {poster['visual_grammar']}.",
        f"Composition: {poster['composition_principle']}.",
        f"Typography: {poster['type_treatment']}.",
        f"Subject: {poster['image_strategy']}.",
        f"Material and texture direction: {poster['texture_finish']}.",
        f"Depth and lighting direction: {poster['light']}.",
        f"Camera and rendering treatment: {poster['camera']}.",
    ]
    if _POSTER_ARCHETYPE_BY_DOMAIN.get(theme["domain_key"]) == archetype:
        directions.append(f"Detected visual domain: {theme['domain_key']} / {theme['label']}.")
    if _uses_domain_scene(theme["domain_key"], archetype):
        directions.extend((
            f"Choose at most one supporting cue grounded in the copy from {theme['background_scene']}.",
            f"Premium scene reference, only where relevant: {theme['scene_quality']}.",
            f"Background plate: {theme['background_plate']} only if it supports the subject.",
        ))
    directions.extend((
        f"Palette: {theme['palette']}.",
        f"Guardrail: {poster['avoid']}. {_PREMIUM_AVOID_STYLE}",
        density_rule,
        "Show the finished artwork edge to edge. Keep copy on a quiet field with clear margins.",
        "Only typeset the copy below, preserving every name, number, unit, qualifier and glyph exactly. "
        "Use the first title as a source label and the final detail as a footer when appropriate. "
        "Keep the final credit small and legible. Add no other text.",
        *copy,
    ))
    return "\n".join(directions)


def _aspect_guidance(aspect_ratio: str) -> str:
    if aspect_ratio == "long_scroll":
        return "Use a long vertical document-style canvas with a repeatable reading rhythm and a clear break between groups."
    if aspect_ratio == "portrait_4_5":
        return "Use a 4:5 portrait print. Balance one dominant focal area with an offset title and leave the lower edge clear for details."
    if aspect_ratio == "square_1_1":
        return "Use a 1:1 square. Balance the focal mass against an open corner for the headline and keep all details within the crop."
    if aspect_ratio == "horizontal_16_9":
        return "Use a 16:9 landscape. Give the subject and the text different widths and align them on a shared horizontal axis."
    return "Use a 9:16 mobile canvas. Keep the main reading path inside the central safe area, away from top and bottom overlays."


def _quality_checks() -> list[dict[str, str]]:
    return [
        {
            "name": "text_readable",
            "required_evidence": "visual_qa_observed",
            "boundary": "prompt guidance is not visual QA evidence",
        },
        {
            "name": "facts_match_source",
            "required_evidence": "human_or_wrapper_review",
            "boundary": "extractive draft copy still requires review before public use",
        },
        {
            "name": "delivery_confirmed",
            "required_evidence": "delivery_observed",
            "boundary": "generated image evidence is not delivery evidence",
        },
    ]


def _mime_type(path_or_uri: str, mime_type: str) -> str:
    supplied = str(mime_type).strip().lower()
    if supplied:
        return supplied
    suffix = Path(urlparse(str(path_or_uri)).path).suffix.lower()
    return _MIME_BY_SUFFIX.get(suffix, "")


def _does_not_prove(observation_type: str, *, receipt_bound: bool) -> list[str]:
    if observation_type == "generated_image_observed":
        # An unbound generated-image observation says a file was reported and
        # nothing more. It cannot name the provider, model, quality, operation,
        # or attempt behind those bytes, so it says so on the record rather than
        # letting a reader infer one from configuration or the file existing.
        return ["visual_qa_passed", "delivered"] if receipt_bound else [
            "visual_qa_passed",
            "delivered",
            "generation_route_attested",
        ]
    if observation_type == "visual_qa_observed":
        return ["delivered"]
    return ["visual_qa_passed"] if observation_type == "delivery_observed" else []


def _observation_path(paths: OmhPaths, observation_id: str) -> Path:
    if not _valid_visual_id(observation_id):
        raise ValueError("visual observation id must contain only letters, digits, and hyphens")
    path = paths.visual_observations_dir / f"{observation_id}.json"
    root = paths.visual_observations_dir.resolve()
    resolved = path.resolve()
    if resolved.parent != root:
        raise ValueError("observation_id escapes visual observation storage")
    return path


def _write_observations_index(paths: OmhPaths) -> None:
    records = list_visual_observations(paths)
    ensure_dir(paths.visual_observations_dir, private=True)
    atomic_write_json(
        paths.visual_observations_index_path,
        {
            "schema_version": VISUAL_OBSERVATIONS_INDEX_SCHEMA_VERSION,
            "updated_at": utc_now(),
            "authority": "cache_only",
            "observations": [summarize_visual_observation(record) for record in records],
        },
        private=True,
    )


def _valid_path_or_uri(value: str) -> bool:
    if not value or "\x00" in value:
        return False
    parsed = urlparse(value)
    # A single-letter "scheme" is a Windows drive letter ("C:\..."), not a URI.
    if parsed.scheme and len(parsed.scheme) > 1:
        if parsed.scheme == "file":
            # url2pathname turns "/C:/x" into a drive path on Windows; identity on POSIX.
            return Path(url2pathname(parsed.path)).is_absolute()
        return bool(parsed.netloc)
    path = Path(value).expanduser()
    if path.is_absolute():
        return True
    # Contract payloads may be recorded on POSIX hosts; a Windows reader must
    # still classify their POSIX-absolute paths as absolute. POSIX readers are
    # unaffected: Path() already accepted every PurePosixPath absolute there.
    return os.name == "nt" and PurePosixPath(value).is_absolute()


def _valid_visual_id(value: str) -> bool:
    return bool(_VISUAL_ID_RE.match(value)) and "/" not in value and "\\" not in value and ".." not in value


def _clip_words(value: str, max_words: int) -> str:
    words = str(value).split()
    if len(words) <= max_words:
        return " ".join(words)
    return " ".join(words[:max_words]).rstrip(" ,;:") + "..."


def _stamp(value: datetime | str | None) -> str:
    if value is None:
        value = datetime.now(timezone.utc)
    if isinstance(value, str):
        try:
            parsed = strict_fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return _slugify(value)[:32] or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        return _stamp(parsed)
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _slugify(value: str) -> str:
    return (_SLUG_RE.sub("-", str(value).lower()).strip("-") or "visual")[:64].strip("-")
