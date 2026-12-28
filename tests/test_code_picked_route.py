"""`delegation.backend: omh`: OMH picks each child's model from its own records, whatever the dispatching model says.

A call goes the way Hermes runs it (agent/tool_executor.py, agent/subagents/spawn.py), through what the plugin registered:
`pre_tool_call` in a copy of the context, then, inside the `tool_execution` middleware, `route_task` for every task and
after that `subagent_start` for every child. No task here names a model, role or tier unless the test is about that.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import contextlib
import contextvars
import json
import os
from pathlib import Path
import re
import threading
import time
from types import SimpleNamespace as NS
import unittest
from unittest import mock

from _local_package import load_local_package
from _module_patch import patch_modules

load_local_package()

import test_card_review as cards  # noqa: E402  (helpers only)
import test_dag_tool as dag_tests  # noqa: E402  (helpers only)
from _delegation_state import PARENT, route, start  # noqa: E402
from test_card_review import GEMINI, OPUS, run  # noqa: E402
from test_local_session_status import _Host  # noqa: E402

from omh.coding.work_campaign import resolve_campaign_routes  # noqa: E402
from omh.plugin_bundle.omh import card_review, dag_run, delegation_ledger, delegation_provider, register  # noqa: E402
from omh.plugin_bundle.omh.delegation_ledger import read_ledger  # noqa: E402
from omh.plugin_bundle.omh.hermes_delegation import MIXTURE_CHAIN_OVERRIDES_SCHEMA_VERSION, PROVIDER_ENTITLEMENTS_SCHEMA_VERSION, effective_provider_entitlements, excluded_among, is_excluded  # noqa: E402

GPT, LUNA = "gpt-6.2-sol", "gpt-6-luna"

# (config, environment, excluded, names that count as excluded, names that do not); `<name> at <address>` is a chat Hermes served there. `probes/account_names.py` asks the real Hermes the same.
_AZURE, _AT, _KEYS = "https://mine.services.ai.azure.com/anthropic", "https://one.example", {"OPENAI_API_KEY": "openai-key-1", "GEMINI_API_KEY": "gemini-key-1", "DASHSCOPE_API_KEY": "dash-key-1"}
_OWN = {"providers": {"google": {"base_url": "https://relay.example/v1"}, "lab": {"name": "The Lab", "base_url": f"{_AT}:8001/v1"},
                      "paid": {"api": f"{_AT}:8002/v1", "key_env": "PAID"}, "paid-claude": {"base_url": "https://two.example/anthropic", "key_env": "PAID_TOO"},
                      "direct": {"base_url": "https://API.openai.com/v1/", "api_key": "another-key"}},
        "custom_providers": [{"name": "Old One", "base_url": f"{_AT}:8003/v1"}]}
_BARE = {**_OWN, "providers": {**_OWN["providers"], "custom": {"models": {"gpt-6.2-sol": {}}}}}
_TWINS = {"providers": {name: {"base_url": url, "api_key": key} for name, url, key in (
    ("paid", f"{_AT}:8002/v1", "shared-key-1"), ("twin", f"{_AT}:8005/v1", "shared-key-1"), ("home-twin", "https://api.openai.com/v1", "shared-key-1"),
    ("home", f"{_AT}:8006/v1", "home-key-1"))}}
_HOST = {"providers": {"one": {"base_url": "https://a.vendor.example/v1", "api_key": "one-key-1"}, "two": {"base_url": "https://b.vendor.example/v1", "api_key": "two-key-1"},
                       "bare": {"base_url": "https://c.vendor.example/v1"}, "bare-too": {"base_url": "https://d.vendor.example/v1"}, "unset": {"base_url": "https://e.vendor.example/v1", "key_env": "UNSET"}}}
_ENV = {"VENDOR_API_KEY": "vendor-key-1", "OPENROUTER_API_KEY": "router-key-1"}
ACCOUNTS = (
    ({}, _KEYS, "openai", ("openai", "openai-api"), ("anthropic", "openai-codex", "openrouter")),
    ({}, _KEYS, "openai-api", ("openai", "custom:openai"), ("anthropic", "openai-codex")),
    ({}, {}, "claude", ("anthropic", "claude-code"), ("chatgpt", "openai-api")),
    ({}, {}, "openai-codex", ("chatgpt",), ("openai", "openai-api")),
    ({"model": {"openai_runtime": "codex_app_server"}}, _KEYS, "openai-codex", ("chatgpt", "openai"), ("openai-api", "anthropic")),
    ({}, _KEYS, "alibaba", ("alibaba-coding-plan",), ("anthropic",)),  # both take one key
    ({}, {}, "minimax", ("minimax",), ("minimax-oauth",)),  # one address, a key and a login
    ({}, {}, "anthropic", ("", "auto", "moa", "custom", "ollama", "llamacpp", "nobody", "custom:nobody"), ("openrouter",)),  # nobody can tell
    ({}, {}, "ollama", ("ollama", "vllm", "custom"), ("openrouter", "ollama-cloud")),
    (_OWN, _KEYS, "openai", ("openai-api", "direct", "custom:direct"), ("lab", "paid", "google")),
    (_OWN, _KEYS, "google", ("google", "custom:google"), ("lab", "openai-api")),
    (_OWN, {}, "lab", ("the-lab", "custom:lab", "Lab"), ("paid", "custom:paid", "old-one")),
    (_OWN, {}, "old-one", ("custom:old-one", "Old One"), ("lab", "paid")),
    (_OWN, {"PAID": "paid-key-1", "PAID_TOO": "paid-key-1"}, "paid", ("paid-claude",), ("lab", "direct")),
    (_OWN, {"PAID": "paid-key-1", "PAID_TOO": "paid-key-2"}, "paid", ("paid",), ("paid-claude",)),
    ({**_BARE, "model": {"provider": "custom", "base_url": f"{_AT}:8002/v1/"}}, {}, "paid", ("custom", "ollama"), ("lab",)),
    ({**_BARE, "model": {"provider": "custom", "base_url": f"{_AT}:8001/v1"}}, {}, "paid", ("paid",), ("custom", "lab")),
    ({**_BARE, "model": {"provider": "lab", "base_url": f"{_AT}:8001/v1"}}, {}, "paid", ("custom",), ("lab",)),  # an address Hermes does not take
    (_BARE, {"CUSTOM_BASE_URL": f"{_AT}:8002/v1"}, "paid", ("custom", "openrouter"), ("lab",)),
    ({**_OWN, "model": {"provider": "anthropic", "base_url": f"{_AT}:8002/v1"}}, {}, "paid", ("anthropic",), ("openai-api",)),
    ({**_TWINS, "model": {"provider": "openai-api", "base_url": f"{_AT}:8005/v1"}}, {}, "paid", ("openai-api", "twin"), ("anthropic", "home")),
    # A key counts only where Hermes sends it: one of the host's name goes to nobody who has, or declared, a key of his own.
    (_HOST, _ENV, "one", ("one",), ("two", "bare", "unset")), (_HOST, _ENV, "bare", ("bare-too",), ("one", "two", "unset")),
    *(({**_HOST, "model": {"provider": "custom", "base_url": "https://f.vendor.example/v1", **key}}, _ENV, "bare", out, free)
      for key, out, free in (({}, ("custom",), ("two",)), ({"api_key": "model-key-1"}, (), ("custom", "two")))),
    ({**_HOST, "model": {"provider": "custom", "base_url": "https://b.vendor.example/v1"}}, _ENV, "bare", (), ("custom", "two")),
    ({**_TWINS, "model": {"provider": "custom", "base_url": f"{_AT}:8007/v1", "api_key": "shared-key-1"}}, {}, "paid", ("custom",), ("home",)),
    ({**_TWINS, "model": {"provider": "custom", "base_url": f"{_AT}:8007/v1", "api_key": "shared-key-1"}}, {"CUSTOM_BASE_URL": f"{_AT}:8009/v1"}, "paid", ("twin",), ("custom",)),
    ({"providers": {**_TWINS["providers"], "beside": {"base_url": f"{_AT}:8005/v1", "api_key": "beside-key-1"}}}, {}, "paid", ("twin",), ("beside", "home")),  # one address, its own key
    ({**_HOST, "model": {"provider": "alibaba", "base_url": "https://a.vendor.example/v1"}}, _KEYS, "alibaba-coding-plan", ("alibaba",), ("one",)),  # its own key counts beside the entry's
    ({"providers": {"paid": {"base_url": f"{_AT}:8002/v1", "key_env": "ANTHROPIC_API_KEY"}}, "model": {"provider": "anthropic", "base_url": "https://mine.openai.azure.com/anthropic", "api_key": "model-key-1"}},
     {"ANTHROPIC_API_KEY": "claude-key-1"}, "paid", ("anthropic",), ("openai-api",)),
    # A built-in's own key counts beside that of an entry at its address: Azure Foundry never takes the entry's, and the others not where
    # a variable or the chat moved them, or where Hermes does not take the address.
    *(({"providers": {**_TWINS["providers"], "beside": {"base_url": _AZURE, "api_key": "beside-key-1"}}, "model": model}, {variable: "shared-key-1", **more}, "paid", out, ("beside", "home"))
      for model, variable, more, out in (
          ({"provider": "azure-foundry", "base_url": _AZURE}, "AZURE_FOUNDRY_API_KEY", {}, ("azure-foundry", f"azure-foundry at {_AZURE}")),
          ({"provider": "openai-api", "base_url": f"{_AT}:8006/v1"}, "OPENAI_API_KEY", {"OPENAI_BASE_URL": f"{_AT}:8009/v1"}, ("openai-api", f"openai-api at {_AT}:8006/v1")),
          ({"provider": "anthropic", "base_url": f"{_AT}:8006/v1"}, "ANTHROPIC_API_KEY", {}, ("anthropic",)),
          ({"provider": "home", "api_key": "model-key-1"}, "AZURE_ANTHROPIC_KEY", {}, (f"anthropic at {_AZURE}",)))),
    # An entry's key goes to an OpenRouter mirror, not where CUSTOM_BASE_URL sends it; with its own key it stays at home.
    ({**_TWINS, "model": {"provider": "openrouter", "base_url": f"{_AT}:8005/v1"}}, _ENV, "paid", ("openrouter", f"openrouter at {_AT}:8005/v1"), ("openai-api", "home")),
    (_TWINS, {"CUSTOM_BASE_URL": f"{_AT}:8005/v1"}, "paid", ("twin",), ("openrouter", "openai-api", "home")),
    (_TWINS, {**_ENV, "CUSTOM_BASE_URL": f"{_AT}:8002/v1"}, "paid", ("custom",), ("openrouter", "home")),
    ({"providers": {"paid": {"base_url": f"{_AT}:8002/v1", "key_env": "OPENROUTER_API_KEY"}}}, {**_ENV, "CUSTOM_BASE_URL": f"{_AT}:8009/v1"}, "paid", ("openrouter",), ("openai-api",)),
    *(({**_TWINS, "model": {"provider": "anthropic", "base_url": "https://mine.openai.azure.com/anthropic", **key}}, environ, "paid", ("anthropic", "twin"), ("home",))
      for key, environ in (({"api_key": "shared-key-1"}, {}), ({"key_env": "MINE"}, {"MINE": "shared-key-1"}), ({}, {"AZURE_ANTHROPIC_KEY": "shared-key-1"}))),
    ({**_TWINS, "model": {"provider": "anthropic", "base_url": f"{_AT}:8007", "api_key": "shared-key-1"}}, {}, "paid", ("twin",), ("anthropic",)),  # not sent there
    ({**_TWINS, "model": {"provider": "openai-api", "base_url": "https://api.openai.com/v1"}}, _KEYS, "paid", ("home-twin",), ("openai-api",)),  # its own address: no entry lends a key
    # Hermes takes the `/v1` off for Anthropic's wire, after it read the address.
    *(({"providers": {"paid": {"base_url": f"{_AZURE}{end}", "api_key": "paid-key-1"}}, "model": {"provider": "azure-foundry", "base_url": f"{_AZURE}{other}", "api_mode": "anthropic_messages"}},
       {"AZURE_FOUNDRY_API_KEY": "foundry-key-1"}, "paid", ("azure-foundry", f"azure-foundry at {_AZURE}"), ("anthropic", f"azure-foundry at {_AZURE}/v2"))
      for end, other in (("", "/v1"), ("/v1", ""), ("", "/v1/"))),
    # Where a chat was served, whatever its provider's name stands for by now, and the key of the entry there.
    (_TWINS, {}, "paid", (f"openai-api at {_AT}:8002/v1", f"openai-api at {_AT}:8002", f"openai-api at {_AT}:8005/v1", f"home at {_AT}:8005", f"openrouter at {_AT}:8002/v1",
                          f"custom at {_AT}:8002/v1", f"custom at {_AT}:8002", f"custom at {_AT}:8009/v1"),
     (f"openai-api at {_AT}:8006/v1", "openai-api at https://api.openai.com/v1", f"home at {_AT}:8006/v1", f"custom at {_AT}:8006/v1", f"custom at {_AT}:8006")),
    ({**_TWINS, "model": {"provider": "openai-api", "base_url": f"{_AT}:8002/v1"}}, {}, "paid", ("openai-api",), ("openai-api at https://api.openai.com/v1",)),
    ({}, _KEYS, "openai", ("openai-api at https://api.openai.com/v1",), ("openai-codex at https://chatgpt.com/backend-api/codex",)),
)


def told_excluded(names: tuple[str, ...], omh_home: object) -> set[str]:
    return {name for name in names for provider, _, at in (name.partition(" at "),) if excluded_among((provider,), omh_home, *filter(None, (at,)))}


def _hermes(config: dict, environ: dict | None = None) -> dict:
    """Hermes' resolvers as far as `_account` asks them, for a suite that runs without Hermes."""
    values = (environ or {}).get
    aliases = {"google": "gemini", "claude": "anthropic", "claude-code": "anthropic", "chatgpt": "openai-codex", "ollama": "custom", "vllm": "custom", "llamacpp": "custom"}
    rows = {name: NS(id=name, auth_type=kind, inference_base_url=url, api_key_env_vars=keys, base_url_env_var="") for name, kind, url, keys in (
        ("openai-api", "api_key", "https://api.openai.com/v1", ("OPENAI_API_KEY",)), ("anthropic", "api_key", "https://api.anthropic.com", ("ANTHROPIC_API_KEY",)),
        ("openai-codex", "oauth_external", "https://chatgpt.com/backend-api/codex", ()), ("gemini", "api_key", "https://gemini.example", ("GEMINI_API_KEY",)),
        ("alibaba", "api_key", "https://dash.example/v1", ("DASHSCOPE_API_KEY",)), ("alibaba-coding-plan", "api_key", "https://dash.example/plan", ("DASHSCOPE_API_KEY",)),
        ("minimax", "api_key", "https://api.minimax.io", ()), ("minimax-oauth", "oauth_minimax", "https://api.minimax.io", ()),
        ("ollama-cloud", "api_key", "https://ollama.com/v1", ()), ("azure-foundry", "api_key", "", ("AZURE_FOUNDRY_API_KEY",)))}
    entries = [(("providers", key), {"name": entry.get("name", key), "key": key, "base_url": entry.get("base_url") or entry.get("api"), **{
        field: entry[field] for field in ("api_key", "key_env") if field in entry}}) for key, entry in (config.get("providers") or {}).items() if entry.get("base_url") or entry.get("api")]
    entries += [(("custom_providers", at), {**entry, "key": ""}) for at, entry in enumerate(config.get("custom_providers") or ())]

    def slug(name: str, key: str = "") -> str:
        return f"custom:{(key or name).lower().replace(' ', '-')}"

    def plain(url: str) -> str:
        scheme, _, rest = url.rstrip("/").partition("://")
        host, slash, path = rest.partition("/")
        return f"{scheme}://{host.lower()}{slash}{path}"

    def select(name: str, **_: object) -> tuple | None:
        wanted = name.lower().replace(" ", "-").removeprefix("custom:")
        return next(((entry, path) for path, entry in entries if wanted in (slug(entry["name"])[7:], entry["key"])), None)

    def codex(provider: str, api_mode: str, model_cfg: dict, requested_provider: str) -> str:
        own = {provider, requested_provider} & {"openai", "openai-codex"} or provider == "custom" and select(requested_provider)
        return "codex_app_server" if own and model_cfg.get("openai_runtime") == "codex_app_server" else api_mode

    return {
        "agent": NS(), "agent.custom_entry_pool": NS(bare_custom_owner=lambda url, _: next(
            ((entry["name"], entry) for _, entry in entries if plain(entry["base_url"]) == plain(url)), None),
            entry_declares_credential=lambda entry: bool(entry.get("api_key") or entry.get("key_env"))),
        "hermes_cli": NS(__name__="hermes_cli"), "hermes_cli.auth": NS(_plugin_aliases=lambda: aliases, _registry_lookup=rows.get, has_usable_secret=lambda key: len(key or "") > 3),
        "hermes_cli.config": NS(get_env_value_prefer_dotenv=values, get_compatible_custom_providers=lambda: [{**entry, "provider_key": entry["key"]} for _, entry in entries]),
        "hermes_cli.providers": NS(custom_provider_slug=slug), "hermes_cli.route_identity": NS(normalize_route_base_url=plain),
        "hermes_cli.runtime_provider": NS(
            load_config=lambda: config, _VERTEX_NAMES=("vertex",), _maybe_apply_codex_app_server_runtime=codex,
            _config_base_url_trustworthy_for_bare_custom=lambda url, provider: bool(url) and aliases.get(provider, provider) == "custom",
            base_url_host_matches=lambda url, host: url.partition("://")[2].partition("/")[0].endswith(host),
            _azure_anthropic_env_key=lambda model: values(model.get("key_env", "")) or model.get("api_key") or values("AZURE_ANTHROPIC_KEY") or "",
            _config_base_url_for_provider=lambda model, provider: model.get("base_url", "") if model.get("provider") == provider else "",
            OPENROUTER_BASE_URL="https://openrouter.ai/api/v1", _openrouter_should_use_pool=lambda _, model, *__: model.get("provider") != "openrouter",
            _host_gated_env_key_candidates=lambda url, ollama: [values(name) if host in url.lower() else "" for host, name in (("//api.openai.com", "OPENAI_API_KEY"), (".vendor.example", "VENDOR_API_KEY"))]),
        "hermes_cli.runtime_provider_backends": NS(_openrouter_endpoint=lambda _, model, __: (url, False, False, False) if (url := values("CUSTOM_BASE_URL")) else (
            (model["base_url"], True, False, True) if model.get("provider") == "openrouter" else ("https://openrouter.ai/api/v1", False, True, True)),
                                                   _openrouter_env_key=lambda url: values("OPENROUTER_API_KEY")),
        "hermes_cli.runtime_provider_custom": NS(
            _select_named_custom_provider=select, _LLAMACPP_ALIASES=("llamacpp",),
            expand_direct_api_alias=lambda name, _: ("custom", "https://api.openai.com/v1") if name == "openai" and not select(name) else (name, None))}
CONFIG = """\
model:
  provider: house
  default: claude-opus-5-6
providers:
  house:
    base_url: http://127.0.0.1:1/v1
    models:
      claude-opus-5-6: {}
  other:
    base_url: http://127.0.0.1:2/v1
    models:
      gpt-6.2-sol: {}
delegation:
  backend: omh
"""


class _Plugin(_Host):
    def register_delegation_provider(self, provider: object) -> None:
        self.provider = provider


class _Routes(cards._Card):
    def setUp(self) -> None:
        super().setUp()
        self.plugin = _Plugin()
        register(self.plugin)
        Path(self.home.hermes, "config.yaml").write_text(CONFIG, encoding="utf-8")
        self.serve(GPT, LUNA, GEMINI)
        dag_tests.slots_table(self.home)

    def serve(self, *models: str) -> None:
        """The models of other makers this person can reach, besides Claude."""
        path = Path(self.home.omh, "routing", "model-providers.json")
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps({"schema_version": "model_provider_routes/v1", "models": {
            OPUS: {"provider": "house", "model": OPUS},
            **{model: {"provider": "other", "model": model} for model in models}}}), encoding="utf-8")

    def routes(self, *tasks: dict, session: str = PARENT, settings: dict | None = None, tools: tuple | None = None,
               between: object = lambda: None, **delegation: object) -> list[dict]:
        """Each task's route. With ``tools`` a child runs for each task, on that model and with those tools."""
        call = {"tool_name": "delegate_task", "args": {"tasks": list(tasks)}, "session_id": session}
        config = {"backend": "omh", "backends": {"omh": settings or {}}, **delegation}

        def spawn(args: dict) -> list[dict]:
            found = [self.plugin.provider.route_task({**task, "index": index}, config) for index, task in enumerate(args["tasks"])]
            for index, used in enumerate(tools or ()):
                name = f"{session}-{index}"
                self.worked(name, found[index].get("model", OPUS), parent=session, tools=used)
                start(self.home, name, f"sa-{index}-{index:08x}", args["tasks"][index]["goal"], parent=session, now=time.time())
                self.stopped(name, tools=used, parent=session, sid=f"sa-{index}-{index:08x}")
            return found

        contextvars.copy_context().run(self.plugin.hooks["pre_tool_call"], **call, task_id="", turn_id="t", tool_call_id="c")
        between()
        middleware = self.plugin.middleware.get("tool_execution")
        return middleware(**call, next_call=spawn) if middleware else spawn(call["args"])

    def recorded(self, session: str = PARENT) -> list[str]:
        """The model OMH recorded for each child of ``session``, in task order; "" for a child without a pick."""
        return [child["route"].get("wire_model", "") for child in read_ledger(self.home.omh, session)["children"]]

    def finish(self, *arguments: object, **fields: object) -> list[tuple]:
        """Closing a card writes a config of its own: put this one back."""
        path = Path(self.home.hermes, "config.yaml")
        config = path.read_text(encoding="utf-8")
        try:
            return super().finish(*arguments, **fields)
        finally:
            path.write_text(config, encoding="utf-8")

    def model(self, goal: str, **fields: str) -> str:
        return self.routes({"goal": goal, **fields})[0].get("model", "the caller's")

    def define(self, *nodes: dict) -> dict:
        result = dag_tests.call(action="define", run="feat", goal="works", nodes=list(nodes))
        self.assertEqual(result["status"], "ok", result)
        return result


class PickedRouteTest(_Routes):
    def test_a_dag_node_runs_on_its_categorys_model_when_the_task_names_none(self) -> None:
        self.define(dag_tests.node("a", category="unspecified-high", scope=("a.py",)),
                    dag_tests.node("b", category="quick", scope=("b.py",)),
                    dag_tests.node("c", category="writing", scope=("c.py",)))
        routes = self.routes(*({"goal": f"Node {name} [dag:feat/{name}]"} for name in "abc"))
        self.assertEqual([(route["provider"], route["model"], route["label"]) for route in routes], [
            ("other", GPT, "omh:unspecified-high"), ("other", LUNA, "omh:quick"), ("house", OPUS, "omh:writing")])

    def failed(self, goal: str, *tools: str) -> dict:
        """The route of a node whose child then ended in a provider error, after it used ``tools``."""
        (route,) = self.routes({"goal": goal}, tools=(tools,))
        node = re.findall(r"/(\w+)]", goal)[0]
        self.assertEqual(dag_tests.call(action="settle", run="feat", node=node, outcome="failed", provider_error=True)["status"], "ok")
        return route

    def test_a_node_moves_on_to_a_model_not_tried_yet_after_a_provider_error(self) -> None:
        self.define(dag_tests.node("a", category="unspecified-high", scope=("a.py",)))
        self.assertEqual(self.failed("Node a [dag:feat/a]")["model"], GPT)
        self.assertEqual(self.model("Node a [dag:feat/a]"), OPUS)

    def test_a_retried_review_takes_the_maker_that_is_left(self) -> None:
        self.define(dag_tests.node("check", category="review-deep", role="review"))
        self.assertEqual(self.failed("Check it [dag:feat/check]", "patch")["model"], GPT)
        self.assertEqual(self.model("Check it [dag:feat/check]"), GEMINI)

    def test_a_retried_review_does_not_get_the_model_that_failed_again(self) -> None:
        self.home.execute("UPDATE session_model_usage SET model = ?", (GPT,))
        self.serve(GPT)
        self.define(dag_tests.node("check", category="review-deep", role="review"))
        first = self.failed("Check it [dag:feat/check]")
        self.assertEqual((first["model"], first["fallback_providers"]), (OPUS, []))
        (second,) = self.routes({"goal": "Check it [dag:feat/check]"})
        self.assertEqual((second["model"], second["fallback_providers"]), (GPT, []))
        self.assertIn("no other maker left", second["label"])

    def test_a_review_with_no_model_left_says_so_and_takes_no_fallback_of_the_profile(self) -> None:
        self.serve()
        self.define(dag_tests.node("check", category="review-deep", role="review"))
        self.assertEqual(self.failed("Check it [dag:feat/check]")["model"], OPUS)
        self.assertEqual(self.routes({"goal": "Check it [dag:feat/check]"}), [
            {"label": "omh:review-deep (caller's model: none of its own is left)", "fallback_providers": []}])

    def test_a_model_nobody_set_up_is_passed_over_and_an_empty_chain_says_so(self) -> None:
        self.define(dag_tests.node("a", category="quick", scope=("a.py",)))
        self.serve()
        (route,) = self.routes({"goal": "Node a [dag:feat/a]"})
        self.assertEqual(route, {"label": "omh:quick (caller's model: none of its own is left)", "fallback_providers": []})

    def test_a_multi_vendor_relay_reaches_the_chain_without_explicit_routes(self) -> None:
        Path(self.home.hermes, "config.yaml").write_text(
            "model:\n  provider: openrouter\n  default: claude-opus-5-6\n"
            "delegation:\n  backend: omh\n", encoding="utf-8")
        Path(self.home.omh, "routing", "model-providers.json").unlink()
        Path(self.home.omh, "routing", "providers.json").write_text(json.dumps({
            "schema_version": "provider_entitlements/v1",
            "providers": {"openrouter": "openrouter"},
            "subscription_clis": [],
        }), encoding="utf-8")
        self.define(dag_tests.node("a", category="capable", scope=("a.py",)))
        (route,) = self.routes({"goal": "Node a [dag:feat/a]"})
        self.assertEqual((route.get("provider"), route.get("model"), route.get("label")),
                         ("openrouter", "claude-opus-5-6", "omh:capable"))

    def test_empty_or_unknown_session_provider_does_not_mask_pinnable_provider(self) -> None:
        Path(self.home.omh, "routing", "model-providers.json").unlink()
        Path(self.home.omh, "routing", "providers.json").write_text(json.dumps({
            "schema_version": "provider_entitlements/v1",
            "providers": {"anthropic": "anthropic", "local-box": "unknown"},
            "subscription_clis": [],
        }), encoding="utf-8")
        self.define(dag_tests.node("a", category="capable", scope=("a.py",)))
        for config_text in (
            "model:\n  default: claude-opus-5-6\ndelegation:\n  backend: omh\n",
            "model:\n  provider: local-box\n  default: qwen3-coder\ndelegation:\n  backend: omh\n",
        ):
            with self.subTest(config_text=config_text.splitlines()[1]):
                Path(self.home.hermes, "config.yaml").write_text(config_text, encoding="utf-8")
                (route,) = self.routes({"goal": "Node a [dag:feat/a]"})
                self.assertEqual((route.get("provider"), route.get("model"), route.get("label")),
                                 ("anthropic", "claude-opus-5-6", "omh:capable"))

    def test_work_without_a_record_runs_on_the_callers_model(self) -> None:
        self.assertEqual(self.routes({"goal": "Count the lines"}, {"goal": "Node a [dag:feat/a]"}), [{}, {}])

    def test_the_mark_of_another_conversations_run_picks_nothing(self) -> None:
        self.define(dag_tests.node("a", category="unspecified-high", scope=("a.py",)))
        self.worked("stranger", OPUS)
        self.assertEqual(self.routes({"goal": "Node a [dag:feat/a]"}, session="stranger"), [{}])

    def test_a_mark_no_run_knows_picks_nothing_whatever_the_first_word(self) -> None:
        self.define(dag_tests.node("a", scope=("a.py",)))
        self.assertEqual(self.routes({"goal": "Review the parser [dag:feat/ghost]"}), [{}])

    def test_two_chats_at_once_with_the_same_goal_each_get_their_own(self) -> None:
        for chat in ("chat-a", "chat-b"):
            self.worked(chat, OPUS, tools=("patch",))
        self.worked("builder", GPT, parent="chat-a", tools=("patch",))
        both = threading.Barrier(2)  # neither call goes on before both hooks have run
        with ThreadPoolExecutor(2) as pool:
            found = [pool.submit(self.routes, {"goal": "Review the diff"}, session=chat, tools=(("read_file",),),
                                 between=lambda: both.wait(20)) for chat in ("chat-a", "chat-b")]
        self.assertEqual([future.result()[0]["model"] for future in found], [GEMINI, GPT])
        self.assertEqual([self.recorded("chat-a"), self.recorded("chat-b")], [[GEMINI], [GPT]])

    def test_a_call_leaves_nothing_behind(self) -> None:
        for backend in ("omh", "default"):
            with self.subTest(backend):
                Path(self.home.hermes, "config.yaml").write_text(CONFIG.replace("backend: omh", f"backend: {backend}"), encoding="utf-8")
                self.routes({"goal": "Review the zebra crossing"})
                self.assertNotIn("zebra", repr(vars(delegation_ledger)))
        self.assertEqual(self.plugin.provider.route_task({"goal": cards.REVIEW, "index": 0}, {"backend": "omh"}), {"fallback_providers": []})

    def test_a_tier_the_person_configured_comes_first(self) -> None:
        settings = {"tiers": {"balanced": {"provider": "house", "model": "claude-sonnet-5-6"}}}
        (named, silent) = self.routes({"goal": cards.REVIEW, "omh_tier": "balanced"}, {"goal": cards.REVIEW}, settings=settings)
        self.assertEqual((named["model"], silent["model"]), ("claude-sonnet-5-6", GPT))

    def test_a_default_route_the_person_configured_comes_first_and_the_card_stays_honest(self) -> None:
        self.define(dag_tests.node("a", category="unspecified-high", scope=("a.py",)))
        for model, verdict in (("claude-sonnet-5-6", "not independent"), (GEMINI, "independent")):
            with self.subTest(model):
                settings = {"default_route": {"provider": "house", "model": model}}
                routes = self.routes({"goal": cards.REVIEW}, {"goal": "Node a [dag:feat/a]"}, {"goal": cards.REVIEW, "omh_role": "reviewer"},
                                     settings=settings)
                self.assertEqual([route["model"] for route in routes], [model] * 3)
                self.child(f"on-{model}", model, goal=cards.REVIEW)
                self.assertEqual(self.line().split(" · ")[2], verdict)

    def test_a_record_that_cannot_be_read_is_logged_and_the_child_still_starts(self) -> None:
        self.home.execute("DROP TABLE session_model_usage")
        with self.assertLogs("omh.delegation_provider", "WARNING"):
            self.assertEqual(self.routes({"goal": cards.REVIEW}), [{"fallback_providers": []}])


class ReviewerTest(_Routes):
    def test_a_review_runs_on_a_maker_that_wrote_nothing(self) -> None:
        self.assertEqual(self.model(cards.REVIEW), GPT)
        self.child("build", GPT, tools=("patch",))
        self.assertEqual(self.model(cards.REVIEW), GEMINI)

    def test_an_earlier_review_that_only_read_does_not_use_its_maker_up(self) -> None:
        self.child("review", GPT, goal=cards.REVIEW)
        self.assertEqual(self.model(cards.REVIEW), GPT)
        self.called("review", "patch")
        self.assertEqual(self.model(cards.REVIEW), GEMINI)

    def test_a_reviewer_falls_back_to_other_makers_only(self) -> None:
        (route,) = self.routes({"goal": cards.REVIEW})
        self.assertEqual(route["fallback_providers"], [{"provider": "other", "model": GEMINI}])

    def test_a_maker_no_review_chain_names_reads_where_it_is_the_only_other_one(self) -> None:
        self.home.execute("UPDATE session_model_usage SET model = ?", (GPT,))
        config = Path(self.home.hermes, "config.yaml")
        config.write_text(CONFIG.replace(OPUS, "deepseek-flash"), encoding="utf-8")
        routes = Path(self.home.omh, "routing", "model-providers.json")
        for models, reader in (({GPT: "other", "deepseek-flash": "house"}, "deepseek-flash"),
                               ({GPT: "other", "deepseek-flash": "house", GEMINI: "other"}, GEMINI), ({"deepseek-flash": "house"}, "deepseek-flash")):
            with self.subTest(models=list(models)):
                routes.write_text(json.dumps({"schema_version": "model_provider_routes/v1", "models": {
                    model: {"provider": provider, "model": model} for model, provider in models.items()}}), encoding="utf-8")
                (route,) = self.routes({"goal": cards.REVIEW})
                self.assertEqual(route["model"], reader)
                self.assertNotIn("no other maker", route["label"])

    def test_a_review_chain_the_person_wrote_is_not_left(self) -> None:
        self.home.execute("UPDATE session_model_usage SET model = ?", (GPT,))
        config = Path(self.home.hermes, "config.yaml")
        config.write_text(CONFIG.replace(OPUS, "deepseek-flash"), encoding="utf-8")
        routing = Path(self.home.omh, "routing")
        (routing / "model-providers.json").write_text(json.dumps({"schema_version": "model_provider_routes/v1", "models": {
            GPT: {"provider": "other", "model": GPT}, GEMINI: {"provider": "other", "model": GEMINI}, "deepseek-flash": {"provider": "house", "model": "deepseek-flash"}}}), encoding="utf-8")
        for chains, reader in (({"review-deep": GPT}, GPT), ({"review": GPT}, GPT), ({"review-wide": GPT}, GPT), ({"review-deep": GPT, "review-wide": "deepseek-flash"}, "deepseek-flash"),
                               ({"quick": GPT}, GEMINI)):
            with self.subTest(chains=chains):
                (routing / "model-chains.json").write_text(json.dumps({
                    "schema_version": MIXTURE_CHAIN_OVERRIDES_SCHEMA_VERSION, "categories": {name: [{"model": model}] for name, model in chains.items()}}), encoding="utf-8")
                (route,) = self.routes({"goal": cards.REVIEW})
                self.assertEqual((route["model"], route["fallback_providers"]), (reader, []))
                self.assertEqual("no other maker left" in route["label"], reader == GPT)

    def test_each_of_two_review_chains_the_person_wrote_reads_its_own_step(self) -> None:
        Path(self.home.omh, "routing", "model-chains.json").write_text(json.dumps({
            "schema_version": MIXTURE_CHAIN_OVERRIDES_SCHEMA_VERSION, "categories": {"review-deep": [{"model": LUNA}], "review-wide": [{"model": GEMINI}]}}), encoding="utf-8")
        self.define(*(dag_tests.node(name, category=f"review-{name}", role="review") for name in ("deep", "wide")))
        found = self.routes(*({"goal": f"Read it [dag:feat/{name}]"} for name in ("deep", "wide")))
        self.assertEqual([route["model"] for route in found], [LUNA, GEMINI])

    def test_an_excluded_provider_reads_nothing_however_its_name_is_written(self) -> None:
        self.assertEqual(self.model(cards.REVIEW), GPT)
        for name in ("other", "custom:other", "Custom:Other"):
            with self.subTest(name=name):
                Path(self.home.omh, "routing", "providers.json").write_text(json.dumps({
                    "schema_version": PROVIDER_ENTITLEMENTS_SCHEMA_VERSION, "excluded_providers": [name]}), encoding="utf-8")
                self.assertEqual(self.model(cards.REVIEW), OPUS)

    def runs_on(self, provider: str, url: str = "") -> None:
        self.home.execute("UPDATE session_model_usage SET billing_provider = ?, billing_base_url = ?", (provider, url))

    def exclude(self, *names: str) -> None:
        Path(self.home.omh, "routing", "providers.json").write_text(json.dumps({
            "schema_version": PROVIDER_ENTITLEMENTS_SCHEMA_VERSION, "excluded_providers": list(names)}), encoding="utf-8")

    def test_an_excluded_provider_is_not_picked_as_the_profiles_default_either(self) -> None:
        self.home.execute("UPDATE session_model_usage SET model = ?", (GPT,))
        self.serve(GPT)
        self.assertEqual(self.routes({"goal": cards.REVIEW})[0]["provider"], "house")
        for name in ("house", "custom:House"):
            with self.subTest(name=name):
                self.exclude(name)
                (route,) = self.routes({"goal": cards.REVIEW})
                self.assertEqual((route["provider"], route["model"], route["fallback_providers"]), ("other", GPT, []))
                self.assertIn("no other maker left", route["label"])

    def test_what_omh_has_no_model_for_takes_the_persons_fallbacks_and_never_the_callers(self) -> None:
        """Hermes gives a child on its caller's model the caller's whole chain where a route holds no usable list."""
        self.define(dag_tests.node("a", category="quick", scope=("a.py",)))
        self.exclude("other", "house")
        node, review, plain = {"goal": "Node a [dag:feat/a]"}, {"goal": cards.REVIEW}, {"goal": "Count the lines"}
        self.runs_on("openrouter")
        theirs = {"provider": "other", "model": GPT, "api_key": "k"}
        for own, expected in ((None, []), ([], []), ([theirs], [theirs]), (theirs, [theirs]), (["other"], []), ([{"provider": " ", "model": GPT}, theirs], [theirs])):
            for unread in (False, True):
                broken = mock.patch.object(delegation_provider, "bound_node", side_effect=OSError) if unread else contextlib.nullcontext()
                with self.subTest(own=own, unread=unread), broken:
                    self.assertEqual([route.get("fallback_providers") for route in self.routes(node, review, fallback_providers=own)], [expected] * 2)
                    self.assertEqual(self.routes(plain, fallback_providers=own), [{}], "Hermes' own rule holds")

    def test_with_only_an_excluded_provider_left_omh_says_so_and_starts_nothing(self) -> None:
        self.runs_on("house")
        self.exclude("house", "other")
        with self.assertRaisesRegex(delegation_provider.DelegationRouteError, "you excluded house, the caller's own provider"):
            self.routes({"goal": cards.REVIEW})
        self.runs_on("openrouter")  # this chat runs on one that is allowed
        self.assertEqual(self.routes({"goal": cards.REVIEW})[0]["label"], "omh:review-deep (caller's model: none of its own is left)")

    def test_what_omh_chooses_for_never_inherits_an_excluded_provider(self) -> None:
        self.serve()
        self.define(dag_tests.node("a", category="quick", scope=("a.py",)))
        chosen = {"goal": cards.REVIEW}, {"goal": "Node a [dag:feat/a]"}, {"goal": cards.REVIEW, "omh_role": "reviewer"}
        self.runs_on("house")
        self.exclude("house", "other")
        for task in chosen:
            with self.subTest(task=task), self.assertRaisesRegex(delegation_provider.DelegationRouteError, "you excluded house"):
                self.routes(task)
        self.home.execute("DROP TABLE session_model_usage")
        for task in chosen:
            with self.subTest(task=task, unreadable=True), self.assertRaisesRegex(delegation_provider.DelegationRouteError, "cannot read which provider"):
                self.routes(task)
        with mock.patch.object(delegation_provider, "bound_node", side_effect=OSError), \
                self.assertRaisesRegex(delegation_provider.DelegationRouteError, "cannot read which provider"):
            self.routes(chosen[1])

    def test_an_excluded_provider_is_excluded_under_every_name_hermes_runs_it_by(self) -> None:
        """Mutations: compare names; compare addresses without keys; let a name Hermes cannot place pass; let an entry's key replace a built-in's."""
        for config, environ, excluded, out, free in ACCOUNTS:
            with self.subTest(excluded=excluded, model=config.get("model"), own="providers" in config), patch_modules(_hermes(config, environ)):
                self.exclude(excluded)
                self.assertEqual(told_excluded(out + free, self.home.omh), set(out))
        with patch_modules({"hermes_cli": NS()}):
            self.exclude("gemini")
            self.assertTrue(is_excluded("house", self.home.omh), "a Hermes without these resolvers tells nothing")
            Path(self.home.omh, "routing", "providers.json").unlink()
            self.assertFalse(is_excluded("house", self.home.omh), "nobody excluded anything")
        house = {"providers": {"house": {"base_url": "http://127.0.0.1:1/v1"}}}
        config = Path(self.home.hermes, "config.yaml")
        config.write_text(f"model:\n  provider: google\n  default: {GEMINI}\nproviders:\n  google:\n    models:\n      - {GEMINI}\n", encoding="utf-8")
        Path(self.home.omh, "routing", "model-providers.json").unlink()
        with patch_modules(_hermes(house)):
            self.exclude("other")
            self.assertEqual(self.routes({"goal": cards.REVIEW})[0].get("provider"), "google", "what is left without the exclusion")
            self.exclude("gemini")
            self.runs_on("house")
            self.assertNotIn("provider", self.routes({"goal": cards.REVIEW})[0])
            self.runs_on("google")
            with self.assertRaisesRegex(delegation_provider.DelegationRouteError, "you excluded google"):
                self.routes({"goal": cards.REVIEW})

    def test_no_review_or_node_is_picked_on_an_excluded_account(self) -> None:
        """The two routes of the ninth reading: the same OpenAI account under its other name, and a bare `custom` at an excluded address."""
        self.define(dag_tests.node("a", category="unspecified-high", scope=("a.py",)))
        tasks = {"goal": cards.REVIEW}, {"goal": "Node a [dag:feat/a]"}
        house = {"house": {"base_url": "http://127.0.0.1:1/v1", "models": {OPUS: {}}}}
        paid = {**house, "paid": {"base_url": f"{_AT}:8002/v1"}, "custom": {"models": {GPT: {}}}}
        for config, named, excluded in (({"providers": {**house, "openai-api": {"models": {GPT: {}}}}}, "openai-api", "openai"),
                                        ({"model": {"provider": "custom", "base_url": f"{_AT}:8002/v1"}, "providers": paid}, "custom", "paid")):
            lines = [f"{section}:\n" + "".join(f"  {key}: {json.dumps(value)}\n" if section == "model" else f"  {key}:\n" + "".join(
                f"    {field}: {json.dumps(held)}\n" for field, held in value.items()) for key, value in config[section].items()) for section in config]
            Path(self.home.hermes, "config.yaml").write_text("".join(lines), encoding="utf-8")
            Path(self.home.omh, "routing", "model-providers.json").write_text(json.dumps({"schema_version": "model_provider_routes/v1", "models": {
                OPUS: {"provider": "house", "model": OPUS}, GPT: {"provider": named, "model": GPT}}}), encoding="utf-8")
            with self.subTest(excluded=excluded), patch_modules(_hermes(config, _KEYS)):
                self.exclude("nobody-here")
                self.assertEqual(self.routes(tasks[0])[0].get("provider"), named, "what is picked without the exclusion")
                self.exclude(excluded)
                for found in self.routes(*tasks):
                    self.assertNotIn(named, [found.get("provider"), *(item["provider"] for item in found.get("fallback_providers", ()))])

    def test_the_provider_list_and_a_campaign_leave_the_account_out_too(self) -> None:
        """Also where the person once recorded it under its other name. Mutation: keep what is recorded."""
        Path(self.home.omh, "routing", "model-providers.json").unlink()
        record = Path(self.home.omh, "routing", "providers.json")
        homes = {"omh_home": self.home.omh, "hermes_home": self.home.hermes}
        for excluded in ([], ["openai"]):
            record.write_text(json.dumps({"schema_version": PROVIDER_ENTITLEMENTS_SCHEMA_VERSION, "providers": {"openai-api": "openai"},
                                          "excluded_providers": excluded}), encoding="utf-8")
            with self.subTest(excluded=excluded), patch_modules(_hermes({}, _KEYS)):
                self.assertEqual("openai-api" in (effective_provider_entitlements(**homes)[0] or {}).get("providers", {}), not excluded)
                self.assertEqual("openai-api" in {route["provider"] for route in resolve_campaign_routes(**homes, owner_model=GPT).values()}, not excluded)

    def test_hermes_own_table_is_the_one_that_is_asked(self) -> None:
        try:
            import hermes_cli.auth  # noqa: F401
        except ImportError:
            self.skipTest("Hermes is not here")
        self.exclude("gemini", "anthropic")
        self.assertEqual([is_excluded(name, self.home.omh) for name in ("google", "claude", "chatgpt")], [True, True, False])

    def test_a_caller_hermes_only_calls_custom_is_known_by_its_whole_endpoint(self) -> None:
        """Hermes says which entries it has, whatever key names their address; the stand-in here answers as it does."""
        self.serve()
        config = Path(self.home.hermes, "config.yaml")
        config.write_text(config.read_text(encoding="utf-8").replace("providers:\n", (
            "providers:\n  lab:\n    base_url: https://one.example:8001/v1\n  paid:\n    api: https://one.example:8002/v1\n"), 1), encoding="utf-8")
        ports = {"lab": "8001/v1", "paid": "8002/v1", "a": "8004/v1", "b": "8004/v1"}
        hermes = _hermes({"providers": {key: {"base_url": f"{_AT}:{port}"} for key, port in ports.items()},
                          "custom_providers": [{"name": "Old One", "base_url": f"{_AT}:8003/v1"}]})
        unknown, untold, nobody = "cannot read which provider", "you excluded custom, .* or OMH cannot tell its account", dict.fromkeys(hermes)
        for host, provider, end, excluded, said in (
                (hermes, "custom", "8002/v1/", "paid", "you excluded custom,"), (hermes, "custom", "8001/v1", "paid", ""),
                (hermes, "custom", "8001/v2", "paid", untold), (hermes, "custom", "8003/v1", "old-one", untold),
                (hermes, "custom", "8004/v1", "custom:b", untold), (hermes, "", "", "paid", unknown),
                (hermes, "custom", "", "paid", untold), (nobody, "custom", "8001/v1", "paid", untold)):
            with self.subTest(end=end, excluded=excluded, asked=host is hermes), patch_modules(host):
                self.runs_on(provider, end and f"https://one.example:{end}")
                self.exclude(excluded, "other", "house")
                self.assertEqual(self.routes({"goal": "Count the lines"}), [{}], "plain work")
                if said:
                    with self.assertRaisesRegex(delegation_provider.DelegationRouteError, said):
                        self.routes({"goal": cards.REVIEW})
                else:
                    self.assertIn("caller's model", self.routes({"goal": cards.REVIEW})[0]["label"])

    def test_a_caller_with_a_name_is_known_by_where_it_was_served_too(self) -> None:
        """The review inherits that address, also where the config says another one by now. Mutation: ask for the name alone."""
        self.serve()
        with patch_modules(_hermes(_TWINS, _KEYS)):
            self.exclude("paid", "other", "house")
            for end, refused in (("8002/v1", True), ("8002", True), ("8005/v1", True), ("8006/v1", False)):
                self.runs_on("openai-api", f"{_AT}:{end}")
                with self.subTest(end=end), self.assertRaisesRegex(delegation_provider.DelegationRouteError, "you excluded openai-api") if refused else contextlib.nullcontext():
                    self.assertIn("caller's model", self.routes({"goal": cards.REVIEW})[0]["label"])

    def test_other_work_inherits_whatever_is_excluded_or_unreadable(self) -> None:
        self.serve()
        self.runs_on("house")
        self.exclude("house", "other")
        goal, tiers = "Count the lines", {"tiers": {"fast": {"reasoning_effort": "low"}}}
        for unreadable in (False, True):
            if unreadable:
                self.home.execute("DROP TABLE session_model_usage")
            for task, settings, expected in (
                    ({"goal": goal}, {}, {}), ({"goal": "Node x [dag:none/x]"}, {}, {}),
                    ({"goal": goal, "omh_role": "explore"}, {}, {"label": "omh:explore:fast"}),
                    ({"goal": goal, "omh_tier": "fast"}, tiers, {"reasoning_effort": "low", "label": "omh:fast"}),
                    ({"goal": cards.REVIEW, "omh_tier": "fast"}, tiers, {"reasoning_effort": "low", "label": "omh:fast"})):
                with self.subTest(task=task, unreadable=unreadable):
                    self.assertEqual(self.routes(task, settings=settings), [expected])

    def test_a_retry_takes_a_maker_that_wrote_in_no_run_of_the_card(self) -> None:
        self.worked("run-1", GPT, tools=("patch",))
        with mock.patch.dict(os.environ, {"HERMES_KANBAN_TASK": cards.CARD}):
            with self.board((run(1, "run-1"),)):
                self.assertEqual(self.model(cards.REVIEW), GEMINI)
            with self.board((run(1, "run-1", outcome="completed"),), reviews=(1,)):
                self.assertEqual(self.model(cards.REVIEW), GEMINI, "a run claimed as the review that wrote")
            with self.board((run(1, ""),)):
                self.assertEqual(self.model(cards.REVIEW), GPT, "a run that crashed left no session to look at")
            with mock.patch.object(card_review, "_card_runs", side_effect=OSError), self.board(()), self.assertLogs("omh.card_review", "WARNING"):
                self.assertEqual(self.model(cards.REVIEW), GPT)
        self.assertEqual(self.model(cards.REVIEW), GPT, "outside a card")

    def test_without_another_maker_the_route_and_the_card_both_say_so(self) -> None:
        self.serve()
        (route,) = self.routes({"goal": cards.REVIEW})
        self.assertEqual((route["model"], route["fallback_providers"]), (OPUS, []))
        self.assertIn("no other maker left", route["label"])
        self.child("review", route["model"], goal=cards.REVIEW)
        self.assertNotIndependent()

    def test_two_equal_goals_in_one_call_each_keep_their_own_route(self) -> None:
        settings = {"tiers": {"fast": {"provider": "other", "model": GEMINI}}}
        fast, reads, edits = {"omh_tier": "fast"}, ("read_file",), ("patch",)
        for chat, goal, named, recorded, verdict in (
                ("by-role", "Look at auth.py", ({"omh_role": "reviewer"}, fast), ["", ""],
                 ["no clean review", "not independent"]),
                ("by-word", "Review auth.py", ({}, fast), [GPT, ""], [f"reviewed by {GEMINI}", "independent"]),
                ("reversed", "Review auth.py", (fast, {}), ["", GPT], [f"reviewed by {GPT}", "independent"])):
            with self.subTest(chat):
                self.worked(chat, OPUS, tools=edits)
                self.routes(*({"goal": goal, **fields} for fields in named), settings=settings, session=chat, tools=(edits, reads))
                self.assertEqual(self.line(run(session=chat)).split(" · ")[1:], verdict)
                self.assertEqual(self.recorded(chat), recorded)

    def test_a_child_that_is_not_plainly_one_of_the_calls_tasks_gets_no_route(self) -> None:
        def spawn(args: dict) -> None:
            self.assertEqual(self.plugin.provider.route_task({**args, "index": 0}, {"backend": "omh"})["model"], GPT)
            self.worked("odd", GPT, parent=PARENT)
            start(self.home, "odd", "child-1", args["goal"], now=time.time())
            start(self.home, "inner", "sa-0-00000001", args["goal"], parent="odd", now=time.time())  # another caller's

        self.plugin.middleware["tool_execution"](tool_name="delegate_task", args={"goal": cards.REVIEW}, session_id=PARENT,
                                                 next_call=spawn)
        self.assertEqual(self.recorded(), ["", ""])

    def test_a_dag_part_is_a_review_by_its_recorded_role_not_by_its_first_word(self) -> None:
        self.define(dag_tests.node("fix", category="unspecified-high", role="build", scope=("a.py",), label="Review comments fix"),
                    dag_tests.node("look", category="review-deep", role="review", label="Second pair of eyes"))
        self.routes({"goal": "Review comments fix [dag:feat/fix]"}, tools=(("terminal",),))
        self.assertEqual(self.line(), f"Written by {OPUS}, {GPT} · no clean review · not independent")
        self.child("c-look", GEMINI, goal="Second pair of eyes [dag:feat/look]")
        self.assertEqual(self.line(), f"Written by {OPUS}, {GPT} · reviewed by {GEMINI} · independent")

    def test_a_dag_reviewers_own_report_is_no_writing_and_any_other_file_is(self) -> None:
        given = self.define(dag_tests.node("check", category="review-deep", role="review"),
                            dag_tests.node("b", scope=("b.py",)))
        paths = {Path(path).stem: path for call in given["calls"] for task in call["tasks"]
                 for path in re.findall(r"write your report to (.+?\.md)", task["context"])}
        own, other = paths["check"], paths["b"]
        self.child("c-check", GPT, goal="Review the parser [dag:feat/check]", tools=("terminal",))
        self.child("review", GPT, goal=cards.REVIEW, tools=("terminal",))
        self.assertIndependent()
        self.wrote("c-check", own)
        self.assertIndependent()
        for child, path in (("c-check", other), ("c-check", f"{own}/../b.md"), ("c-check", Path(own).name), ("review", own)):
            with self.subTest(child=child, path=path):
                self.wrote(child, path)
                self.assertNotIndependent()
                self.home.execute("DELETE FROM messages WHERE session_id = ? AND tool_calls LIKE '%write_file%'", (child,))
                self.assertIndependent()
        self.home.execute("DELETE FROM messages WHERE session_id = 'c-check'")
        self.wrote("c-check", own)
        self.assertNotIndependent()  # a report on a change it never looked at

    def test_a_mark_no_run_knows_asks_for_no_review(self) -> None:
        self.child("c-ghost", GPT, goal="Review the parser [dag:feat/ghost]", tools=("terminal",))
        self.assertNotIndependent()

    def wrote(self, session: str, path: str) -> None:
        self.arguments(session, "write_file", {"path": path, "content": "x"})

    def arguments(self, session: str, tool: str, given: dict) -> None:
        self.called(session, tool, **given)

    def test_a_tool_loaded_on_demand_counts_as_the_tool_it_ran(self) -> None:
        self.child("review", GPT, goal=cards.REVIEW)
        self.arguments("review", "tool_call", {"calls": [{"name": "search_files", "arguments": {}}]})
        self.assertIndependent()
        self.arguments("review", "tool_call", {"calls": [{"name": "read_file", "arguments": {}}, {"name": "patch", "arguments": {}}]})
        self.assertNotIndependent()

    def test_a_call_nested_too_deep_to_read_counts_as_writing(self) -> None:
        self.child("review", GPT, goal=cards.REVIEW)
        self.home.execute("INSERT INTO messages (session_id, role, tool_calls) VALUES ('review', 'assistant', ?)", (json.dumps(
            [{"id": "c1", "type": "function", "function": {"name": "tool_call", "arguments": "[" * 100_000}}]),))
        self.assertNotIndependent()

    def test_the_card_says_it_without_a_second_switch(self) -> None:
        self.child("review", GPT, goal=cards.REVIEW)
        with mock.patch.object(Path, "write_text"):  # `finish` would write its own config over this one
            ((_card, _author, line),) = self.finish(None, run())
        self.assertEqual(line, f"Written by {OPUS} · reviewed by {GPT} · independent")
        off = f"{CONFIG}plugins:\n  entries:\n    omh:\n      settings:\n        card_review: off\n"
        Path(self.home.hermes, "config.yaml").write_text(off, encoding="utf-8")
        with mock.patch.object(Path, "write_text"):
            self.assertEqual(self.finish(None, run()), [], "and off leaves it out")


class TogetherTest(_Routes):
    NODES = (dag_tests.node("a", category="unspecified-high", scope=("a.py",)), dag_tests.node("b", scope=("b.py",)),
             dag_tests.node("check", category="review-deep", role="review", depends_on=("a", "b")))

    def calls(self, **environ: str) -> dict:
        with mock.patch.dict(os.environ, environ):
            return self.define(*self.NODES)

    def test_in_a_card_all_ready_parts_go_into_one_call_and_the_dependent_one_waits(self) -> None:
        result = self.calls(HERMES_KANBAN_TASK=cards.CARD)
        self.assertEqual([call["nodes"] for call in result["calls"]], [["a", "b"]])
        self.assertEqual(result["calls"][0]["route"], {"backend": "omh", "status": "picked_in_code"})
        self.assertFalse([item for item in result["lint"] if item.startswith("joined_batch_split")])
        for name in "ab":
            start(self.home, f"child-{name}", f"sa-{name}", f"Node {name} [dag:feat/{name}]", now=time.time())
            dag_tests.handoff(self.home, "feat", name)
        self.assertEqual(dag_tests.call(action="settle", run="feat", node="a", outcome="accepted")["calls"], [])
        after = dag_tests.call(action="settle", run="feat", node="b", outcome="accepted")
        self.assertEqual([call["nodes"] for call in after["calls"]], [["check"]])

    def test_a_part_with_an_identity_is_refused_not_run_without_it(self) -> None:
        with mock.patch.dict(os.environ, HERMES_KANBAN_TASK=cards.CARD):
            result = dag_tests.call(action="define", run="feat", goal="works",
                                    nodes=[{**self.NODES[0], "identity": "builtin:builder"}, self.NODES[1]])
        self.assertEqual((result["status"], result["reason"]), ("refused", "identity_route_unavailable"))

    def test_outside_a_card_and_without_the_backend_nothing_changes(self) -> None:
        self.assertEqual([call["nodes"] for call in self.calls()["calls"]], [["a"], ["b"]])

    def test_a_card_without_the_backend_keeps_one_call_per_category(self) -> None:
        Path(self.home.hermes, "config.yaml").write_text(CONFIG.replace("backend: omh", "backend: default"), encoding="utf-8")
        result = self.calls(HERMES_KANBAN_TASK=cards.CARD)
        self.assertEqual([call["nodes"] for call in result["calls"]], [["a"], ["b"]])
        self.assertEqual(result["calls"][0]["route"]["tool"], "omh_delegate_route")
        route(self.home, "quick", LUNA, "low", written_at=time.time())
        dag_tests.child_started(self.home, "feat", "b")
        dag_tests.call(action="settle", run="feat", node="b", outcome="failed", provider_error=True)
        self.assertEqual(self.recorded(), [LUNA])
        attempts = {node["id"]: node["attempts"] for node in dag_run.read_run(dag_run.record_path(self.home.omh, PARENT, "feat"))["nodes"]}
        self.assertEqual((attempts["b"][0]["outcome"], "model" in attempts["b"][0]), ("retry", False))


if __name__ == "__main__":
    unittest.main()
