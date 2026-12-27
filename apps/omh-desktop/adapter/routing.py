"""Profile-bound OMH category preferences. No configuration paths come from the UI."""

from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path


def _homes(env):
    store = Path(env.get("OMH_HOME") or "")
    profile = Path(env.get("HERMES_HOME") or "")
    if not store.is_absolute() or not profile.is_absolute() or not profile.is_dir():
        raise ValueError("Reconnect to a Hermes profile before editing model routing.")
    folder = store / "routing"
    if store.is_symlink() or folder.is_symlink() or (folder.exists() and not folder.is_dir()):
        raise ValueError("The OMH routing directory must be a regular directory.")
    # The picker also reads custom identities and provider aliases. Reject special
    # files before invoking it, including FIFOs that would block the adapter.
    for name in ("model-chains", "model-efforts", "model-providers", "providers", "identities"):
        path = folder / (name + ".json")
        if path.is_symlink() or (path.exists() and (not path.is_file() or path.stat().st_size > 2**20)):
            raise ValueError(f"Check {name}.json in the OMH routing directory before editing.")
    return store, profile


def _options(picker, delegation, store, profile, data, routes, contract):
    providers = {p["id"]: p["kind"] for p in data["providers"]}
    options = {m["alias"]: m for m in data["models"]}
    # A profile can map a local alias without having used it in a chain yet.
    # Resolve its wire model's effort ladder through the same OMH resolver.
    if routes.keys() - options.keys():
        resolve, _ = picker.effort_option_resolver(store, contract)
        entitlements, _, _ = delegation.effective_provider_entitlements(store, profile)
        for alias in sorted(routes.keys() - options.keys()):
            ladder = resolve(alias)
            options[alias] = {
                "alias": alias, "label": alias,
                "efforts": list(ladder["efforts"] if ladder else picker.PICKER_EFFORT_RING),
                "efforts_configured": ladder is not None,
                "served": delegation.alias_is_served(alias, entitlements or {}, routes),
            }
    models = []
    for alias, item in options.items():
        wire, pinned = delegation.resolve_provider_model(alias, routes=routes)
        possible = [pinned] if pinned else list(delegation.providers_serving_alias(alias, {"providers": providers}))
        models.append({
            "model": alias, "label": item["label"], "efforts": item["efforts"],
            "known": item["efforts_configured"], "served": item["served"] if providers else None,
            "wire": wire, "providers": possible, "pinned": bool(pinned),
        })
    return sorted(models, key=lambda m: (m["served"] is False, m["label"].casefold()))


def _snapshot(store, profile):
    from omh.catalogs.model_chain_table import CHAIN_SURFACE_PURPOSES, MODEL_DISPLAY_LABELS
    from omh.coding.model_contracts import contract_effort_option
    from omh.plugin_bundle.omh import hermes_delegation as delegation
    from omh.plugin_bundle.omh import model_chain_picker as picker
    from omh.plugin_bundle.omh.delegation_backend_mode import read_backend_mode

    data = picker.picker_rows(
        store, hermes_home=profile, labels=MODEL_DISPLAY_LABELS,
        purposes=CHAIN_SURFACE_PURPOSES, contract_option=contract_effort_option,
    )
    routes, route_status = delegation.load_model_provider_routes(store)
    for name, status in (
        ("model-chains", data["document_status"]), ("model-efforts", data["effort_document_status"]),
        ("providers", data["entitlements_status"]), ("model-providers", route_status),
    ):
        if status.startswith("invalid"):
            # The CLI can replace a damaged document. Never do that implicitly
            # from a category edit and never reflect arbitrary JSON in an error.
            raise ValueError(f"Repair {name}.json in the OMH routing directory, then refresh.")
    models = _options(picker, delegation, store, profile, data, routes, contract_effort_option)
    effective = delegation.effective_mixture_category_chains(store, profile)
    rows = [
        {
            "category": row["category"], "purpose": row["purpose"], "origin": row["origin"],
            "chain": picker.chain_entries(picker.chain_from_entries(row["chain"])),
            "effective": picker.chain_entries(effective[row["category"]]),
            "defaults": row["default_chain"],
        }
        for row in data["categories"]
    ]
    mode = read_backend_mode(profile)
    backend = mode["backend"] if mode["backend"] in {"default", "omh", "model_map", "profile_routes"} else "other"
    location = "~/.omh" if store == Path.home() / ".omh" else "$OMH_HOME"
    result = {
        "rows": rows, "models": models,
        "source": location + "/routing/model-chains.json",
        "backend": backend if mode["status"] == "read" else "unknown",
    }
    # A revision is scoped to both homes even when two profiles look identical.
    serialized = json.dumps([str(store), str(profile), result], sort_keys=True, separators=(",", ":"))
    result["revision"] = sha256(serialized.encode("utf-8")).hexdigest()
    return result


def _save(store, profile, data, params):
    from omh.coding.model_contracts import contract_effort_option
    from omh.plugin_bundle.omh import model_chain_picker as picker

    if params.get("revision") != data["revision"]:
        raise ValueError("Routing changed. Refresh before applying your selection.")
    name = params.get("category")
    row = next((row for row in data["rows"] if row["category"] == name), None)
    if not row:
        raise ValueError("Choose an OMH category from this profile.")
    edits = frozenset()
    previous = picker.chain_from_entries(row["chain"])
    if params.get("reset") is True and set(params) == {"revision", "category", "reset"}:
        chain = picker.chain_from_entries(row["defaults"])
    elif set(params) == {"revision", "category", "model", "effort"}:
        model, effort = params["model"], params["effort"]
        option = next((m for m in data["models"] if m["model"] == model), None)
        if not option:
            raise ValueError("Select an OMH model from this profile.")
        if effort not in (option["efforts"] or [""]):
            raise ValueError("Choose a supported effort for this model.")
        active = picker.chain_from_entries(row["effective"])[0]
        if model == active[0]:
            # Provider matching can put a fallback first. Editing its effort
            # must never promote it or drop the saved preference ahead of it.
            position = previous.index(active)
            chain = previous[:position] + ((model, effort),) + previous[position + 1:]
        else:
            # Preserve OMH's picker semantics when changing the preferred model.
            position = 0
            tail = previous[1:] if previous[0][0] == model else tuple(item for item in previous[1:] if item[0] != model)
            chain = ((model, effort),) + tail
        if chain == previous:
            return data
        # OMH only revalidates the first slot. All slots were checked above
        # against the same live ladder, including a provider-matched fallback.
        if position == 0 and option["efforts"]:
            edits = frozenset({name})
    else:
        raise ValueError("Apply one category change or reset it to its default.")
    result = picker.apply_picker_changes(
        store, picker.PickerChanges({name: chain}, effort_edits=edits),
        hermes_home=profile, contract_option=contract_effort_option,
    )
    if result.get("error") or name not in result.get("categories_changed", []):
        raise ValueError("OMH could not save that category. Check its routing files and refresh.")
    updated = _snapshot(store, profile)
    saved = next(row for row in updated["rows"] if row["category"] == name)
    if picker.chain_from_entries(saved["chain"]) != chain:
        raise ValueError("The saved route changed. Refresh to see its current value.")
    return updated


def routing(env, method, params):
    """A fresh read for every edit, followed by OMH's validated atomic save."""
    try:
        if method not in ("routing.get", "routing.set") or (method == "routing.get" and params):
            raise ValueError("Unsupported routing request.")
        store, profile = _homes(env)
        data = _snapshot(store, profile)
        if method == "routing.set":
            return _save(store, profile, data, params)
        return data
    except (ImportError, AttributeError, KeyError, TypeError) as exc:
        raise ValueError("This OMH installation does not support the category picker. Check for updates.") from exc
    except (OSError, RecursionError) as exc:
        raise ValueError("Could not read the OMH routing files. Check this profile and refresh.") from exc
