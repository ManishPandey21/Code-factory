"""The factory's exceptions."""
from __future__ import annotations


class FactoryError(Exception):
    pass


class TransientError(FactoryError):
    """A remote/transport command failed; local verification evidence is unaffected."""
