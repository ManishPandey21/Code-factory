"""The Claude Code CLI provider (``claude -p``)."""
import contextlib
import json
import os
from pathlib import Path
import re
import subprocess

from code_factory.providers.common import (EFFORTS, MEMORY_SERVER, MEMORY_TOOLS, SKILL_SERVER, SKILL_TOOLS, Outcome, Provider,
                              RoutingError, mcp_servers, report_cli_failure, resolve_cli, write_overflow)

FULL_CLAUDE_ID = re.compile(r'claude-(?:[a-z]+(?:-[0-9]+)+|[0-9]+(?:-[0-9]+)*-[a-z]+-[0-9]{8})')
# Variables that could change which model or effort a strict run uses. They are removed (or, for
# the effort level, set explicitly) so the requested pair is the effective one.
MODEL_OVERRIDES = ('ANTHROPIC_MODEL', 'ANTHROPIC_DEFAULT_OPUS_MODEL', 'ANTHROPIC_DEFAULT_SONNET_MODEL',
                   'ANTHROPIC_DEFAULT_HAIKU_MODEL', 'ANTHROPIC_DEFAULT_FABLE_MODEL', 'ANTHROPIC_SMALL_FAST_MODEL',
                   'CLAUDE_CODE_SUBAGENT_MODEL', 'CLAUDE_CODE_SUBAGENT_EFFORT')
CLAUDE_OVERFLOW = re.compile(r'prompt is too long|context.{0,20}(?:length|window)', re.IGNORECASE)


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


class Claude(Provider):
    name, label = 'claude', 'Claude'
    auth_keys = frozenset({'ANTHROPIC_API_KEY', 'CLAUDE_CODE_OAUTH_TOKEN'})
    config_env, config_default, credential_name = 'CLAUDE_CONFIG_DIR', '.claude', '.credentials.json'
    reports_served_models = True

    def check_request(self, a):
        if not FULL_CLAUDE_ID.fullmatch(a.model):
            raise RoutingError(f'model {a.model!r} is not a full Claude model id; aliases can be remapped')

    def missing_login_warning(self, source, env):
        if source.exists() or self.auth_keys & set(env):
            return None
        # macOS keeps a claude.ai login in the Keychain, which this fresh profile cannot reach.
        return ('agent_bridge: warning: no Claude login reaches the reviewer profile (no '
                f'{source}, ANTHROPIC_API_KEY or CLAUDE_CODE_OAUTH_TOKEN); the reviewer will be signed '
                'out. On macOS run `claude setup-token` and export CLAUDE_CODE_OAUTH_TOKEN.')

    def overflow(self, data):
        text = data.get('result') if isinstance(data, dict) else None
        found = CLAUDE_OVERFLOW.search(text) if isinstance(text, str) else None
        return found.group(0)[:200] if found else None

    def execute(self, a, prompt, env, evidence, mcp_folder):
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
            matched = self.overflow(envelope)
            if matched:
                return Outcome(code=write_overflow(a, matched))
        if result.returncode:
            report_cli_failure('claude', result.returncode, envelope, result.stdout)
            return Outcome(code=result.returncode)
        if not isinstance(envelope, dict) or envelope.get('is_error'):
            raise ValueError('Claude returned an error or unsupported envelope')
        return Outcome(output=envelope.get('result'),
                       served=evidence['served_models'] if evidence is not None else None)

