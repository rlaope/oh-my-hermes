"""Submit displayed rows through the stock session acknowledgement path."""

from collections.abc import Mapping

from omh.tui.profile_sessions import RenderedRowProof, ack_rendered_rows


def ack_default_rows(
    environ: Mapping[str, str], session_id: str, row_ids: list[int], *proofs: tuple[int, str, str],
) -> bool:
    """Keep requested IDs independent of the (ID, role, text) proofs, including mismatches."""
    return ack_rendered_rows(
        environ,
        profile="default",
        session_id=session_id,
        row_ids=row_ids,
        row_proofs=[RenderedRowProof(row_id=row_id, role=role, text=text) for row_id, role, text in proofs],
    )
