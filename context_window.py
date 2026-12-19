"""Typed prompt items, token estimate and rendering for builder context windows."""
from dataclasses import dataclass, field, replace
import hashlib
import json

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


SUMMARY_MAX_TOKENS = 1500


@dataclass
class Boundary:
    layer: str
    before_tokens: int
    after_tokens: int
    before: list
    replaced: list
    summary: str | None = None


@dataclass
class Reduction:
    items: list
    boundaries: list = field(default_factory=list)
    compactor_error: str | None = None


def _path(item: Item) -> str:
    return item.source or 'ledger'


def _stub(item: Item) -> Item:
    text = f'[snipped {item.label}: {tokens(item.text)} tokens, see {_path(item)}]'
    return replace(item, text=text, meta={**item.meta, 'stub': True})


def _is_stub(item: Item) -> bool:
    return bool(item.meta.get('stub'))


def _attempts(items):
    return [i for i in items if i.kind == 'attempt']


def _latest_attempt(items):
    attempts = _attempts(items)
    flagged = [i for i in attempts if i.meta.get('latest')]
    if flagged:
        return flagged[-1]
    return max(attempts, key=lambda i: i.meta.get('attempt', 0), default=None)


def _latest_number(items) -> int:
    latest = _latest_attempt(items)
    return latest.meta.get('attempt', 0) if latest else 0


def _marker(n: int, path: str) -> str:
    return f'[… {n} lines elided, see {path} …]'


def _cut_by_chars(text: str, allowed: int, path: str) -> str:
    raw = text.encode('utf-8')
    head_n, tail_n = allowed * 3 // 10, allowed * 6 // 10
    head = raw[:head_n].decode('utf-8', 'ignore')
    tail = raw[len(raw) - tail_n:].decode('utf-8', 'ignore') if tail_n else ''
    middle = raw[head_n:len(raw) - tail_n].decode('utf-8', 'ignore')
    return f'{head}\n{_marker(middle.count(chr(10)), path)}\n{tail}'


def _cut_text(text: str, allowed: int, path: str) -> str:
    if len(text.encode('utf-8')) <= allowed:
        return text
    lines = text.split('\n')
    head_n, tail_n = allowed * 3 // 10, allowed * 6 // 10
    head, used = [], 0
    for line in lines:
        used += len(line.encode('utf-8')) + 1
        if used > head_n:
            break
        head.append(line)
    tail, used = [], 0
    for line in reversed(lines):
        used += len(line.encode('utf-8')) + 1
        if used > tail_n:
            break
        tail.append(line)
    tail.reverse()
    elided = len(lines) - len(head) - len(tail)
    if len(lines) < 3 or not head or not tail or elided < 1:
        return _cut_by_chars(text, allowed, path)
    return '\n'.join(head + [_marker(elided, path)] + tail)


def _shorten_json(value, allowed: int, path: str):
    if isinstance(value, str):
        return _cut_text(value, allowed, path)
    if isinstance(value, list):
        return [_shorten_json(v, allowed, path) for v in value]
    if isinstance(value, dict):
        return {k: _shorten_json(v, allowed, path) for k, v in value.items()}
    return value


def _count_strings(value) -> int:
    if isinstance(value, str):
        return 1 if len(value.encode('utf-8')) > 120 else 0
    if isinstance(value, list):
        return sum(_count_strings(v) for v in value)
    if isinstance(value, dict):
        return sum(_count_strings(v) for v in value.values())
    return 0


def _microcompact_item(item: Item, soft_cap: int) -> Item:
    path = _path(item)
    allowed = soft_cap * 3
    limit = soft_cap + tokens(_marker(10 ** 9, path))
    if item.meta.get('json'):
        try:
            data = json.loads(item.text)
        except ValueError:
            data = None
        if isinstance(data, (dict, list)):
            n = max(1, _count_strings(data))
            overhead = len(_marker(10 ** 9, path).encode('utf-8')) + 2
            share = max(12, (allowed - n * overhead) // n)
            while True:
                text = json.dumps(_shorten_json(data, share, path), ensure_ascii=False)
                if tokens(text) <= limit or share <= 12:
                    # Valid JSON with every key wins over the soft cap when the two conflict.
                    return replace(item, text=text)
                share = max(12, share // 2)
    return replace(item, text=_cut_text(item.text, allowed, path))


def _snip_rules(items):
    latest_n = _latest_number(items)
    summary = next((i for i in reversed(items) if i.kind == 'summary'), None)
    covered = set(summary.meta.get('covers') or []) if summary else set()
    attempts = _attempts(items)
    out = []
    for i in items:
        hit = False
        if not i.pinned and not _is_stub(i):
            if i.kind == 'log_tail' and i.meta.get('attempt', latest_n) < latest_n:
                hit = True
            elif i.kind == 'attempt' and i.meta.get('fingerprint') is not None:
                hit = any(o.meta.get('attempt', 0) > i.meta.get('attempt', 0)
                          and o.meta.get('fingerprint') == i.meta['fingerprint'] for o in attempts)
            if i.id in covered:
                hit = True
        out.append(_stub(i) if hit else i)
    return out


def _collapse_line(i: Item):
    m = i.meta
    if i.kind == 'attempt':
        return f"attempt {m.get('attempt')}: {m.get('outcome')} · {m.get('fingerprint')} · {(m.get('error') or '')[:160]}"
    if i.kind == 'upstream':
        return f"upstream {i.id.split(':', 1)[-1]}: {m.get('title')} · {len(m.get('files') or [])} changed files"
    if i.kind == 'exploration':
        return f"failed approach {m.get('ticket')} attempt {m.get('attempt')}: {m.get('outcome')}"
    if i.kind == 'summary':
        return i.text[:400]
    if i.kind == 'log_tail':
        return None
    return f'{i.label}: {i.text[:160]}'


def _collapse(items):
    latest = _latest_attempt(items)
    latest_n = latest.meta.get('attempt', 0) if latest else 0
    # The newest attempt's own log tail has no attempt line to stand in for it, so it stays.
    folded = [i for i in items if not i.pinned and i is not latest and i.kind != 'repair'
              and not (i.kind == 'log_tail' and latest is not None and i.meta.get('attempt', 0) >= latest_n)]
    lines = [ln for ln in (_collapse_line(i) for i in folded) if ln is not None]
    if not folded or not lines:
        return items, []
    covers = []
    for i in folded:
        for c in [i.id] + list(i.meta.get('covers') or []) if i.kind == 'summary' else [i.id]:
            if c not in covers:
                covers.append(c)
    digest = Item('collapse', 'summary', 'COLLAPSED_HISTORY', '\n'.join(lines), False, meta={'covers': covers})
    ids = {id(i) for i in folded}
    out, placed = [], False
    for i in items:
        if id(i) in ids:
            if not placed:
                out.append(digest)
                placed = True
        else:
            out.append(i)
    return out, folded


def _summary_error(summary):
    if not isinstance(summary, str):
        return 'summary is not text'
    if not summary.strip():
        return 'empty summary'
    if tokens(summary) > SUMMARY_MAX_TOKENS:
        return f'summary over {SUMMARY_MAX_TOKENS} tokens'
    return None


def reduce(items, budget: int, soft_cap: int, compactor=None) -> Reduction:
    cur = list(items)
    boundaries = []
    error = None

    def record(layer, new, replaced, summary=None):
        boundaries.append(Boundary(layer, unpinned_tokens(cur), unpinned_tokens(new), list(cur), list(replaced), summary))

    def over(x):
        return unpinned_tokens(x) > budget

    if over(cur):
        new = _snip_rules(cur)
        changed = [o for o, n in zip(cur, new) if o is not n]
        if changed:
            record('snip', new, changed)
            cur = new
    if over(cur):
        new = [i if i.pinned or _is_stub(i) or tokens(i.text) <= soft_cap else _microcompact_item(i, soft_cap)
               for i in cur]
        changed = [o for o, n in zip(cur, new) if o is not n]
        if changed:
            record('microcompact', new, changed)
            cur = new
    digest = None
    if over(cur):
        new, folded = _collapse(cur)
        if folded:
            record('collapse', new, folded)
            cur = new
            digest = next(i for i in cur if i.id == 'collapse' and i.label == 'COLLAPSED_HISTORY')
            if over(cur) and compactor is not None:
                try:
                    summary = compactor(folded)
                    error = _summary_error(summary)
                except Exception as exc:  # the compactor is arbitrary caller code
                    summary, error = None, str(exc) or type(exc).__name__
                if error is None:
                    done = replace(digest, label='SUMMARY', text=summary)
                    new = [done if i is digest else i for i in cur]
                    record('autocompact', new, [digest], summary)
                    cur = new
    if over(cur):
        latest = _latest_attempt(cur)
        todo = [i for i in cur if not i.pinned and not _is_stub(i)]
        order = ([i for i in todo if i is not latest and i.kind != 'repair']
                 + [i for i in todo if i.kind == 'repair' and i is not latest]
                 + [i for i in todo if i is latest])
        new, replaced = list(cur), []
        for i in order:
            if not over(new):
                break
            new = [_stub(i) if o is i else o for o in new]
            replaced.append(i)
        if replaced:
            record('snip', new, replaced)
            cur = new
    return Reduction(cur, boundaries, error)
