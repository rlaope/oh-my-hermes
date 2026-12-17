"""Turn a reviewed synthetic failure into permanent test data after verifying the candidate."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from omh.quality.self_check import observe, read_input, replay_target

CORPUS = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "self_check"


def promote(report: dict, directory: Path, *, write: bool) -> dict:
    seed, trials, targets = replay_target(report)
    result = observe(seed=seed, trials=trials, replay=targets)
    if result["synthetic_status"] != "passed":
        raise ValueError("Candidate did not pass both runs with matching contracts")
    # Only parameters and expectations matched against the installed code survive.
    case = {"seed": seed, "trials": trials, "targets": targets}
    if write:
        name = f"{seed}-{trials}-{'-'.join(sorted(targets))}.json"
        if directory.is_symlink():
            raise ValueError("Refusing a linked corpus")
        with (directory / name).open("x", encoding="utf-8", newline="\n") as stream:
            json.dump(case, stream, indent=2, sort_keys=True)
            stream.write("\n")
    return case


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--write", action="store_true", help="Add the verified case to the repository regression corpus.")
    args = parser.parse_args()
    try:
        print(json.dumps(promote(read_input(args.report), CORPUS, write=args.write)))
    except (OSError, ValueError, TypeError, RecursionError):
        parser.error("Cannot promote this report. Check inputs, candidate results and existing cases.")


if __name__ == "__main__":
    main()
