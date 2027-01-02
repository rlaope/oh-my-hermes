"""Read-only library for an active pair. The editor checks Sync.current() on both sides.

Never discover or issue a visit here. The link constrains the projection, not the
permission to call it. No commands, skill bodies or review actions are dispatched.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
from typing import TYPE_CHECKING

from ..mcp.agent_work import pair_key, safe
from ..mcp.bridge import _call_tool
from ..plugin_bundle.omh.memory_admission import MODEL_CAPTURE_SOURCE, read_project_memory_policy
from ..plugin_bundle.omh.memory_recall_settings import configured_recall_mode
from ..plugin_bundle.omh.memory_store_io import memory_candidate_path, memory_record_path
from ..plugin_bundle.omh.project_identity import require_project_identity
from ..system.secure_regular_file import SecureFileError, open_regular_read, read_bounded, validate_no_symlinks
from .agent_sync import ERRORS, _text

if TYPE_CHECKING:
    from .agent_switch import Link

_READ_ERRORS = (*ERRORS, SecureFileError, AttributeError, OverflowError)
_SKILL_LIMIT = 24
_MEMORY_HELP = '/memory project [query] · /memory review mem_ID or cand_ID'
_CONVENTION_TAGS = {'convention', 'conventions', 'rule', 'rules', 'policy', 'standard'}


def _description(path: Path) -> str:
    """Only a single-line frontmatter description from the fixed SKILL.md path.

    Do not parse YAML, follow references, or fall back to text in the body.
    A local file with a catalog name does not inherit the catalog's claims.
    """
    with open_regular_read(path) as fd:
        info = os.fstat(fd)
        if info.st_nlink != 1:
            raise ValueError('Aliased skill')
        raw = os.read(fd, 4096)
        if info.st_ctime_ns != os.fstat(fd).st_ctime_ns:
            raise ValueError('Changed skill')
    lines = raw.replace(b'\r\n', b'\n').split(b'\n')
    if lines[0] != b'---' or b'---' not in lines[1:-1]:
        return ''
    values = [line.removeprefix(b'description:').strip() for line in lines[1:lines.index(b'---', 1)]
              if line.startswith(b'description:')]
    if len(values) != 1:
        return ''
    text = values[0].decode('utf-8')
    if not text.isprintable() or text.startswith(('|', '>', '!', '&', '*', '{', '[')):
        return ''
    return _text(text, 160)


def _skills(link: Link, query: str) -> list[str]:
    from ..skills.catalog import omh_skill_install_path
    from ..skills.skill_record import skill_records
    from .agent_runtime import _installed

    needle = '' if query == 'refresh' else query.casefold()
    rows = []
    sources = [('Workspace', link.cwd / '.agents/skills', '.agents/skills')]
    if link.account == 'main' and (home := os.environ.get('HOME')) and Path(home).is_absolute():
        sources.append(('Personal', Path(home) / '.gemini/config/skills', '~/.gemini/config/skills'))
    for origin, root, label in sources:
        for name in _installed(root):
            if not safe(name, 100):
                continue
            try:
                desc = _description(root / name / 'SKILL.md')
            except _READ_ERRORS:
                continue
            if needle in name.casefold() or needle in desc.casefold():
                rows.append((name, f'{origin} · {name} · compatibility unknown',
                             f'  {desc or "No short description available."}', f'  {label}/{name}/SKILL.md'))
    compatibility = {'portable': 'portable', 'requires-omh-cli': 'requires OMH CLI', 'hermes-only': 'Hermes only'}
    for skill in skill_records():
        if not skill.exposure.install_visibility:
            continue
        name = skill.display_name
        description = _text(skill.definition.description, 240)
        if not any(needle in value.casefold() for value in (name, skill.name, description)):
            continue
        kind = compatibility.get(skill.portability, 'compatibility unknown')
        rows.append((name, f'OMH catalog · {name} · {kind}', f'  {description or "Description unavailable."}',
                     f'  Hermes path: {omh_skill_install_path(skill.name)}/SKILL.md'))
    rows.sort(key=lambda row: (row[0].casefold() != needle, needle not in row[0].casefold()))
    result = ['Skills · /skills [query] or /skills refresh · nothing activated',
              'Ask Hermes to use a skill by name. Catalog entries are not proof of installation.',
              'In Antigravity, use a native command only if advertised. File presence does not prove support.']
    for _, *lines in rows[:_SKILL_LIMIT]:
        result.extend(lines)
    if not rows:
        result.append('No matching skills.')
    elif len(rows) > _SKILL_LIMIT:
        result.append(f'Showing {_SKILL_LIMIT} of {len(rows)} matches. Narrow the search with /skills TEXT.')
    return result


def _project(link: Link) -> dict[str, str]:
    paths = link.paths
    validate_no_symlinks(paths.memory_dir)
    if (read_project_memory_policy(paths.omh_home)['recall_enabled'] is not True
            or configured_recall_mode(paths.hermes_home) == 'off'):
        raise ValueError('Recall disabled')
    return {'kind': 'project', 'ref': require_project_identity(link.cwd)}


def _proposal(link: Link, scope: dict[str, str], ref: str) -> list[str]:
    """Inspect one explicit TUI proposal locally. Never list candidates or use one as recall."""
    from ..workflows.memory import build_project_memory_review_card, candidate_is_review_card_backed
    from .antigravity_hooks import _unique

    path = memory_candidate_path(link.paths.omh_home, ref)
    with open_regular_read(path) as fd:
        info = os.fstat(fd)
        if info.st_nlink != 1 or (os.name == 'posix' and (info.st_uid != os.getuid() or info.st_mode & 0o077)):
            raise ValueError('Non-private proposal')
        candidate = json.loads(read_bounded(fd, 16384), object_pairs_hook=_unique)
        if info.st_ctime_ns != os.fstat(fd).st_ctime_ns:
            raise ValueError('Changed proposal')
    if (not isinstance(candidate, dict) or not candidate_is_review_card_backed(candidate)
            or candidate.get('candidate_id') != ref or candidate.get('scope') != scope
            or candidate.get('source') != MODEL_CAPTURE_SOURCE or candidate.get('source_ref') != 'tui:workspace'
            or candidate.get('status') != 'pending_review' or candidate.get('safety', {}).get('status') != 'safe'
            or 'identity' in candidate or not _text(candidate.get('summary'))):
        raise ValueError('Not a pending workspace proposal')
    card = build_project_memory_review_card(candidate)
    return [f'Local project proposal · {ref} · pending review · not approved or shared',
            f"  {_text(card['summary'], 500)}", 'For corrections, /memory capture FACT proposes a separate review.',
            f'Operator review: omh memory review --candidate {ref}']


def _selected(link: Link, scope: dict[str, str], query: str, *, review: bool, rules: bool):
    # Use the same governed MCP selection as ProjectMemory, never a direct record scan.
    root = str(link.cwd)
    if review:
        validate_no_symlinks(memory_record_path(link.paths.omh_home, query))
        payload = _call_tool(link.paths, 'omh_memory_read', {'repo_root': root, 'record_id': query})['payload']
        items = [payload['record']] if (payload.get('mode') == 'record' and payload.get('found') is True
                                        and payload.get('eligible') is True) else []
    else:
        payload = _call_tool(link.paths, 'omh_memory_recall', {'repo_root': root, 'scope': 'project',
                                                             'query': query, 'limit': 20})['payload']
        items = payload['items'] if payload.get('enabled') is True else []
    for item in items[:20]:
        ref, freshness = item.get('record_id', ''), item.get('freshness', {})
        if (item.get('scope') != scope or not re.fullmatch('mem_[0-9a-f]{16}', ref)
                or (review and ref != query) or item.get('attention_tier') == 'archive'
                or freshness.get('attention_tier') == 'archive' or freshness.get('state') in ('stale', 'expired')):
            continue
        summary = _text(item.get('summary'), 500)
        kind = _text(item.get('record_type'), 32)
        tags = {_text(tag, 64).casefold() for tag in item.get('tags', [])[:16]}
        if not summary or (rules and kind not in ('decision', 'procedure') and not tags & _CONVENTION_TAGS):
            continue
        if not review and not any(query.casefold() in value.casefold() for value in (ref, kind, summary, *tags)):
            continue
        state = _text(freshness.get('state'), 32) or 'unknown'
        yield ref, kind, state, summary, item.get('revision')


def convention_draft(link: Link, ref: str) -> str:
    """One approved project rule, as editable data. Never a system prompt or a grant."""
    from .agent_switch import _draft

    if not re.fullmatch('mem_[0-9a-f]{16}', ref):
        return ''
    try:
        key, scope = _binding(link), _project(link)
        for _, _, _, summary, _ in _selected(link, scope, ref, review=True, rules=True):
            if key == _binding(link) and scope == _project(link):
                return _draft('Project convention', [('assistant', summary)])
    except _READ_ERRORS:
        pass
    return ''


def _records(link: Link, scope: dict[str, str], query: str, *, review: bool, rules: bool) -> list[str]:
    title = 'Project conventions · approved decisions, procedures and tagged rules' if rules else 'Approved project memory'
    rows = [f'{title} · reference only']
    for ref, kind, state, summary, rev in _selected(link, scope, query, review=review, rules=rules):
        rows.extend([f'{ref} · {kind or "record"} · {state}', f'  {summary if review else summary[:220]}'])
        if review:
            rows.append('/memory capture FACT proposes a correction for review. It does not replace this record.')
            if type(rev) is int and 0 < rev < 2**53:
                rows.append(f'Operator preview: omh memory correct {ref} "replacement" --revision {rev}')
    if len(rows) == 1:
        rows.append('No matching approved project records in this selection.')
    rows.append('/conventions [search] · /memory review mem_ID' if rules else _MEMORY_HELP)
    return rows


def _memory(link: Link, name: str, arg: str) -> list[str]:
    action, _, query = arg.partition(' ') if name == '/memory' else ('conventions', '', arg)
    query = query.strip()
    if (action not in ('project', 'review', 'conventions') or len(query) > 500
            or (action == 'review' and not re.fullmatch(r'(?:mem|cand)_[0-9a-f]{16}', query))):
        return [_MEMORY_HELP]
    scope = _project(link)
    if action == 'review' and query.startswith('cand_'):
        rows = _proposal(link, scope, query)
    else:
        rows = _records(link, scope, query, review=action == 'review', rules=action == 'conventions')
    if scope != _project(link):
        raise ValueError('Project changed')
    return rows


def _binding(link: Link) -> str:
    if (link.sync is not True or link.detached or link.unlinked or not link.hermes or not link.agy
            or not link.cwd.is_absolute() or '..' in link.cwd.parts):
        raise ValueError('No current pair')
    return pair_key(link.paths, link.scope, link.hermes, link.agy)


def report(link: Link, name: str, arg: str) -> list[str]:
    """Project display rows only; the caller retains the active Sync and its grant."""
    if arg and (not safe(arg, 512) or not _text(arg)):
        return ['Use a short, single-line search or record ID.']
    arg = arg.strip()
    try:
        key = _binding(link)
        if name == '/skills':
            rows = _skills(link, arg)
        elif name == '/hooks' and arg == 'status':
            from .antigravity_hooks import hook_status

            rows = hook_status(link)
        elif name in ('/memory', '/conventions'):
            rows = _memory(link, name, arg)
        else:
            return ['/skills [query] · /hooks status · /conventions [search]', _MEMORY_HELP]
        if key == _binding(link):
            return rows
    except _READ_ERRORS:
        if name in ('/memory', '/conventions'):
            return ['Project memory unavailable. Check Sync, the project, policy and ID.', _MEMORY_HELP]
    return ['Library unavailable. Check the active Sync pair.']
