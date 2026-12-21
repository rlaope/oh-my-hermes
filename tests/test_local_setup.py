"""Unit tests for `omh local-setup` (local runtime discovery + one-step preset).

Every HTTP call goes through an injected fake; no test opens a socket. Every
filesystem write goes to explicit temporary OMH/Hermes homes.
"""

from __future__ import annotations

import argparse
import io
import json
import socket
import sys
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

# `python -m unittest tests.test_local_setup` (dotted, from the repo root) does
# not put tests/ on sys.path the way pytest's `pythonpath` setting does.
_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

from _local_package import load_local_package  # noqa: E402

load_local_package()
from _cli_harness import run_cli  # noqa: E402
from omh.commands import local_setup  # noqa: E402
from omh.commands.local_setup import (  # noqa: E402
    DEFAULT_LOCAL_ENDPOINTS,
    _add_local_setup_commands,
    apply_local_setup_plan,
    build_local_setup_plan,
    discover_local_models,
    probe_local_runtimes,
)
from omh.plugin_bundle.omh.hermes_delegation import (  # noqa: E402
    HERMES_MIXTURE_CATEGORY_CHAINS,
    parse_mixture_chain_overrides,
)

OLLAMA_TAGS = DEFAULT_LOCAL_ENDPOINTS["ollama"]
OLLAMA_SHOW = "http://127.0.0.1:11434/api/show"
LLAMACPP = DEFAULT_LOCAL_ENDPOINTS["llamacpp"]
LMSTUDIO = DEFAULT_LOCAL_ENDPOINTS["lmstudio"]
VLLM = DEFAULT_LOCAL_ENDPOINTS["vllm_mlx"]


class FakeHttp:
    """Maps URL (and Ollama /api/show model name) to a JSON body or an exception."""

    def __init__(self, routes: dict[str, object], shows: dict[str, object] | None = None) -> None:
        self.routes = routes
        self.shows = shows or {}
        self.calls: list[tuple[str, float, object]] = []

    def __call__(self, url: str, timeout_s: float, payload: dict | None = None):
        self.calls.append((url, timeout_s, payload))
        if url == OLLAMA_SHOW:
            body = self.shows.get((payload or {}).get("model"), TimeoutError("timed out"))
        else:
            body = self.routes.get(url, ConnectionRefusedError("[Errno 61] Connection refused"))
        if isinstance(body, BaseException):
            raise body
        return body


def _ollama(*names_and_sizes: tuple[str, str]) -> dict:
    return {"models": [{"name": n, "details": {"parameter_size": s}} for n, s in names_and_sizes]}


def _openai(*ids: str, **extra) -> dict:
    return {"object": "list", "data": [{"id": i, "object": "model", **extra} for i in ids]}


def _no_sockets():
    return mock.patch.object(socket.socket, "connect", side_effect=AssertionError("real socket used"))


def _parse(argv: list[str], omh_home: Path, hermes_home: Path) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="omh")
    _add_local_setup_commands(parser.add_subparsers(dest="command"))
    args = parser.parse_args(argv)
    args.omh_home, args.hermes_home, args.scope = str(omh_home), str(hermes_home), None
    return args


def _run(argv: list[str], fake: FakeHttp, omh_home: Path, hermes_home: Path) -> tuple[int, str, str]:
    with _no_sockets(), mock.patch.object(local_setup, "_default_http_get", fake):
        return run_cli(["--omh-home", str(omh_home), "--hermes-home", str(hermes_home), *argv], output_json=False)


def _tree(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


class DiscoveryTests(unittest.TestCase):
    def test_all_four_engines_are_parsed(self) -> None:
        fake = FakeHttp(
            {
                OLLAMA_TAGS: _ollama(("qwen4:35b-a3b", "35.1B")),
                LLAMACPP: _openai("gemma-4-31b-it-Q4_K_M.gguf"),
                LMSTUDIO: _openai("llama-3.2-3b-instruct"),
                VLLM: _openai("openai/gpt-oss-20b", max_model_len=65536),
            },
            shows={"qwen4:35b-a3b": {"parameters": "temperature 0.6\nnum_ctx 65536\n"}},
        )
        with _no_sockets():
            models, engines = probe_local_runtimes(http_get=fake)
        by_engine = {m["engine"]: m for m in models}
        self.assertEqual(set(by_engine), {"ollama", "llamacpp", "lmstudio", "vllm_mlx"})
        self.assertTrue(all(e["status"] == "ok" for e in engines))

        qwen = by_engine["ollama"]
        self.assertEqual(qwen["model"], "qwen4:35b-a3b")
        self.assertEqual(qwen["params_b"], 35.1)
        self.assertTrue(qwen["moe"])
        self.assertEqual(qwen["num_ctx"], 65536)
        self.assertEqual(qwen["family"], "qwen")
        self.assertEqual(qwen["recommended_ctx"], 32768)
        self.assertEqual(qwen["base_url"], "http://127.0.0.1:11434/v1")
        self.assertIn("ollama", qwen["launch_recipes"])
        self.assertIn("num_ctx", qwen["launch_recipe"])
        self.assertTrue(qwen["lean_tool_surface"])

        self.assertEqual(by_engine["llamacpp"]["params_b"], 31.0)
        self.assertEqual(by_engine["llamacpp"]["base_url"], "http://127.0.0.1:8080/v1")
        self.assertEqual(by_engine["lmstudio"]["params_b"], 3.0)
        self.assertIsNone(by_engine["lmstudio"]["num_ctx"])
        self.assertEqual(by_engine["vllm_mlx"]["num_ctx"], 65536)
        self.assertEqual(by_engine["vllm_mlx"]["family"], "gpt-oss")
        self.assertTrue(all(timeout == 0.8 for _, timeout, _ in fake.calls))

    def test_partial_failures_and_timeouts_never_raise(self) -> None:
        fake = FakeHttp(
            {
                OLLAMA_TAGS: _ollama(("qwen4:35b-a3b", "35B")),  # /api/show times out (default)
                LLAMACPP: TimeoutError("timed out"),
                LMSTUDIO: ValueError("Expecting value: line 1"),
                VLLM: ["not", "a", "dict"],
            }
        )
        with _no_sockets():
            models, engines = probe_local_runtimes(http_get=fake, timeout_s=0.1)
        self.assertEqual([m["model"] for m in models], ["qwen4:35b-a3b"])
        self.assertIsNone(models[0]["num_ctx"])
        status = {e["engine"]: e["status"] for e in engines}
        self.assertEqual(
            status, {"ollama": "ok", "llamacpp": "unreachable", "lmstudio": "unreachable", "vllm_mlx": "invalid_response"}
        )
        self.assertIn("TimeoutError", next(e for e in engines if e["engine"] == "llamacpp")["error"])

    def test_nothing_running_returns_empty_list(self) -> None:
        with _no_sockets():
            self.assertEqual(discover_local_models(http_get=FakeHttp({})), [])

    def test_custom_endpoints_and_malformed_items_are_skipped(self) -> None:
        fake = FakeHttp({"http://box:9000/v1/models": {"data": [{"id": ""}, "junk", {"id": "phi-4-14b"}]}})
        with _no_sockets():
            models = discover_local_models(endpoints={"vllm_mlx": "http://box:9000/v1/models"}, http_get=fake)
        self.assertEqual([m["model"] for m in models], ["phi-4-14b"])
        self.assertEqual(models[0]["base_url"], "http://box:9000/v1")


def _record(model: str, params_b: float | None, *, engine: str = "ollama", num_ctx: int | None = 65536) -> dict:
    fake = FakeHttp(
        {OLLAMA_TAGS: _ollama((model, f"{params_b}B" if params_b else ""))},
        shows={model: {"parameters": f"num_ctx {num_ctx}"}} if num_ctx else {},
    )
    if engine != "ollama":
        fake = FakeHttp({DEFAULT_LOCAL_ENDPOINTS[engine]: _openai(model)})
    with _no_sockets():
        return probe_local_runtimes(endpoints={engine: DEFAULT_LOCAL_ENDPOINTS[engine]}, http_get=fake)[0][0]


class PlanTests(unittest.TestCase):
    def test_tier1_moe_model_gets_local_only(self) -> None:
        plan = build_local_setup_plan([_record("qwen4:35b-a3b", 35.1)])
        self.assertEqual(plan["status"], "ready")
        self.assertEqual(plan["preset"], "local-only")
        self.assertEqual(plan["warnings"], [])
        self.assertEqual(
            plan["hermes_config_delta"],
            {"model.provider": "custom", "model.default": "qwen4:35b-a3b", "model.base_url": "http://127.0.0.1:11434/v1"},
        )
        self.assertEqual(plan["omh_plugin_settings"], {"local_middleware": "on", "local_toolset": "lean"})
        categories = plan["model_chains"]["categories"]
        self.assertEqual(set(categories), set(HERMES_MIXTURE_CATEGORY_CHAINS))
        self.assertTrue(all(chain[0]["model"] == "qwen4:35b-a3b" for chain in categories.values()))
        self.assertEqual(plan["apply_command"], "omh local-setup --apply --preset local-only --model qwen4:35b-a3b")

    def test_small_model_gets_hybrid_saver(self) -> None:
        plan = build_local_setup_plan([_record("llama3.2:3b", 3.2)])
        self.assertEqual(plan["preset"], "hybrid-saver")
        self.assertEqual(plan["omh_plugin_settings"], {"local_middleware": "auto"})
        quick = plan["model_chains"]["categories"]["quick"]
        self.assertEqual(quick[0]["model"], "llama3.2:3b")

    def test_largest_estimated_size_is_chosen_by_default(self) -> None:
        plan = build_local_setup_plan([_record("llama3.2:3b", 3.2), _record("gemma4:31b", 31.0)])
        self.assertEqual(plan["model"]["model"], "gemma4:31b")
        self.assertEqual(plan["preset"], "local-only")
        self.assertEqual(plan["discovered_count"], 2)

    def test_size_threshold_is_a_preset_hint_even_for_explicit_models(self) -> None:
        for size, expected in ((19.9, "hybrid-saver"), (20, "local-only")):
            with self.subTest(size=size):
                model = _record("custom-quant", size)
                plan = build_local_setup_plan([model], selected_model="custom-quant")
                self.assertEqual(plan["preset"], expected)
                self.assertEqual(plan["selection"]["model_basis"], "explicit")
                self.assertEqual(plan["selection"]["preset_basis"], "estimated_params")
                self.assertEqual(plan["selection"]["threshold_params_b"], 20)
                self.assertEqual(plan["verification"]["active_model"], "not_observed")

    def test_explicit_model_and_preset_override_auto(self) -> None:
        discovered = [_record("llama3.2:3b", 3.2), _record("gemma4:31b", 31.0)]
        plan = build_local_setup_plan(discovered, selected_model="LLAMA3.2:3b", preset="local-only")
        self.assertEqual(plan["model"]["model"], "llama3.2:3b")
        self.assertEqual(plan["preset"], "local-only")
        self.assertTrue(any("local-only may struggle" in w for w in plan["warnings"]))

    def test_unknown_explicit_model_is_reported(self) -> None:
        plan = build_local_setup_plan([_record("llama3.2:3b", 3.2)], selected_model="nope:1b")
        self.assertEqual(plan["status"], "model_not_found")
        self.assertEqual(plan["available_models"], ["ollama:llama3.2:3b"])

    def test_zero_models_gives_next_steps(self) -> None:
        plan = build_local_setup_plan([])
        self.assertEqual(plan["status"], "no_local_models")
        self.assertEqual(plan["discovered_count"], 0)
        self.assertTrue(plan["next_steps"])
        self.assertNotIn("model_chains", plan)

    def test_num_ctx_below_recommended_warns(self) -> None:
        plan = build_local_setup_plan([_record("qwen4:35b-a3b", 35.0, num_ctx=8192)])
        self.assertEqual(len(plan["warnings"]), 1)
        self.assertIn("num_ctx=8192", plan["warnings"][0])
        self.assertIn("32768", plan["warnings"][0])

    def test_unset_ollama_num_ctx_warns(self) -> None:
        plan = build_local_setup_plan([_record("qwen4:35b-a3b", 35.0, num_ctx=None)])
        self.assertTrue(any("no num_ctx" in w for w in plan["warnings"]))

    def test_unknown_preset_raises(self) -> None:
        with self.assertRaises(ValueError):
            build_local_setup_plan([], preset="cloud-only")


class ApplyTests(unittest.TestCase):
    def test_apply_writes_valid_chains_and_preserves_config_keys(self) -> None:
        with TemporaryDirectory() as tmp:
            omh_home, hermes_home = Path(tmp) / "omh", Path(tmp) / "hermes"
            omh_home.mkdir()
            hermes_home.mkdir()
            config = hermes_home / "config.yaml"
            config.write_text("model:\n  default: claude-opus-5-5\n  provider: anthropic\nmemory:\n  limit: 5\n", encoding="utf-8")
            plan = build_local_setup_plan([_record("qwen4:35b-a3b", 35.0)])
            result = apply_local_setup_plan(plan, omh_home=omh_home, hermes_home=hermes_home)

            chains = json.loads(Path(result["model_chains_path"]).read_text(encoding="utf-8"))
            _, status = parse_mixture_chain_overrides(chains)
            self.assertFalse(status.startswith("invalid"), status)
            text = config.read_text(encoding="utf-8")
            self.assertIn("default: claude-opus-5-5", text)  # Hermes model.* is never written
            self.assertIn("limit: 5", text)
            self.assertIn("local_middleware: 'on'", text)
            self.assertIn("local_toolset: 'lean'", text)
            self.assertEqual(result["hermes_config"]["status"], "written")

    def test_apply_skips_missing_hermes_config(self) -> None:
        with TemporaryDirectory() as tmp:
            omh_home, hermes_home = Path(tmp) / "omh", Path(tmp) / "hermes"
            plan = build_local_setup_plan([_record("qwen4:35b-a3b", 35.0)])
            result = apply_local_setup_plan(plan, omh_home=omh_home, hermes_home=hermes_home)
            self.assertEqual(result["hermes_config"]["status"], "missing")
            self.assertFalse(hermes_home.exists())

    def test_apply_refuses_a_plan_that_is_not_ready(self) -> None:
        with TemporaryDirectory() as tmp, self.assertRaises(ValueError):
            apply_local_setup_plan(build_local_setup_plan([]), omh_home=Path(tmp))


class CommandTests(unittest.TestCase):
    ROUTES = {OLLAMA_TAGS: _ollama(("qwen4:35b-a3b", "35.1B"), ("llama3.2:3b", "3.2B"))}
    SHOWS = {"qwen4:35b-a3b": {"parameters": "num_ctx 65536"}}

    def _homes(self, tmp: str) -> tuple[Path, Path]:
        omh_home, hermes_home = Path(tmp) / "omh", Path(tmp) / "hermes"
        omh_home.mkdir()
        hermes_home.mkdir()
        (hermes_home / "config.yaml").write_text("display:\n  skin: kami\n", encoding="utf-8")
        return omh_home, hermes_home

    def test_only_explicit_profile_option_requests_a_tailnet_model_list(self) -> None:
        from omh.commands import local_runtime_probe as bridge

        with TemporaryDirectory() as tmp:
            omh, hermes = self._homes(tmp)
            config = hermes / "config.yaml"
            config.write_text(self._tailnet_config("https://gpu.tail1234.ts.net/v1/"), encoding="utf-8")
            before = _tree(Path(tmp))
            local = FakeHttp({})
            with mock.patch.object(bridge, "build_opener") as create:
                response = create.return_value.open.return_value.__enter__.return_value
                response.read.return_value = json.dumps(_openai("qwen3:8b", "unrelated-model")).encode()
                response.status = 200
                code, _, _ = _run(["local-setup", "--json"], local, omh, hermes)
                self.assertEqual(code, 0)
                create.assert_not_called()
                local.calls.clear()
                args = ["local-setup", "--check-tailnet-option", "gpu", "--json"]
                code, out, err = _run(args, local, omh, hermes)
                self.assertEqual(code, 0, err)
                self.assertEqual(json.loads(out)["status"], "model_listed")
                self.assertNotIn("unrelated-model", out + err)
                self.assertNotIn("tail1234", out + err)
                request = create.return_value.open.call_args.args[0]
                self.assertEqual(request.full_url, "https://gpu.tail1234.ts.net/v1/models")
                self.assertEqual((request.get_method(), request.data), ("GET", None))
                self.assertFalse(request.has_header("Authorization"))
                self.assertLessEqual(create.return_value.open.call_args.kwargs["timeout"], 2.0)
                response.read.assert_called_once_with(bridge.MAX_RESPONSE_BYTES + 1)
                create.return_value.open.assert_called_once()
                self.assertEqual(local.calls, [])
            self.assertEqual(_tree(Path(tmp)), before)

    @staticmethod
    def _tailnet_config(url: str) -> str:
        return ("delegation:\n  backend: model_map\n  backends:\n    model_map:\n      options:\n"
                "        - name: gpu\n          model: qwen3:8b\n          base_url: '" + url + "'\n")

    def test_tailnet_check_refuses_undeclared_or_out_of_scope_targets_before_io(self) -> None:
        from omh.commands import local_runtime_probe as bridge

        with TemporaryDirectory() as tmp, mock.patch.object(bridge, "build_opener") as create:
            omh, hermes = self._homes(tmp)
            config = hermes / "config.yaml"
            for url in ("https://example.com/v1", "http://localhost:8000/v1", "http://192.168.0.4:8000",
                        "http://name:private-value@gpu.tail.ts.net", "http://gpu.ts.net.invalid",
                        "http://100.64.0.1/v1?private-value", "http://100.64.0.1/v1#x", "http://100.64.0.1:99999",
                        "http://100.64.0.1/private-value", "file:///v1", "http://[bad/v1", "http://100.64.0.1:0"):
                with self.subTest(url=url):
                    config.write_text(self._tailnet_config(url), encoding="utf-8")
                    code, out, err = _run(["local-setup", "--check-tailnet-option", "gpu", "--json"],
                                          FakeHttp({}), omh, hermes)
                    self.assertEqual(code, 2)
                    self.assertEqual(json.loads(out)["status"], "invalid_option")
                    self.assertNotIn("private-value", out + err)
            config.write_text(self._tailnet_config("https://gpu.tail.ts.net/v1"), encoding="utf-8")
            for name in ("absent", "https://gpu.tail.ts.net/v1", ""):
                code, _, _ = _run(["local-setup", "--check-tailnet-option", name], FakeHttp({}), omh, hermes)
                self.assertEqual(code, 2)
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                _parse(["local-setup", "--check-tailnet-option", "gpu", "--apply"], omh, hermes)
            create.assert_not_called()

    def test_tailnet_check_is_bounded_and_never_reports_a_missing_model_as_ready(self) -> None:
        from omh.commands import local_runtime_probe as bridge

        with TemporaryDirectory() as tmp, mock.patch.object(bridge, "build_opener") as create:
            omh, hermes = self._homes(tmp)
            for url in ("http://100.83.1.2:8000/v1", "http://[fd7a:115c:a1e0::1]:8000/v1"):
                (hermes / "config.yaml").write_text(self._tailnet_config(url), encoding="utf-8")
                args = ["local-setup", "--check-tailnet-option", "gpu", "--json"]
                response = create.return_value.open.return_value.__enter__.return_value
                for status, body, expected in (
                    (200, b'{"data":[{"id":"other"}]}', "model_not_listed"),
                    (200, b"[]", "invalid_response"),
                    (302, b'{"data":[{"id":"qwen3:8b"}]}', "unreachable"),
                    (200, b" " * (bridge.MAX_RESPONSE_BYTES + 1), "unreachable"),
                    (200, TimeoutError("private-value"), "unreachable"),
                ):
                    response.status = status
                    response.read.side_effect = [body]
                    code, out, err = _run(args, FakeHttp({}), omh, hermes)
                    self.assertEqual(code, 1)
                    self.assertEqual(json.loads(out)["status"], expected)
                    self.assertIn("HTTP", json.loads(out)["warning"])
                    self.assertNotIn("private-value", out + err)

    def test_default_and_dry_run_json_write_nothing(self) -> None:
        with TemporaryDirectory() as tmp:
            omh_home, hermes_home = self._homes(tmp)
            before = _tree(Path(tmp))
            for argv in (["local-setup", "--json"], ["local-setup", "--dry-run", "--json"]):
                code, out, _ = _run(argv, FakeHttp(self.ROUTES, self.SHOWS), omh_home, hermes_home)
                self.assertEqual(code, 0)
                payload = json.loads(out)
                self.assertEqual(payload["mode"], "dry_run")
                self.assertIsNone(payload["applied"])
                self.assertEqual(payload["plan"]["preset"], "local-only")
                self.assertEqual(payload["plan"]["selection"]["model_basis"], "largest_estimated_params")
                self.assertEqual(payload["plan"]["selection"]["preset_basis"], "estimated_params")
                self.assertEqual(payload["plan"]["model"]["num_ctx"], 65536)
                self.assertEqual(payload["plan"]["verification"], {
                    "active_model": "not_observed", "effective_context": "not_observed",
                    "tool_use": "not_observed", "post_edit_tests": "not_observed",
                })
                self.assertEqual(len(payload["engines"]), 4)
            self.assertEqual(_tree(Path(tmp)), before)

    def test_apply_json_writes_config_and_keeps_unrelated_keys(self) -> None:
        with TemporaryDirectory() as tmp:
            omh_home, hermes_home = self._homes(tmp)
            argv = ["local-setup", "--apply", "--json", "--preset", "hybrid-saver", "--model", "llama3.2:3b"]
            code, out, err = _run(argv, FakeHttp(self.ROUTES, self.SHOWS), omh_home, hermes_home)
            self.assertEqual(code, 0, err)
            payload = json.loads(out)
            self.assertEqual(payload["mode"], "apply")
            self.assertEqual(payload["plan"]["preset"], "hybrid-saver")
            self.assertEqual(payload["plan"]["selection"]["model_basis"], "explicit")
            self.assertEqual(payload["plan"]["selection"]["preset_basis"], "explicit")
            self.assertEqual(payload["plan"]["verification"]["active_model"], "not_observed")
            chains = json.loads((omh_home / "routing" / "model-chains.json").read_text(encoding="utf-8"))
            self.assertFalse(parse_mixture_chain_overrides(chains)[1].startswith("invalid"))
            self.assertEqual(chains["categories"]["quick"][0]["model"], "llama3.2:3b")
            config = (hermes_home / "config.yaml").read_text(encoding="utf-8")
            self.assertIn("skin: kami", config)
            self.assertIn("local_middleware: 'auto'", config)
            self.assertNotIn("model:", config)

    def test_human_dry_run_prints_apply_command(self) -> None:
        with TemporaryDirectory() as tmp:
            omh_home, hermes_home = self._homes(tmp)
            code, out, _ = _run(["local-setup"], FakeHttp(self.ROUTES, self.SHOWS), omh_home, hermes_home)
            self.assertEqual(code, 0)
            self.assertIn("omh local-setup --apply --preset local-only --model qwen4:35b-a3b", out)
            self.assertIn("hermes config set model.base_url http://127.0.0.1:11434/v1", out)
            self.assertIn("Dry run; nothing written.", out)
            self.assertIn("largest estimated parameter count", out)
            self.assertIn("20B", out)
            self.assertIn("65536", out)
            self.assertIn("effective context", out)
            self.assertIn("unverified", out)

    def test_duplicate_models_show_all_engines_and_preserve_the_plan_on_apply(self) -> None:
        with TemporaryDirectory() as tmp:
            omh_home, hermes_home = self._homes(tmp)
            fake = FakeHttp({OLLAMA_TAGS: _ollama(("same-20b", "19B")), LLAMACPP: _openai("SAME-20B")})
            before = _tree(Path(tmp))
            code, out, err = _run(["local-setup", "--json"], fake, omh_home, hermes_home)
            self.assertEqual(code, 0, err)
            plan = json.loads(out)["plan"]
            self.assertEqual(plan["selection"]["matching_engines"], ["ollama", "llamacpp"])
            self.assertEqual(plan["model"]["engine"], "llamacpp")
            self.assertIn("Ollama", plan["warnings"][0])
            self.assertIn("llama.cpp", plan["warnings"][0])
            code, out, err = _run(["local-setup", "--model", "same-20b", "--preset", "local-only"],
                                  fake, omh_home, hermes_home)
            self.assertEqual(code, 0, err)
            self.assertIn("selected by --model", out)
            self.assertIn("selected by --preset", out)
            self.assertIn("Selected Ollama", out)
            self.assertEqual(_tree(Path(tmp)), before)
            code, out, err = _run([*plan["apply_command"].split()[1:], "--json"], fake, omh_home, hermes_home)
            self.assertEqual(code, 0, err)
            self.assertEqual(json.loads(out)["plan"]["hermes_config_delta"], plan["hermes_config_delta"])

    def test_missing_size_and_context_are_unknown_even_after_apply(self) -> None:
        with TemporaryDirectory() as tmp:
            omh_home, hermes_home = self._homes(tmp)
            fake = FakeHttp({LMSTUDIO: _openai("custom-quant", "other")})
            code, out, err = _run(["local-setup", "--json"], fake, omh_home, hermes_home)
            self.assertEqual(code, 0, err)
            plan = json.loads(out)["plan"]
            self.assertEqual(plan["selection"]["model_basis"], "discovery_order")
            self.assertEqual(plan["selection"]["preset_basis"], "unknown_size_fallback")
            self.assertEqual(plan["model"]["model"], "custom-quant")
            self.assertEqual(plan["preset"], "hybrid-saver")
            code, out, err = _run(["local-setup", "--apply"], fake, omh_home, hermes_home)
            self.assertEqual(code, 0, err)
            self.assertIn("size unknown", out)
            self.assertIn("cloud", out)
            self.assertIn("unverified", out)
            self.assertIn("Hermes model settings stay unchanged", out)

    def test_unknown_model_exits_2_and_apply_without_models_exits_1(self) -> None:
        with TemporaryDirectory() as tmp:
            omh_home, hermes_home = self._homes(tmp)
            before = _tree(Path(tmp))
            code, _, err = _run(["local-setup", "--model", "nope:1b"], FakeHttp(self.ROUTES), omh_home, hermes_home)
            self.assertEqual(code, 2)
            self.assertIn("nope:1b", err)
            code, out, _ = _run(["local-setup", "--apply", "--json"], FakeHttp({}), omh_home, hermes_home)
            self.assertEqual(code, 1)
            self.assertEqual(json.loads(out)["plan"]["status"], "no_local_models")
            self.assertEqual(_tree(Path(tmp)), before)

    def test_dry_run_and_apply_are_mutually_exclusive(self) -> None:
        with TemporaryDirectory() as tmp, redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            _parse(["local-setup", "--dry-run", "--apply"], Path(tmp), Path(tmp))



class LoopbackProbeTests(unittest.TestCase):
    def test_probe_refuses_non_loopback_hosts_and_schemes_before_connecting(self) -> None:
        from omh.commands.local_runtime_probe import probe_loopback_json

        for url in ("https://example.com", "http://10.0.0.1:11434/api/tags", "file:///etc/passwd",
                    "http://example.com/v1/models", "https://127.0.0.1:8080/v1/models"):
            with self.subTest(url=url), _no_sockets(), self.assertRaises(ValueError):
                probe_loopback_json(url, 0.5)

    def test_default_probe_failure_is_reported_not_raised(self) -> None:
        with _no_sockets():
            body, error = local_setup._safe_call(local_setup._default_http_get, "http://10.0.0.1:11434/api/tags", 0.5)
        self.assertIsNone(body)
        self.assertTrue(error.startswith("ValueError: loopback probe refuses non-loopback host"))

    def test_non_http_listener_is_one_unreachable_engine_not_a_crash(self) -> None:
        # An SSH banner on :8080 makes urllib raise http.client.BadStatusLine, which is not an
        # OSError/ValueError. It must stay that engine's failure and keep the other engines' models.
        import http.client

        def fake_get(url, timeout_s, payload=None):  # noqa: ANN001, ANN202
            if ":8080" in url:
                raise http.client.BadStatusLine("SSH-2.0-OpenSSH_9.6")
            if ":11434/api/tags" in url:
                return {"models": [{"name": "qwen4:35b-a3b", "details": {"parameter_size": "35B"}}]}
            if ":11434/api/show" in url:
                return {"parameters": "num_ctx 32768"}
            raise ConnectionRefusedError("refused")

        body, error = local_setup._safe_call(fake_get, "http://127.0.0.1:8080/v1/models", 0.5)
        self.assertIsNone(body)
        self.assertTrue(error.startswith("BadStatusLine: SSH-2.0"))

        models = local_setup.discover_local_models(http_get=fake_get, timeout_s=0.5)
        self.assertEqual([m.get("id") or m.get("model") for m in models], ["qwen4:35b-a3b"])


if __name__ == "__main__":
    unittest.main()
