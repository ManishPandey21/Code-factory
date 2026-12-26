"""Moved to src/code_factory/core/. This name keeps old imports working."""
from _moved import forward

forward(__name__, 'core', ('config', 'errors'))
