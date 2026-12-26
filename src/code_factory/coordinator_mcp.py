#!/usr/bin/env python3
"""Stdio MCP server that gives a coordinator session the Agent tool.

``Agent(description, prompt, mode)`` starts one isolated, read-only worker through
``coordinator.run_parallel`` and returns its answer as fenced data. Calls are served on their own
threads, so several Agent calls in one turn run at once, up to ``coordinator.max_workers``.

The server refuses to start below the top level: ``FACTORY_AGENT_DEPTH`` must be smaller than
``coordinator.max_depth``. Workers never get this server (they run in a fresh profile with no MCP
configuration), so they cannot delegate further.

Start it through ``factory.py coordinator --repo R``, which prints the MCP configuration and the
system-prompt segment for the coordinator session.

Protocol: JSON-RPC 2.0, one message per line (MCP stdio transport). Standard library only.
"""
import argparse
import json
import sys
import threading

from code_factory import coordinator
from code_factory.fence import fenced
from code_factory.runtime import FactoryError, config, locations

SERVER = 'factory_coordinator'
PROTOCOL = '2025-06-18'
TOOL = {
    'name': 'Agent',
    'description': ('Delegate one self-contained research or review question to an isolated, read-only worker '
                    'agent. It starts in a clean checkout of the base branch, sees only your prompt, cannot edit '
                    'files or spawn agents, and returns its answer. Put independent questions in separate Agent '
                    'calls in the same turn so they run in parallel. Code changes go through factory tickets.'),
    'inputSchema': {'type': 'object', 'additionalProperties': False, 'required': ['description', 'prompt'],
                    'properties': {'description': {'type': 'string', 'description': 'a 3-8 word label'},
                                   'prompt': {'type': 'string', 'description': 'the full, self-contained task'},
                                   'mode': {'type': 'string', 'enum': list(coordinator.MODES)}}},
}


class Server:
    def __init__(self, repo, runner=None):
        self.repo, self.home = locations(repo)
        self.c = config(self.repo)
        s = coordinator.validate_settings(self.c)
        depth = coordinator.current_depth()
        if depth >= s['max_depth']:
            raise FactoryError(f'agent depth {depth} has reached coordinator.max_depth {s["max_depth"]}')
        self.slots = threading.BoundedSemaphore(s['max_workers'])
        self.runner = runner or coordinator.run_parallel
        self.count = 0
        self.count_lock = threading.Lock()

    def agent(self, args):
        prompt, description = args.get('prompt'), args.get('description', '')
        mode = args.get('mode', 'research')
        with self.count_lock:
            self.count += 1
            tid = f'agent{self.count}'
        task = {'id': tid, 'prompt': prompt, 'mode': mode, 'description': description}
        with self.slots:
            summary = self.runner(self.repo, self.home, self.c, [task], limit=1)
        result = summary['results'][0]
        if not result['ok']:
            return f'Worker {tid} failed: {result.get("error")} (log: {result["log"]})', True
        meta = json.dumps({'confidence': result['confidence'], 'files': result['files'],
                           'seconds': result['seconds'], 'log': result['log']})
        return fenced('worker-answer', result['answer']) + meta, False

    def handle(self, message):
        if not isinstance(message, dict) or message.get('jsonrpc') != '2.0' or not isinstance(message.get('method'), str):
            return error(message.get('id') if isinstance(message, dict) else None, -32600, 'invalid request')
        method, ident = message['method'], message.get('id')
        if 'id' not in message:
            return None
        params = message.get('params') or {}
        if method == 'initialize':
            version = params.get('protocolVersion') if isinstance(params, dict) else None
            return reply(ident, {'protocolVersion': version if isinstance(version, str) and version else PROTOCOL,
                                 'capabilities': {'tools': {'listChanged': False}},
                                 'serverInfo': {'name': SERVER, 'version': '1'}})
        if method == 'ping':
            return reply(ident, {})
        if method == 'tools/list':
            return reply(ident, {'tools': [TOOL]})
        if method == 'tools/call':
            name = params.get('name') if isinstance(params, dict) else None
            args = params.get('arguments') or {} if isinstance(params, dict) else {}
            if name != 'Agent' or not isinstance(args, dict):
                return error(ident, -32602, 'unknown tool or arguments')
            try:
                text, failed = self.agent(args)
            except (OSError, ValueError, FactoryError) as exc:
                text, failed = 'Refused: ' + str(exc), True
            return reply(ident, {'content': [{'type': 'text', 'text': text}], 'isError': failed})
        return error(ident, -32601, 'method not found: ' + method)


def reply(ident, result):
    return {'jsonrpc': '2.0', 'id': ident, 'result': result}


def error(ident, code, text):
    return {'jsonrpc': '2.0', 'id': ident, 'error': {'code': code, 'message': text}}


def serve(server, stdin, stdout):
    """Answer each message; tool calls run on their own threads so they overlap."""
    write = threading.Lock()
    threads = []

    def answer(message):
        out = server.handle(message)
        if out is not None:
            with write:
                stdout.write(json.dumps(out) + '\n')
                stdout.flush()

    for line in stdin:
        if not line.strip():
            continue
        try:
            message = json.loads(line)
        except ValueError:
            with write:
                stdout.write(json.dumps(error(None, -32700, 'parse error')) + '\n')
                stdout.flush()
            continue
        if isinstance(message, dict) and message.get('method') == 'tools/call':
            t = threading.Thread(target=answer, args=(message,), daemon=True)
            t.start()
            threads.append(t)
        else:
            answer(message)
    for t in threads:
        t.join()


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--repo', required=True)
    a = p.parse_args(argv)
    stdin = open(sys.stdin.fileno(), encoding='utf-8', closefd=False)
    stdout = open(sys.stdout.fileno(), 'w', encoding='utf-8', newline='\n', closefd=False)
    serve(Server(a.repo), stdin, stdout)
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, TypeError, FactoryError) as exc:
        print('coordinator_mcp: ' + str(exc), file=sys.stderr)
        sys.exit(2)
