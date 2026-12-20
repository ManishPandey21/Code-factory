#!/usr/bin/env python3
"""Live pilot: a signed-in Claude (or Codex) CLI calls RecallMemory and RecordMemory end to end.

Runs one builder through agent_bridge.py exactly as the factory does (strict routing, memory
snapshot and outbox), in a throwaway folder, then checks that:

1. the agent recalled a memory only the snapshot holds (its codeword ends up in the result file),
2. the agent proposed a memory through RecordMemory (a proposal lands in the outbox),
3. the proposal passes the controller's own validation (project_memory.validate),
4. for Claude, the transcript shows both MCP tool calls.

Usage:
    python scripts/memory_pilot.py --provider claude --model claude-sonnet-5-5 --effort low
    python scripts/memory_pilot.py --provider codex  --model YOUR_CODEX_MODEL --effort low

Exit code 0 means every check passed. Costs one short agent run.
"""
import argparse
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile

FACTORY = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(FACTORY))
import project_memory as pm  # noqa: E402


def snapshot(path, codeword):
    now = pm.now_iso()
    meta = {'name': 'pilot-codeword', 'description': 'The codeword the memory pilot asks for',
            'type': 'reference', 'status': 'active', 'source': 'owner', 'created': now, 'updated': now,
            'paths': [], 'tags': ['pilot']}
    meta, body = pm.validate(meta, f'The pilot codeword is {codeword}.\n')
    path.write_text(json.dumps({'schema': 1, 'memories': [{'meta': meta, 'body': body, 'staleness': ''}]}),
                    encoding='utf-8')


PROMPT = """You are running a short pilot of the project-memory tools. Do exactly this, in order:

1. Call the RecallMemory tool with the query "pilot codeword" and read the result.
2. Create a file named pilot-result.txt in the current folder whose only content is the codeword
   that the memory gives (the text after "The pilot codeword is", without the final period).
3. Call the RecordMemory tool once with:
   name "pilot-roundtrip", type "lesson",
   description "The memory pilot recalled and recorded through the MCP tools",
   body "RecallMemory and RecordMemory both worked in the live pilot."
4. Reply with one line: DONE.

Do not guess the codeword: it is only in project memory.
"""


def preflight(snap, outbox):
    """Start the memory server the way the CLI will and list its tools; return (ok, detail).

    A server that dies at start shows up in the CLI only as "CONNECTION_CLOSED", so run it
    here first and print its own error.
    """
    script = FACTORY / 'memory_mcp.py'
    msgs = [{'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
             'params': {'protocolVersion': '2025-06-18', 'capabilities': {},
                        'clientInfo': {'name': 'memory-pilot', 'version': '1'}}},
            {'jsonrpc': '2.0', 'method': 'notifications/initialized'},
            {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'}]
    try:
        proc = subprocess.run([sys.executable, str(script), '--snapshot', str(snap), '--outbox', str(outbox)],
                              input=''.join(json.dumps(m) + '\n' for m in msgs), capture_output=True,
                              text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, f'{type(exc).__name__}: {exc}'
    tools = []
    for line in proc.stdout.splitlines():
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if msg.get('id') == 2:
            tools = sorted(t.get('name') for t in (msg.get('result') or {}).get('tools', []))
    if tools == ['RecallMemory', 'RecordMemory']:
        return True, 'tools: ' + ', '.join(tools)
    err = proc.stderr.strip().splitlines()
    return False, f'exit {proc.returncode}; server stderr: ' + (' | '.join(err[-3:]) if err else '(none)')


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--provider', choices=['claude', 'codex'], default='claude')
    p.add_argument('--model', required=True)
    p.add_argument('--effort', default='low')
    p.add_argument('--keep', action='store_true', help='keep the pilot folder for inspection')
    a = p.parse_args()

    root = Path(tempfile.mkdtemp(prefix='memory-pilot-')).resolve()
    work, out = root / 'work', root / 'out'
    outbox = root / 'outbox'
    for d in (work, out, outbox):
        d.mkdir()
    codeword = 'PILOT-' + secrets.token_hex(4).upper()
    snap = root / 'snapshot.json'
    snapshot(snap, codeword)
    prompt = root / 'prompt.md'
    prompt.write_text(PROMPT, encoding='utf-8')
    result = out / 'result.json'

    argv = [sys.executable, str(FACTORY / 'agent_bridge.py'), '--provider', a.provider, '--mode', 'builder',
            '--model', a.model, '--effort', a.effort, '--strict-routing',
            '--prompt-file', str(prompt), '--result-file', str(result),
            '--memory-snapshot', str(snap), '--memory-outbox', str(outbox)]
    print('Pilot folder:', root)
    print('Python:', sys.executable, sys.version.split()[0])
    if sys.version_info < (3, 10):
        print('WARNING: the factory needs Python 3.10 or newer (GETTING_STARTED.md).')
    ok, detail = preflight(snap, outbox)
    print(('PASS ' if ok else 'FAIL ') + 'memory server starts and lists both tools' + ('' if ok else f'  ({detail})'))
    if not ok:
        print('\nPILOT FAILED before the agent run: the CLI would report this server as CONNECTION_CLOSED.')
        print('Kept for inspection:', root)
        return 1
    print('Running:', ' '.join(argv))
    code = subprocess.run(argv, cwd=work).returncode

    checks = []
    checks.append(('agent_bridge exited 0', code == 0, f'exit {code}'))
    written = work / 'pilot-result.txt'
    got = written.read_text(encoding='utf-8').strip() if written.is_file() else ''
    checks.append(('RecallMemory: codeword recalled', got == codeword, f'expected {codeword}, file has {got!r}'))
    proposals = sorted(outbox.glob('*.json'))
    checks.append(('RecordMemory: proposal in outbox', bool(proposals), f'{len(proposals)} file(s)'))
    valid = False
    detail = 'no proposal'
    if proposals:
        try:
            data = json.loads(proposals[0].read_text(encoding='utf-8'))
            meta, _ = pm.proposal_meta(data, 'agent:builder:PILOT-1', pm.now_iso())
            valid, detail = True, f"name={meta['name']}"
        except Exception as exc:  # report, do not crash
            detail = f'{type(exc).__name__}: {exc}'
    checks.append(('proposal passes controller validation', valid, detail))
    transcript = out / 'result.transcript.jsonl'
    if a.provider == 'claude':
        text = transcript.read_text(encoding='utf-8') if transcript.is_file() else ''
        for tool in ('RecallMemory', 'RecordMemory'):
            name = f'mcp__factory_memory__{tool}'
            checks.append((f'transcript shows {name}', f'"name":"{name}"' in text.replace(' ', ''),
                           'transcript ' + ('found' if text else 'missing')))
    evidence = out / 'result.routing.json'
    if evidence.is_file():
        ev = json.loads(evidence.read_text(encoding='utf-8'))
        print('Routing evidence: outcome=%s served=%s grants=%s' % (
            ev.get('outcome'), ev.get('served_models'), ev.get('tool_grants')))

    print()
    ok = True
    for label, passed, info in checks:
        ok &= passed
        print(('PASS ' if passed else 'FAIL ') + label + ('' if passed else f'  ({info})'))
    print('\nPILOT ' + ('PASSED' if ok else 'FAILED'))
    if not a.keep and ok:
        import shutil
        shutil.rmtree(root, ignore_errors=True)
    else:
        print('Kept for inspection:', root)
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
