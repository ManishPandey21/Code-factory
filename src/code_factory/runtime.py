"""Compatibility surface: every name runtime.py used to define, re-exported from its new module.

The code lives in core/ (errors, configuration) and workspace/ (Git, paths, locks, scope, processes);
see docs/ARCHITECTURE_REVIEW_2026_12_23.md. Existing `from runtime import ...` and `runtime.<name>`
keep working, and shared state (STOP, ACTIVE, CLI_SLOTS, the locks) is the same object either way.
"""
from __future__ import annotations
# Modules runtime.py imported, which callers and tests reach as runtime.<module>.
import subprocess  # noqa: F401

from code_factory.core.errors import (  # noqa: F401
    FactoryError, TransientError,
)
from code_factory.core.config import (  # noqa: F401
    default_config, config_hash, _positive_int, validate_context, validate_strict_command, config, CONFIG_PATH, committed_config, CONFIG_GATE, BASE_GATE, SETUP_GATES, UNRECORDED_MERGE, require_clean_base, require_committed_config, COMPLEXITIES, MAX_ATTEMPTS, attempt_limit,
)
from code_factory.workspace.git import (  # noqa: F401
    git, locations, changed_entries, diff_paths, dirty,
)
from code_factory.workspace.paths import (  # noqa: F401
    worktree_root,
)
from code_factory.workspace.locks import (  # noqa: F401
    VERIFY_LOCK, GIT_LOCK, alive, lock,
)
from code_factory.workspace.scope import (  # noqa: F401
    reserved, protected, within, overlap, assert_committed_scope, scoped,
)
from code_factory.workspace.process import (  # noqa: F401
    CLI_SLOTS, ACTIVE, STOP, command, kill_tree, interrupt, invoke, PromptTooLong, overflow_marker, _valid_overflow_marker, run_agent,
)
