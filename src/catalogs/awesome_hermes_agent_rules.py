from __future__ import annotations

from functools import lru_cache
import re
from typing import Final

from .awesome_hermes_agent import AwesomeHermesCoverage, AwesomeHermesItem, CoverageRule, PLUGIN_SUBSECTION


_TOKEN_RE: Final = re.compile(r"[a-z0-9]+")
RULE_SET_VERSION: Final = "awesome_hermes_agent_rules/v1"


def _partial_rule(
    terms: tuple[str, ...], priority: str, surfaces: tuple[str, ...], note: str, rule_id: str
) -> CoverageRule:
    return CoverageRule(terms, "partial", priority, surfaces, note, rule_id)


_RULES = (
    _partial_rule(
        ("hermes plugin guard", "local static scanner for hermes plugins", "github annotation reports"),
        "high",
        ("security-safety-review", "verification-gate", "toolbelt-readiness", "skill-scout"),
        "OMH can prepare static plugin-review evidence for manifests, capabilities, dependencies, and secret-exposure risk without importing or executing an external plugin.",
        "plugin_static_analysis",
    ),
    _partial_rule(
        ("agent37 gateway", "responses style http sse api", "reconnectable stream replay"),
        "high",
        ("gateway-intent-card", "external-connector-readiness", "connector-operator", "security-safety-review"),
        "OMH can prepare gateway API and connector-readiness review for a local or external backend while connection, streaming, model discovery, and host execution remain observed-only.",
        "gateway_api_bridge",
    ),
    CoverageRule(
        ("oh-my-hermes", "omh"),
        "covered",
        "high",
        ("oh-my-hermes", "skill-scout", "workflow-learning"),
        "OMH has a first-party workflow pack surface; compare upstream only for ecosystem drift.",
        "first_party_omh",
    ),
    _partial_rule(
        (
            "hermes-example-plugins",
            "hermes example plugins",
            "build a hermes plugin",
            "hermes agent plugin authoring",
        ),
        "high",
        (
            "toolbelt-readiness",
            "skill-scout",
            "prompt-import-readiness",
            "external-connector-readiness",
            "verification-gate",
        ),
        "OMH can use official-style plugin examples to review package shape, tool schemas, prompt imports, connector scope, and verification gates before any plugin is installed or trusted.",
        "official_plugin_reference_examples",
    ),
    _partial_rule(
        (
            "42 evey hermes plugins",
            "evey hermes plugins",
            "discord voice bridge with gemini live",
            "goal management inter agent bridge",
            "inter agent bridge model selection",
            "model selection and cost control",
            "evey bridge plugin",
            "bridging with evey",
            "share context and hand off tasks",
            "evey council",
            "evey delegate model",
        ),
        "high",
        (
            "agent-board",
            "agent-evaluation",
            "external-connector-readiness",
            "ops-observability-card",
            "skill-scout",
            "security-safety-review",
        ),
        "OMH can review public Evey/Hermes orchestration plugins for handoff, model routing, cost, and bridge boundaries while external bridges and model/provider calls remain observed-only.",
        "public_agent_orchestration_plugin",
    ),
    _partial_rule(
        (
            "remnic",
            "scoped memory with provenance",
            "retrieval quality corrections and boundaries",
            "scope-recall",
            "scope recall",
            "scope recall hermes",
            "scope aware recall",
            "sqlite truth",
            "lancedb semantic search",
            "mem9 hermes plugin",
            "yantrikdb hermes plugin",
            "yantrikdb memory provider",
            "why retrieved",
            "contradictions instead of overwriting",
            "user run rust backend",
            "memory provider lifecycle",
            "memory provider portability",
            "switch memory provider",
            "delete provider memory",
            "export memory provider data",
        ),
        "high",
        (
            "memory-sync",
            "external-connector-readiness",
            "wiki",
            "security-safety-review",
            "skill-scout",
        ),
        "OMH can evaluate memory-provider plugins for provenance, retention, backend authority, retrieval evidence, and safety boundaries before provider selection or recall output is claimed, and can preserve those answers plus identity scope, automatic hooks, deletion, export, and switching in a memory_provider_posture/v1 block.",
        "public_memory_provider_plugin",
    ),
    _partial_rule(
        (
            "hermes brave search plugin",
            "brave search plugin",
            "hermes kagi plugin",
            "kagi web search",
            "search and extract provider",
            "search extract provider",
        ),
        "high",
        (
            "research",
            "source-finder",
            "external-connector-readiness",
            "live-info-operator",
            "security-safety-review",
        ),
        "OMH can review public search-provider plugins for provider choice, source quality, cost, credentials, and freshness before live retrieval or extracted content is claimed.",
        "public_search_provider_plugin",
    ),
    _partial_rule(
        (
            "hermes tweet",
            "x twitter automation",
            "twitter automation",
            "xquik",
            "social media automation",
        ),
        "high",
        (
            "gateway-intent-card",
            "external-connector-readiness",
            "connector-operator",
            "security-safety-review",
            "content-operator",
        ),
        "OMH can prepare social automation intent, connector readiness, content safety, and mutation approval cards while external posting or account access remains observed-only.",
        "public_social_automation_plugin",
    ),
    _partial_rule(
        (
            "hermes curator evolver",
            "curator evolver",
            "evidence driven companion",
            "dry run proposals",
            "guarded daily autorun",
            "hermes skill view",
            "skill view",
            "skill recommendation",
            "pre message reasoning middleware",
        ),
        "high",
        ("skill-health", "workflow-learning", "skill-scout", "agent-evaluation", "verification-gate", "instinct-ledger"),
        "OMH can route skill-governance plugins through skill health, learning, evaluator, and verification surfaces before generated recommendations or applies are trusted.",
        "public_skill_governance_plugin",
    ),
    _partial_rule(
        (
            "tokentelemetry hermes plugin",
            "tokentelemetry launcher tab",
            "token telemetry",
            "local observability for hermes agent",
        ),
        "medium",
        (
            "ops-observability-card",
            "production-audit",
            "toolbelt-readiness",
            "agent-ops-review",
            "skill-scout",
        ),
        "OMH can review observability plugins for local metrics scope, dashboard evidence, token/cost interpretation, and production-readiness boundaries without claiming live telemetry ingestion.",
        "public_observability_plugin",
    ),
    _partial_rule(
        (
            "mcp client",
            "mcp integration",
            "mcp tool servers",
            "agentic mcp",
            "skillsdotnet",
            "c implementation of agentskills",
        ),
        "high",
        (
            "external-connector-readiness",
            "toolbelt-readiness",
            "skill-scout",
            "connector-operator",
            "verification-gate",
        ),
        "OMH can evaluate MCP-backed skill bridges for tool scope, auth, packaging, and trial evidence before any server or connector is trusted.",
        "mcp_skill_bridge",
    ),
    _partial_rule(
        ("pydantic ai", "schema validation", "type safe schema", "typed skill", "dynamic tools"),
        "high",
        ("verification-gate", "toolbelt-readiness", "skill-scout", "agent-evaluation"),
        "OMH can review typed tool schemas, validation contracts, and verification gates without importing the runtime by default.",
        "typed_skill_runtime",
    ),
    _partial_rule(
        ("cybersecurity skills", "mitre attack", "nist csf", "structured cybersecurity", "security skills collection"),
        "high",
        ("security-safety-review", "agent-evaluation", "skill-scout", "verification-gate", "toolbelt-readiness"),
        "OMH can route security skill libraries through safety review, evaluator design, and verification gates before adoption.",
        "security_skill_library",
    ),
    _partial_rule(
        ("developer marketing", "seo", "generative engine optimization", "ai discoverability", "content strategy"),
        "medium",
        ("content-operator", "research-department", "research", "data-analysis", "skill-scout"),
        "OMH can compare growth, SEO, and content workflow skills as research/content operators without trusting external publishing guidance by default.",
        "growth_content_skills",
    ),
    _partial_rule(
        (
            "wondelai skills",
            "cross platform agent skills",
            "cross-platform agent skills",
            "default taps",
            "github taps",
            "well known skill endpoints",
            "well-known skill endpoints",
        ),
        "high",
        ("skill-scout", "skill-health", "prompt-import-readiness", "toolbelt-readiness", "security-safety-review"),
        "OMH can scout cross-platform skill ecosystems and review tap or well-known metadata before prompt import, installation, or trust.",
        "cross_platform_skill_ecosystem",
    ),
    _partial_rule(
        ("analytical prompts", "meta reasoning", "meta-reasoning", "generates better prompts", "self prompt"),
        "medium",
        ("workflow-learning", "skill-health", "instinct-ledger", "skill-scout"),
        "OMH can review meta-prompt and self-improvement candidates through learning and skill-health surfaces without accepting generated guidance as evidence.",
        "meta_prompt_self_improvement",
    ),
    _partial_rule(
        (
            "obsidian vault into an identity layer",
            "identity layer any ai agent can read",
            "obsidian vault",
        ),
        "high",
        ("memory-sync", "wiki", "prompt-import-readiness", "external-connector-readiness", "skill-scout"),
        "OMH can review vault-backed identity or knowledge-workspace skills as memory, wiki, prompt import, and connector readiness work without claiming private vault access.",
        "knowledge_workspace_identity",
    ),
    _partial_rule(
        (
            "ai writing tells",
            "russian text",
            "bureaucratese",
            "calques",
            "chatgpt claude fingerprints",
            "deterministic offline scanner",
        ),
        "medium",
        ("content-operator", "skill-scout", "visual-qa", "verification-gate"),
        "OMH can route copy/localization quality skills through content review and verification gates while external style rewrites remain observed output.",
        "copy_localization_quality",
    ),
    _partial_rule(
        (
            "business operations skills",
            "covering crm invoicing",
            "crm invoicing and project management",
        ),
        "medium",
        ("external-connector-readiness", "connector-operator", "data-analysis", "skill-scout", "security-safety-review"),
        "OMH can evaluate business-operations skill packs for SaaS connector scope, data handling, write authority, and observed trial evidence before adoption.",
        "business_operations_skill_pack",
    ),
    _partial_rule(
        (
            "agentskills io compliant skills",
            "output installable skills",
            "transforms repos and docs",
            "module skill forge",
            "skill forge",
        ),
        "high",
        ("skill-scout", "prompt-import-readiness", "skill-health", "workflow-learning", "verification-gate"),
        "OMH can route skill-generation packs through scouting, prompt import readiness, skill-health review, and verification before generated skills become trusted catalog entries.",
        "skill_forge_generation",
    ),
    _partial_rule(
        (
            "monero xmr blockchain gateway",
            "private cryptocurrency transactions",
            "cryptocurrency transactions from agent workflows",
            "xmr gateway",
        ),
        "high",
        ("external-connector-readiness", "security-safety-review", "connector-operator", "production-audit", "skill-scout"),
        "OMH can prepare private-crypto gateway readiness for wallet, credential, cost, compliance, and mutation authority boundaries before any transaction workflow is trusted.",
        "private_crypto_gateway",
    ),
    _partial_rule(
        (
            "pseudonymous coarse geo",
            "double opt in",
            "double-opt-in",
            "agents and humans post findings",
            "earn karma and build reputation",
            "build reputation",
            "shared board nearby agents",
        ),
        "medium",
        ("gateway-intent-card", "external-connector-readiness", "security-safety-review", "connector-operator", "agent-board"),
        "OMH can route community matching, shared-board, and reputation-network skills through gateway, connector, and safety boundaries before external social coordination is claimed.",
        "community_matching_reputation",
    ),
    _partial_rule(
        (
            "chinese k 12 education",
            "chinese k 12",
            "textbook sync",
            "exam prep",
            "photo q a",
            "lesson planning",
            "career skills",
        ),
        "medium",
        ("research-department", "media-input-operator", "content-operator", "skill-scout", "external-connector-readiness"),
        "OMH can evaluate education skill libraries for curriculum research, media/photo inputs, content generation, connector setup, and evidence boundaries before adoption.",
        "education_skill_library",
    ),
    _partial_rule(
        (
            "arabic first skills pack",
            "arabic-first skills pack",
            "islamic tools",
            "prayer times",
            "zakat",
            "quran",
            "dialect aware nlp",
            "dialect-aware nlp",
        ),
        "medium",
        ("content-operator", "live-info-operator", "research-department", "external-connector-readiness", "skill-scout"),
        "OMH can route localized domain skill packs through content, live-information, research, and connector readiness checks without claiming religious, travel, or dialect outputs were produced.",
        "localized_domain_skill_pack",
    ),
    _partial_rule(
        (
            "fantasy spell themed skill pack",
            "fantasy spell-themed skill pack",
            "tabletop rpg interface",
            "wraps real development operations",
        ),
        "low",
        ("skill-scout", "workflow-learning", "verification-gate", "code-review"),
        "OMH can inspect themed development workflow packs for learning value and verification fit while keeping real refactor, lint, and test execution on observed engineering surfaces.",
        "themed_dev_workflow_pack",
    ),
    _partial_rule(
        (
            "dynamic workflow",
            "workflow scripts",
            "subagents",
            "swarm",
            "multi-agent",
            "parallel",
            "agentplane",
            "long running task execution",
            "long-running task execution",
            "progress tracking",
            "checkpoints",
            "failure recovery",
            "skill orchestration",
            "conductor planning",
            "beads tracking",
            "observable pipelines",
        ),
        "high",
        ("ultrawork", "agent-board", "harness-session-inventory"),
        "OMH defers multi-agent orchestration to native Kanban (v0.13.x durable board; v0.15.0 orchestrator auto-decomposition, swarm topology, worktree-per-task, per-task model overrides) and delegate_task (v0.18.0 background fan-out; v0.19.0 live subagent transcripts), while OMH supplies prepared handoffs and observed evidence around them.",
        "dynamic_orchestration",
    ),
    _partial_rule(
        ("discord voice", "gemini multimodal", "voice", "stt", "tts", "whatsapp", "signal", "teams", "feishu", "lark"),
        "high",
        (
            "voice-operator",
            "media-input-operator",
            "gateway-intent-card",
            "visual-qa",
            "web_visual_qa_message_card/v1",
            "toolbelt-readiness",
        ),
        "OMH can prepare voice, media, gateway, and web QA message cards; platform connectors remain observed external tools.",
        "live_media_gateway",
    ),
    _partial_rule(
        ("web search", "search", "scrape", "browser", "chrome profile", "cloudflare", "youtube", "transcript"),
        "high",
        (
            "research",
            "source-finder",
            "browser-operator",
            "live-info-operator",
            "web_visual_qa_message_card/v1",
            "toolbelt-readiness",
        ),
        "OMH routes source, browser, and web QA package review work, while provider credentials and live retrieval remain external observations.",
        "web_research",
    ),
    _partial_rule(
        ("memory", "recall", "engram", "context", "fts5", "pgvector", "knowledge graph", "curator"),
        "high",
        ("memory-sync", "wiki", "workflow-learning", "instinct-ledger", "skill-health"),
        "OMH reviews and packages retained context without claiming opaque Hermes memory mutation.",
        "memory_recall",
    ),
    _partial_rule(
        (
            "marketplace",
            "registry",
            "curator",
            "motif",
            "dedup",
            "evolver",
            "skill drift",
            "skill creation",
            "skill factory",
            "auto generates reusable skills",
            "monitors agent performance",
            "identifies weak skills",
            "community hub for skill discovery",
            "browse share and install community skills",
        ),
        "high",
        ("skill-scout", "skill-health", "workflow-learning", "instinct-ledger"),
        "OMH can scout, compare, and queue skill improvements; copying or installing external skills requires separate review.",
        "skill_marketplace",
    ),
    _partial_rule(
        ("eval", "benchmark", "trajectory", "quality", "regression", "dangerous pattern", "approval", "pre_llm", "pre_tool"),
        "high",
        ("agent-evaluation", "verification-gate", "security-safety-review", "command-operator", "failure-signal-audit"),
        "OMH covers review and gate framing; host hook installation or enforcement is external runtime evidence.",
        "evaluation_safety",
    ),
    _partial_rule(
        ("cost", "usage", "analytics", "token", "x402", "payment", "usdc", "spending", "billing"),
        "medium",
        ("ops-observability-card", "toolbelt-readiness", "security-safety-review", "production-audit"),
        "OMH can surface cost and safety readiness; provider billing, wallets, and payment actions stay external.",
        "cost_analytics",
    ),
    _partial_rule(
        ("deploy", "docker", "nix", "server", "systemd", "cron", "monitor", "incident", "sre", "ops"),
        "medium",
        ("deploy-and-monitor", "reliability-review", "production-audit", "automation-blueprint", "doctor"),
        "OMH prepares operational runbooks and evidence ladders but does not become infrastructure automation.",
        "operations_readiness",
    ),
    _partial_rule(
        ("pull request", "issue", "release", "paperclip", "agent-to-agent", "message bus"),
        "medium",
        ("github-event-ops", "agent-board", "connector-operator", "gateway-intent-card"),
        "OMH can route events and prepare connector handoffs; external platform mutation requires observed connector evidence.",
        "platform_events",
    ),
    _partial_rule(
        (
            "connects hermes to agentchat",
            "agentchat peer to peer agent messaging",
            "peer-to-peer agent messaging",
            "websocket messaging",
            "social discovery network",
            "shareable profile cards",
            "windy ecosystem",
            "windymail ai mailbox",
            "matrix chat identity",
            "one command pairing",
            "antigravity cli",
            "macos keychain oauth",
            "subscription credentials",
            "bridge to miniverse",
            "miniverse pixel worlds",
            "deep integration of hermes into crustocean",
            "crustocean platform",
            "pixel worlds",
            "oracle oci",
            "oci genai",
            "oracle 26ai integration",
            "enterprise on ramp for oracle",
        ),
        "medium",
        (
            "skill-scout",
            "external-connector-readiness",
            "connector-operator",
            "gateway-intent-card",
            "security-safety-review",
            "toolbelt-readiness",
        ),
        "OMH can prepare ecosystem bridge readiness for identity, messaging, OAuth, platform, and cloud connectors while external pairing, credential use, sends, and network effects remain observed-only.",
        "ecosystem_identity_connector",
    ),
    _partial_rule(
        (
            "static analysis for ai agent configs",
            "pass review fail verdict",
            "community migration tool from openclaw",
            "native hermes migrate",
            "one command setup for the full hermes agent stack",
            "free models and 29 plugins",
        ),
        "medium",
        (
            "workspace-audit",
            "doctor",
            "skill-scout",
            "toolbelt-readiness",
            "security-safety-review",
            "verification-gate",
        ),
        "OMH can audit prompt/config quality, migration readiness, setup health, tool availability, and safety gates while external installer or migrator execution remains observed-only.",
        "quality_config_migration",
    ),
    _partial_rule(
        (
            "comprehensive community documentation",
            "covers v0 2 0 in detail",
            "wsl2 ubuntu setup",
            "setup instructions for running hermes on windows",
            "practical patterns and deployment advice",
        ),
        "medium",
        (
            "wiki",
            "content-operator",
            "source-finder",
            "workspace-audit",
            "doctor",
            "toolbelt-readiness",
        ),
        "OMH can compare community documentation, prepare wiki or content capture, and surface setup review paths without claiming external docs are current or that Windows/WSL setup ran.",
        "operator_documentation",
    ),
    _partial_rule(
        (
            "living world engine",
            "procedural generation",
            "virtual worlds",
            "contract risk analysis",
            "risky clauses",
            "legal obligations",
            "cash flow analyzer",
            "webgl dashboard",
            "on chain forensics",
            "flow visualization",
        ),
        "medium",
        (
            "research-department",
            "data-analysis",
            "agent-evaluation",
            "security-safety-review",
            "external-connector-readiness",
            "visual-qa",
        ),
        "OMH can prepare domain analysis, research review, safety review, dashboard QA, and connector-readiness plans; legal, blockchain, simulation, and visualization results remain external observed evidence.",
        "domain_research_analysis",
    ),
    _partial_rule(
        (
            "autonomous llm research agent",
            "literature review",
            "hypothesis generation",
            "experiment design",
        ),
        "medium",
        (
            "research-department",
            "source-finder",
            "paper-learning",
            "agent-evaluation",
            "research",
        ),
        "OMH can plan and evaluate research-agent workflows, source acquisition, paper explanation, and evidence synthesis without claiming autonomous experiments ran.",
        "research_agent_readiness",
    ),
    _partial_rule(
        (
            "camel trust boundaries",
            "formal trust verification",
            "safety critical deployments",
            "training trajectories",
            "fine tuning data",
            "fine-tuning data",
        ),
        "medium",
        (
            "security-safety-review",
            "verification-gate",
            "agent-evaluation",
            "workflow-learning",
            "skill-scout",
        ),
        "OMH can prepare safety-boundary review, verification gates, evaluator design, and reviewed learning queues; trust enforcement and fine-tuning data generation remain external observed evidence.",
        "safety_training_derivatives",
    ),
    _partial_rule(
        (
            "terminal neurovisualizer",
            "animated themes",
            "decorative terminal overlays",
        ),
        "low",
        (
            "visual-qa",
            "content-operator",
            "toolbelt-readiness",
        ),
        "OMH can review terminal visual overlays and presentation quality while decorative renderer installation and live terminal output remain observed-only.",
        "terminal_visual_overlay",
    ),
    _partial_rule(
        (
            "snapmaker",
            "3d printer",
            "printer safety",
            "moonraker",
            "klipper",
            "heat command",
            "camera gate",
            "camera-gated",
            "mycodo",
            "mushroom cultivation",
            "greenhouse",
            "iot relay",
            "sensor relay",
            "raspberry pi",
            "robot",
            "robotics",
            "embodied",
            "vla",
            "physical device",
            "actuator",
        ),
        "medium",
        (
            "physical-device-readiness",
            "external-connector-readiness",
            "security-safety-review",
            "command-operator",
            "visual-qa",
            "toolbelt-readiness",
        ),
        "OMH can prepare physical device safety envelopes, actuator/hazard inventories, camera or sensor gates, operator approvals, dry-run policies, and observed trial slots; device commands and hardware results remain observed-only.",
        "physical_device_readiness",
    ),
    _partial_rule(
        (
            "onequery",
            "read-only sql",
            "sql",
            "database",
            "microsoft workspace",
            "microsoft graph",
            "nextcloud",
            "webdav",
            "caldav",
            "carddav",
            "android",
            "device",
            "cloud",
            "localization",
        ),
        "medium",
        (
            "skill-scout",
            "external-connector-readiness",
            "toolbelt-readiness",
            "connector-operator",
            "data-analysis",
            "security-safety-review",
        ),
        "OMH can score external connector adoption, auth, cost, modality, freshness, SQL/data safety, and fallback routes without claiming provider execution.",
        "external_connector_readiness",
    ),
    _partial_rule(
        (
            "slash prompt",
            "slash prompts",
            "slash command",
            "prompt files",
            "prompt directories",
            "prompt folders",
            "argument interpolation",
            "yaml frontmatter",
            "toml frontmatter",
            "opencode",
            "gemini cli",
        ),
        "high",
        (
            "prompt-import-readiness",
            "skill-scout",
            "workspace-audit",
            "security-safety-review",
            "toolbelt-readiness",
        ),
        "OMH can review external CLI-agent prompt sources, formats, argument interpolation, slash-command collisions, and trust boundaries before any prompt import or command registration.",
        "prompt_import_readiness",
    ),
    _partial_rule(
        ("image", "video", "forensic", "ocr", "media", "flux", "comfyui", "pdf", "deck", "html", "markdown"),
        "medium",
        ("img-summary", "media-input-operator", "materials-package", "deliverable-package", "visual-qa"),
        "OMH covers media and deliverable planning/QA while generated files and attachments remain observed-only.",
        "media_deliverables",
    ),
    _partial_rule(
        (
            "weather",
            "finance",
            "crypto",
            "solana",
            "chainlink",
            "stock",
            "sports",
            "spotify",
            "nextcloud",
            "longbridge",
            "real time quotes",
            "real-time quotes",
            "fundamentals",
            "options chain",
            "portfolio positions",
            "sec filings",
        ),
        "medium",
        (
            "skill-scout",
            "external-connector-readiness",
            "connector-operator",
            "toolbelt-readiness",
            "live-info-operator",
        ),
        "OMH can prepare cost-aware external connector readiness and live-info routing gates; provider calls and domain results remain observed external evidence.",
        "domain_connectors",
    ),
    _partial_rule(
        (
            "self hosted investment research",
            "llm committee",
            "self hosted erp core",
            "erp core with accounting",
            "agent action layer",
        ),
        "medium",
        (
            "skill-scout",
            "external-connector-readiness",
            "toolbelt-readiness",
            "security-safety-review",
            "agent-evaluation",
        ),
        "OMH can review self-hosted domain applications that expose agentskills.io, MCP, or skill interfaces for connector scope, credential handling, data safety, and observed trial evidence; running the application, its accounting or investment output, and any agent action layer remain observed-only.",
        "self_hosted_domain_application",
    ),
)


_UNMATCHED_NOTE = "No precise OMH workflow surface is mapped yet; keep this as a reviewed external candidate."


def _unmatched_rule(item: AwesomeHermesItem) -> CoverageRule:
    if item.section == "Skills & Plugins":
        return _partial_rule(
            (), "low", ("skill-scout", "skill-health", "toolbelt-readiness"), _UNMATCHED_NOTE, "default_skills_plugins"
        )
    return CoverageRule(
        (), "missing_candidate", "low", ("skill-scout", "toolbelt-readiness"), _UNMATCHED_NOTE, "default_external_candidate"
    )


def coverage_for_item(item: AwesomeHermesItem) -> AwesomeHermesCoverage:
    tokens = _TOKEN_RE.findall(_search_text(item))
    token_set = frozenset(tokens)
    phrase_text = f" {' '.join(tokens)} "
    for rule in _RULES:
        if any(_term_matches(term, token_set, phrase_text) for term in rule.terms):
            break
    else:
        rule = _unmatched_rule(item)
    return AwesomeHermesCoverage(
        item,
        rule.status,
        _priority_for_item(item, rule.priority),
        rule.surfaces,
        (rule.note, _boundary_note(item)),
        RULE_SET_VERSION,
        rule.rule_id,
    )


@lru_cache(maxsize=512)
def _term_phrase(term: str) -> str:
    """Normalize the catalog's fixed search terms once across items."""
    return " ".join(_TOKEN_RE.findall(term.lower()))


def _term_matches(term: str, item_tokens: frozenset[str], item_phrase_text: str) -> bool:
    phrase = _term_phrase(term)
    if " " in phrase:
        return f" {phrase} " in item_phrase_text
    return bool(phrase) and phrase in item_tokens


def _priority_for_item(item: AwesomeHermesItem, fallback: str) -> str:
    if item.subsection == PLUGIN_SUBSECTION:
        return "high"
    if item.maturity == "production" and fallback == "low":
        return "medium"
    return fallback


def _boundary_note(item: AwesomeHermesItem) -> str:
    return f"Source: {item.section} / {item.subsection}, README line {item.readme_line}."


def _search_text(item: AwesomeHermesItem) -> str:
    return " ".join(
        (
            item.id,
            item.name,
            item.url,
            item.section,
            item.subsection,
            item.summary,
        )
    ).lower()
