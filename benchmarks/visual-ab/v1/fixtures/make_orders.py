#!/usr/bin/env python3
"""Write the warehouse order export used by the data-heavy screen task.

Same bytes on every run. The rows hold the shapes that break a screen: a very
long customer name, a zero quantity, a missing carrier, a failed payment, an
order from last week that never left. `--facts` prints the totals a judge may
check a screen against, computed from the same rows.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
from pathlib import Path
import random

COLUMNS = ("order_id", "placed_at", "customer", "city", "items", "total_eur", "status", "carrier", "promised_by", "note")
CITIES = ("Lyon", "Gent", "Porto", "Malmö", "Kraków", "Graz", "Bilbao", "Aarhus")
NAMES = ("A. Moreau", "Jonas Berg", "Inês Prata", "K. Nowak", "Lena Huber", "Mikkel Dahl", "S. Okafor", "Yuna Seo")
CARRIERS = ("NordPost", "Velo Express", "Atlas")
TODAY = "2026-03-12"
ROWS = 420


def rows() -> list[dict[str, str]]:
    rng = random.Random(20260312)
    result = []
    for index in range(ROWS):
        roll = rng.random()
        status = "delivered" if roll < .52 else "shipped" if roll < .80 else "packing" if roll < .95 else "payment_failed" if roll < .98 else "returned"
        day = rng.randint(9, 12) if status == "packing" else rng.randint(5, 12)
        items = rng.randint(1, 9)
        result.append({
            "order_id": f"W-{48210 + index}",
            "placed_at": f"2026-03-{day:02d} {rng.randint(6, 21):02d}:{rng.randint(0, 59):02d}",
            "customer": rng.choice(NAMES),
            "city": rng.choice(CITIES),
            "items": str(items),
            "total_eur": f"{items * rng.uniform(6, 74):.2f}",
            "status": status,
            "carrier": "" if status in ("packing", "payment_failed") else rng.choice(CARRIERS),
            "promised_by": f"2026-03-{min(day + rng.randint(1, 4), 31):02d}",
            "note": "",
        })
    result[17].update(customer="Gemeinschaftspraxis für Physiotherapie Dr. Wolkenstein-Hohenfels & Partner", note="Call before delivery, gate code changes daily")
    result[58].update(items="0", total_eur="0.00", status="packing", carrier="", note="Quantity came through as zero")
    result[133].update(placed_at="2026-03-04 08:12", status="packing", carrier="", promised_by="2026-03-06", note="Shelf empty, stock count says 3")
    result[240].update(total_eur="18450.00", items="410", note="Pallet delivery")
    return result


def facts() -> dict[str, object]:
    table = rows()
    counts: dict[str, int] = {}
    for row in table:
        counts[row["status"]] = counts.get(row["status"], 0) + 1
    late = [row["order_id"] for row in table if row["status"] == "packing" and row["promised_by"] < TODAY]
    due = [row["order_id"] for row in table if row["status"] == "packing" and row["promised_by"] == TODAY]
    return {
        "today": TODAY,
        "orders": len(table),
        "by_status": dict(sorted(counts.items())),
        "still_packing_and_promised_before_today": late,
        "still_packing_and_promised_today": due,
        "zero_quantity_order": table[58]["order_id"],
        "largest_order": table[240]["order_id"],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, nargs="?")
    parser.add_argument("--facts", action="store_true")
    args = parser.parse_args()
    if args.facts:
        print(json.dumps(facts(), ensure_ascii=False, indent=2))
        return 0
    if args.output is None:
        parser.error("give an output path, or --facts")
    text = io.StringIO()
    writer = csv.DictWriter(text, COLUMNS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows())
    args.output.write_text(text.getvalue(), encoding="utf-8", newline="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
