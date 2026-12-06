"""Operator workflow for rebuilding the derived SQLite memory sidecar index."""

from __future__ import annotations

from ..paths import OmhPaths
from ..plugin_bundle.omh.memory_sqlite_index import EmbedFn, sync_record_store_index

MEMORY_SQLITE_REINDEX_SCHEMA_VERSION = "omh_memory_sqlite_reindex/v1"


def rebuild_memory_sqlite_index(
    paths: OmhPaths,
    *,
    include_embeddings: bool = False,
    embed_fn: EmbedFn | None = None,
) -> dict[str, object]:
    """Rebuild ``<omh_home>/memory/index.sqlite`` from canonical JSON files."""
    result = sync_record_store_index(
        paths.memory_dir,
        rebuild=True,
        include_embeddings=include_embeddings,
        embed_fn=embed_fn,
    )
    return {
        "schema_version": MEMORY_SQLITE_REINDEX_SCHEMA_VERSION,
        "index_path": str(result.index_path),
        "rebuilt": result.rebuilt,
        "used_sqlite": result.used_sqlite,
        "indexed_records": result.indexed_records,
        "indexed_reviews": result.indexed_reviews,
        "unreadable_count": len(result.unreadable),
        "fts5_enabled": result.fts5_enabled,
        "embedding_count": result.embedding_count,
        "elapsed_ms": round(result.elapsed_ms, 2),
        "claim_boundary": (
            "index.sqlite is a derived disposable cache rebuilt from canonical JSON files "
            "under memory/records and memory/reviews."
        ),
    }


__all__ = [
    "MEMORY_SQLITE_REINDEX_SCHEMA_VERSION",
    "rebuild_memory_sqlite_index",
]
