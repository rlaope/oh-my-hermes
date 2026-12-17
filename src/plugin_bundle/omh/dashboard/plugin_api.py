"""Backend half of the OMH Hermes Desktop plugin.

Hermes' web server (``hermes_cli/web_server_dashboard.py``,
``_mount_plugin_api_routes``) imports this file by path as the module
``hermes_dashboard_plugin_omh`` and mounts ``router`` under
``/api/plugins/omh`` -- only while ``omh`` is in the host's ``plugins.enabled``
allow-list, the registration ``omh setup`` and ``omh update`` write. That
import is standalone -- no package, no ``omh`` on the path, and the same
process as the agent -- so the bundle's reader is loaded here by path as well,
under a private package name, and everything it needs resolves through the
bundle's own relative imports.

``GET /hud?session=<stored session id>`` answers with the ``omh_hud/v1``
payload the OMH TUI's panels draw. All three routes honor the Desktop
proxy's optional ``profile`` query. An explicit, unavailable profile or an
unbound sibling store answers with a reader error, never another profile's
data. HTTP 200 with an error record lets the pane distinguish a failed
reader from a failed transport.

``cols`` is the width of the pane's drawing in monospace cells, measured by
the pane. With it, an active delegation graph comes back drawn as well, under
``delegation_drawing``: the box drawing the OMH TUI prints into its
transcript (``src/tui/dag_block.py``), made by the bundle's own
``delegation_view``, so the pane shows the TUI's drawing rather than an
imitation of it. A run of up to ``SMALL_GRAPH_LANES`` lanes is drawn as boxes
with no Dependencies or Node details, as the TUI prints it; where boxes do not
fit the width, or the run is bigger, the renderer's tree is drawn instead.
Each segment keeps the role the renderer gave it (``node:running``), which is
what the pane colours by. A drawing that fails is answered as a record with
``error`` beside a HUD that still reads.

``GET /runs?limit=<n>&session=<stored session id>`` lists the dag-ulw runs of
the store, newest change first, for the pane's DAG page (``omh_desktop_runs/v1``),
and ``GET /run?key=<session key>&run=<run id>`` answers one of them in full,
its nodes, attempts, park, local handoff and recorded pull-request links
(``omh_desktop_run/v1``). Both are read by the bundle's ``desktop_runs``, from
local files only, and answer a failure the way ``/hud`` does: HTTP 200 with
``error``.

The pure functions, ``load_reader``, ``delegation_drawing``, ``hud_payload``,
``runs_payload`` and ``run_payload``, are kept apart from the routes so OMH's
own tests can call them without FastAPI, which is the host's dependency and
not OMH's.
"""

from __future__ import annotations

import importlib.util
import logging
import os
import re
import sys
import threading
import types
from pathlib import Path
from typing import Any

_LOGGER = logging.getLogger(__name__)

_PROFILE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

try:
    from fastapi import APIRouter
    from fastapi.concurrency import run_in_threadpool
except ImportError:  # OMH's own gates import this file on a host without FastAPI
    APIRouter = None
    run_in_threadpool = None

DESKTOP_HUD_SCHEMA_VERSION = "omh_desktop_hud/v1"
DRAWING_SCHEMA_VERSION = "omh_desktop_dag/v1"
RUNS_SCHEMA_VERSION = "omh_desktop_runs/v1"
RUN_SCHEMA_VERSION = "omh_desktop_run/v1"
# The runs one list answers when the page names no count, and the most it may ask for.
DEFAULT_RUN_LIMIT = 50
MAX_RUN_LIMIT = 200
# The lanes a run may have and still print as boxes: `dag_block.SMALL_GRAPH_LANES`, held equal by
# tests/test_desktop_half.py. A bigger run is drawn as the tree.
SMALL_GRAPH_LANES = 12
# The cells a drawing may take: the renderer's own floor, and a ceiling no pane reaches.
MIN_COLS = 8
MAX_COLS = 240
# The tree of a big run is kept to this many lines; the renderer folds the rest into its `+N more` line.
TREE_MAX_LINES = 48

# The name the bundle is loaded under here. It is neither ``omh`` (the package
# is not on this interpreter's path and must not be assumed) nor the name
# Hermes' plugin lane gives the same files, so the two loads never share a
# half-initialised module (#1623).
READER_PACKAGE = "omh_desktop_bundle"
BUNDLE_ROOT = Path(__file__).resolve().parent.parent

# Hermes serves the route from a thread pool, so two first polls -- two
# Desktop windows, or Desktop beside the browser dashboard -- can arrive
# together. The module is registered in ``sys.modules`` before it has
# executed, so without this lock the second caller takes the half-initialised
# module as its cache hit and, on its own failure, pops the package the first
# load is still executing.
_LOAD_LOCK = threading.Lock()


def _forget_reader_package() -> None:
    for name in list(sys.modules):
        if name == READER_PACKAGE or name.startswith(f"{READER_PACKAGE}."):
            sys.modules.pop(name, None)


def load_reader(bundle_root: str | Path = BUNDLE_ROOT) -> types.ModuleType:
    """The bundle's ``runtime_reader``, loaded by path under a private package.

    A bare parent module whose ``__path__`` is the bundle root is registered
    first, so ``from . import runtime_paths`` and the reader's other relative
    imports resolve to the sibling files of the same bundle. The loaded module
    is reused on later calls while it still comes from ``bundle_root``; a
    module that failed to exec is dropped rather than left half-initialised.
    One caller loads at a time; the others wait and take the finished module.
    """
    root = Path(bundle_root).resolve()
    reader_path = root / "runtime_reader.py"
    module_name = f"{READER_PACKAGE}.runtime_reader"
    with _LOAD_LOCK:
        cached = sys.modules.get(module_name)
        if cached is not None and str(getattr(cached, "__file__", "") or "") == str(reader_path):
            return cached
        _forget_reader_package()
        package = types.ModuleType(READER_PACKAGE)
        package.__path__ = [str(root)]
        sys.modules[READER_PACKAGE] = package
        spec = importlib.util.spec_from_file_location(module_name, reader_path)
        if spec is None or spec.loader is None:
            _forget_reader_package()
            raise ImportError(f"no loadable runtime_reader at {reader_path}")
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        loaded = False
        try:
            spec.loader.exec_module(module)
            loaded = True
        finally:
            if not loaded:
                _forget_reader_package()
        return module


def resolve_hermes_home(profile: str = "") -> Path | None:
    """The Hermes home this request reads: the host's own answer when it is
    importable, else the process ``HERMES_HOME``, else Hermes' platform default.

    When ``profile`` is supplied by Hermes Desktop's shared-backend proxy
    (e.g. ``?profile=kami``), validate it strictly as a single safe profile
    directory name (no traversal, no symlinks) and resolve the sibling profile
    home under ``<root>/profiles/<profile>`` when it exists; ``default`` resolves
    to the base root. Only an omitted profile uses the current home.
    """
    base: Path | None = None
    try:
        from hermes_constants import get_hermes_home
    except ImportError:
        get_hermes_home = None
    if get_hermes_home is not None:
        base = Path(get_hermes_home())
    if base is None:
        configured = os.environ.get("HERMES_HOME", "").strip()
        if configured:
            base = Path(configured)
        elif sys.platform == "win32":
            local_appdata = os.environ.get("LOCALAPPDATA", "").strip()
            root = Path(local_appdata) if local_appdata else Path.home() / "AppData" / "Local"
            base = root / ("hermes" + os.environ.get("HERMES_DATA_DIR_SUFFIX", ""))
        else:
            base = Path.home() / (".hermes" + os.environ.get("HERMES_DATA_DIR_SUFFIX", ""))

    if not profile:
        return base
    if not _PROFILE_NAME_RE.fullmatch(profile):
        return None
    # If the launch home is already inside `<root>/profiles/<name>`, derive `<root>`.
    root_home = base.parent.parent if base.parent.name == "profiles" else base
    if root_home.is_symlink() or not root_home.is_dir():
        return None
    if profile == "default":
        return root_home
    profiles = root_home / "profiles"
    candidate = profiles / profile
    if profiles.is_symlink() or candidate.is_symlink() or not candidate.is_dir():
        return None
    return candidate


def _lane_count(graph: dict[str, Any]) -> int:
    """The run's lanes, the ones the graph reader left out (`hidden_nodes`) included, as `dag_block` counts them."""
    nodes = graph.get("nodes") if isinstance(graph.get("nodes"), list) else []
    hidden = graph.get("hidden_nodes")
    lanes = sum(1 for node in nodes if isinstance(node, dict) and node.get("kind") != "root")
    return lanes + (hidden if isinstance(hidden, int) and not isinstance(hidden, bool) else 0)


def delegation_drawing(
    graph: dict[str, Any], cols: int, *, bundle_root: str | Path = BUNDLE_ROOT
) -> dict[str, Any]:
    """``graph`` drawn ``cols`` cells wide, as the TUI prints a dag-ulw run: boxes, else the tree.

    ``layout`` is what was drawn (``box``, ``tree``, or ``header`` when not
    even the tree fits), and every line is a list of ``{text, role}``
    segments, the renderer's own, so the pane paints a state where the
    drawing carries one and never re-lays a cell. A segment whose width in
    cells is not its length (a wide CJK character counts two) carries
    ``cells``, since a browser's fallback font draws such a character
    narrower than two monospace cells.
    """
    load_reader(bundle_root)  # registers the private package whose `__path__` is the bundle root
    from omh_desktop_bundle import delegation_view  # a sibling of the reader, through that package

    width = min(MAX_COLS, max(MIN_COLS, int(cols)))
    lines: Any = None
    layout = "box"
    if _lane_count(graph) <= SMALL_GRAPH_LANES:
        boxes = delegation_view._box_view(graph, width, delegation_view.UNICODE, sections=0)
        lines = boxes.lines if boxes is not None else None
    if lines is None:
        view = delegation_view.render_delegation_view(graph, width=width, max_lines=TREE_MAX_LINES, layout="tree")
        lines, layout = view.lines, view.layout
    return {
        "schema_version": DRAWING_SCHEMA_VERSION,
        "layout": layout,
        "cols": width,
        "lines": [[_segment(segment, delegation_view.cells) for segment in line] for line in lines],
    }


def _segment(segment: Any, cells: Any) -> dict[str, Any]:
    """One drawing segment; ``cells``, the renderer's own width for it, only where that is not one per character
    (a wide CJK character counts two), so the pane can hold the segment to the cells the layout gave it."""
    drawn = {"text": segment.text, "role": segment.role}
    width = cells(segment.text)
    if width != len(segment.text):
        drawn["cells"] = width
    return drawn


# ponytail: a pane holds a handful of layers open; past this many the rest are drawn from the usual bound.
OPEN_LAYER_LIMIT = 64


def open_layers(text: str) -> tuple[int, ...]:
    """The layer indexes a ``dag_open`` query names: ASCII digits only, each once, at most `OPEN_LAYER_LIMIT`.

    ``str.isdigit`` alone takes other scripts' digits (``int`` reads them) and superscripts (``int`` raises on
    them, which would turn the whole HUD into an error record), so a part must be ASCII too. The scan stops at
    the limit rather than reading the rest of a long query.
    """
    picked: list[int] = []
    for part in str(text or "").split(","):
        if len(picked) >= OPEN_LAYER_LIMIT:
            break
        part = part.strip()
        if part.isascii() and part.isdigit() and len(part) <= 5 and int(part) not in picked:
            picked.append(int(part))
    return tuple(picked)


def _resolve_profile_omh_home(hermes_home: str | Path, bundle_root: str | Path) -> Path | None:
    """Resolve the selected profile's own store, including profile-relative paths.

    A shared backend can route requests for several homes. Only the current
    home may consult its runtime defaults. Other homes must explicitly name
    a store. Use the bundle's config reader so an unrelated YAML key cannot
    select a different store.
    """
    load_reader(bundle_root)
    from omh_desktop_bundle import runtime_paths

    home = Path(hermes_home)
    cfg = home / "config.yaml"
    try:
        if cfg.is_symlink():
            raise ValueError("Linked profile configuration")
        if cfg.is_file():
            found, raw = runtime_paths.standalone_omh_home_setting(cfg.read_text(encoding="utf-8"))
            if found:
                return runtime_paths.expand_path(raw, hermes_home=home, relative_to=home)
        if home != resolve_hermes_home():
            raise ValueError("Unbound profile store")
        return runtime_paths.default_omh_home()
    except Exception as exc:
        _LOGGER.debug("profile store fallback failed: %s", type(exc).__name__)
        return None


def _profile_store(hermes_home: str | Path, bundle_root: str | Path) -> Path:
    store = _resolve_profile_omh_home(hermes_home, bundle_root)
    if store is None:
        raise ValueError("The OMH store for this profile is unavailable")
    return store


def hud_payload(
    hermes_home: str | Path,
    session: str = "",
    *,
    cols: int = 0,
    dag_run: str = "",
    dag_open: str = "",
    bundle_root: str | Path = BUNDLE_ROOT,
) -> dict[str, Any]:
    """The HUD the pane renders, or the error record it shows instead.

    The store and the session database belong to the same selected profile.
    ``session`` is the focused stored session id the app names, and naming
    one is what makes the plan todo session-scoped rather than a
    most-recent-TUI guess. ``cols``, when positive, adds the active delegation
    graph's drawing (`delegation_drawing`) under ``delegation_drawing``.
    A named session's own recorded figures (`delegation_graph.session_usage`)
    come under ``session_usage``, where Hermes counted any; a failed read is a
    record there with ``error`` naming the exception, beside a HUD that still reads.
    ``dag_run`` is the dag run the person switched to (empty: the newest, which the pane follows); the payload's
    ``dag_runs`` lists the session's runs to switch between. ``dag_open`` is the comma-separated layer indexes the
    pane holds open; their lanes come whole, past the graph's usual bound.
    """
    session_ref = str(session or "").strip()
    try:
        reader = load_reader(bundle_root)
        target_omh_home = _profile_store(hermes_home, bundle_root)
        payload = reader.read_omh_hud(
            target_omh_home,
            hermes_home,
            graph_preference="auto",
            tui_session_ref=session_ref,
            session_scoped=True,
            tui_identity_expected=bool(session_ref),
            dag_run=str(dag_run or "").strip(),
            dag_open=open_layers(dag_open),
        )
    except Exception as exc:  # the failure becomes the record the pane shows
        return {
            "error": f"{type(exc).__name__}: {exc}",
            "schema_version": DESKTOP_HUD_SCHEMA_VERSION,
        }
    if not isinstance(payload, dict):
        return {
            "error": f"reader returned {type(payload).__name__}, not a HUD payload",
            "schema_version": DESKTOP_HUD_SCHEMA_VERSION,
        }
    graph = payload.get("delegation_graph")
    if isinstance(cols, int) and not isinstance(cols, bool) and cols > 0 and isinstance(graph, dict) \
            and graph.get("status") == "active":
        try:
            payload["delegation_drawing"] = delegation_drawing(graph, cols, bundle_root=bundle_root)
        except Exception as exc:  # the HUD still reads; the pane draws its lane rows instead
            payload["delegation_drawing"] = {
                "error": f"{type(exc).__name__}: {exc}",
                "schema_version": DRAWING_SCHEMA_VERSION,
            }
    if session_ref:
        try:
            from omh_desktop_bundle import delegation_graph  # a sibling of the reader, through its private package

            usage = delegation_graph.session_usage(Path(hermes_home), session_ref)
        except Exception as exc:  # the HUD still reads; the board shows dashes for the row and keeps the stream
            usage = {"session_id": session_ref, "error": f"{type(exc).__name__}: {exc}"}
        if usage:
            payload["session_usage"] = usage
    return payload


def run_limit(text: str) -> int:
    """The count a ``limit`` query asks for, held to 1..`MAX_RUN_LIMIT`; `DEFAULT_RUN_LIMIT` when it names none.

    Read as text, as ``open_layers`` reads its query: an int query would answer a bad value with the host's 422
    instead of a list.
    """
    part = str(text or "").strip()
    if not (part.isascii() and part.isdigit() and len(part) <= 6):
        return DEFAULT_RUN_LIMIT
    return min(MAX_RUN_LIMIT, max(1, int(part)))


def _omh_home(bundle_root: str | Path, hermes_home: str | Path | None = None) -> tuple[Any, Path]:
    """The bundle's ``desktop_runs`` and the OMH home resolved for ``hermes_home`` (or default)."""
    load_reader(bundle_root)  # registers the private package whose `__path__` is the bundle root
    from omh_desktop_bundle import desktop_runs, runtime_paths  # siblings of the reader, through that package

    if hermes_home is not None:
        return desktop_runs, _profile_store(hermes_home, bundle_root)
    return desktop_runs, runtime_paths.default_omh_home()


def runs_payload(
    hermes_home: str | Path, session: str = "", limit: str = "", *, bundle_root: str | Path = BUNDLE_ROOT
) -> dict[str, Any]:
    """The dag runs the DAG page lists (``desktop_runs.list_runs``), or the error record it shows instead."""
    try:
        desktop_runs, omh_home = _omh_home(bundle_root, hermes_home)
        body = desktop_runs.list_runs(omh_home, Path(hermes_home), session=str(session or "").strip(),
                                      limit=run_limit(limit))
    except Exception as exc:  # the failure becomes the record the page shows
        return {"error": f"{type(exc).__name__}: {exc}", "schema_version": RUNS_SCHEMA_VERSION}
    return {**body, "schema_version": RUNS_SCHEMA_VERSION}


def run_payload(
    hermes_home: str | Path, key: str = "", run: str = "", *, bundle_root: str | Path = BUNDLE_ROOT
) -> dict[str, Any]:
    """One dag run in full (``desktop_runs.run_detail``), or the error record the page shows instead.

    ``key`` and ``run`` come from the client; ``run_detail`` refuses any that is not one path component the writer
    could have made, before a path is built from it.
    """
    try:
        desktop_runs, omh_home = _omh_home(bundle_root, hermes_home)
        body = desktop_runs.run_detail(omh_home, Path(hermes_home), str(key or ""), str(run or ""))
    except Exception as exc:  # the failure becomes the record the page shows
        return {"error": f"{type(exc).__name__}: {exc}", "schema_version": RUN_SCHEMA_VERSION}
    return {**body, "schema_version": RUN_SCHEMA_VERSION}


if APIRouter is not None:
    router = APIRouter()

    @router.get("/hud")
    async def hud(session: str = "", cols: int = 0, dag_run: str = "", dag_open: str = "", profile: str = "") -> dict[str, Any]:
        # The reader's file and sqlite reads run off the loop so a slow home
        # never stalls the stream. Optional `profile` routes shared-backend
        # Hermes Desktop tabs safely to their profile home.
        home = resolve_hermes_home(profile)
        if home is None:
            return {"schema_version": DESKTOP_HUD_SCHEMA_VERSION, "error": "The selected Hermes profile is unavailable"}
        return await run_in_threadpool(lambda: hud_payload(home, session, cols=cols, dag_run=dag_run, dag_open=dag_open))

    @router.get("/runs")
    async def runs(limit: str = "", session: str = "", profile: str = "") -> dict[str, Any]:
        home = resolve_hermes_home(profile)
        if home is None:
            return {"schema_version": RUNS_SCHEMA_VERSION, "error": "The selected Hermes profile is unavailable"}
        return await run_in_threadpool(lambda: runs_payload(home, session, limit))

    @router.get("/run")
    async def run_detail(key: str = "", run: str = "", profile: str = "") -> dict[str, Any]:
        home = resolve_hermes_home(profile)
        if home is None:
            return {"schema_version": RUN_SCHEMA_VERSION, "error": "The selected Hermes profile is unavailable"}
        return await run_in_threadpool(lambda: run_payload(home, key, run))
