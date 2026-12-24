"""Where candidate worktrees live."""
from __future__ import annotations
import os
from pathlib import Path


def worktree_root(home):
    """Where candidate checkouts live.

    Agent CLIs (Claude Code among them) refuse to edit any path under a `.git`
    directory, so a worktree inside `<repo>/.git/infra-factory` leaves the
    builder unable to write. When the factory home sits inside `.git`, the
    checkouts go beside the repository instead: `<repo>.factory-worktrees`.
    INFRA_FACTORY_WORKTREES overrides both.
    """
    override = os.environ.get('INFRA_FACTORY_WORKTREES')
    if override:
        return Path(override).expanduser().resolve()
    home = Path(home)
    for parent in home.parents:
        if parent.name == '.git':
            return parent.parent.parent / (parent.parent.name + '.factory-worktrees')
    return home / 'worktrees'
