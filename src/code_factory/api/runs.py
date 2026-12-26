"""Agent runs, their retained logs and the factory command trace."""
from __future__ import annotations
from pathlib import Path
import re
import sqlite3
from code_factory.api.common import NOT_INSTRUMENTED, _config, _decode, _ledger, _reviewer_key, _rows



RUN_FILE = re.compile(r'(builder(?:-retry)?|risk|compactor-[0-9]+|review-[a-z0-9_]+(?:-[a-z0-9_]+)*)'
                      r'(\.log|-prompt\.txt|-result\.json)')


RUN_DIR = re.compile(r'[A-Za-z0-9._-]+')


LOG_TAIL = 64_000


def _role_of(prefix):
    if prefix in ('builder', 'builder-retry'):  # builder-retry: the reactive retry after a prompt-too-long
        return 'builder', None
    if prefix.startswith('compactor-'):
        return 'compactor', None
    if prefix == 'risk':
        return 'risk', None
    return 'review', prefix[len('review-'):]


def _result_summary(role, result):
    if not isinstance(result, dict):
        return None, 'unreadable result'
    # Result files are what the agent wrote, even ones the controller refused: report only text.
    if role == 'review':
        findings = result.get('findings')
        findings = len(findings) if isinstance(findings, list) else 0
        verdict = result.get('verdict') if isinstance(result.get('verdict'), str) else None
        return verdict, f"{verdict or 'no verdict'}" + (f", {findings} finding{'s' if findings != 1 else ''}" if findings else '')
    if role == 'risk':
        level = result.get('level') if isinstance(result.get('level'), str) else None
        return level, f"risk {level}" + ('; asks for a human' if result.get('requires_human') else '')
    return 'DONE', 'candidate written' if result == {} else 'result recorded'


def runs(home, repo=None):
    """Agent runs reconstructed from the retained log directories.

    A run's prompt file is written just before the agent starts and its result
    file when it returns, so file times bound the run. A run without a result
    is running only if its ticket is still in that phase in that directory.
    """
    c = _config(repo)
    commands = (c or {}).get('commands', {})
    with _ledger(home) as con:
        rows = {r['id']: r for r in _rows(con)}
        dirs = {}
        for r in con.execute("SELECT ticket_id,details FROM events WHERE state='RUNNING'"):
            branch = (_decode(r['details']) or {}).get('branch')
            if branch:
                dirs[branch.rsplit('/', 1)[-1]] = r['ticket_id']
    for row in rows.values():
        if row['worktree']:
            dirs[Path(row['worktree']).name] = row['id']
    try:
        from code_factory.dispatch import builder_key
    except ImportError:  # pragma: no cover
        builder_key = None
    logs = Path(home) / 'logs'
    out = []
    for directory in sorted(logs.iterdir()) if logs.is_dir() else []:
        tid = dirs.get(directory.name)
        if directory.is_symlink() or not directory.is_dir() or tid is None:
            continue  # never follow a link out of the logs directory
        row = rows.get(tid)
        current = bool(row and row['worktree'] and Path(row['worktree']).name == directory.name)
        prefixes = {}
        for f in directory.iterdir():
            m = RUN_FILE.fullmatch(f.name)
            if m and f.is_file() and not f.is_symlink():  # never follow a link out of the log directory
                prefixes.setdefault(m.group(1), {})[m.group(2)] = f
        for prefix, files in prefixes.items():
            role, lens = _role_of(prefix)
            if role == 'builder':
                agent = None
                if c is not None and builder_key is not None and row:
                    try:
                        agent = builder_key(c, row['ticket'])
                    except Exception:  # noqa: BLE001
                        agent = None
                agent = agent or 'builder'
            elif role == 'review':
                agent = _reviewer_key(commands, row['ticket'], lens) if row else 'reviewer'
            elif role == 'compactor':
                agent = 'compactor'
            else:
                agent = 'risk_assessor'
            times = {k: f.stat().st_mtime for k, f in files.items()}
            started = times.get('-prompt.txt', min(times.values()))
            result_file = files.get('-result.json')
            if result_file:
                verdict, summary = _result_summary(role, _decode(result_file.read_text(encoding='utf-8', errors='replace')))
                finished, status = max(times.values()), 'finished'
            else:
                verdict, summary, finished = None, None, None
                phase = 'RUNNING' if role in ('builder', 'compactor') else 'REVIEWING'
                status = 'running' if current and row and row['state'] == phase else 'no_result'
            out.append({'id': f'{directory.name}/{prefix}', 'directory': directory.name, 'prefix': prefix,
                        'ticket': tid, 'title': row['ticket']['title'] if row else None, 'current_attempt': current,
                        'role': role, 'lens': lens, 'agent': agent, 'started': started, 'finished': finished,
                        'seconds': (finished - started) if finished else None, 'status': status,
                        'verdict': verdict, 'summary': summary,
                        'files': {k.strip('.-').replace('-', '_').replace('.txt', '').replace('.json', ''): f.stat().st_size
                                  for k, f in files.items()}})
    out.sort(key=lambda r: (r['started'], r['id']))
    return {'runs': out, 'invocations': _invocations(home), 'not_instrumented': NOT_INSTRUMENTED,
            'timing_source': 'file modification times of each run\'s prompt, log and result'}


def run_log(home, directory, prefix, kind):
    """Tail of one run file. Names are validated against the factory's own naming; nothing else is readable."""
    suffix = {'log': '.log', 'prompt': '-prompt.txt', 'result': '-result.json'}.get(kind)
    if suffix is None or not RUN_DIR.fullmatch(directory or '') or directory in ('.', '..') \
            or not RUN_FILE.fullmatch((prefix or '') + suffix):
        raise ValueError('invalid run file')
    base = (Path(home) / 'logs').resolve()
    path = (base / directory / (prefix + suffix)).resolve()
    if path.parent.parent != base or not path.is_file():
        raise KeyError(directory)
    size = path.stat().st_size
    with path.open('rb') as handle:
        handle.seek(max(0, size - LOG_TAIL))
        text = handle.read().decode('utf-8', errors='replace')
    return {'directory': directory, 'prefix': prefix, 'kind': kind, 'bytes': size, 'truncated': size > LOG_TAIL,
            'modified': path.stat().st_mtime, 'text': text}


def _invocations(home, limit=60):
    """Factory commands from the local usage trace: start/finish pairs, newest first."""
    from code_factory.runtime import alive
    from datetime import datetime
    path = Path(home) / 'usage.sqlite3'
    if not path.is_file():
        return []
    con = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=5)
    try:
        events = [_decode(r[0]) for r in con.execute('SELECT event FROM usage_events ORDER BY sequence')]
    except sqlite3.Error:
        return []
    finally:
        con.close()
    by_id = {}
    for e in events:
        if not isinstance(e, dict) or 'invocation' not in e:
            continue
        item = by_id.setdefault(e['invocation'], {'invocation': e['invocation'], 'command': e.get('command'),
                                                  'preview': e.get('preview'), 'pid': e.get('pid')})
        at = datetime.fromisoformat(e['at']).timestamp() if e.get('at') else None
        if e.get('event') == 'start':
            item['started'] = at
        elif e.get('event') == 'finish':
            item.update(finished=at, outcome=e.get('outcome'), exit_code=e.get('exit_code'),
                        seconds=(e.get('duration_ms') or 0) / 1000)
    items = sorted(by_id.values(), key=lambda i: i.get('started') or 0, reverse=True)[:limit]
    for item in items:
        if 'outcome' not in item:
            # runtime.alive, never os.kill(pid, 0): on Windows that terminates the probed process.
            pid = item.get('pid')
            running = type(pid) is int and pid > 0 and alive(pid)
            item['outcome'] = 'running' if running else 'no_finish'
    return items
