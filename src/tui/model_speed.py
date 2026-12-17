"""Local observed model speed telemetry (TTFT and decode tok/s) for `/model`.

Records an exponential moving average (EMA) of real observed time-to-first-token
(`ttft_s`) and decode throughput (`tok_per_s`) per `(model, provider)` pair under
`<omh_home>/tui/model-speed.json`.

Strict boundaries:
- Pure stdlib + `atomic_write_json` / `read_json_object_result` only.
- Zero network calls, zero secrets, zero fabricated numbers.
- Bounded to `MAX_ENTRIES` (100) most recently updated entries.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path

from ..system.local_store import atomic_write_json, read_json_object_result
from .gateway_contract import plain_word

SCHEMA = "omh_tui_model_speed/v1"
MAX_ENTRIES = 100
EMA_ALPHA = 0.3


@dataclass(frozen=True)
class SpeedStat:
    ttft_s: float
    tok_per_s: float
    samples: int


def speed_path(omh_home: Path) -> Path:
    """Where observed per-model speed stats live under the OMH home."""
    return Path(omh_home) / "tui" / "model-speed.json"


def _positive_finite(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    try:
        number = float(value)
    except OverflowError:  # an int too large for a float is not a usable measurement
        return None
    return number if math.isfinite(number) and number > 0 else None


def _positive_int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if value > 0 else None


def read_speed_stats(omh_home: Path) -> dict[tuple[str, str], SpeedStat]:
    """Read stored `(model, provider) -> SpeedStat` mapping, newest first; `{}` when missing or invalid."""
    record, _error = read_json_object_result(speed_path(omh_home))
    entries = record.get("entries") if record is not None and record.get("schema_version") == SCHEMA else None
    stats: dict[tuple[str, str], SpeedStat] = {}
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict):
            continue
        pair = (plain_word(entry.get("model")), plain_word(entry.get("provider")))
        if not all(pair) or pair in stats:
            continue
        ttft = _positive_finite(entry.get("ttft_s"))
        tps = _positive_finite(entry.get("tok_per_s"))
        samples = _positive_int(entry.get("samples"))
        if ttft is None or tps is None or samples is None:
            continue
        stats[pair] = SpeedStat(ttft_s=ttft, tok_per_s=tps, samples=samples)
        if len(stats) >= MAX_ENTRIES:
            break
    return stats


def record_speed_sample(
    omh_home: Path,
    model: str,
    provider: str,
    ttft_s: float,
    tok_per_s: float,
) -> bool:
    """Fold one real observed `(ttft_s, tok_per_s)` sample into the EMA store, newest first, capped at 100 entries."""
    pair = (plain_word(model), plain_word(provider))
    ttft = _positive_finite(ttft_s)
    tps = _positive_finite(tok_per_s)
    if not all(pair) or ttft is None or tps is None:
        return False
    existing = read_speed_stats(omh_home)
    prev = existing.pop(pair, None)
    if prev is not None:
        new_ttft = EMA_ALPHA * ttft + (1.0 - EMA_ALPHA) * prev.ttft_s
        new_tps = EMA_ALPHA * tps + (1.0 - EMA_ALPHA) * prev.tok_per_s
        new_samples = prev.samples + 1
    else:
        new_ttft = ttft
        new_tps = tps
        new_samples = 1
    if not (math.isfinite(new_ttft) and new_ttft > 0 and math.isfinite(new_tps) and new_tps > 0):
        return False
    rounded_ttft = round(new_ttft, 4)
    rounded_tps = round(new_tps, 2)
    if rounded_ttft <= 0 or rounded_tps <= 0:
        return False
    ordered: list[tuple[tuple[str, str], SpeedStat]] = [
        (pair, SpeedStat(ttft_s=rounded_ttft, tok_per_s=rounded_tps, samples=new_samples)),
        *list(existing.items())[: MAX_ENTRIES - 1],
    ]
    record = {
        "schema_version": SCHEMA,
        "entries": [
            {
                "model": m,
                "provider": p,
                "ttft_s": round(stat.ttft_s, 4),
                "tok_per_s": round(stat.tok_per_s, 2),
                "samples": stat.samples,
            }
            for (m, p), stat in ordered
        ],
    }
    try:
        atomic_write_json(speed_path(omh_home), record)
    except OSError:
        return False
    return True


def compact_ttft(ttft_s: float | None) -> str:
    """Compact TTFT label (`420ms`, `1.4s`, `12s`), or empty string when unknown/non-finite."""
    val = _positive_finite(ttft_s)
    if val is None:
        return ""
    if val < 1.0:
        ms = round(val * 1000)
        if ms >= 1000:
            return "1.0s"
        return f"{max(ms, 1)}ms"
    if val < 10.0:
        return f"{val:.1f}s"
    return f"{round(val)}s"


def compact_tps(tok_per_s: float | None) -> str:
    """Compact decode speed label (`~66t/s`, `~4.5t/s`, `~<0.1t/s`), or empty string when unknown/non-finite."""
    val = _positive_finite(tok_per_s)
    if val is None:
        return ""
    if val < 0.1:
        return "~<0.1t/s"
    if val >= 9.95:
        return f"~{round(val)}t/s"
    return f"~{val:.1f}t/s"
