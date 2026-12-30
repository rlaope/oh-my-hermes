"""Profile one caller-supplied interval trace without observing a display."""

from __future__ import annotations

from fractions import Fraction
from math import floor
import re


CADENCE_SOURCES = {
    "callback": "Callback spacing cannot establish when pixels reached the display.",
    "presentation": "Presentation timing alone cannot identify repeated content or the cause of a delay.",
    "encoded": "Encoded timestamps alone cannot establish player pacing or distinct images.",
}

# Bound both arithmetic and parsing. In particular, do not pass unchecked
# exponents to Fraction, which could expand a short token into a huge integer.
_DECIMAL = re.compile(r"(?:[0-9]{1,18}(?:\.[0-9]{0,18})?|\.[0-9]{1,18})")
_RATIO = re.compile(r"[0-9]{1,18}/[1-9][0-9]{0,17}")


def _target(fps: str) -> Fraction:
    if _DECIMAL.fullmatch(fps) or _RATIO.fullmatch(fps):
        value = Fraction(fps)
        if Fraction(1, 1000) <= value <= 1_000_000:
            return value
    raise ValueError("--fps requires a decimal or ratio between 0.001 and 1000000, e.g. 60 or 60000/1001.")


def _interval(raw: str, index: int) -> Fraction:
    if _DECIMAL.fullmatch(raw):
        value = Fraction(raw)
        if Fraction(1, 1_000_000) <= value <= 86_400_000:
            return value
    raise ValueError(f"--intervals-ms sample {index} requires a decimal between 0.000001 and 86400000.")


def prepare_design_cadence(
    source: str, fps: str, intervals_ms: tuple[str, ...], *, variable_refresh: bool = False,
) -> dict[str, object]:
    """Keep all supplied intervals, using exact ratios at half-slot boundaries."""
    if source not in CADENCE_SOURCES:
        raise ValueError("Unknown cadence source.")
    if not 1 <= len(intervals_ms) <= 10_000:
        raise ValueError("Supply between 1 and 10000 consecutive --intervals-ms samples.")
    target = _target(fps)
    period = 1000 / target
    intervals = [_interval(raw, i) for i, raw in enumerate(intervals_ms, start=1)]
    ordered = sorted(intervals)
    count = len(intervals)
    elapsed = sum(intervals)
    worst = intervals.index(ordered[-1])
    if variable_refresh:
        long_count = missed = None
        method = "Variable cadence. Fixed-slot estimates are unavailable."
    else:
        # A single three-period gap represents one hitch and two possible
        # missed opportunities. Faster callbacks cannot cancel that gap.
        half = Fraction(1, 2)
        gaps = [max(0, floor(interval / period + half) - 1) for interval in intervals]
        long_count = sum(gap > 0 for gap in gaps)
        missed = sum(gaps)
        method = (
            "Count intervals of at least 1.5 target periods. For each, round to the nearest "
            "number of periods (ties up) and subtract one to estimate missed opportunities."
        )
    return {
        "schema_version": "design_cadence/v1",
        "status": "prepared_not_observed",
        "source": source,
        "target_fps": float(target),
        "target_fps_ratio": str(target),
        "target_period_ms": float(period),
        "variable_refresh": variable_refresh,
        "interval_count": count,
        "elapsed_ms": float(elapsed),
        "mean_ms": float(elapsed / count),
        "p95_ms": float(ordered[(95 * count - 1) // 100]),
        "worst_ms": float(ordered[-1]),
        "worst_interval_1based": worst + 1,
        "worst_start_ms": float(sum(intervals[:worst])),
        "long_interval_count": long_count,
        "estimated_missed_opportunities": missed,
        "method": f"All supplied intervals. Nearest-rank p95. {method}",
        "evidence_boundary": (
            f"{CADENCE_SOURCES[source]} Only supplied timing was analyzed. "
            "No playback, smoothness or dropped frames were verified."
        ),
    }
