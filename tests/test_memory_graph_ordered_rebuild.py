"""Chronological graph rebuilds must preserve the incremental edge history."""
from __future__ import annotations

from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from _local_package import load_local_package

load_local_package()
from omh.plugin_bundle.omh import memory_graph as graph


_RECORDED = "2026-05-04T14:00:00.024681Z"
_SCOPES = ("project:alpha", "project:beta")


def _record(key: str, minute: int, destination: str, *, scope: str = "alpha") -> dict:
    return {
        "record_id": key,
        "scope": {"kind": "project", "ref": scope},
        "approved_at": f"2026-05-01T10:{minute:02d}:00Z",
        "summary": f"Gateway uses {destination}.",
    }


def _rows(home: Path) -> tuple[list[dict], list[dict]]:
    with closing(sqlite3.connect(graph.graph_db_path(home))) as db:
        db.row_factory = sqlite3.Row
        return (
            [dict(row) for row in db.execute("SELECT * FROM entities ORDER BY entity_id")],
            [dict(row) for row in db.execute("SELECT * FROM edges ORDER BY edge_id")],
        )


class OrderedGraphRebuildTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()

    def test_rebuild_matches_incremental_rows_including_ties_duplicates_and_late_backfill(self) -> None:
        # Many records can support one edge. A conflicting destination must
        # supersede every open copy, including copies made at the same time.
        records = [_record(f"same-{i:03d}", i // 4, "Envoy") for i in range(48)]
        conflicting = _record("tie-b", 20, "Envoy")
        records.extend([
            _record("tie-a", 20, "Nginx"),
            conflicting,
            _record("tie-c", 20, "Envoy"),
            _record("next", 40, "Haproxy"),
            _record("other", 10, "Traefik", scope="beta"),
            _record("other-next", 40, "Nginx", scope="beta"),
        ])
        # Two conflicting triples in one record, repeated under the same
        # edge ids. Duplicate edges must not close the later interval.
        triples = {
            "tie-b": [("gateway", "uses", "Caddy"), ("gateway", "owned_by", "EdgeTeam")],
            "tie-c": [("worker", "uses", "Nginx"), ("gateway", "owned_by", "OpsTeam")],
        }
        records.extend([records[0], conflicting, records[-1]])
        foreign = _record("foreign", 5, "Squid", scope="foreign")
        for scoped in (True, False):
            with self.subTest(scoped=scoped):
                baseline = self.root / f"baseline-{scoped}"
                rebuilt = self.root / f"rebuilt-{scoped}"
                scopes = _SCOPES if scoped else None
                if scoped:
                    for home in (baseline, rebuilt):
                        graph.sync_records_to_graph(home, [foreign], recorded_at=_RECORDED)
                graph.sync_records_to_graph(rebuilt, [_record("obsolete", 0, "Apache")], recorded_at=_RECORDED)
                expected = graph.sync_records_to_graph(
                    baseline, sorted(records, key=lambda r: (r["approved_at"], r["record_id"])),
                    rebuild=False, scope_keys=scopes, record_triples=triples, recorded_at=_RECORDED,
                )
                actual = graph.sync_records_to_graph(
                    rebuilt, reversed(records), rebuild=True, scope_keys=scopes,
                    record_triples=triples, recorded_at=_RECORDED,
                )
                self.assertEqual(actual, {**expected, "db_path": str(graph.graph_db_path(rebuilt))})
                self.assertGreater(actual["superseded_edge_count"], 48)
                self.assertEqual(_rows(rebuilt), _rows(baseline))

                # Incremental inserts must still split a closed historical
                # interval after the fast path has committed and closed.
                for home in (baseline, rebuilt):
                    graph.ingest_record_to_graph(home, _record("late", 15, "Varnish"), recorded_at=_RECORDED)
                entities, edges = _rows(rebuilt)
                self.assertEqual((entities, edges), _rows(baseline))
                self.assertEqual([row["valid_to"] for row in edges if row["record_id"] == "late"], ["2026-05-01T10:20:00.000000Z"])
                self.assertEqual([row["record_id"] for row in edges if row["scope_key"] == "project:foreign"], ["foreign"] if scoped else [])

    def test_only_incremental_inserts_look_up_predecessor_and_successor_intervals(self) -> None:
        reads = []
        real_open = graph._open_writable_graph

        def trace(sql: str) -> None:
            statement = " ".join(sql.upper().split())
            if statement.startswith("SELECT ") and " FROM EDGES " in statement and "VALID_FROM" in statement:
                reads.append(statement)

        def traced_open(home: Path):
            connection, path = real_open(home)
            connection.set_trace_callback(trace)
            return connection, path

        records = [_record(f"same-{i:03d}", i // 4, "Envoy") for i in range(96)]
        records.append(_record("change", 40, "Nginx"))
        with patch.object(graph, "_open_writable_graph", traced_open):
            counts = graph.sync_records_to_graph(
                self.root, reversed(records), rebuild=True, scope_keys=_SCOPES, recorded_at=_RECORDED,
            )
            self.assertEqual((counts["edge_count"], counts["active_edge_count"]), (97, 1))
            self.assertEqual(len(reads), 0, reads[:1])
            graph.sync_records_to_graph(
                self.root, [_record("backfill", 30, "Varnish")], rebuild=False, recorded_at=_RECORDED,
            )
        self.assertTrue(any("VALID_FROM <=" in sql for sql in reads))
        self.assertTrue(any("VALID_FROM >" in sql for sql in reads))


if __name__ == "__main__":
    unittest.main()
