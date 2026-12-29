from __future__ import annotations

import argparse
import json
from pathlib import Path

from ..core.errors import OmhError
from ..workflows.memory_provider_posture import (
    build_memory_provider_posture,
    parse_memory_provider_posture_input,
    write_memory_provider_posture,
)
from .common import _paths, _json_ok, _print_json as _print_json


def cmd_ops_memory_provider_posture(args: argparse.Namespace) -> int:
    try:
        raw = json.loads(Path(args.input).expanduser().read_text(encoding="utf-8"))
        posture = build_memory_provider_posture(parse_memory_provider_posture_input(raw))
        artifact = write_memory_provider_posture(_paths(args), posture) if args.write else {"written": False}
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        raise OmhError(str(exc)) from exc
    return _json_ok({**posture, "artifact": artifact})


def add_ops_memory_provider_posture_command(ops_sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    posture = ops_sub.add_parser(
        "memory-provider-posture",
        help=(
            "Prepare optional memory-provider lifecycle and portability readiness without reading secrets "
            "or calling the provider."
        ),
    )
    posture.add_argument("--input", required=True, help="Path to a memory_provider_posture_input/v1 JSON file.")
    posture.add_argument("--write", action="store_true", help="Write the deterministic posture under the OMH operations store.")
    posture.set_defaults(func=cmd_ops_memory_provider_posture)
