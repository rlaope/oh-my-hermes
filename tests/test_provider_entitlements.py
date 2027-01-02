"""Provider entitlements: the recorded answer and how it reshapes chains.

Chains stay provider-neutral alias lists; the entitlement document is the one
place a machine's own accounts are described. Shaping reorders, never drops.
"""

from __future__ import annotations

import argparse
import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from _cli_harness import assert_cli_ok, run_cli

from omh.coding.model_recommendations import SHIPPED_MODEL_RECOMMENDATIONS  # noqa: E402
from omh.commands.common import _wants_json  # noqa: E402
from omh.commands.language import tr  # noqa: E402
from omh.coding.model_routing import CLAUDE_FRONTIER_CHAIN_MODELS  # noqa: E402
from omh.commands import setup as setup_cmd  # noqa: E402
from omh.commands import provider_entitlements as entitlements_module  # noqa: E402
from omh.config_adapter import configured_provider_ids  # noqa: E402
from omh.plugin_bundle.omh.hermes_delegation import (  # noqa: E402
    HERMES_MIXTURE_ALIAS_PROVIDER_FAMILIES,
    HERMES_MIXTURE_CATEGORY_CHAINS,
    PROVIDER_ENTITLEMENTS_SCHEMA_VERSION,
    PROVIDER_FAMILY_VOCABULARY,
    alias_is_served,
    effective_mixture_category_chains,
    entitlement_shaped_chain,
    load_provider_entitlements,
    parse_provider_entitlements,
    provider_entitlements_path,
)


def _entitlements(providers: dict[str, str], clis: list[str] | None = None, excluded: list[str] | None = None) -> dict[str, object]:
    return {"providers": providers, "subscription_clis": list(clis or []), "excluded_providers": list(excluded or [])}


def _write(path: Path, document: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document), encoding="utf-8")


class ParityTests(unittest.TestCase):
    """The plugin bundle cannot import src/coding, so it embeds two mirrors."""

    # Aliases the router recognizes but no shipped chain recommends. Claude
    # Mythos 5.1 is Claude Fable 5.1 served only to Project Glasswing-approved
    # accounts, so it left the chains (owner decision, 2026-09-06) while
    # staying routable for a user who names it — and that user is exactly who
    # needs "which of my providers serves this" answered rather than unknown.
    # The exception is a named list, not a loosened comparison: an alias may
    # sit here only while it is genuinely absent from every shipped chain, so
    # a chain entry that silently disappears still fails this gate.
    # The retired generations (owner decision, 2026-09-11) sit here for the
    # same reason: a machine-level chain override may still name them.
    _RECOGNITION_ONLY_ALIAS_FAMILIES: dict[str, tuple[str, ...]] = {
        "claude-mythos-5-1": ("ccapi", "anthropic", "openrouter"),
        # Mythos 5.2 is Fable 5.2 served only to verified organizations
        # (onboarded 2026-11-10), on the Mythos 5.1 terms.
        "claude-mythos-5-2": ("ccapi", "anthropic", "openrouter"),
        # Retired 2026-11-10 when Claude Fable 5.2 took every Fable 5.1 slot.
        "claude-fable-5-1": ("ccapi", "anthropic", "openrouter"),
        # Retired 2026-12-12 when GPT-6.3 Astra took every GPT-6.2 Astra slot
        # and the head of deep-work.
        "gpt-6.2-astra": ("openai-codex", "openai"),
        # Onboarded 2026-10-27 ahead of any chain placement.
        "gpt-6.1-terra": ("openai-codex", "openai", "openrouter"),
        # Onboarded 2026-11-06, access-gated (Daybreak Red), so never chained:
        # GPT-6 Cyber follows Mythos 5.1.
        "gpt-6-cyber": ("openai-codex", "openai"),
        # Onboarded 2026-11-23 as a provider row only; in no shipped chain.
        "glm-5.4": ("zai",),
        # Onboarded 2026-11-06; a legal specialist, in no shipped chain.
        "glm-5.3-flashx-legal": ("zai",),
        # Onboarded 2026-10-24; no shipped chain names the Highspeed tier.
        "kimi-k3.1-pro-highspeed": ("kimi-coding",),
        # Retired 2026-10-24 when Kimi K3.1 Pro took every K3 slot.
        "kimi-k3": ("apitopia", "kimi-coding", "openrouter", "opencode"),
        # Retired 2026-10-28 when Gemini 4 Argon took every Gemini 3.1 Pro slot.
        "gemini-3.1-pro": ("google", "gemini", "openrouter"),
        # The versioned spelling of the shipped `deepseek-flash` pointer;
        # gateways serve it under this id.
        "deepseek-v4.1-flash": ("deepseek", "openrouter", "opencode"),
        "claude-fable-5": ("ccapi", "anthropic", "openrouter"),
        "deepseek-v3.2": ("deepseek", "openrouter", "opencode"),
        "glm-5.2": ("zai", "openrouter", "opencode"),
        "glm-5.2-ultrafast": ("zai", "openrouter", "opencode"),
        # Kept for explicit routes after leaving quick and swarm.
        "glm-5.3-flash": ("zai", "openrouter", "opencode"),
        # Retired 2026-12-22 when each 5.6 successor took all its old slots.
        "claude-sonnet-5-5": ("ccapi", "anthropic", "openrouter"),
        "claude-opus-5-5": ("ccapi", "anthropic", "openrouter"),
        # Retired 2026-09-23 when Opus 5.5 and GPT-6 Luna took their slots.
        "claude-opus-5": ("ccapi", "anthropic", "openrouter"),
        "gpt-5.6-luna": ("openai-codex", "openai"),
        # Retired 2026-09-23 when GPT-6 Sol took both GPT-5.6 tiers' slots.
        "gpt-5.6-sol": ("openai-codex", "openai"),
        "gpt-5.6-terra": ("openai-codex", "openai"),
        # Retired 2027-01-02: xAI stopped serving it on 2026-11-19.
        "grok-build-0.1": ("xai", "openrouter"),
        # Retired 2026-10-01: xAI served the alias as Grok Build 0.1.
        "grok-code-fast": ("xai", "openrouter"),
        # Retired 2026-10-01 when GPT-6.1 Sol took every GPT-6 Sol slot.
        "gpt-6-sol": ("openai-codex", "openai"),
        # Retired 2026-11-18 when GPT-6.2 Astra and GPT-6.2 Sol took every slot
        # of GPT-6 Astra and GPT-6.1 Sol.
        "gpt-6-astra": ("openai-codex", "openai"),
        "gpt-6.1-sol": ("openai-codex", "openai"),
        # Retired 2026-10-13: Claude Haiku 4.5 behind Haiku 5.5, and the 2025
        # Qwen3-Coder with no Qwen successor.
        "claude-haiku-4-5": ("ccapi", "anthropic", "openrouter"),
        "qwen3-coder": ("qwen-oauth", "openrouter", "opencode"),
        # Catalog sync 2026-10-28: recognized, priced, and provider-mapped
        # ahead of any chain placement.
        "deepseek-v4-pro": ("deepseek", "openrouter"),
        "glm-5.3-flashx": ("zai", "openrouter"),
        # grok-4.7 left this table on 2026-10-28, when the routing recipe
        # placed it at the x-search head.
        "grok-4.6": ("xai", "openrouter"),
        "grok-4.5": ("xai", "openrouter"),
        "grok-4.3": ("xai", "openrouter"),
        # Onboarded 2027-01-02: an access-gated beta, in no shipped chain.
        "grok-5-beta": ("xai",),
        # Catalog sync 2027-01-02.
        "grok-4.20": ("xai", "openrouter"),
        "grok-4.20-multi-agent": ("xai", "openrouter"),
        "grok-4.20-0309-reasoning": ("xai",),
        "grok-4.20-0309-non-reasoning": ("xai",),
        "grok-4.20-multi-agent-0309": ("xai",),
        "gemini-3.8-flash": ("google", "gemini", "openrouter"),
        "gemini-3.6-flash": ("google", "gemini", "openrouter"),
        # gemini-3.5-flash-lite, gemini-4-carbon, gemini-4-hydrogen, and
        # gemini-4-neon left this table on 2026-12-10, when the Google AI
        # Ultra plan placement put each in shipped chains.
    }
    # Provider families whose last catalog member retired, kept in the
    # vocabulary by name. The entitlement parser is strict and atomic, so
    # dropping a kind would invalidate as a whole every providers.json that
    # recorded it; `qwen-oauth` lost its only member (qwen3-coder) on
    # 2026-10-13 and is still named by that recognition-only row.
    # `apitopia` lost its only member on 2026-10-24, when kimi-k3.1-pro took
    # the K3 slots without it (nobody observed Apitopia serving K3.1 Pro);
    # recognition-only kimi-k3 still names it.
    _RETAINED_PROVIDER_FAMILIES: frozenset[str] = frozenset({"apitopia", "qwen-oauth"})

    def _catalog_families(self) -> dict[str, tuple[str, ...]]:
        families: dict[str, tuple[str, ...]] = {}
        for section in ("categories", "role_suggestions", "domain_affinities", "last_resort"):
            for chain in SHIPPED_MODEL_RECOMMENDATIONS[section].values():
                for candidate in chain:
                    alias = str(candidate["model_alias"])
                    listed = tuple(candidate["preferred_provider_families"])
                    self.assertEqual(families.get(alias, listed), listed, alias)
                    families[alias] = listed
        return families

    def test_alias_families_mirror_the_catalog(self) -> None:
        catalog = self._catalog_families()
        for alias in self._RECOGNITION_ONLY_ALIAS_FAMILIES:
            self.assertNotIn(alias, catalog, alias)
        self.assertEqual(
            HERMES_MIXTURE_ALIAS_PROVIDER_FAMILIES,
            {**catalog, **self._RECOGNITION_ONLY_ALIAS_FAMILIES},
        )

    def test_family_vocabulary_is_the_catalog_union(self) -> None:
        union = {family for families in self._catalog_families().values() for family in families}
        # A retained family is one the catalog no longer names; once a chain
        # names it again the exception is moot and must be removed.
        self.assertEqual(sorted(self._RETAINED_PROVIDER_FAMILIES & union), [])
        self.assertEqual(list(PROVIDER_FAMILY_VOCABULARY), sorted(union | self._RETAINED_PROVIDER_FAMILIES))
        # A recognition-only alias may only name families the vocabulary
        # already holds; it never widens what a person can record.
        vocabulary = union | self._RETAINED_PROVIDER_FAMILIES
        for alias, families in self._RECOGNITION_ONLY_ALIAS_FAMILIES.items():
            self.assertEqual(sorted(set(families) - vocabulary), [], alias)


class ParseTests(unittest.TestCase):
    def test_valid_document(self) -> None:
        parsed, status = parse_provider_entitlements(
            {
                "schema_version": PROVIDER_ENTITLEMENTS_SCHEMA_VERSION,
                "providers": {"og": "gateway", "zai": "zai"},
                "subscription_clis": ["claude-code", "claude-code"],
            }
        )
        self.assertEqual(status, "applied")
        self.assertEqual(parsed, _entitlements({"og": "gateway", "zai": "zai"}, ["claude-code"]))
        # The optional exclusion list: linked ids the operator cleared.
        parsed, status = parse_provider_entitlements(
            {
                "schema_version": PROVIDER_ENTITLEMENTS_SCHEMA_VERSION,
                "providers": {"zai": "zai"},
                "excluded_providers": ["anthropic", "anthropic"],
            }
        )
        self.assertEqual(status, "applied")
        self.assertEqual(parsed, _entitlements({"zai": "zai"}, [], ["anthropic"]))

    def test_invalid_documents_yield_none(self) -> None:
        cases = [
            ({"schema_version": PROVIDER_ENTITLEMENTS_SCHEMA_VERSION, "excluded_providers": "zai"}, "must be a list"),
            ({"schema_version": PROVIDER_ENTITLEMENTS_SCHEMA_VERSION, "excluded_providers": ["bad id"]}, "plain identifier"),
            (
                {"schema_version": PROVIDER_ENTITLEMENTS_SCHEMA_VERSION, "providers": {"zai": "zai"}, "excluded_providers": ["zai"]},
                "both recorded and excluded",
            ),
            ([], "must be a JSON object"),
            ({"schema_version": "nope"}, "schema_version"),
            ({"schema_version": PROVIDER_ENTITLEMENTS_SCHEMA_VERSION, "extra": 1}, "unsupported fields"),
            ({"schema_version": PROVIDER_ENTITLEMENTS_SCHEMA_VERSION, "providers": []}, "providers must be"),
            ({"schema_version": PROVIDER_ENTITLEMENTS_SCHEMA_VERSION, "providers": {"bad id": "zai"}}, "plain identifier"),
            ({"schema_version": PROVIDER_ENTITLEMENTS_SCHEMA_VERSION, "providers": {"og": "warp"}}, "kind must be one of"),
            ({"schema_version": PROVIDER_ENTITLEMENTS_SCHEMA_VERSION, "subscription_clis": "claude-code"}, "must be a list"),
            ({"schema_version": PROVIDER_ENTITLEMENTS_SCHEMA_VERSION, "subscription_clis": ["cursor"]}, "must be one of"),
            # A Codex login is a Hermes provider (openai-codex), not a Maestro-only subscription.
            ({"schema_version": PROVIDER_ENTITLEMENTS_SCHEMA_VERSION, "subscription_clis": ["codex"]}, "must be one of"),
        ]
        for raw, fragment in cases:
            with self.subTest(raw=raw):
                parsed, status = parse_provider_entitlements(raw)
                self.assertIsNone(parsed)
                self.assertIn(fragment, status)

    def test_loader_reports_absent_and_unreadable(self) -> None:
        with TemporaryDirectory() as tmp:
            self.assertEqual(load_provider_entitlements(tmp), (None, "absent"))
            provider_entitlements_path(tmp).parent.mkdir(parents=True)
            provider_entitlements_path(tmp).write_text("{", encoding="utf-8")
            self.assertEqual(load_provider_entitlements(tmp), (None, "invalid: unreadable JSON"))


class ServingRuleTests(unittest.TestCase):
    def test_vendor_provider_serves_only_its_families(self) -> None:
        zai = _entitlements({"zai": "zai"})
        self.assertTrue(alias_is_served("glm-5.3", zai))
        self.assertFalse(alias_is_served("claude-fable-5-1", zai))
        self.assertFalse(alias_is_served("kimi-k3", zai))

    def test_gateway_and_unknown_serve_everything(self) -> None:
        for kind in ("gateway", "unknown", "openrouter", "opencode"):
            with self.subTest(kind=kind):
                self.assertTrue(alias_is_served("claude-fable-5-1", _entitlements({"p": kind})))

    def test_fail_open_without_providers_or_catalog_knowledge(self) -> None:
        self.assertTrue(alias_is_served("claude-fable-5-1", _entitlements({})))
        self.assertTrue(alias_is_served("some-new-model", _entitlements({"zai": "zai"})))

    def test_explicit_route_decides_before_families(self) -> None:
        routes = {"claude-fable-5": ("og", "anthropic/claude-fable-5")}
        # Routed to a confirmed provider: served even for a vendor-only account.
        self.assertTrue(alias_is_served("claude-fable-5", _entitlements({"og": "zai"}), routes))
        # Routed to a provider the operator did not confirm: unserved even
        # though a gateway is present.
        self.assertFalse(alias_is_served("claude-fable-5", _entitlements({"other": "gateway"}), routes))

    def test_shaping_is_a_stable_partition(self) -> None:
        # A deepseek-only machine serves the third entry of
        # `unspecified-low`; shaping moves it to the front and keeps the
        # unserved entries in shipped order behind it — a no-op would fail.
        deepseek = _entitlements({"deepseek": "deepseek"})
        chain = HERMES_MIXTURE_CATEGORY_CHAINS["unspecified-low"]
        self.assertEqual(chain[2][0], "deepseek-flash")
        shaped = entitlement_shaped_chain(chain, deepseek)
        aliases = [alias for alias, _ in shaped]
        self.assertEqual(aliases[:1], ["deepseek-flash"])
        self.assertEqual(sorted(aliases), sorted(alias for alias, _ in chain))
        unserved = [alias for alias, _ in chain if alias != "deepseek-flash"]
        self.assertEqual(aliases[1:], unserved)

    def test_effective_chains_apply_entitlements_after_overrides(self) -> None:
        with TemporaryDirectory() as tmp:
            _write(
                Path(tmp) / "routing" / "model-chains.json",
                {
                    "schema_version": "mixture_chain_overrides/v1",
                    "categories": {"quick": [{"model": "claude-opus-5", "reasoning_effort": "low"}, {"model": "glm-5.3", "reasoning_effort": "low"}]},
                },
            )
            _write(
                provider_entitlements_path(tmp),
                {"schema_version": PROVIDER_ENTITLEMENTS_SCHEMA_VERSION, "providers": {"zai": "zai"}, "subscription_clis": []},
            )
            chains = effective_mixture_category_chains(tmp, Path(tmp) / "hermes")
            self.assertEqual(chains["quick"], (("glm-5.3", "low"), ("claude-opus-5", "low")))
            # An untouched category is shaped from the shipped default.
            self.assertEqual(chains["unspecified-low"][0][0], "glm-5.3")

    def test_absent_document_leaves_chains_untouched(self) -> None:
        with TemporaryDirectory() as tmp:
            self.assertEqual(effective_mixture_category_chains(tmp, Path(tmp) / "hermes"), dict(HERMES_MIXTURE_CATEGORY_CHAINS))


class ChainSurfaceConsistencyTests(unittest.TestCase):
    """Every chain reader sees the same head: show, the route tool, the HUD projection."""

    def _home(self, tmp: str, *additional_providers: str) -> Path:
        home = Path(tmp) / ".omh"
        _write(
            provider_entitlements_path(home),
            {
                "schema_version": PROVIDER_ENTITLEMENTS_SCHEMA_VERSION,
                "providers": {name: name for name in ("openai-codex", *additional_providers)},
                "subscription_clis": [],
            },
        )
        return home

    def test_model_chains_show_marks_reordered_chains_in_text_and_json(self) -> None:
        import io
        from contextlib import redirect_stdout

        from omh.commands.model_chains import _print_state, _state

        with TemporaryDirectory() as tmp:
            home = self._home(tmp)
            # A Hermes home with nothing linked, so the record alone decides.
            state = _state(home, Path(tmp) / ".hermes")
            self.assertEqual(state["entitlements_status"], "applied")
            self.assertEqual(state["entitlements_path"], str(provider_entitlements_path(home)))
            architect = next(row for row in state["categories"] if row["category"] == "architect")
            self.assertTrue(architect["entitlement_shaped"])
            # The one GPT entry is served by the confirmed openai-codex
            # provider and leads; the Claude and Kimi entries follow as
            # unserved in shipped order (Opus 5.6, Gemini 4 Carbon, Fable 5.2).
            self.assertEqual(architect["chain"][0]["model"], "gpt-6.3-astra")
            self.assertEqual(architect["chain"][1]["model"], "claude-opus-5-6")
            self.assertEqual(architect["chain"][2]["model"], "gemini-4-carbon")
            self.assertEqual(architect["chain"][3]["model"], "claude-fable-5-2")
            self.assertTrue(architect["chain"][0]["served"])
            for entry in architect["chain"][1:]:
                self.assertFalse(entry["served"], entry)
            out = io.StringIO()
            with redirect_stdout(out):
                _print_state(state)
            self.assertIn(
                "architect: gpt-6.3-astra:xhigh, claude-opus-5-6:xhigh, gemini-4-carbon:high, claude-fable-5-2:xhigh,"
                " kimi-k3.1-pro:xhigh",
                out.getvalue(),
            )
            self.assertIn("(reordered by this machine's providers)", out.getvalue())
            self.assertIn("Linked Hermes providers: none found", out.getvalue())
            self.assertIn(f"Provider entitlements: {provider_entitlements_path(home)} [applied]", out.getvalue())

    def test_route_tool_and_show_agree_on_the_head_and_the_fallback_walk(self) -> None:
        from omh.commands.model_chains import _state
        from omh.plugin_bundle.omh.tools.delegate_route_tool import omh_delegate_route_handler

        # The displayed chain retains unavailable entries. Only served entries
        # can be dispatched when the inherited provider is a known miss (#4006).
        for additional in ((), ("anthropic", "google", "kimi-coding")):
            with self.subTest(additional=additional), TemporaryDirectory() as tmp:
                home = self._home(tmp, *additional)
                hermes_home = Path(tmp) / ".hermes"
                hermes_home.mkdir()
                (hermes_home / "config.yaml").write_text("model:\n  provider: openai-codex\n", encoding="utf-8")
                common = {"omh_home": str(home), "hermes_home": str(hermes_home)}

                def route(action: str) -> dict:
                    # Only the host session that wrote the route can advance it (#2175).
                    return json.loads(omh_delegate_route_handler(
                        {"action": action, "category": "architect", **common}, session_id="host-session",
                    ))

                rows = _state(home, hermes_home)["categories"]
                chain = next(row["chain"] for row in rows if row["category"] == "architect")
                served = [entry["model"] for entry in chain if entry["served"]]
                unserved = [entry["model"] for entry in chain if not entry["served"]]
                gpt, opus = "gpt-6.3-astra", "claude-opus-5-6"
                tail = ["gemini-4-carbon", "claude-fable-5-2", "kimi-k3.1-pro"]
                self.assertEqual(served, [opus, gpt, *tail] if additional else [gpt])
                self.assertEqual(unserved, [] if additional else [opus, *tail])
                routed = route("set")
                self.assertEqual(routed["status"], "routed", routed)
                self.assertEqual(routed["applied"]["alias"], served[0])
                for expected in served[1:]:
                    fallback = route("fallback")
                    self.assertEqual(fallback["status"], "fell_back", fallback)
                    self.assertEqual(fallback["applied"]["alias"], expected)
                exhausted = route("fallback")
                self.assertEqual(exhausted["status"], "exhausted_to_inherit", exhausted)
                self.assertEqual(
                    exhausted.get("skipped_unserved", []),
                    [{"alias": alias, "provider": "openai-codex"} for alias in unserved],
                )
                status = json.loads(omh_delegate_route_handler({"action": "status", **common}))
                self.assertEqual(
                    [entry["alias"] for entry in status["categories"]["architect"]],
                    [entry["model"] for entry in chain],
                )


class ConfigReaderTests(unittest.TestCase):
    def test_reads_provider_keys_and_default_provider(self) -> None:
        config = (
            "model:\n"
            "  provider: openai-codex\n"
            "  default: gpt-5.6-sol\n"
            "providers:\n"
            "  og:\n"
            "    base_url: https://example.invalid/v1\n"
            "  # commented: out\n"
            "  zai:\n"
            "    api_mode: chat_completions\n"
            "plugins:\n"
            "  enabled: [omh]\n"
        )
        self.assertEqual(configured_provider_ids(config), ["openai-codex", "og", "zai"])

    def test_empty_and_absent_sections(self) -> None:
        self.assertEqual(configured_provider_ids(""), [])
        self.assertEqual(configured_provider_ids("providers:\n  og:\n    base_url: x\nmodel:\n  provider: og\n"), ["og"])


class FreeTextPromptTests(unittest.TestCase):
    """`_ask`, the primitive under every free-text setup prompt.

    The arrow keys that drive the menu right above it keep being pressed into
    the free-text prompt that follows, and `input()` returns their escape
    bytes as if they had been typed. Stripping them is `_ask`'s job because
    every call site would otherwise have to remember to do it, and because a
    caller that echoes the answer back would write the control bytes into the
    terminal.
    """

    def _ask(self, typed: str) -> str:
        with patch.object(setup_cmd.sys, "stdin", io.StringIO(typed)), redirect_stdout(io.StringIO()):
            return setup_cmd._ask("Add another provider by name", default="", use_color=False)

    def test_a_line_of_arrow_keys_reads_as_enter(self) -> None:
        # The observed line: down, up, down, then a truncated sequence the
        # person's Enter cut short. Nothing here was typed, so nothing is
        # answered -- and "" is what every call site already treats as Enter.
        self.assertEqual(self._ask("\x1b[B\x1b[A\x1b[B\x1b[\n"), "")

    def test_ordinary_input_still_answers_and_is_still_trimmed(self) -> None:
        self.assertEqual(self._ask("  gpt5  \n"), "gpt5")
        self.assertEqual(self._ask("work-relay\n"), "work-relay")

    def test_every_control_form_is_removed_not_only_the_escape_byte(self) -> None:
        # A CSI stripped as a bare ESC would leave `[B` behind as text, which
        # reads as a typed answer rather than as nothing.
        self.assertEqual(self._ask("\x1b[1;5Dog\x1b[3~\n"), "og")
        # SS3, which is what the arrows send in application-cursor mode.
        self.assertEqual(self._ask("\x1bOA\x1bOBog\n"), "og")
        # A sequence the submitting Enter cut short. Its ESC alone is not
        # enough: `[` left behind reads as a typed answer.
        self.assertEqual(self._ask("og\x1b[\n"), "og")
        self.assertEqual(self._ask("og\x1b[1;\n"), "og")
        self.assertEqual(self._ask("og\x1bO\n"), "og")
        # A bare ESC, a stray C0, DEL, and a C1 byte.
        self.assertEqual(self._ask("\x1b\x07o\x7fg\x9b\n"), "og")
        # Nothing a person can legitimately type is touched.
        self.assertEqual(self._ask("한국어-provider.v2/x\n"), "한국어-provider.v2/x")

    def test_answer_carries_no_control_byte_for_a_caller_to_echo(self) -> None:
        answer = self._ask("\x1b[Bmy\x1bOAprovider\x1b[A\n")
        self.assertEqual(answer, "myprovider")
        self.assertFalse(any(ord(character) < 0x20 or 0x7F <= ord(character) <= 0x9F for character in answer))

    def test_end_of_input_is_still_an_empty_answer(self) -> None:
        self.assertEqual(self._ask(""), "")


class SingleChoicePromptTests(unittest.TestCase):
    """The arrow-key menu `omh setup --with-mcp --interactive` still uses."""

    rendered = ""
    defaults: list[str] = []
    OPTIONS = [
        {"choice": "1", "value": "og", "label": "og", "description": "found in your Hermes config"},
        {"choice": "2", "value": "zai", "label": "Z.ai (GLM)", "description": ""},
        {"choice": "3", "value": "openrouter", "label": "OpenRouter", "description": "relays every model family"},
    ]

    LONG_OPTIONS = [
        {"choice": str(index), "value": f"row{index}", "label": f"row {index}", "description": ""} for index in range(1, 19)
    ]

    def _single_keys(self, keys: list[str], options=None, default_choice: str = "1") -> str:
        stream = iter(keys)
        out = io.StringIO()
        with patch.object(setup_cmd, "_keyboard_menu_available", return_value=True), patch.object(
            setup_cmd, "_read_tui_key", side_effect=lambda: next(stream)
        ), redirect_stdout(out):
            chosen = setup_cmd._ask_single_choice(
                "Which one?",
                ["pick one"],
                options or self.LONG_OPTIONS,
                default_choice=default_choice,
                use_color=False,
                language="en",
            )
        self.rendered = out.getvalue()
        with self.assertRaises(StopIteration):
            next(stream)
        return chosen

    def test_single_choice_digits_build_a_two_digit_row_number(self) -> None:
        # Before: `1` returned row 1 at once and the `2` was left for the
        # next prompt to read.
        self.assertEqual(self._single_keys(["1", "2"]), "row12")
        self.assertIn(tr("en", "menu_pending_row", row="1"), self.rendered)
        # A number nothing can extend still answers at once.
        self.assertEqual(self._single_keys(["5"]), "row5")
        # A pending row is chosen by Space or Enter, with the cursor on it.
        self.assertEqual(self._single_keys(["1", "\r"], default_choice="3"), "row1")
        self.assertEqual(self._single_keys(["1", " "], default_choice="3"), "row1")
        # An arrow abandons it and moves on from that row.
        self.assertEqual(self._single_keys(["1", "\x1b[B", "\r"]), "row2")
        # A digit no row continues starts a new number; `0` alone is nothing.
        self.assertEqual(self._single_keys(["1", "9"]), "row9")
        self.assertEqual(self._single_keys(["0", "4"]), "row4")

    def test_single_choice_on_a_short_list_is_unchanged(self) -> None:
        self.assertEqual(self._single_keys(["3"], options=self.OPTIONS), "openrouter")
        self.assertEqual(self._single_keys(["9", "2"], options=self.OPTIONS), "zai")
        self.assertNotIn("_ --", self.rendered)

class SetupAsksNothingTests(unittest.TestCase):
    def _paths(self, root: Path):
        args = argparse.Namespace(omh_home=str(root / ".omh"), hermes_home=str(root / ".hermes"), scope=None)
        return setup_cmd._paths(args)

    def _config(self, paths, text: str) -> None:
        paths.hermes_config_path.parent.mkdir(parents=True, exist_ok=True)
        paths.hermes_config_path.write_text(text, encoding="utf-8")

    def test_every_setup_suppressor_still_closes_the_only_door(self) -> None:
        """Re-derive the suppressor list from the gate rather than restating it.

        The test message and the one offer run only when
        `_setup_should_interact` says so. A new suppressor
        added to the gate without a case here fails this test.
        """
        import inspect
        import re as _re

        from omh.commands.main import build_parser

        gate = inspect.getsource(setup_cmd._setup_should_interact) + inspect.getsource(_wants_json)
        read = set(_re.findall(r'getattr\(args, "([a-z_]+)"', gate)) | set(_re.findall(r"args\.([a-z_]+)", gate))
        suppressors = {
            "json": True,
            "dry_run": True,
            "yes": True,
            "no_interactive": True,
            "profile": ["safety-first"],
            "default_executor": "codex",
            "profile_pack": ["team"],
            "with_mcp": True,
            "memory_mode": "auto",
            "with_menubar": True,
            "no_menubar": True,
            "skip_apply": True,
            "scope": "user",
            "model_setup": True,
        }
        self.assertEqual(read - {"interactive"}, set(suppressors))
        parser = build_parser()
        for name, value in suppressors.items():
            with self.subTest(suppressor=name):
                args = parser.parse_args(["setup"])
                self.assertIn(name, vars(args))
                # `vars()`, not `setattr`: the static shard planner rejects a
                # `setattr` whose name is not a literal.
                vars(args)[name] = value
                self.assertFalse(setup_cmd._setup_should_interact(args))
        # `OMH_OUTPUT=json` is the same hard suppressor without a flag.
        with patch.dict("os.environ", {"OMH_OUTPUT": "json"}):
            self.assertFalse(setup_cmd._setup_should_interact(parser.parse_args(["setup", "--interactive"])))
        # `--interactive` is the one flag that forces the question on.
        forced = parser.parse_args(["setup", "--interactive"])
        self.assertTrue(setup_cmd._setup_should_interact(forced))

    def test_yes_run_writes_no_entitlement_document(self) -> None:
        """`--yes` is consent for the display choice, never for an entitlement answer."""
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = self._paths(root)
            self._config(paths, "providers:\n  og:\n    base_url: x\n")
            assert_cli_ok(self, run_cli(
                ["--omh-home", str(paths.omh_home), "--hermes-home", str(paths.hermes_home), "setup", "--yes"],
                output_json=False,
            ))
            self.assertFalse(provider_entitlements_path(paths.omh_home).exists())

    def test_claude_code_seed_refuses_a_document_the_reader_would_ignore(self) -> None:
        from omh.coding.fanout_dispatch import _dispatch_model_preference

        with TemporaryDirectory() as tmp:
            paths = self._paths(Path(tmp))
            path = paths.omh_home / "routing" / "dispatch-models.json"
            for document in ({"schema_version": "omh_dispatch_model_preferences/v0", "profiles": {}}, {"profiles": {}}, {"schema_version": "omh_dispatch_model_preferences/v1", "profiles": []}):
                with self.subTest(document=document):
                    _write(path, document)
                    self.assertEqual(entitlements_module._seed_claude_code_dispatch_head(paths)["status"], "unreadable")
                    self.assertEqual(json.loads(path.read_text(encoding="utf-8")), document)
            path.unlink()
            self.assertEqual(entitlements_module._seed_claude_code_dispatch_head(paths)["status"], "seeded")
            # What the seed wrote is what the dispatch reader accepts.
            self.assertEqual(_dispatch_model_preference(paths, "claude-code"), CLAUDE_FRONTIER_CHAIN_MODELS[0])

    def test_claude_code_seed_never_overwrites_an_existing_value(self) -> None:
        with TemporaryDirectory() as tmp:
            paths = self._paths(Path(tmp))
            path = paths.omh_home / "routing" / "dispatch-models.json"
            _write(path, {"schema_version": "omh_dispatch_model_preferences/v1", "profiles": {"claude-code": "opus"}})
            self.assertEqual(entitlements_module._seed_claude_code_dispatch_head(paths)["status"], "already_present")
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["profiles"], {"claude-code": "opus"})
            _write(path, {"schema_version": "omh_dispatch_model_preferences/v1", "profiles": {"codex": "gpt-5.6-sol"}})
            self.assertEqual(entitlements_module._seed_claude_code_dispatch_head(paths)["status"], "seeded")
            self.assertEqual(
                json.loads(path.read_text(encoding="utf-8"))["profiles"],
                {"claude-code": CLAUDE_FRONTIER_CHAIN_MODELS[0], "codex": "gpt-5.6-sol"},
            )

    def test_the_subscription_command_says_which_model_is_in_force(self) -> None:
        ours = CLAUDE_FRONTIER_CHAIN_MODELS[0]
        kept = json.dumps({"schema_version": "omh_dispatch_model_preferences/v1", "profiles": {"claude-code": "claude-sonnet-5-6"}})
        for before, model, status, says in (
            (None, ours, "seeded", f"now use {ours}"), (kept, "claude-sonnet-5-6", "already_present", "keep using claude-sonnet-5-6"),
            ("{", None, "unreadable", "not changed"),
            (kept.replace('"claude-sonnet-5-6"', '{"api_key": "CANARY"}'), None, "unreadable", "not changed"),
        ):
            with self.subTest(before=before), TemporaryDirectory() as tmp:
                paths = self._paths(Path(tmp))
                path = paths.omh_home / "routing" / "dispatch-models.json"
                command = ["--omh-home", str(paths.omh_home), "--hermes-home", str(paths.hermes_home), "model-chains", "provider", "subscription", "claude-code"]
                if before is not None:
                    path.parent.mkdir(parents=True)
                    path.write_text(before, encoding="utf-8")
                code, stdout, stderr = run_cli(command, output_json=False)
                self.assertEqual(code, 0, stderr)
                self.assertIn(says, stdout)
                self.assertNotIn("CANARY", stdout + stderr)
                self.assertEqual(ours in stdout, model == ours)
                if before is not None:
                    self.assertEqual(path.read_text(encoding="utf-8"), before)
                    seed = json.loads(run_cli([*command, "--json"])[1])["dispatch_model"]
                    self.assertNotIn("CANARY", json.dumps(seed))
                    self.assertEqual((seed["status"], seed["model"]), (status, model))


if __name__ == "__main__":
    unittest.main()
