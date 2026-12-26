"""Retained candidate worktrees."""
from __future__ import annotations
from pathlib import Path
import subprocess
from code_factory.api.common import _decode, _git, _ledger, _rows



def worktrees(home, repo):
    """Each ticket's recorded worktree against what Git and the filesystem hold now."""
    with _ledger(home) as con:
        rows = _rows(con)
    listed, current = {}, {}
    try:
        for line in _git(repo, 'worktree', 'list', '--porcelain').splitlines() + ['']:
            if line.startswith('worktree '):
                current = {'path': line[9:]}
            elif line.startswith('HEAD '):
                current['head'] = line[5:]
            elif line.startswith('branch '):
                current['branch'] = line[7:].removeprefix('refs/heads/')
            elif line.startswith(('prunable', 'locked')):
                current[line.split()[0]] = True
            elif not line and current:
                listed[str(Path(current['path']).resolve())] = current
                current = {}
    except (OSError, subprocess.SubprocessError):
        listed = {}
    with _ledger(home) as con:
        attempts = {}  # branch -> ticket, from every dispatch event, so earlier attempts are attributed
        for r in con.execute("SELECT ticket_id,details FROM events WHERE state='RUNNING'"):
            branch = (_decode(r['details']) or {}).get('branch')
            if branch:
                attempts[branch] = r['ticket_id']
    out, claimed = [], set()
    for row in rows:
        if not row['worktree']:
            continue
        path = str(Path(row['worktree']).resolve())
        claimed.add(path)
        git_entry = listed.get(path)
        exists = Path(path).is_dir()
        head = git_entry.get('head') if git_entry else None
        dirty = None
        if exists and git_entry:
            try:
                dirty = len([l for l in _git(path, 'status', '--porcelain', '--untracked-files=normal').splitlines() if l.strip()])
            except (OSError, subprocess.SubprocessError):
                dirty = None
        active = row['state'] in ('RUNNING', 'REVIEWING')
        if not exists or not git_entry:
            status = 'missing'
        elif git_entry.get('prunable'):
            status = 'prunable'
        elif row['head_sha'] and head and head != row['head_sha'] and not active:
            status = 'drifted'
        elif dirty:
            status = 'dirty'
        else:
            status = 'active' if active else 'retained'
        out.append({'ticket': row['id'], 'title': row['ticket']['title'], 'state': row['state'], 'path': row['worktree'],
                    'branch': row['branch'], 'recorded_head': row['head_sha'], 'worktree_head': head,
                    'exists': exists, 'registered': bool(git_entry), 'dirty_files': dirty, 'status': status})
    repo_root = str(Path(repo).resolve()) if repo else None
    earlier, orphans = [], []
    for p, w in listed.items():
        if p in claimed or p == repo_root:
            continue
        entry = {'path': w['path'], 'branch': w.get('branch'), 'head': w.get('head')}
        if w.get('branch') in attempts:
            earlier.append({**entry, 'ticket': attempts[w['branch']]})
        else:
            orphans.append(entry)
    return {'worktrees': out, 'earlier_attempts': earlier, 'orphans': orphans}
