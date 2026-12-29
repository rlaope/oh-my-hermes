"""Recurring domain-intelligence inputs. Each call writes to the caller's own store."""

from omh.paths import OmhPaths
from omh.workflows.domain_intelligence import capture_domain_candidate


def capture_sales_project(paths: OmhPaths, scope_ref: str, term: str) -> dict:
    return capture_domain_candidate(
        paths, scope_kind="project", scope_ref=scope_ref, domain_id="sales", mappings=[(term, term)],
    )


def capture_user_sales(paths: OmhPaths, scope_ref: str) -> dict:
    return capture_domain_candidate(
        paths, scope_kind="user", scope_ref=scope_ref, domain_id="sales", mappings=[("qbr", "qbr")],
    )


def capture_user_support(paths: OmhPaths, scope_ref: str) -> dict:
    return capture_domain_candidate(
        paths, scope_kind="user", scope_ref=scope_ref, domain_id="support", mappings=[("sla", "sla")],
    )


def capture_payment_org(paths: OmhPaths, scope_ref: str, term: str) -> dict:
    return capture_domain_candidate(
        paths, scope_kind="organization", scope_ref=scope_ref, domain_id="payments", mappings=[(term, term)],
    )


def capture_term(
    paths: OmhPaths, *, scope: tuple[str, str], domain_id: str, mapping: tuple[str, str], **metadata: object,
) -> dict:
    """Capture one phrase and canonical term in a named scope."""
    return capture_domain_candidate(
        paths,
        scope_kind=scope[0],
        scope_ref=scope[1],
        domain_id=domain_id,
        mappings=[mapping],
        **metadata,
    )
