"""Which paths a ticket may change, and which paths no ticket may."""
from __future__ import annotations
from pathlib import PurePosixPath

from code_factory.core.errors import FactoryError
from code_factory.workspace.git import changed_entries, dirty, git


def reserved(row):
    """Only active candidates and held pending/blocked tickets reserve paths."""
    return (row['state'] in ('READY', 'AWAITING_HUMAN', 'RUNNING', 'REVIEWING') or
            (row['state'] in ('PENDING', 'BLOCKED') and row.get('hold_reason') is not None))


def protected(p):
    parts = PurePosixPath(p).parts
    return any(x.lower() in {'.git', '.infra-factory', '.github', '.claude', '.codex', '.agents', 'agents.md', 'claude.md', 'skill.md', '.factory-handoff.json'} for x in parts)


def within(p, root):
    p = PurePosixPath(p).as_posix()
    root = str(PurePosixPath(root)).rstrip('/')
    return p == root or p.startswith(root + '/')


def overlap(a, b):
    return any(within(x, y) or within(y, x) for x in a for y in b)


def assert_committed_scope(repo, ticket, base, head):
    for status, path in changed_entries(repo, base, head):
        if protected(path) or not any(within(path, x) for x in ticket['paths']):
            raise FactoryError(f'Committed change outside allowed paths ({status}): {path}')


def scoped(worktree, ticket, base):
    if git(worktree, 'rev-parse', 'HEAD') != base:
        raise FactoryError('Worker/check changed HEAD; only controller may commit')
    paths = dirty(worktree)
    for p in paths:
        if protected(p) or not any(within(p, x) for x in ticket['paths']):
            raise FactoryError(f'Out-of-scope or protected change: {p}')
    return paths
