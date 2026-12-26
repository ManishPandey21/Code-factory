"""Moved to src/code_factory/workspace/. This name keeps old imports working."""
from _moved import forward

forward(__name__, 'workspace', ('git', 'locks', 'paths', 'process', 'scope'))
