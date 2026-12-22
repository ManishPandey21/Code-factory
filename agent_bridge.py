#!/usr/bin/env python3
"""Normalize final review JSON from local authenticated Claude/Codex CLIs.

No embedded credentials, SDK, provider API or permission bypass. Reviewer runs
receive a disposable home/config/cache and only provider authentication material,
never user settings, plugins, history or memory. This is context hygiene, not an
OS security boundary: same-user processes can still access host files. Desktop
keychain authentication (especially Claude on macOS) may not work in this profile;
run a live authenticated pilot before adoption. Only fake-CLI tests have run here.

0.3.4 strict routing (``--strict-routing``, written by configurations that pin models): the
requested model must be a full model id (no alias another variable could remap), ``--effort`` is
required and validated (the Claude CLI itself accepts unknown effort names silently), the effort is
passed both as ``--effort`` and as ``CLAUDE_CODE_EFFORT_LEVEL`` (which the CLI lets override the
flag), model fallback is disabled, a settings ``maxEffortLevel`` below the request refuses the run
instead of being clamped silently, the model that actually served the run must be the requested
one, and a routing evidence file records what was requested and what happened (never credentials).
"""
import argparse
import contextlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

from agent_skills import safe_command

EFFORTS = ('low', 'medium', 'high', 'xhigh', 'max')   # Claude Code CLI `--effort` levels, in order
CODEX_EFFORTS = ('low', 'medium', 'high')             # Codex model_reasoning_effort values used here
FULL_CLAUDE_ID = re.compile(r'claude-(?:[a-z]+(?:-[0-9]+)+|[0-9]+(?:-[0-9]+)*-[a-z]+-[0-9]{8})')
# Variables that could change which model or effort a strict run uses. They are removed (or, for
# the effort level, set explicitly) so the requested pair is the effective one.
MODEL_OVERRIDES = ('ANTHROPIC_MODEL', 'ANTHROPIC_DEFAULT_OPUS_MODEL', 'ANTHROPIC_DEFAULT_SONNET_MODEL',
                   'ANTHROPIC_DEFAULT_HAIKU_MODEL', 'ANTHROPIC_DEFAULT_FABLE_MODEL', 'ANTHROPIC_SMALL_FAST_MODEL',
                   'CLAUDE_CODE_SUBAGENT_MODEL', 'CLAUDE_CODE_SUBAGENT_EFFORT')
# What reviewer_environment copies into a fresh reviewer profile (docs/CONFIGURATION.md).
PLATFORM_KEYS = frozenset({'PATH', 'SYSTEMROOT', 'WINDIR', 'COMSPEC', 'PATHEXT', 'LANG', 'LC_ALL', 'LC_CTYPE', 'TZ'})
# Network reachability is host configuration, not builder context: without these a
# reviewer behind a corporate proxy/private CA cannot reach its provider. Matched case-blind.
NETWORK_KEYS = frozenset({'HTTPS_PROXY', 'HTTP_PROXY', 'NO_PROXY', 'ALL_PROXY', 'SSL_CERT_FILE',
                          'SSL_CERT_DIR', 'NODE_EXTRA_CA_CERTS', 'REQUESTS_CA_BUNDLE'})
AUTH_KEYS = {'codex': frozenset({'OPENAI_API_KEY', 'CODEX_API_KEY'}),
             'claude': frozenset({'ANTHROPIC_API_KEY', 'CLAUDE_CODE_OAUTH_TOKEN'})}


class RoutingError(ValueError):
    """The requested model/effort cannot be honoured exactly; the run must not proceed."""


def resolve_cli(name, env=None):
    """Full path of an agent CLI, so Windows npm shims (claude.cmd, codex.cmd) launch without a shell.

    subprocess without a shell finds only .exe files on Windows; shutil.which also honours PATHEXT.
    Falls back to the bare name, so a missing CLI still fails with the usual FileNotFoundError.
    """
    path = (env if env is not None else os.environ).get('PATH')
    return shutil.which(name, path=path) or name


def settings_files(cwd, env):
    """Settings files the Claude CLI reads for this run, most general first."""
    config = Path(env.get('CLAUDE_CONFIG_DIR') or Path(env.get('HOME', str(Path.home()))) / '.claude')
    files = [Path('/etc/claude-code/managed-settings.json'),
             Path('/Library/Application Support/ClaudeCode/managed-settings.json'),
             config / 'settings.json', cwd / '.claude' / 'settings.json', cwd / '.claude' / 'settings.local.json']
    return [f for f in files if f.is_file()]


def effort_caps(cwd, env):
    caps = []
    for f in settings_files(cwd, env):
        try:
            data = json.loads(f.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            raise RoutingError(f'cannot read Claude settings file {f} to check effort caps')
        if isinstance(data, dict) and data.get('maxEffortLevel') is not None:
            caps.append({'file': str(f), 'maxEffortLevel': data['maxEffortLevel']})
    return caps


def strict_claude_env(base, effort):
    env = dict(os.environ if base is None else base)
    removed = sorted(k for k in MODEL_OVERRIDES if k in env)
    for key in removed:
        del env[key]
    env['CLAUDE_CODE_EFFORT_LEVEL'] = effort      # the CLI lets this override --effort: make them equal
    env['CLAUDE_CODE_NO_MODEL_FALLBACK'] = '1'
    return env, removed


def served_models(envelope):
    usage = envelope.get('modelUsage')
    if not isinstance(usage, dict):
        return {}
    keep = ('inputTokens', 'outputTokens', 'cacheReadInputTokens', 'cacheCreationInputTokens', 'costUSD')
    return {str(m): {k: v.get(k) for k in keep if isinstance(v, dict) and k in v} for m, v in usage.items()}


def check_served(requested, served):
    if requested not in served:
        raise RoutingError(f'requested model {requested} did not serve this run (served: {sorted(served) or "none"}); '
                           'refusing a substituted or fallback model')
    mine = served[requested].get('outputTokens') or 0
    for model, usage in served.items():
        if model != requested and (usage.get('outputTokens') or 0) > mine:
            raise RoutingError(f'model {model} produced more output than the requested {requested}; '
                               'treating it as a silent substitution')


def write_evidence(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as stream:
        stream.write(json.dumps(data, indent=2, sort_keys=True) + '\n')


@contextlib.contextmanager
def reviewer_environment(provider):
    """Keep the entire CLI lifetime inside a new, nonpersistent user profile."""
    platform_keys = set(PLATFORM_KEYS) | {k for k in os.environ if k.upper() in NETWORK_KEYS}
    auth_keys = AUTH_KEYS['codex' if provider == 'codex' else 'claude']
    env = {key: value for key, value in os.environ.items()
           if key in platform_keys | auth_keys}
    source_home = Path.home()
    source_config = Path(os.environ.get(
        'CODEX_HOME' if provider == 'codex' else 'CLAUDE_CONFIG_DIR',
        str(source_home / ('.codex' if provider == 'codex' else '.claude'))))
    with tempfile.TemporaryDirectory(prefix='infra-cold-profile-') as tmp:
        home = Path(tmp)
        paths = {'HOME': home, 'USERPROFILE': home,
                 'CODEX_HOME': home / '.codex', 'CLAUDE_CONFIG_DIR': home / '.claude',
                 'XDG_CONFIG_HOME': home / '.config', 'XDG_CACHE_HOME': home / '.cache',
                 'XDG_STATE_HOME': home / '.state', 'XDG_DATA_HOME': home / '.local/share',
                 'TMP': home / 'tmp', 'TEMP': home / 'tmp', 'TMPDIR': home / 'tmp'}
        for key, path in paths.items():
            path.mkdir(mode=0o700, parents=True, exist_ok=True)
            env[key] = str(path)
        credential_name = 'auth.json' if provider == 'codex' else '.credentials.json'
        source = source_config / credential_name
        if source.is_symlink():
            raise ValueError('Reviewer credential file must not be a symlink')
        copied = target = None
        if provider == 'claude' and not source.exists() and not (auth_keys & set(env)):
            # macOS keeps a claude.ai login in the Keychain, which this fresh profile cannot reach.
            print('agent_bridge: warning: no Claude login reaches the reviewer profile (no '
                  f'{source}, ANTHROPIC_API_KEY or CLAUDE_CODE_OAUTH_TOKEN); the reviewer will be signed '
                  'out. On macOS run `claude setup-token` and export CLAUDE_CODE_OAUTH_TOKEN.', file=sys.stderr)
        if source.exists():
            if not source.is_file():
                raise ValueError('Reviewer credential path must be a regular file')
            target = paths['CODEX_HOME' if provider == 'codex' else 'CLAUDE_CONFIG_DIR'] / credential_name
            copied = source.read_bytes()
            fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, 'wb') as stream:
                stream.write(copied)
        try:
            yield env
        finally:
            if copied is not None:
                persist_refreshed_credential(source, target, copied)


def report_cli_failure(provider, returncode, envelope, stdout):
    """Put what a failed CLI said into the run log; stdout is otherwise only parsed, never logged."""
    said = envelope.get('result') if isinstance(envelope, dict) else None
    if not isinstance(said, str) or not said.strip():
        said = (stdout or '').strip()[-1500:]
    print(f'agent_bridge: {provider} exited {returncode}: ' + (said.strip() or '(no output)'), file=sys.stderr)


def persist_refreshed_credential(source, target, copied):
    """Do not strand a rotated login in the disposable profile.

    OAuth refresh tokens are single-use. If the CLI refreshed inside the temporary
    profile and that file were simply deleted, the owner's real login would hold a
    spent refresh token and be signed out later. Write the refreshed file back, but
    only when the original is byte-identical to what was copied; otherwise another
    session refreshed concurrently and overwriting would discard the newer login.
    """
    try:
        if target.is_symlink() or not target.is_file():
            return
        refreshed = target.read_bytes()
        if refreshed == copied:
            return
        if not isinstance(json.loads(refreshed.decode('utf-8')), dict):
            raise ValueError('refreshed credential is not a JSON object')
        if source.is_symlink() or not source.is_file() or source.read_bytes() != copied:
            print('agent_bridge: WARNING: the reviewer CLI refreshed its login while the original credential '
                  'file also changed; nothing was overwritten. If a CLI later reports an expired or reused '
                  'token, sign in again. Use a dedicated reviewer token to avoid this.', file=sys.stderr)
            return
        staging = source.with_name(source.name + '.factory-refresh-' + str(os.getpid()))
        fd = os.open(staging, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(refreshed)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(staging, source)
        finally:
            if staging.exists():
                staging.unlink()
    except (OSError, ValueError) as exc:
        print('agent_bridge: WARNING: could not persist a refreshed reviewer credential: ' + str(exc), file=sys.stderr)


CLAUDE_OVERFLOW = re.compile(r'prompt is too long|context.{0,20}(?:length|window)', re.IGNORECASE)
CODEX_OVERFLOW = re.compile(r'context_length_exceeded', re.IGNORECASE)
OVERFLOW_EXIT = 3
CODEX_TAIL_BYTES = 64 * 1024     # kept from the end of Codex output
CODEX_MATCH_BYTES = 4 * 1024     # only the last few KB are searched for an overflow


def overflow_match(provider, data):
    """Text that shows a context overflow, or None. Claude: the result envelope dict; Codex: output str."""
    if provider == 'codex':
        found = CODEX_OVERFLOW.search(data) if isinstance(data, str) else None
    else:
        text = data.get('result') if isinstance(data, dict) else None
        found = CLAUDE_OVERFLOW.search(text) if isinstance(text, str) else None
    return found.group(0)[:200] if found else None


def stream_output(args, prompt, env):
    """Run a CLI with stderr merged into stdout, copying its raw bytes to our stdout as they arrive
    (the factory's log). The prompt is fed from a thread so neither pipe can deadlock.
    Returns (exit code, the last CODEX_TAIL_BYTES of output)."""
    sys.stdout.flush()
    out = sys.stdout.buffer
    tail = bytearray()
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          env=env) as proc:
        def feed():
            with contextlib.suppress(OSError):    # the CLI may exit without reading everything
                proc.stdin.write(prompt)
            with contextlib.suppress(OSError):
                proc.stdin.close()
        writer = threading.Thread(target=feed, daemon=True)
        writer.start()
        while True:
            chunk = proc.stdout.read1(65536)
            if not chunk:
                break
            out.write(chunk)
            out.flush()
            tail += chunk
            del tail[:-CODEX_TAIL_BYTES]
        writer.join()
        returncode = proc.wait()
    return returncode, bytes(tail)


def overflow_path(a):
    return a.result_file.with_name(a.result_file.stem + '.overflow.json')


def write_overflow(a, matched):
    fd = os.open(overflow_path(a), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as stream:
        stream.write(json.dumps({'schema': 1, 'provider': a.provider, 'matched': matched[:200]}))
    a.overflow_confirmed = True
    return OVERFLOW_EXIT


def bridge_exit_code(a, code):
    """The bridge's own exit code. 3 means a confirmed overflow (marker written) and nothing else:
    a CLI that exits 3 for an unrelated reason is reported as a plain failure (1)."""
    if code == OVERFLOW_EXIT and not getattr(a, 'overflow_confirmed', False):
        return 1
    return code


def validate_grants(a):
    """Grants are exact: plain command words only, absolute existing folders only."""
    if a.mode == 'compactor' and (a.allow_command or a.read_dir):
        raise ValueError('the compactor gets no tool grants: --allow-command and --read-dir are refused')
    if a.allow_command and a.mode != 'builder':
        raise ValueError('--allow-command is for builders only; reviewers stay read only')
    for prefix in a.allow_command:
        if not safe_command(prefix):
            raise ValueError(f'Unsafe --allow-command {prefix!r}: plain words only, no shell operators, quotes, '
                             'globs, shells or code flags')
    for folder in a.read_dir:
        if not folder.is_absolute() or folder.is_symlink() or not folder.is_dir():
            raise ValueError(f'--read-dir must be an existing absolute folder: {folder}')
    if (a.memory_snapshot is None) != (a.memory_outbox is None):
        raise ValueError('--memory-snapshot and --memory-outbox go together')
    if a.memory_snapshot is not None:
        if a.mode != 'builder':
            raise ValueError('memory tools are for builders only; reviewers judge the candidate cold')
        if (not a.memory_snapshot.is_absolute() or a.memory_snapshot.is_symlink()
                or not a.memory_snapshot.is_file()):
            raise ValueError(f'--memory-snapshot must be an existing absolute file: {a.memory_snapshot}')
        if not a.memory_outbox.is_absolute() or a.memory_outbox.is_symlink() or not a.memory_outbox.is_dir():
            raise ValueError(f'--memory-outbox must be an existing absolute folder: {a.memory_outbox}')
    if (a.skill_catalog is None) != (a.skill_outbox is None):
        raise ValueError('--skill-catalog and --skill-outbox go together')
    if a.skill_catalog is not None:
        if a.mode != 'builder':
            raise ValueError('on-demand skills are for builders only')
        if not a.skill_catalog.is_absolute() or a.skill_catalog.is_symlink() or not a.skill_catalog.is_file():
            raise ValueError(f'--skill-catalog must be an existing absolute file: {a.skill_catalog}')
        if not a.skill_outbox.is_absolute() or a.skill_outbox.is_symlink() or not a.skill_outbox.is_dir():
            raise ValueError(f'--skill-outbox must be an existing absolute folder: {a.skill_outbox}')


MEMORY_SERVER = 'factory_memory'
MEMORY_TOOLS = ('RecallMemory', 'RecordMemory')


def memory_server(a):
    """The command that starts this run's memory MCP server (see memory_mcp.py)."""
    script = Path(__file__).resolve().with_name('memory_mcp.py')
    return sys.executable, [str(script), '--snapshot', str(a.memory_snapshot), '--outbox', str(a.memory_outbox)]


MEMORY_PREFLIGHT_SECONDS = 30
SKILL_SERVER = 'factory_skills'
SKILL_TOOLS = ('Skill', 'SkillTool')


def skill_server(a):
    """The command that starts this run's on-demand skill MCP server (see skill_mcp.py)."""
    script = Path(__file__).resolve().with_name('skill_mcp.py')
    return sys.executable, [str(script), '--catalog', str(a.skill_catalog), '--outbox', str(a.skill_outbox)]


def mcp_servers(a):
    """Every MCP server this run gets, by name: (command, args)."""
    out = {}
    if a.memory_snapshot is not None:
        out[MEMORY_SERVER] = memory_server(a)
    if a.skill_catalog is not None:
        out[SKILL_SERVER] = skill_server(a)
    return out


def check_memory_server(a):
    check_server(memory_server(a), MEMORY_TOOLS, 'memory')


def check_server(server, expected, label):
    """Start this run's memory server once, as the CLI will, and require both tools.

    A server that dies at start (bad snapshot, an interpreter too old for its imports) reaches the
    CLI only as "CONNECTION_CLOSED", and the builder then runs without memory while the run still
    looks fine. Refuse the run instead, with the server's own error.
    """
    command, args = server
    msgs = [{'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
             'params': {'protocolVersion': '2025-06-18', 'capabilities': {},
                        'clientInfo': {'name': 'agent_bridge', 'version': '1'}}},
            {'jsonrpc': '2.0', 'method': 'notifications/initialized'},
            {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'}]
    try:
        proc = subprocess.run([command, *args], input=''.join(json.dumps(m) + '\n' for m in msgs),
                              capture_output=True, text=True, encoding='utf-8', timeout=MEMORY_PREFLIGHT_SECONDS)
    except subprocess.TimeoutExpired:
        raise ValueError(f'{label} server did not start: no answer within {MEMORY_PREFLIGHT_SECONDS} s') from None
    tools = []
    for line in proc.stdout.splitlines():
        with contextlib.suppress(ValueError, AttributeError, TypeError):
            msg = json.loads(line)
            if msg.get('id') == 2:
                tools = sorted(t.get('name') for t in msg['result']['tools'])
    if tools != sorted(expected):
        err = [line for line in proc.stderr.strip().splitlines() if line.strip()]
        raise ValueError(f'{label} server did not start (exit {proc.returncode}): '
                         + (' | '.join(err[-3:]) if err else f'it listed tools {tools}'))


def claude_memory_status(stdout, server=MEMORY_SERVER):
    """An MCP server's status (factory_memory by default) in a Claude stream-json init message, or None."""
    for line in stdout.splitlines():
        with contextlib.suppress(ValueError):
            item = json.loads(line)
            if isinstance(item, dict) and item.get('type') == 'system' and item.get('subtype') == 'init':
                for entry in item.get('mcp_servers') or []:
                    if isinstance(entry, dict) and entry.get('name') == server:
                        return str(entry.get('status'))
                return None
    return None


def claude_memory_config(a, folder):
    servers = {name: {'type': 'stdio', 'command': command, 'args': args}
               for name, (command, args) in mcp_servers(a).items()}
    path = Path(folder) / 'factory-memory-mcp.json'
    path.write_text(json.dumps({'mcpServers': servers}), encoding='utf-8')
    return ['--mcp-config', str(path), '--strict-mcp-config']


def codex_memory_config(a):
    out = []
    for name, (command, args) in mcp_servers(a).items():
        # JSON strings and arrays are valid TOML values, so -c takes them as they are.
        out += ['-c', f'mcp_servers.{name}.command={json.dumps(command)}',
                '-c', f'mcp_servers.{name}.args={json.dumps(args)}']
    return out


def read_rule(folder):
    """Claude Code permission rule granting read-only access to a folder tree.

    Absolute paths take a leading `//`; Windows drives are written `//c/...`.
    """
    path = Path(folder).resolve()
    posix = path.as_posix()
    if path.drive:
        posix = '/' + path.drive[0].lower() + posix[len(path.drive):]
    return 'Read(/' + posix.rstrip('/') + '/**)'


def claude_tool_rules(a):
    rules = [read_rule(d) for d in a.read_dir] + [f'Bash({c}:*)' for c in a.allow_command]
    if a.memory_snapshot is not None:
        rules += [f'mcp__{MEMORY_SERVER}__{tool}' for tool in MEMORY_TOOLS]
    if a.skill_catalog is not None:
        rules += [f'mcp__{SKILL_SERVER}__{tool}' for tool in SKILL_TOOLS]
    return rules


def parse_review(text):
    text = text.strip()
    if text.startswith('```'):
        parts = text.splitlines()
        if len(parts) < 3 or parts[-1].strip() != '```':
            raise ValueError('Incomplete fenced review JSON')
        text = '\n'.join(parts[1:-1])
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError('Review result must be a JSON object')
    return data


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--provider', required=True, choices=['claude', 'codex'])
    p.add_argument('--mode', required=True, choices=['builder', 'reviewer', 'compactor'])
    p.add_argument('--model', required=True)
    p.add_argument('--prompt-file', required=True, type=Path)
    p.add_argument('--result-file', required=True, type=Path)
    p.add_argument('--effort', choices=EFFORTS, help='reasoning effort (required with --strict-routing)')
    p.add_argument('--strict-routing', action='store_true',
                   help='pinned model id + explicit effort, no fallback, served-model check, routing evidence')
    p.add_argument('--evidence-file', type=Path,
                   help='routing evidence path (default: <result-file stem>.routing.json beside it)')
    p.add_argument('--read-dir', action='append', type=Path, default=[],
                   help='folder the agent may read (never write), e.g. a skill folder; repeatable')
    p.add_argument('--allow-command', action='append', default=[],
                   help='builder only: shell command prefix the agent may run, e.g. "python3 -m pytest"; repeatable')
    p.add_argument('--memory-snapshot', type=Path,
                   help='builder only: project-memory snapshot for the RecallMemory/RecordMemory tools')
    p.add_argument('--memory-outbox', type=Path,
                   help='builder only: folder where RecordMemory proposals are written for the controller')
    p.add_argument('--skill-catalog', type=Path,
                   help='builder only: on-demand skill catalog for the Skill/SkillTool tools')
    p.add_argument('--skill-outbox', type=Path,
                   help='builder only: folder where the skill server logs invocations for the controller')
    a = p.parse_args()
    validate_grants(a)
    if a.result_file.exists() or a.result_file.is_symlink():
        raise ValueError('Result path already exists; stale evidence cannot be reused')
    marker = overflow_path(a)
    if marker.exists() or marker.is_symlink():
        raise ValueError('Overflow marker path already exists; stale evidence cannot be reused')
    if not a.strict_routing:
        return bridge_exit_code(a, run(a, None))
    evidence_path = a.evidence_file or a.result_file.with_name(a.result_file.stem + '.routing.json')
    if evidence_path.exists() or evidence_path.is_symlink():
        raise ValueError('Routing evidence path already exists; stale evidence cannot be reused')
    evidence = {'schema': 1, 'provider': a.provider, 'mode': a.mode, 'requested_model': a.model,
                'requested_effort': a.effort, 'started_at': time.time(), 'outcome': 'error',
                'tool_grants': {'read_dirs': [str(d) for d in a.read_dir], 'commands': list(a.allow_command)}}
    if a.memory_snapshot is not None:
        evidence['tool_grants']['memory_tools'] = list(MEMORY_TOOLS)
    if a.skill_catalog is not None:
        evidence['tool_grants']['skill_tools'] = list(SKILL_TOOLS)
    try:
        if a.effort is None:
            raise RoutingError('--strict-routing requires --effort')
        if a.provider == 'claude' and not FULL_CLAUDE_ID.fullmatch(a.model):
            raise RoutingError(f'model {a.model!r} is not a full Claude model id; aliases can be remapped')
        if a.provider == 'codex' and a.effort not in CODEX_EFFORTS:
            raise RoutingError(f'effort {a.effort!r} is not supported for codex ({", ".join(CODEX_EFFORTS)})')
        code = bridge_exit_code(a, run(a, evidence))
        evidence['exit_code'] = code
        evidence['outcome'] = ('ok' if code == 0 else 'prompt_too_long'
                               if getattr(a, 'overflow_confirmed', False) else 'cli_failed')
        return code
    except (OSError, ValueError) as exc:
        evidence['outcome'] = 'routing_refused' if isinstance(exc, RoutingError) else 'error'
        evidence['error'] = str(exc)
        raise
    finally:
        cli_code = getattr(a, 'cli_exit_code', None)
        if cli_code is not None:
            evidence['cli_exit_code'] = cli_code
        evidence['finished_at'] = time.time()
        write_evidence(evidence_path, evidence)


def run(a, evidence):
    """One agent run. ``evidence`` is None for legacy (non-strict) configurations."""
    if a.prompt_file.is_symlink() or not a.prompt_file.is_file():
        raise ValueError('Prompt must be a regular file, not a symlink')
    prompt_bytes = a.prompt_file.read_bytes()
    prompt = prompt_bytes.decode('utf-8')
    if a.mode == 'reviewer':
        prompt += ('\nTransport override: do not write a result file yourself. Return ONLY the required JSON object '
                   'as your final answer; the local adapter will save it at the designated result path. '
                   'Do not mutate repository files or spawn agents.')
    if a.memory_snapshot is not None:
        check_memory_server(a)
        if evidence is not None:
            evidence['memory_server'] = {'preflight': 'ok'}
    if a.skill_catalog is not None:
        check_server(skill_server(a), SKILL_TOOLS, 'skill')
        if evidence is not None:
            evidence['skill_server'] = {'preflight': 'ok'}
    profile = reviewer_environment(a.provider) if a.mode != 'builder' else contextlib.nullcontext(None)
    with profile as env, tempfile.TemporaryDirectory(prefix='infra-memory-mcp-') as mcp_folder:
        if a.provider == 'codex':
            with tempfile.TemporaryDirectory(prefix='infra-final-') as tmp:
                final = Path(tmp)/'final.txt'
                args = [resolve_cli('codex', env), 'exec', '--ephemeral', '--model', a.model, '--sandbox',
                        'workspace-write' if a.mode == 'builder' else 'read-only',
                        '--output-last-message', str(final), '-']
                if a.memory_snapshot is not None or a.skill_catalog is not None:
                    args[2:2] = codex_memory_config(a)
                if evidence is not None:
                    args[2:2] = ['-c', f'model_reasoning_effort="{a.effort}"']
                    evidence['effort_controls'] = {'codex_config': f'model_reasoning_effort={a.effort}'}
                    # Codex reports no per-run model usage here; the requested pair is recorded as is.
                    evidence['served_models_verified'] = False
                returncode, tail = stream_output(args, prompt.encode('utf-8'), env)
                a.cli_exit_code = returncode
                if returncode:
                    matched = overflow_match('codex', tail[-CODEX_MATCH_BYTES:].decode('utf-8', 'replace'))
                    return write_overflow(a, matched) if matched else returncode
                if final.is_symlink():
                    raise ValueError('CLI result must not be a symlink')
                output = final.read_text(encoding='utf-8')
        else:
            args = [resolve_cli('claude', env), '-p', '--no-session-persistence', '--model', a.model, '--output-format', 'json',
                    '--permission-mode', 'acceptEdits' if a.mode == 'builder' else 'plan']
            transcript = None
            envelope = None
            if evidence is not None:
                env, removed = strict_claude_env(env, a.effort)
                caps = effort_caps(Path.cwd(), env)
                evidence['effort_controls'] = {'flag': a.effort, 'CLAUDE_CODE_EFFORT_LEVEL': a.effort,
                                               'CLAUDE_CODE_NO_MODEL_FALLBACK': '1', 'removed_overrides': removed}
                evidence['settings_effort_caps'] = caps
                for cap in caps:
                    level = cap['maxEffortLevel']
                    if level not in EFFORTS or EFFORTS.index(level) < EFFORTS.index(a.effort):
                        raise RoutingError(f'{cap["file"]} sets maxEffortLevel={level!r}, which would silently '
                                           f'clamp the requested effort {a.effort!r}')
                args += ['--effort', a.effort]
                if a.mode == 'builder':
                    # Keep the builder's full transcript as evidence (stream-json needs --verbose).
                    args[args.index('json')] = 'stream-json'
                    args.append('--verbose')
                    transcript = a.result_file.with_name(a.result_file.stem + '.transcript.jsonl')
            if a.memory_snapshot is not None or a.skill_catalog is not None:
                args += claude_memory_config(a, mcp_folder)
            rules = claude_tool_rules(a)
            if rules:
                # Variadic flag: keep it last so no later option is read as a tool rule.
                args += ['--allowedTools', *rules]
            # Permission modes retain host/tool restrictions; no bypass flags. Never --fallback-model.
            result = subprocess.run(args, input=prompt, text=True, stdout=subprocess.PIPE, env=env, encoding='utf-8')
            a.cli_exit_code = result.returncode   # recorded now: later parsing may raise and evidence still needs it
            if transcript is not None:
                fd = os.open(transcript, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, 'w', encoding='utf-8') as stream:
                    stream.write(result.stdout)
                evidence['transcript'] = str(transcript)
                for line in reversed(result.stdout.splitlines()):
                    with contextlib.suppress(ValueError):
                        item = json.loads(line)
                        if isinstance(item, dict) and item.get('type') == 'result':
                            envelope = item
                            break
                if envelope is None and not result.returncode:
                    raise ValueError('Claude stream ended without a result message')
                if a.memory_snapshot is not None:
                    status = claude_memory_status(result.stdout)
                    evidence['memory_server']['cli_status'] = status
                    if status is not None and status != 'connected':
                        raise ValueError(f'Claude reported {MEMORY_SERVER} status {status!r}: the builder ran '
                                         'without its memory tools')
                if a.skill_catalog is not None:
                    status = claude_memory_status(result.stdout, SKILL_SERVER)
                    evidence['skill_server']['cli_status'] = status
                    if status is not None and status != 'connected':
                        raise ValueError(f'Claude reported {SKILL_SERVER} status {status!r}: the builder ran '
                                         'without its skill tools')
            elif not result.returncode:
                envelope = json.loads(result.stdout)
            else:
                with contextlib.suppress(ValueError):   # best effort: what a failed run reported
                    envelope = json.loads(result.stdout)
            if evidence is not None and isinstance(envelope, dict):
                served = served_models(envelope)
                evidence['served_models'] = served
                for key in ('duration_ms', 'num_turns', 'total_cost_usd', 'is_error', 'stop_reason'):
                    if key in envelope:
                        evidence[key] = envelope[key]
                denials = envelope.get('permission_denials')
                if isinstance(denials, list):
                    evidence['permission_denials'] = [str(d.get('tool_name')) for d in denials if isinstance(d, dict)]
            if result.returncode or (isinstance(envelope, dict) and envelope.get('is_error')):
                matched = overflow_match('claude', envelope)
                if matched:
                    return write_overflow(a, matched)
            if result.returncode:
                report_cli_failure('claude', result.returncode, envelope, result.stdout)
                return result.returncode
            if not isinstance(envelope, dict) or envelope.get('is_error'):
                raise ValueError('Claude returned an error or unsupported envelope')
            if evidence is not None:
                check_served(a.model, evidence['served_models'])
                evidence['served_models_verified'] = True
            output = envelope.get('result')
            if not isinstance(output, str):
                raise ValueError('Claude did not return a textual final result')
    if a.prompt_file.is_symlink() or a.prompt_file.read_bytes() != prompt_bytes:
        raise ValueError('Prompt changed during agent execution')
    data = parse_review(output) if a.mode == 'reviewer' else {'summary': output}
    # Exclusive creation also catches a result planted while the CLI was running.
    fd = os.open(a.result_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as stream:
        stream.write(json.dumps(data, indent=2)+'\n')
    return 0

if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError) as exc:
        print('agent_bridge: '+str(exc), file=sys.stderr)
        sys.exit(2)
