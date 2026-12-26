"""Git commands, factory locations and the changed-path views of a commit."""
from __future__ import annotations
import os
from pathlib import Path
import subprocess

from code_factory.core.errors import FactoryError


def git(repo, *args):
    p = subprocess.run(['git', '-C', str(repo), *args], capture_output=True, timeout=60)
    if p.returncode:
        raise FactoryError(p.stderr.decode(errors='replace', encoding='utf-8').strip())
    return p.stdout.decode(errors='surrogateescape', encoding='utf-8').strip()


def locations(repo):
    repo = Path(git(Path(repo).resolve(), 'rev-parse', '--show-toplevel'))
    common = Path(git(repo, 'rev-parse', '--git-common-dir'))
    if not common.is_absolute():
        common = repo / common
    return repo, common.resolve() / 'infra-factory'


def changed_entries(repo, base, head):
    """Every path a commit touches, with rename detection off.

    Default rename detection reports only the destination, so a hook that deletes
    an out-of-scope file by renaming it onto an allowed path would otherwise
    look in-scope. Status letters and paths are NUL-separated pairs.
    """
    raw = git(repo, 'diff', '--name-status', '--no-renames', '-z', base, head)
    fields = raw.split('\0')
    entries = []
    for i in range(0, len(fields) - 1, 2):
        status, path = fields[i], fields[i + 1]
        if status and path:
            entries.append((status, path))
    return entries


def diff_paths(repo, base, head):
    """Paths a commit adds, modifies or deletes. Rename detection is off.

    `git diff --name-only` drops the source of a rename, so reviewers were asked
    to attest a file list that did not include the deleted path.
    """
    return sorted({path for _, path in changed_entries(repo, base, head)})


def dirty(repo, allow_config=False):
    # Porcelain -z avoids ambiguity from spaces, quotes and newlines in filenames.
    # Read-only: without optional locks, status never takes index.lock to refresh stat data, so a console
    # poll cannot make the operator's own merge or commit in the base checkout fail.
    raw = subprocess.check_output(['git', '-C', str(repo), 'status', '--porcelain=v1', '-z', '--untracked-files=all'],
                                  timeout=60, env={**os.environ, 'GIT_OPTIONAL_LOCKS': '0'})
    fields = raw.decode(errors='surrogateescape', encoding='utf-8').split('\0')
    paths = []
    i = 0
    while i < len(fields):
        item = fields[i]
        i += 1
        if not item:
            continue
        p = item[3:]
        if not (allow_config and p == '.infra-factory/config.json' and item[:2] == '??'):
            paths.append(p)
        if 'R' in item[:2] or 'C' in item[:2]:
            paths.append(fields[i])
            i += 1
    return paths
