"""Typed prompt items, token estimate and rendering for builder context windows."""
from dataclasses import dataclass, field
import hashlib

from fence import fenced

KINDS = ('rules', 'ticket', 'skill', 'summary', 'attempt', 'log_tail', 'repair', 'upstream', 'exploration')
PINNED = ('rules', 'ticket', 'skill')
DEFAULTS = {'max_history_tokens': 24000, 'breaker_failures': 3, 'item_soft_cap_tokens': 4000}
SKILL_HEADER = 'Skills in force (verbatim, re-injected after summary):'


@dataclass(frozen=True)
class Item:
    id: str
    kind: str
    label: str
    text: str
    pinned: bool
    source: str | None = None
    meta: dict = field(default_factory=dict)

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.text.encode('utf-8')).hexdigest()


def tokens(text: str) -> int:
    return -(-len(text.encode('utf-8')) // 3)


def unpinned_tokens(items) -> int:
    return sum(tokens(i.text) for i in items if not i.pinned)


def pinned_tokens(items) -> int:
    return sum(tokens(i.text) for i in items if i.pinned)


def settings(c: dict, spec: dict | None) -> dict:
    out = dict(DEFAULTS)
    out.update((c or {}).get('context') or {})
    if spec and 'max_history_tokens' in spec:
        out['max_history_tokens'] = spec['max_history_tokens']
    return out


def render(items, header: bool = False) -> str:
    items = list(items)
    latest_summary = next((i for i in reversed(items) if i.kind == 'summary'), None)
    parts = [i.text for i in items if i.kind == 'rules']
    parts += [i.text for i in items if i.kind == 'ticket']
    if latest_summary is not None:
        parts.append(fenced('SUMMARY', latest_summary.text))
    for n, i in enumerate(i for i in items if i.kind == 'skill'):
        parts.append(f'{SKILL_HEADER}\n{i.text}' if header and n == 0 else i.text)
    rest = [i for i in items if not i.pinned and i is not latest_summary]
    parts += [fenced(i.label, i.text) for i in rest if not i.meta.get('latest')]
    parts += [fenced(i.label, i.text) for i in rest if i.meta.get('latest')]
    return '\n'.join(parts)


def item_dict(item: Item) -> dict:
    return {'id': item.id, 'kind': item.kind, 'label': item.label, 'text': item.text,
            'pinned': item.pinned, 'source': item.source, 'meta': dict(item.meta)}


def item_from_dict(d: dict) -> Item:
    return Item(d['id'], d['kind'], d['label'], d['text'], d['pinned'], d.get('source'), dict(d.get('meta') or {}))
