"""Bounded OMH native tools for Desktop: read-only doctor, local-runtime scan, opt-in proofread, offline skill-eval."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from omh.commands.local_setup import build_local_setup_plan, probe_local_runtimes
from omh.maintenance.doctor import doctor_ok, run_doctor
from omh.skills.harness_fit import check_catalog
from omh.system.paths import resolve_paths
from omh.tui.proofread import (
    MAX_TEXT_CHARS,
    NOTHING_NOTICE,
    TOO_LONG_NOTICE,
    Job,
    ProofreadError,
    corrections,
    endpoint,
    issues_from,
    post_check,
    protect,
)

_MAX_SKILLS = 60


def _clip(value: object, limit: int = 320) -> str:
    return " ".join(str(value or "").split())[:limit]


def doctor_report(env: Mapping[str, str]) -> dict[str, Any]:
    """Run OMH doctor checks strictly read-only (`state_write=False`) for the connected profile."""
    hermes_home = Path(env["HERMES_HOME"]) if env.get("HERMES_HOME") else None
    omh_home = Path(env["OMH_HOME"]) if env.get("OMH_HOME") else None
    paths = resolve_paths(omh_home, hermes_home)
    checks = run_doctor(paths, state_write=False)
    counts = {"ok": 0, "warning": 0, "error": 0}
    rows: list[dict[str, Any]] = []
    for item in checks:
        sev = str(getattr(item, "severity", "") or ("ok" if item.ok else "error")).lower()
        if sev not in counts:
            sev = "ok" if item.ok else "warning"
        counts[sev] += 1
        rows.append({
            "name": _clip(getattr(item, "name", ""), 80),
            "ok": bool(getattr(item, "ok", False)),
            "severity": sev,
            "message": _clip(getattr(item, "message", ""), 360),
            "next_action": _clip(getattr(item, "next_action", ""), 260),
            "observed": bool(getattr(item, "observed", True)),
        })
    return {
        "ok": bool(doctor_ok(checks)),
        "counts": counts,
        "checks": rows,
    }


def local_models_report(
    env: Mapping[str, str],
    *,
    timeout_s: float = 0.6,
    http_get: Any = None,
) -> dict[str, Any]:
    """Discover loopback local LLM runtimes (Ollama, llama.cpp, LM Studio, vLLM/MLX) without writing config."""
    _ = env
    models, engines = probe_local_runtimes(timeout_s=min(max(0.1, float(timeout_s)), 2.0), http_get=http_get)
    plan = build_local_setup_plan(models)
    clean_engines = [
        {
            "engine": _clip(row.get("engine"), 40),
            "label": _clip(row.get("label"), 60),
            "endpoint": _clip(row.get("endpoint"), 160),
            "status": _clip(row.get("status"), 32),
            "model_count": int(row.get("model_count") or 0),
            "error": _clip(row.get("error"), 180),
        }
        for row in engines
    ]
    clean_models = [
        {
            "engine": _clip(m.get("engine"), 40),
            "engine_label": _clip(m.get("engine_label"), 60),
            "model": _clip(m.get("model"), 160),
            "base_url": _clip(m.get("base_url"), 160),
            "params_b": m.get("params_b"),
            "active_params_b": m.get("active_params_b"),
            "num_ctx": m.get("num_ctx"),
            "recommended_ctx": int(m.get("recommended_ctx") or 0),
            "family": _clip(m.get("family"), 60),
            "notes": _clip(m.get("notes"), 240),
            "launch_recipe": _clip(m.get("launch_recipe"), 260),
        }
        for m in models[:40]
    ]
    selected = plan.get("model") or plan.get("selected_model")
    clean_plan = {
        "status": _clip(plan.get("status") or ("ready" if clean_models else "no_local_models"), 40),
        "preset": _clip(plan.get("preset"), 40),
        "selected_model": _clip(selected.get("model") if isinstance(selected, Mapping) else selected, 160),
        "apply_command": _clip(plan.get("apply_command"), 200),
        "warnings": [_clip(w, 240) for w in (plan.get("warnings") or [])[:6]],
        "next_steps": [_clip(step, 240) for step in (plan.get("next_steps") or [])[:5]],
    }
    return {
        "engines": clean_engines,
        "models": clean_models,
        "plan": clean_plan,
    }


def proofread_draft(
    env: Mapping[str, str],
    text: object,
    *,
    post: Any = None,
) -> dict[str, Any]:
    """Explicit opt-in local proofreading via the TUI's loopback-only LanguageTool client."""
    if not isinstance(text, str):
        raise ValueError("Provide draft text to proofread.")
    if len(text) > MAX_TEXT_CHARS:
        return {"ok": False, "error": TOO_LONG_NOTICE, "issues": []}
    protected = protect(text, [])
    if not protected.readable:
        return {"ok": True, "message": NOTHING_NOTICE, "issues": []}
    try:
        where = endpoint(env)
        job = Job(where, protected, text, None)  # type: ignore[arg-type]
        raw = (post or post_check)(where, protected.sent)
        found = corrections(issues_from(raw, job))
    except ProofreadError as error:
        return {"ok": False, "error": _clip(error, 260), "issues": []}
    return {
        "ok": True,
        "endpoint": f"http://{where.host}:{where.port}{where.path}",
        "language": where.language,
        "issues": [
            {
                "start": item.start,
                "end": item.end,
                "original": item.original,
                "message": _clip(item.message, 200),
                "replacements": list(item.replacements[:5]),
            }
            for item in found
        ],
    }


def _skill_status(hosts: list[dict[str, Any]]) -> tuple[str, str, int]:
    """Summarize per-host skill-eval verdicts conservatively."""
    hermes_row = next((h for h in hosts if str(h.get("host") or "").lower() == "hermes"), None)
    rows = [hermes_row] if hermes_row else hosts
    statuses = [str(r.get("status") or "unverified") for r in rows if isinstance(r, Mapping)]
    findings = [f for r in rows if isinstance(r, Mapping) for f in (r.get("findings") or []) if isinstance(f, Mapping)]
    if "not_loaded" in statuses:
        status = "not_loaded"
    elif "degraded" in statuses:
        status = "degraded"
    elif statuses and all(s == "loads" for s in statuses):
        status = "loads"
    else:
        status = "unverified"
    summary = _clip(findings[0].get("message"), 180) if findings else ""
    return status, summary, len(findings)


def skill_eval_summary(env: Mapping[str, str], root: Path | None = None) -> dict[str, Any]:
    """Offline host-fit compatibility summary for discovered Hermes & project skills."""
    candidates: list[tuple[str, Path]] = []
    if env.get("HERMES_HOME"):
        candidates.append(("profile", Path(env["HERMES_HOME"]) / "skills"))
    if root is not None and root.is_absolute():
        candidates.append(("project", root / ".agents" / "skills"))
    counts = {"loads": 0, "degraded": 0, "not_loaded": 0, "unverified": 0}
    by_name: dict[str, dict[str, Any]] = {}
    for scope, folder in candidates:
        try:
            if folder.is_symlink() or not folder.is_dir():
                continue
            result = check_catalog(folder, hosts=["hermes"])
        except (OSError, ValueError):
            continue
        for entry in (result.get("skills") or [])[:_MAX_SKILLS]:
            if not isinstance(entry, Mapping):
                continue
            target = str(entry.get("target") or "")
            name = Path(target).name if target else ""
            if not name or name in by_name:
                continue
            hosts = list(entry.get("hosts") or [])
            status, summary, finding_count = _skill_status(hosts)
            counts[status] = counts.get(status, 0) + 1
            by_name[name] = {
                "name": _clip(name, 80),
                "scope": scope,
                "status": status,
                "summary": summary,
                "findings_count": finding_count,
            }
            if len(by_name) >= _MAX_SKILLS:
                break
    return {
        "counts": counts,
        "skills": sorted(by_name.values(), key=lambda item: item["name"]),
    }
