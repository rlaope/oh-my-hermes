from __future__ import annotations

import argparse

from ..plugin_bundle.omh.memory_blocks import DEFAULT_BLOCK_LIMIT_CHARS
from ..plugin_bundle.omh.memory_governance import SCOPE_KINDS, SOURCE_CLASSES
from ..plugin_bundle.omh.memory_recall_settings import RECALL_LINES, RECALL_MODES
from ..workflows.memory import CAPTURE_ON_DUPLICATE_CHOICES, MEMORY_ATTENTION_TIERS
from . import memory
from .domain_intelligence_parser import add_domain_intelligence_commands
from .common import add_command, add_flag


def _add_candidate_revision_argument(parser: argparse.ArgumentParser, verb: str) -> None:
    """Bind one review verb to the card revision its reviewer rendered.

    Spelled and defaulted identically on both verbs so a wrapper submits the
    same field either way. The default stays empty rather than absent: an
    empty value means "no card was proven", which the command refuses, and a
    caller that never rendered a card gets that refusal instead of a silent
    decision on a payload it never read.
    """
    parser.add_argument(
        "--candidate-revision",
        default="",
        help=(
            f"Candidate revision from the `memory review` card being acted on; "
            f"{verb} refuses when the stored candidate no longer matches it."
        ),
    )


def add_memory_commands(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    command = sub.add_parser("memory", help="Agent/operator-only OMH memory review, migration, lifecycle, and prepared-context controls.")
    memory_sub = command.add_subparsers(dest="memory_command", required=True)

    identity = memory_sub.add_parser("project-identity", help="Operator-only stable repository identity and reviewed scope migration.")
    identity_sub = identity.add_subparsers(dest="identity_command", required=True)
    for verb in ("show", "init", "report", "migrate"):
        action = identity_sub.add_parser(verb)
        action.set_defaults(func=memory.cmd_memory_project_identity)
        if verb == "migrate":
            approval = action.add_mutually_exclusive_group(required=True)
            approval.add_argument("--approve", metavar="REPORT_DIGEST")
            approval.add_argument("--rollback", metavar="RECEIPT_ID")

    status = add_command(memory_sub, "status", memory.cmd_memory_status, "Show OMH project-memory policy, store paths, and review counts.")
    status.add_argument("--json", action="store_true", help=argparse.SUPPRESS)

    capture = add_command(memory_sub, "capture", memory.cmd_memory_capture, "Capture an OMH project-memory candidate for review.")
    capture.add_argument("summary", nargs="*", help="Short reviewed-memory summary to capture.")
    capture.add_argument("--type", choices=("fact", "decision", "lesson", "procedure", "episode"), default="fact", help="Typed memory record category.")
    capture.add_argument("--content", default="", help="Optional raw source text. It is hashed/length-counted, not persisted raw.")
    add_flag(capture, "--stdin", "Read optional raw source text from stdin without persisting it raw.")
    capture.add_argument("--scope-kind", choices=tuple(sorted(SCOPE_KINDS)), default="project")
    capture.add_argument("--scope-ref", default=None)
    capture.add_argument("--source", default="cli")
    capture.add_argument(
        "--source-ref",
        default="",
        help="What this memory is about. An absolute path to a readable local file is also digested, so a later change to that file marks the record stale.",
    )
    capture.add_argument("--tag", action="append", default=[])
    capture.add_argument("--wing", default="", help="Optional top-level spatial wing slug (e.g. payments, frontend).")
    capture.add_argument("--room", default="", help="Optional sub-topic spatial room slug (e.g. stripe-webhook, design-mode).")
    capture.add_argument("--ttl-days", type=int, default=None)
    capture.add_argument("--stale-after-days", type=int, default=None)
    capture.add_argument(
        "--stale-after",
        default="",
        metavar="DATE",
        help="Absolute review deadline (YYYY-MM-DD = start of that UTC day, or a full ISO timestamp); mutually exclusive with --stale-after-days.",
    )
    capture.add_argument(
        "--expires-at",
        default="",
        metavar="DATE",
        help="Absolute retention expiry (YYYY-MM-DD = start of that UTC day, or a full ISO timestamp); mutually exclusive with --ttl-days.",
    )
    capture.add_argument("--retention-class", choices=("volatile", "standard", "durable"), default="standard", help="Retention class for the review candidate.")
    capture.add_argument(
        "--derived-from",
        action="append",
        default=[],
        metavar="RECORD_ID",
        help="Existing approved record this candidate was derived from; repeatable, at most 8.",
    )
    capture.add_argument("--observer", default=None, help="Optional perspective observer label; defaults to hermes when --observed is set.")
    capture.add_argument("--observed", default=None, help="Actor this record is about (e.g. codex, claude); scoped records only surface through a matching lens.")
    capture.add_argument("--source-class", choices=tuple(sorted(SOURCE_CLASSES)), default="omh_local", help="Source class; direct capture accepts OMH-local candidates only.")
    capture.add_argument("--principal-context", default=None, metavar="PATH", help="Operator-supplied local memory_principal_context/v1 JSON; not host authentication evidence.")
    capture.add_argument("--audience-principal", action="append", default=[], help="Opaque principal allowed to recall a reviewed shared project/thread record; repeatable.")
    capture.add_argument(
        "--unresolved",
        action="store_true",
        help=(
            "Mark the record as an open question: past its review deadline it stays delivered as "
            "'open · N days unresolved' instead of going stale, until confirm, correct, or retire answers it."
        ),
    )
    capture.add_argument(
        "--on-duplicate",
        choices=CAPTURE_ON_DUPLICATE_CHOICES,
        default="candidate",
        help=(
            "What an exact-summary duplicate of a live record does: 'candidate' (default) keeps a pending "
            "candidate stamped duplicate_of; 'skip' persists nothing and reports the existing record."
        ),
    )

    review = add_command(memory_sub, "review", memory.cmd_memory_review, "Return review cards for pending OMH project-memory candidates.")
    review.add_argument("--candidate", default=None, help="Limit review output to one candidate id.")
    review.add_argument("--limit", type=int, default=20)

    approve = add_command(memory_sub, "approve", memory.cmd_memory_approve, "Approve a reviewed project-memory candidate.")
    approve.add_argument("candidate_id")
    approve.add_argument("--approved-by", default="operator")
    approve.add_argument("--principal-context", default=None, metavar="PATH")
    _add_candidate_revision_argument(approve, "approve")
    approve.add_argument(
        "--retention-class",
        choices=("volatile", "standard", "durable"),
        default=None,
        help=(
            "Re-class the record at approval (most usefully durable, which drops the default "
            "90-day review clock); retention and the review deadline are re-derived for the new class."
        ),
    )
    approve.add_argument(
        "--unresolved",
        action="store_true",
        help="Approve the record as an open question (staleness.resolution: open, clock starting now); see `capture --unresolved`.",
    )

    reject = add_command(memory_sub, "reject", memory.cmd_memory_reject, "Reject a project-memory candidate.")
    reject.add_argument("candidate_id")
    reject.add_argument("--rejected-by", default="operator")
    reject.add_argument("--reason", default="")
    _add_candidate_revision_argument(reject, "reject")

    incident = add_command(
        memory_sub, "recall-incident", memory.cmd_memory_recall_incident,
        "Diagnose one expected memory from local evidence without changing memory.",
    )
    anchor = incident.add_mutually_exclusive_group(required=True)
    anchor.add_argument("--record-id", default="", help="Expected OMH record or candidate ID.")
    anchor.add_argument("--claim-digest", default="", help="SHA256 of the exact expected claim.")
    incident.add_argument("--query", default="", help="Recall query; only its digest is retained.")
    incident.add_argument("--session-id", default="")
    incident.add_argument("--scope-kind", choices=tuple(sorted(SCOPE_KINDS)), default="project")
    incident.add_argument("--scope-ref", default="")
    incident.add_argument("--observer", default=None)
    incident.add_argument("--observed", default=None)
    incident.add_argument("--limit", type=int, default=6)
    incident.add_argument("--max-chars", type=int, default=None)
    incident.add_argument(
        "--provider-served-count", type=int, default=None,
        help="Optional aggregate count; never authoritative record-delivery evidence.",
    )
    add_flag(incident, "--write", "Save only the metadata incident artifact.")

    recall = add_command(memory_sub, "recall", memory.cmd_memory_recall, "Recall reviewed OMH project memory for a task as prepared context.")
    recall.add_argument("query", nargs="*", help="Task/query text used for deterministic keyword recall.")
    recall.add_argument("--executor", default="generic", help="Executor target label to record in the recall pack.")
    recall.add_argument("--session-id", default="", help="Optional wrapper session id to bind to the recall pack.")
    recall.add_argument("--scope-kind", choices=tuple(sorted(SCOPE_KINDS)), default=None)
    recall.add_argument("--scope-ref", default=None)
    recall.add_argument("--limit", type=int, default=6)
    recall.add_argument(
        "--max-chars",
        type=int,
        default=None,
        help="Optional summary-character budget; records cut by it are marked over_budget and the pack says truncated.",
    )
    add_flag(recall, "--include-stale")
    recall.add_argument(
        "--include-archived",
        action="store_true",
        help="Also recall archive-tier records. They are excluded by default as archived_tier, never deleted.",
    )
    recall.add_argument(
        "--intent",
        choices=("auto", "default", "temporal"),
        default="auto",
        help=(
            "State whether the query asks for the most recent, instead of leaving it to the English cue table. "
            "temporal doubles the recency weight inside rank fusion; it never changes which records match. "
            "auto keeps the existing English-cue derivation."
        ),
    )
    recall.add_argument("--observer", default=None, help="Perspective lens: only unscoped records and records with this observer pass.")
    recall.add_argument("--observed", default=None, help="Perspective lens: only unscoped records and records about this actor pass.")
    recall.add_argument("--principal-context", default=None, metavar="PATH", help="Operator-supplied local memory_principal_context/v1 JSON; user-scoped recall fails closed without it.")
    recall.add_argument("--json", action="store_true", help=argparse.SUPPRESS)

    rejected_recall = add_command(
        memory_sub, "rejected-recall", memory.cmd_memory_rejected_recall,
        "Recall reviewed rejected-decision metadata as OMH-local context.",
    )
    rejected_recall.add_argument("query", nargs="*", help="Decision/query text used for deterministic keyword recall.")
    rejected_recall.add_argument("--scope-kind", choices=("project", "target", "thread", "run"), required=True)
    rejected_recall.add_argument("--scope-ref", required=True)
    rejected_recall.add_argument("--tag", action="append", default=[])
    add_flag(rejected_recall, "--include-stale")
    rejected_recall.add_argument("--limit", type=int, default=6)

    add_command(
        memory_sub, "perspectives", memory.cmd_memory_perspectives,
        "List observer/observed perspective pairs with reviewed-record counts.",
    )

    add_domain_intelligence_commands(memory_sub)

    rollup = add_command(
        memory_sub, "rollup", memory.cmd_memory_rollup,
        "Report an additive episode rollup over matching records; --apply stages the reviewable episode candidate.",
    )
    rollup.add_argument("--tag", default=None, help="Roll up records carrying this tag.")
    rollup.add_argument("--scope-kind", choices=("project", "target", "thread", "run"), default=None)
    rollup.add_argument("--scope-ref", default=None)
    add_flag(rollup, "--apply", "Stage the episode candidate through the normal capture/review pipeline (default is report-only).")

    list_command = add_command(
        memory_sub, "list", memory.cmd_memory_list,
        "Read-only list of reviewed records, pending candidates, and archived records with pin marks.",
    )
    add_flag(list_command, "--json", "Print the omh_memory_list/v1 JSON instead of a text table.")
    list_command.add_argument("--include", default="records,candidates,archive", help="Comma list of records, candidates, archive (default all three).")
    list_command.add_argument("--query", default="", help="Case-insensitive substring over summary, subject, and tags (NFKC-normalised).")
    list_command.add_argument("--limit", type=int, default=500, help="Most items to return, newest updated first (default 500, max 2000).")

    pin = add_command(
        memory_sub, "pin", memory.cmd_memory_pin,
        "Mark one reviewed record as a recall anchor: first in packs, exempt from no-overlap cuts, never from eligibility.",
    )
    pin.add_argument("record_id")

    unpin = add_command(memory_sub, "unpin", memory.cmd_memory_unpin, "Remove one record's recall-anchor marker.")
    unpin.add_argument("record_id")

    demote = add_command(
        memory_sub, "demote", memory.cmd_memory_demote,
        help=(
            "Plan moving capped Hermes memory entries (L1) down into the OMH store (L2), leaving a short "
            "reference line; --stage captures the planned entries as review-first candidates."
        ),
    )
    demote.add_argument("--file", default=None, help="Only plan one Hermes memory file (MEMORY.md or USER.md).")
    demote.add_argument("--max", type=int, default=5, help="Most entries to plan, biggest savings first (default 5).")
    demote.add_argument(
        "--stage",
        action="store_true",
        help="Capture the planned entries as OMH candidates (default is report-only). Hermes itself applies the L1 edits.",
    )

    confirm = add_command(
        memory_sub, "confirm", memory.cmd_memory_confirm,
        help=(
            "Confirm one approved record is still true and reset its review deadline; "
            "--all-due confirms every record whose deadline has passed."
        ),
    )
    confirm.add_argument("record_id", nargs="?", default="", help="Record to confirm; omit when using --all-due.")
    add_flag(confirm, "--all-due", "Confirm every approved record whose review deadline has passed; refusals are reported as skipped.")
    confirm.add_argument(
        "--stale-after-days",
        type=int,
        default=None,
        help="Days until the next review deadline (default 90).",
    )
    confirm.add_argument(
        "--stale-after",
        default="",
        metavar="DATE",
        help="Absolute next review deadline (YYYY-MM-DD = start of that UTC day, or ISO timestamp); mutually exclusive with --stale-after-days.",
    )
    confirm.add_argument("--confirmed-by", default="operator", help="Who confirmed the record; stored as bounded metadata.")

    keep_open = add_command(
        memory_sub, "keep-open", memory.cmd_memory_keep_open,
        help=(
            "Answer 'still open' for one unresolved record: resets the reminder clock only; "
            "the record, its deadline, and its state are untouched."
        ),
    )
    keep_open.add_argument("record_id", help="Open record to keep open; refused (not_open) when the record is not marked unresolved.")

    attention = add_command(
        memory_sub, "attention", memory.cmd_memory_attention,
        "Report how one record's attention tier would change the working context; --apply writes the local tier change.",
    )
    attention.add_argument("record_id")
    attention.add_argument(
        "--tier",
        choices=MEMORY_ATTENTION_TIERS,
        required=True,
        help="active leads the working context; reference stays recallable behind active peers; archive leaves default recall without deleting anything.",
    )
    attention.add_argument("--reason", default="", help="Why the tier changed; stored as bounded metadata on the record and in the local journal.")
    attention.add_argument("--query", nargs="*", default=[], help="Optional task text so the previewed working context matches the recall this tier change affects.")
    attention.add_argument("--limit", type=int, default=6, help="Recall budget used to preview the working context.")
    add_flag(attention, "--apply", "Write the tier change (default is report-only).")

    sources = add_command(
        memory_sub, "sources", memory.cmd_memory_sources,
        help=(
            "Index reviewed records by the source they were admitted from; with --source, enumerate that "
            "source's blast radius. Read-only: it quarantines and deletes nothing."
        ),
    )
    sources.add_argument(
        "--source",
        default="",
        help="Enumerate every record admitted from this source value, matched on each source axis it appears on.",
    )
    sources.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Maximum selected record cards to return; the reported count stays the full match.",
    )

    lineage = add_command(
        memory_sub, "lineage", memory.cmd_memory_lineage,
        "Trace derived-from provenance links for one reviewed memory record.",
    )
    lineage.add_argument("record_id")
    lineage.add_argument("--depth", type=int, default=3, help="Maximum ancestor/descendant hops to traverse (clamped to 1-10).")

    retire = add_command(
        memory_sub, "retire", memory.cmd_memory_retire,
        help=(
            "Report expired OMH project-memory records; --apply moves them into the local archive. "
            "With a record id, retire that one record -- including an open (unresolved) record the operator chose to drop."
        ),
    )
    retire.add_argument(
        "record_id",
        nargs="?",
        default="",
        help="Only this record: expired records and open records qualify; a live settled record is refused as not_expired.",
    )
    add_flag(retire, "--apply", "Move expired records into .omh/memory/archive/ (default is report-only).")
    retire.add_argument("--window-days", type=int, default=7, help="How many days ahead counts as expiring soon.")

    inspect = add_command(memory_sub, "inspect", memory.cmd_memory_inspect)
    inspect.add_argument("--fixture", default=None, help="Optional memory_snapshot/v1 JSON fixture supplied by a wrapper for deterministic inspection.")
    inspect.add_argument("--scope-kind", choices=("project", "target", "thread", "run"), default=None, help="Only inspect snapshots from this scope kind.")
    inspect.add_argument("--scope-ref", default=None, help="Only inspect snapshots with this scope reference.")
    inspect.add_argument("--session-limit", type=int, default=None, help="Maximum recent wrapper session snapshots to inspect.")
    inspect.add_argument("--review-item-limit", type=int, default=None, help="Maximum review items to return.")
    add_flag(inspect, "--summary", "Return snapshot summaries instead of full snapshot items.")

    pack = add_command(memory_sub, "pack", memory.cmd_memory_pack)
    pack.add_argument("--fixture", default=None, help="Optional memory_snapshot/v1 JSON fixture supplied by a wrapper before packing handoff context.")
    pack.add_argument("--executor", default="generic", help="Executor target label to record in the context pack.")
    pack.add_argument("--session-id", default="", help="Optional wrapper session id to bind to the context pack.")
    pack.add_argument("--scope-kind", choices=("project", "target", "thread", "run"), default=None, help="Only pack context from this scope kind.")
    pack.add_argument("--scope-ref", default=None, help="Only pack context with this scope reference.")
    pack.add_argument("--session-limit", type=int, default=None, help="Maximum recent wrapper session snapshots to inspect.")
    pack.add_argument("--review-item-limit", type=int, default=None, help="Maximum review items to build when a fixture is supplied.")
    pack.add_argument("--context-limit", type=int, default=12, help="Maximum context items to include in the handoff pack.")

    apply = add_command(memory_sub, "apply", memory.cmd_memory_apply, "Compatibility report for direct batches; it never writes scope memory.")
    apply.add_argument("--batch", required=True, help="Path to memory_update_batch/v1 JSON, or '-' to read from stdin.")
    add_flag(apply, "--dry-run", "Retained compatibility marker; direct batches are always review-required and write-free.")

    inventory = add_command(
        memory_sub, "inventory", memory.cmd_memory_inventory,
        "Emit a dry-run v1/v2 memory ledger; write it only with --write-ledger.",
    )
    add_flag(inventory, "--write-ledger", "Persist the bounded metadata-only inventory ledger through the operation store.")

    reactivate = add_command(
        memory_sub, "reactivate", memory.cmd_memory_reactivate,
        "Reactivate exactly one legacy artifact only after matching immutable review.",
    )
    reactivate.add_argument("artifact_id")
    reactivate.add_argument("--revision", required=True, type=int, help="Exact legacy artifact revision.")
    reactivate.add_argument("--review-id", required=True, help="Matching immutable legacy-review record id.")
    add_flag(reactivate, "--apply", "Perform the exact reviewed reactivation (default is report-only).")

    batch_stage = add_command(
        memory_sub, "batch-stage", memory.cmd_memory_batch_stage,
        "Stage a scope-update batch for immutable review; never makes it prompt eligible.",
    )
    batch_stage.add_argument("--batch", required=True, help="Path to memory_update_batch/v1 JSON, or '-' to read from stdin.")

    batch_review = add_command(
        memory_sub, "batch-review", memory.cmd_memory_batch_review,
        "Record one immutable remember/refuse/defer decision per staged item.",
    )
    batch_review.add_argument("batch_id")
    batch_review.add_argument("--decisions", required=True, help="Path to an object mapping exact staged item ids to remember, refuse, or defer.")
    batch_review.add_argument("--reviewer-label", default="operator", help="Reviewer claim label; it is not an authenticated identity.")

    batch_apply = add_command(
        memory_sub, "batch-apply", memory.cmd_memory_batch_apply,
        "Apply a fully remembered staged batch only with --apply.",
    )
    batch_apply.add_argument("batch_id")
    add_flag(batch_apply, "--apply", "Perform the staged batch apply (default is report-only).")

    restore = add_command(
        memory_sub, "restore", memory.cmd_memory_restore,
        "Report one archived revision; --apply requires the lifecycle transaction executor.",
    )
    restore.add_argument("record_id")
    restore.add_argument("--revision", required=True, type=int)
    add_flag(restore, "--apply", "Request restore of the exact archive revision (default is report-only).")
    restore.add_argument("--principal-context", default=None, metavar="PATH")

    prune = add_command(
        memory_sub, "prune", memory.cmd_memory_prune,
        "Report hard-delete-local targets for one expired approved volatile revision.",
    )
    prune.add_argument("record_id")
    prune.add_argument("--revision", required=True, type=int)
    add_flag(prune, "--apply", "Request hard-delete-local apply (default is report-only).")
    add_flag(prune, "--confirm-hard-delete-local", "Required alongside --apply; does not claim external deletion or erasure.")
    prune.add_argument("--principal-context", default=None, metavar="PATH")

    correct = add_command(
        memory_sub, "correct", memory.cmd_memory_correct,
        "Prepare a superseding pending correction; --apply requires the lifecycle transaction executor.",
    )
    correct.add_argument("record_id")
    correct.add_argument("summary", nargs="+", help="Bounded replacement summary for review.")
    correct.add_argument("--revision", required=True, type=int)
    add_flag(correct, "--apply", "Request correction apply (default is report-only).")
    correct.add_argument("--principal-context", default=None, metavar="PATH")

    evaluate = add_command(
        memory_sub, "evaluate", memory.cmd_memory_evaluate,
        "Run deterministic, host-normalized OMH memory evaluation evidence.",
    )
    evaluate.add_argument("--profile", choices=("small", "medium", "stress"), default="small", help="OMH-owned deterministic corpus profile.")
    evaluate.add_argument("--repetitions", type=int, default=3, help="Target and same-host baseline samples to preserve.")
    evaluate.add_argument("--seed", type=int, default=None, help="Override the profile's declared deterministic seed.")
    evaluate.add_argument("--output", default=None, help="Write the exact JSON evidence object to this path.")

    recall_suite = add_command(
        memory_sub, "recall-suite", memory.cmd_memory_recall_suite,
        "Run the retained retrieval-quality corpus through the production recall-pack builder; exits non-zero on a regression.",
    )
    recall_suite.add_argument("--revision", default="", help="Target revision this report is bound to; two reports compare only when it matches.")
    recall_suite.add_argument("--output", default=None, help="Write the exact JSON regression report to this path.")

    blocks = add_command(memory_sub, "blocks", memory.cmd_memory_blocks, "List OMH memory blocks by label, without their values.")
    blocks.add_argument("--tier", choices=("system", "reference"), default=None, help="Limit the listing to one tier.")

    block_set = add_command(memory_sub, "block-set", memory.cmd_memory_block_set, "Create or replace one OMH memory block.")
    block_set.add_argument("label", help="Block label: lowercase letters, digits, '-' or '_'.")
    block_set.add_argument("--value", default="", help="Block content. Rejected when longer than --limit.")
    add_flag(block_set, "--stdin", "Read block content from stdin instead of --value.")
    block_set.add_argument("--description", default="", help="What the block is for; shown to the model beside the value.")
    block_set.add_argument("--limit", type=int, default=DEFAULT_BLOCK_LIMIT_CHARS, help="Per-block character budget.")
    block_set.add_argument("--tier", choices=("system", "reference"), default="system", help="'system' renders every turn; 'reference' is listed by label and read on request.")

    block_remove = add_command(memory_sub, "block-remove", memory.cmd_memory_block_remove, "Remove one OMH memory block.")
    block_remove.add_argument("label")
    block_remove.add_argument("--tier", choices=("system", "reference"), default="system")

    dream = add_command(
        memory_sub, "dream", memory.cmd_memory_dream,
        "Report whether memory consolidation is due, and why. Never consolidates.",
    )
    add_flag(dream, "--evaluate", "Weigh the triggers now and write the consolidation handoff when they fire.")

    reflect = add_command(
        memory_sub, "reflect", memory.cmd_memory_reflect,
        help=(
            "Run an offline, deterministic reflection pass (entity graph, duplicates, contradictions, "
            "and structured insights). Dry-run by default; --apply updates graph.sqlite and reflect.json."
        ),
    )
    reflect.add_argument(
        "--apply",
        action="store_true",
        help="Refresh <memory_root>/graph.sqlite and write <memory_root>/profiles/<slot>/reflect.json (default is dry-run).",
    )
    add_flag(reflect, "--json", "Emit the reflect_report/v1 JSON payload.")

    benchmark = add_command(
        memory_sub, "benchmark", memory.cmd_memory_benchmark,
        "Run the offline multi-session 3-axis memory benchmark (accuracy, latency, token cost).",
    )
    add_flag(benchmark, "--json", "Emit the omh_memory_multisession_benchmark/v1 JSON payload.")
    benchmark.add_argument("--output", default=None, help="Optional path to write the benchmark JSON report.")

    migration = add_command(
        memory_sub, "principal-migration", memory.cmd_memory_principal_migration,
        "Report, apply, or roll back reviewed acting-principal assignments.",
    )
    migration_mode = migration.add_mutually_exclusive_group(required=True)
    add_flag(migration_mode, "--report", "List bounded identity-unbound revisions without content or writes.")
    migration_mode.add_argument("--plan", default=None, metavar="PATH", help="Reviewed memory_principal_migration_plan/v1 JSON.")
    migration_mode.add_argument("--rollback", default=None, metavar="OPERATION_ID", help="Reverse an unchanged migrated revision.")
    add_flag(migration, "--apply", "Required for plan application or rollback.")
    migration.add_argument("--json", action="store_true", help=argparse.SUPPRESS)

    principal_export = add_command(
        memory_sub, "principal-export", memory.cmd_memory_principal_export,
        "Export records allowed for one acting principal.",
    )
    principal_export.add_argument("--principal-context", required=True, metavar="PATH")
    principal_export.add_argument("--json", action="store_true", help=argparse.SUPPRESS)

    provider = add_command(
        memory_sub, "provider", memory.cmd_memory_provider,
        "Show or change Hermes' single external memory-provider selection.",
    )
    provider_slot = provider.add_mutually_exclusive_group()
    add_flag(provider_slot, "--enable", "Point Hermes' memory.provider at OMH. Refused when another provider holds the slot.")
    add_flag(provider_slot, "--disable", "Hand the slot back, only when OMH currently holds it.")
    add_flag(provider, "--dry-run", "Report the change without writing Hermes config.")

    recall_line = add_command(
        memory_sub, "recall-line", memory.cmd_memory_recall_line,
        "Show or set where Hermes shows the OMH recall line for this profile (default: console).",
    )
    recall_line.add_argument("value", nargs="?", choices=RECALL_LINES, help="all: every surface; console: CLI, TUI and Desktop only; off: nowhere.")
    add_flag(recall_line, "--dry-run", "Report the change without writing Hermes config.")

    recall_mode = add_command(
        memory_sub, "recall-mode", memory.cmd_memory_recall_mode,
        "Show or set whether this profile recalls OMH memory every turn (default: auto).",
    )
    recall_mode.add_argument(
        "value", nargs="?", choices=RECALL_MODES,
        help="auto: every turn; on_demand: only when the model asks; off: never, tool recall refused too.",
    )
    add_flag(recall_mode, "--dry-run", "Report the change without writing Hermes config.")

    recall_glyph = add_command(
        memory_sub, "recall-glyph", memory.cmd_memory_recall_glyph,
        "Show or set the OMH memory recall icon/glyph per surface, or export the open-book icon assets.",
    )
    recall_glyph.add_argument(
        "--platform",
        default="default",
        help="Target surface (default, console, cli, tui, desktop, discord, slack, telegram, or custom platform name).",
    )
    recall_glyph.add_argument(
        "--set",
        dest="glyph_value",
        default=None,
        metavar="GLYPH",
        help="Set the recall glyph for --platform (e.g. '◫', '<:omh_book:ID>', ':omh_book:').",
    )
    recall_glyph.add_argument(
        "--export-icon",
        default=None,
        metavar="DIR",
        help="Copy omh-memory-book.svg and omh-memory-book.png into DIR with Discord/Slack upload instructions.",
    )
    add_flag(recall_glyph, "--dry-run", "Report the change without writing Hermes config.")

    export_wiki = add_command(
        memory_sub, "export-wiki", memory.cmd_memory_export_wiki,
        "Export approved, eligible OMH memory records as an Obsidian-compatible Markdown wiki.",
    )
    export_wiki.add_argument("output_dir", help="Destination directory for the exported Markdown wiki.")
    add_flag(export_wiki, "--include-drawers", "Include collapsible verbatim evidence drawer excerpts where available.")
    add_flag(export_wiki, "--dry-run", "Validate and report planned wiki pages without writing to disk.")

    add_command(
        memory_sub, "reindex", memory.cmd_memory_reindex,
        "Rebuild the disposable SQLite sidecar index (FTS5 + file cache) from canonical JSON files.",
    )
