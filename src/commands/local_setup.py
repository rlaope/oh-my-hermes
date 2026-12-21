"""`omh local-setup`: discover local LLM runtimes and apply a local preset in one step.

Probes the default loopback endpoints of Ollama, llama.cpp, LM Studio and
vLLM/MLX with a short timeout, enriches each discovered model with the shared
local serving profile (`local_model_profiles`), and builds one plan:

* the model with the largest estimated parameter count (or the one named with `--model`),
* a `local-only` or `hybrid-saver` mixture chain preset
  (`model_chains.build_local_preset_overrides`, the same writer
  `omh model-chains preset` uses),
* the Hermes `model.*` delta, printed as `hermes config set` commands (OMH
  never writes `model.provider/default/base_url` itself), and
* the OMH plugin settings (`local_middleware`, `local_toolset`).

The default is a dry run that writes nothing. `--apply` writes only
`<omh_home>/routing/model-chains.json` and, when the Hermes `config.yaml`
already exists, the two plugin settings through `update_config`.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Callable

from ..install.config_adapter import ConfigChange, ConfigWriteRefused, set_plugin_setting, update_config
from ..plugin_bundle.omh.local_model_profiles import engine_launch_recipes, local_model_profile
from .common import _paths
from .local_runtime_probe import probe_loopback_json, probe_tailnet_models, tailnet_models_url
from .model_chains import _effort_for_preset_model, _write_document, build_local_preset_overrides

LOCAL_SETUP_SCHEMA_VERSION = "local_setup_plan/v1"
PRESET_CHOICES = ("auto", "local-only", "hybrid-saver")
TIER1_MIN_PARAMS_B = 20.0

DEFAULT_LOCAL_ENDPOINTS: dict[str, str] = {
    "ollama": "http://127.0.0.1:11434/api/tags",
    "llamacpp": "http://127.0.0.1:8080/v1/models",
    "lmstudio": "http://127.0.0.1:1234/v1/models",
    "vllm_mlx": "http://127.0.0.1:8000/v1/models",
}

_ENGINE_LABELS = {
    "ollama": "Ollama",
    "llamacpp": "llama.cpp",
    "lmstudio": "LM Studio",
    "vllm_mlx": "vLLM/MLX",
}
# Key into `engine_launch_recipes` for each engine.
_ENGINE_RECIPE_KEYS = {"ollama": "ollama", "llamacpp": "llama_cpp", "lmstudio": "llama_cpp", "vllm_mlx": "vllm"}

_SIZE_RE = re.compile(r"(?<![a-z0-9.])(e?)(\d+(?:\.\d+)?)b(?![a-z])")
_ACTIVE_RE = re.compile(r"(?<![a-z0-9])a(\d+(?:\.\d+)?)b(?![a-z])")
_NUM_CTX_RE = re.compile(r"(?m)^\s*num_ctx\s+(\d+)\s*$")

HttpGet = Callable[..., Any]


def _default_http_get(url: str, timeout_s: float, payload: dict[str, Any] | None = None) -> Any:
    """GET (or POST JSON when `payload` is given) a loopback URL and return parsed JSON; raises on any failure."""
    return probe_loopback_json(url, timeout_s, payload)


def _safe_call(http_get: HttpGet, url: str, timeout_s: float, payload: dict[str, Any] | None = None) -> tuple[Any, str]:
    try:
        if payload is None:
            return http_get(url, timeout_s), ""
        return http_get(url, timeout_s, payload), ""
    # Refused/timeout/URLError are OSError and bad JSON or a refused URL/redirect is ValueError, but a
    # non-HTTP listener on a probed port (an SSH banner on :8080) raises http.client.HTTPException
    # (BadStatusLine, IncompleteRead, LineTooLong), which subclasses Exception directly and which
    # INVARIANT 2 keeps this module from importing. Every failure becomes this engine's
    # `unreachable` row with the exception class named; it never hides the other engines' models.
    except Exception as exc:  # noqa: BLE001 - classified in tests/test_broad_exception_policy.py
        return None, f"{type(exc).__name__}: {exc}"[:200]


def _base_url(engine: str, url: str) -> str:
    if engine == "ollama":
        return url.split("/api/", 1)[0] + "/v1"
    return url[: -len("/models")] if url.endswith("/models") else url


def _params_billion(model_id: str, details: dict[str, Any] | None = None) -> tuple[float | None, float | None]:
    """(total, active) parameter counts in billions read off Ollama details or the id."""
    key = model_id.casefold()
    active_match = _ACTIVE_RE.search(key)
    active = float(active_match.group(1)) if active_match else None
    raw = str((details or {}).get("parameter_size") or "").strip().casefold()
    if raw.endswith("b"):
        try:
            return float(raw[:-1]), active
        except ValueError:
            pass
    sizes = [float(m.group(2)) for m in _SIZE_RE.finditer(key)]
    return (max(sizes) if sizes else None), active


def _ollama_num_ctx(show: Any) -> int | None:
    if not isinstance(show, dict):
        return None
    match = _NUM_CTX_RE.search(str(show.get("parameters") or ""))
    return int(match.group(1)) if match else None


def _model_record(engine: str, url: str, model_id: str, *, details: dict[str, Any] | None, num_ctx: int | None) -> dict[str, Any]:
    profile = local_model_profile(model_id)
    total, active = _params_billion(model_id, details)
    recommended_ctx = int(profile.get("min_recommended_ctx") or 0)
    recipes = engine_launch_recipes(model_id)
    return {
        "engine": engine,
        "engine_label": _ENGINE_LABELS.get(engine, engine),
        "endpoint": url,
        "base_url": _base_url(engine, url),
        "model": model_id,
        "params_b": total,
        "active_params_b": active,
        "moe": active is not None,
        "num_ctx": num_ctx,
        "family": profile.get("family"),
        "recommended_ctx": recommended_ctx,
        "lean_tool_surface": True,
        "reasoning_effort": _effort_for_preset_model(model_id, "high") or None,
        "notes": profile.get("notes") or "",
        "launch_recipes": recipes,
        "launch_recipe": recipes.get(_ENGINE_RECIPE_KEYS.get(engine, ""), ""),
    }


def probe_local_runtimes(
    *, endpoints: dict[str, str] | None = None, timeout_s: float = 0.8, http_get: HttpGet | None = None
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return (models, engines): every discovered model and one status row per probed engine."""
    getter = http_get or _default_http_get
    models: list[dict[str, Any]] = []
    engines: list[dict[str, Any]] = []
    for engine, url in (endpoints or DEFAULT_LOCAL_ENDPOINTS).items():
        body, error = _safe_call(getter, url, timeout_s)
        row: dict[str, Any] = {"engine": engine, "label": _ENGINE_LABELS.get(engine, engine), "endpoint": url}
        if error:
            engines.append({**row, "status": "unreachable", "error": error, "model_count": 0})
            continue
        found: list[dict[str, Any]] = []
        if isinstance(body, dict) and isinstance(body.get("models"), list):
            show_url = url.split("/api/", 1)[0] + "/api/show"
            for item in body["models"]:
                if not isinstance(item, dict):
                    continue
                name = str(item.get("name") or item.get("model") or "").strip()
                if not name:
                    continue
                show, _ = _safe_call(getter, show_url, timeout_s, {"model": name})
                details = item.get("details") if isinstance(item.get("details"), dict) else None
                found.append(_model_record(engine, url, name, details=details, num_ctx=_ollama_num_ctx(show)))
        elif isinstance(body, dict) and isinstance(body.get("data"), list):
            for item in body["data"]:
                if not isinstance(item, dict):
                    continue
                model_id = str(item.get("id") or "").strip()
                if not model_id:
                    continue
                ctx = item.get("max_model_len")
                num_ctx = ctx if isinstance(ctx, int) and not isinstance(ctx, bool) and ctx > 0 else None
                found.append(_model_record(engine, url, model_id, details=None, num_ctx=num_ctx))
        else:
            engines.append({**row, "status": "invalid_response", "error": "unrecognized response shape", "model_count": 0})
            continue
        engines.append({**row, "status": "ok", "error": "", "model_count": len(found)})
        models.extend(found)
    return models, engines


def discover_local_models(
    *, endpoints: dict[str, str] | None = None, timeout_s: float = 0.8, http_get: HttpGet | None = None
) -> list[dict[str, Any]]:
    """Probe local runtimes and return every discovered model; never raises on network errors."""
    models, _ = probe_local_runtimes(endpoints=endpoints, timeout_s=timeout_s, http_get=http_get)
    return models


def _estimated_size(record: dict[str, Any]) -> float:
    return float(record.get("params_b") or 0.0)


def _auto_preset(record: dict[str, Any]) -> str:
    return "local-only" if _estimated_size(record) >= TIER1_MIN_PARAMS_B else "hybrid-saver"


def _apply_command(preset: str, model: str | None) -> str:
    return f"omh local-setup --apply --preset {preset}" + (f" --model {model}" if model else "")


def build_local_setup_plan(
    discovered: list[dict[str, Any]], *, preset: str = "auto", selected_model: str | None = None
) -> dict[str, Any]:
    """Choose a model and preset and return the exact config delta; pure, writes nothing."""
    if preset not in PRESET_CHOICES:
        raise ValueError(f"unknown preset {preset!r}; choose one of {', '.join(PRESET_CHOICES)}")
    plan: dict[str, Any] = {
        "schema_version": LOCAL_SETUP_SCHEMA_VERSION,
        "discovered_count": len(discovered),
        "available_models": [f"{m['engine']}:{m['model']}" for m in discovered],
        "warnings": [],
    }
    if not discovered:
        plan.update(
            status="no_local_models",
            next_steps=[
                "Start a local runtime: `ollama serve`, `llama-server -m <model.gguf>`, LM Studio's server, or `vllm serve <model>`.",
                "Load or pull a model (e.g. `ollama pull qwen4:35b-a3b`), then rerun `omh local-setup`.",
                "See docs/LOCAL-MODELS.md for recommended models and launch flags.",
            ],
        )
        return plan

    # The automatic choice keeps the first on ties. A named model always uses
    # the first match, even when a later engine reports a larger size.
    if selected_model:
        wanted = selected_model.strip().casefold()
        chosen = next((m for m in discovered if m["model"].casefold() == wanted), None)
        if chosen is None:
            plan.update(status="model_not_found", error=f"--model {selected_model!r} was not discovered on any local runtime")
            return plan
    else:
        chosen = max(discovered, key=_estimated_size)
    matching_engines = list(dict.fromkeys(
        m["engine"] for m in discovered if m["model"].casefold() == chosen["model"].casefold()
    ))
    model_basis = "largest_estimated_params" if _estimated_size(chosen) else "discovery_order"
    preset_basis = "estimated_params" if _estimated_size(chosen) else "unknown_size_fallback"

    effective_preset = _auto_preset(chosen) if preset == "auto" else preset
    try:
        categories = build_local_preset_overrides(effective_preset, local_model=chosen["model"])
    except ValueError as exc:
        plan.update(status="invalid_model", error=str(exc))
        return plan

    warnings: list[str] = plan["warnings"]
    if len(matching_engines) > 1:
        labels = ", ".join(_ENGINE_LABELS.get(engine, engine) for engine in matching_engines)
        warnings.append(f"{chosen['model']} is listed by {labels}. Selected {chosen['engine_label']} for this plan.")
    num_ctx, recommended = chosen.get("num_ctx"), int(chosen.get("recommended_ctx") or 0)
    if num_ctx is not None and recommended and num_ctx < recommended:
        warnings.append(
            f"{chosen['model']} reports num_ctx={num_ctx}, below the recommended {recommended}; "
            f"raise it ({chosen['launch_recipe']})."
        )
    elif num_ctx is None and chosen["engine"] == "ollama":
        warnings.append(
            f"Ollama reported no num_ctx for {chosen['model']}. Check PARAMETER num_ctx against the recommended {recommended}."
        )
    if effective_preset == "local-only" and 0 < _estimated_size(chosen) < TIER1_MIN_PARAMS_B:
        warnings.append(f"{chosen['model']} looks smaller than {TIER1_MIN_PARAMS_B:g}B; local-only may struggle on heavy lanes.")

    hermes_delta = {"model.provider": "custom", "model.default": chosen["model"], "model.base_url": chosen["base_url"]}
    omh_settings = {"local_middleware": "on", "local_toolset": "lean"} if effective_preset == "local-only" else {"local_middleware": "auto"}
    plan.update(
        status="ready",
        preset=effective_preset,
        preset_requested=preset,
        model=chosen,
        selection={
            "model_basis": "explicit" if selected_model else model_basis,
            "preset_basis": preset_basis if preset == "auto" else "explicit",
            "threshold_params_b": TIER1_MIN_PARAMS_B if preset == "auto" else None,
            "matching_engines": matching_engines,
        },
        verification={
            "active_model": "not_observed",
            "effective_context": "not_observed",
            "tool_use": "not_observed",
            "post_edit_tests": "not_observed",
        },
        hermes_config_delta=hermes_delta,
        hermes_commands=[f"hermes config set {key} {value}" for key, value in hermes_delta.items()],
        omh_plugin_settings=omh_settings,
        model_chains={"preset": effective_preset, "category_count": len(categories), "categories": categories},
        # Repeating --model would silently pick the first engine on a collision.
        apply_command=_apply_command(effective_preset, chosen["model"] if chosen["engine"] == matching_engines[0] else None),
    )
    return plan


def apply_local_setup_plan(plan: dict[str, Any], *, omh_home: Path, hermes_home: Path | None = None) -> dict[str, Any]:
    """Write the plan's chains document and OMH plugin settings; touches only files under the two homes."""
    if plan.get("status") != "ready":
        raise ValueError(f"plan is not ready to apply (status={plan.get('status')!r})")
    chains_path = _write_document(
        omh_home,
        {"schema_version": "mixture_chain_overrides/v1", "categories": plan["model_chains"]["categories"]},
    )
    result: dict[str, Any] = {"model_chains_path": chains_path, "hermes_config": {"status": "skipped"}}
    if hermes_home is None:
        return result
    config_path = Path(hermes_home) / "config.yaml"
    if not config_path.is_file():
        result["hermes_config"] = {"status": "missing", "path": str(config_path)}
        return result
    settings = dict(plan.get("omh_plugin_settings") or {})

    def _set_settings(text: str) -> ConfigChange:
        changed, messages = False, []
        for name, value in settings.items():
            change = set_plugin_setting(text, name, value)
            changed, text = changed or change.changed, change.text
            messages.append(change.message)
        return ConfigChange(changed, "; ".join(messages), text)

    try:
        update = update_config(config_path, _set_settings, omh_home=omh_home)
    except ConfigWriteRefused as exc:
        result["hermes_config"] = {"status": "refused", "path": str(config_path), "message": str(exc)}
        return result
    result["hermes_config"] = {
        "status": "written" if update.written else "unchanged",
        "path": str(config_path),
        "settings": settings,
        "message": update.message,
    }
    return result


def _print_summary(plan: dict[str, Any], engines: list[dict[str, Any]], applied: dict[str, Any] | None) -> None:
    print("Local runtimes:")
    for row in engines:
        detail = f"{row['model_count']} model(s)" if row["status"] == "ok" else row["status"]
        print(f"  {row['label']:<10} {row['endpoint']}  {detail}")
    status = plan["status"]
    if status == "no_local_models":
        print("No local models found. Next steps:")
        for step in plan["next_steps"]:
            print(f"  - {step}")
        return
    if status != "ready":
        print(f"omh: {plan.get('error', status)}", file=sys.stderr)
        if plan["available_models"]:
            print("Available: " + ", ".join(plan["available_models"]), file=sys.stderr)
        return
    model = plan["model"]
    selection = plan["selection"]
    model_reason = {
        "explicit": "selected by --model",
        "largest_estimated_params": "largest estimated parameter count",
        "discovery_order": "first discovered model, sizes unknown",
    }[selection["model_basis"]]
    preset_reason = {
        "explicit": "selected by --preset",
        "estimated_params": f"estimated size, {TIER1_MIN_PARAMS_B:g}B threshold",
        "unknown_size_fallback": "fallback for unknown model size",
    }[selection["preset_basis"]]
    size = f"{model['params_b']:g}B" if model["params_b"] else "size unknown"
    print(f"Model:  {model['model']} on {model['engine_label']} ({size}, family {model['family']}, {model['base_url']})")
    print(f"Choice: {model_reason}")
    print(f"Preset: {plan['preset']} ({preset_reason}, {plan['model_chains']['category_count']} categories)")
    if plan["preset"] == "hybrid-saver":
        print("Hybrid chains include cloud models. Use --preset local-only for local chains.")
    context = f"{model['num_ctx']} tokens" if model["num_ctx"] else "unknown"
    print(f"Reported context: {context}. Active model, effective context, tool use and post-edit tests remain unverified.")
    print("OMH settings: " + ", ".join(f"{k}={v}" for k, v in plan["omh_plugin_settings"].items()))
    for warning in plan["warnings"]:
        print(f"Warning: {warning}")
    print("Hermes model settings stay unchanged by --apply. To switch Hermes, run:")
    for command in plan["hermes_commands"]:
        print(f"  {command}")
    if applied is None:
        print(f"Dry run; nothing written. Apply with:\n  {plan['apply_command']}")
        return
    print(f"Wrote {applied['model_chains_path']}")
    hermes = applied["hermes_config"]
    print(f"Hermes config.yaml plugin settings: {hermes['status']}" + (f" ({hermes['path']})" if hermes.get("path") else ""))


def _check_tailnet_option(args: argparse.Namespace) -> int:
    """Check only the named option in the selected profile, without applying a plan."""
    from ..plugin_bundle.omh.delegation_backend_mode import is_local_option, read_backend_mode

    def refuse(reason: str) -> int:
        if args.json:
            print(json.dumps({"mode": "check_tailnet_option", "status": "invalid_option", "reason": reason}, sort_keys=True))
        else:
            print(f"omh: {reason}", file=sys.stderr)
        return 2

    if args.model is not None or args.preset != "auto" or not 0 < args.timeout <= 2:
        return refuse("use a timeout of up to two seconds and omit model and preset overrides.")
    mode = read_backend_mode(_paths(args).hermes_home)
    option = next((row for row in mode["options"] if row["name"] == args.check_tailnet_option), None)
    if mode["status"] != "read" or not option or not option["model"] or not is_local_option(option):
        return refuse("choose a configured Tailscale model_map option with a model and base_url.")
    base_url = option["base_url"]
    try:
        url = tailnet_models_url(base_url)
    except ValueError:
        return refuse("expected a Tailscale HTTP(S) root or /v1 URL without credentials, query or fragment.")
    warning = "The endpoint uses HTTP. Restrict access to the inference port." if url.startswith("http:") else ""
    body, error = _safe_call(probe_tailnet_models, base_url, args.timeout)
    models = body.get("data") if isinstance(body, dict) else None
    if error:
        status = "unreachable"
    elif not isinstance(models, list) or any(
        not isinstance(item, dict) or not isinstance(item.get("id"), str) for item in models
    ):
        status = "invalid_response"
    else:
        status = "model_listed" if any(item["id"] == option["model"] for item in models) else "model_not_listed"
    if args.json:
        print(json.dumps({"mode": "check_tailnet_option", "status": status, "warning": warning}, sort_keys=True))
    else:
        if warning:
            print(warning, file=sys.stderr)
        print(f"Tailscale model check: {status.replace('_', ' ')}. No inference or settings change.")
    return 0 if status == "model_listed" else 1


def cmd_local_setup(args: argparse.Namespace) -> int:
    """Discover local runtimes, print the plan (dry run) or apply it."""
    if getattr(args, "check_tailnet_option", None) is not None:
        return _check_tailnet_option(args)
    models, engines = probe_local_runtimes(timeout_s=float(getattr(args, "timeout", 0.8) or 0.8))
    try:
        plan = build_local_setup_plan(models, preset=str(args.preset or "auto"), selected_model=args.model or None)
    except ValueError as exc:
        print(f"omh: {exc}", file=sys.stderr)
        return 2
    applied: dict[str, Any] | None = None
    exit_code = 0
    if plan["status"] in ("model_not_found", "invalid_model"):
        exit_code = 2
    elif plan["status"] == "no_local_models":
        exit_code = 1 if args.apply else 0
    elif args.apply:
        paths = _paths(args)
        try:
            applied = apply_local_setup_plan(plan, omh_home=paths.omh_home, hermes_home=paths.hermes_home)
        except ValueError as exc:
            print(f"omh: refused to write the preset: {exc}", file=sys.stderr)
            return 2
        if applied["hermes_config"]["status"] == "refused":
            exit_code = 2
    if args.json:
        payload = {"mode": "apply" if args.apply else "dry_run", "engines": engines, "plan": plan, "applied": applied}
        print(json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":")))
    else:
        _print_summary(plan, engines, applied)
    return exit_code


def _add_local_setup_commands(sub) -> None:
    parser = sub.add_parser(
        "local-setup",
        allow_abbrev=False,
        help="Discover local LLM runtimes (Ollama, llama.cpp, LM Studio, vLLM/MLX) and set up a local preset.",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check-tailnet-option", metavar="NAME",
                      help="Check one Tailscale model_map option in this profile. Only GET its model list, without applying a preset.")
    mode.add_argument("--dry-run", action="store_true", help="Print the plan without writing anything (default).")
    mode.add_argument("--apply", action="store_true", help="Write the model-chains preset and OMH plugin settings.")
    parser.add_argument("--preset", choices=PRESET_CHOICES, default="auto", help="auto (default), local-only, or hybrid-saver.")
    parser.add_argument("--model", default=None, help="Use the first match for this id instead of the largest estimated model.")
    parser.add_argument("--timeout", type=float, default=0.8, help="Per-endpoint probe timeout in seconds (default 0.8).")
    parser.add_argument("--json", action="store_true", help="Print the machine-readable plan payload.")
    parser.set_defaults(func=cmd_local_setup)


__all__ = [
    "DEFAULT_LOCAL_ENDPOINTS",
    "_add_local_setup_commands",
    "apply_local_setup_plan",
    "build_local_setup_plan",
    "cmd_local_setup",
    "discover_local_models",
    "probe_local_runtimes",
]
