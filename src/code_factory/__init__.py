"""Infra Code Factory: the factory's Python modules.

The checkout root keeps a small file under each module's former name (`factory.py`,
`agent_bridge.py`, `records.py`, ...), so every documented command, configured argv and old
import keeps working. See docs/decisions/ADR-009-src-package.md.
"""
from pathlib import Path

PACKAGE = Path(__file__).resolve().parent
# The checkout root: the documented commands, skills/ and web/ live here.
HOME = PACKAGE.parent.parent
