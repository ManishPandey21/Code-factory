"""Agent CLI providers behind one interface (see providers/common.py ``Provider``).

``agent_bridge.py`` keeps everything providers share and every safety check: grant validation,
the reviewer's disposable profile, MCP preflights, strict routing and the served-model check,
routing evidence and the result file. A provider only knows how to run its own CLI.
``scripted`` is not an AI model: it runs a fixture script and its runs are recorded as such.
"""
from providers.claude import Claude
from providers.codex import Codex
from providers.scripted import Scripted

PROVIDERS = {p.name: p for p in (Claude(), Codex(), Scripted())}
