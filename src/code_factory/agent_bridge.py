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

``--provider local --model ID --base-url URL`` runs the Codex CLI against a local model server
(Ollama, vLLM, llama.cpp; see providers/local.py and docs/LOCAL_MODELS.md). ``--base-url`` defaults
to Ollama's ``http://localhost:11434/v1`` and is refused for every other provider.

``--provider scripted --script FIXTURE`` runs a deterministic fixture instead of an AI CLI (see
providers/scripted.py). It takes no model, effort, routing flag or tool grant, and always writes
routing evidence with ``ai_generated: false`` and model identity and token usage ``not_applicable``.
"""
import argparse
import contextlib
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from code_factory import credentials
from code_factory.agent_skills import safe_command
from code_factory.providers import PROVIDERS
from code_factory.providers.claude import (CLAUDE_OVERFLOW, FULL_CLAUDE_ID, MODEL_OVERRIDES, claude_memory_config,  # noqa: F401 - moved
                              claude_memory_status, claude_tool_rules, effort_caps, read_rule, served_models,
                              settings_files, strict_claude_env)
from code_factory.providers.codex import CODEX_EFFORTS, CODEX_MATCH_BYTES, CODEX_OVERFLOW, codex_memory_config  # noqa: F401 - moved
from code_factory.providers.local import DEFAULT_BASE_URL, check_base_url
from code_factory.providers.common import (CODEX_TAIL_BYTES, EFFORTS, MEMORY_SERVER, MEMORY_TOOLS, OVERFLOW_EXIT, SKILL_SERVER,  # noqa: F401
                              SKILL_TOOLS, RoutingError, mcp_servers, memory_server, overflow_path,
                              report_cli_failure, resolve_cli, skill_server, stream_output, write_overflow)

# What reviewer_environment copies into a fresh reviewer profile (docs/CONFIGURATION.md).
PLATFORM_KEYS = frozenset({'PATH', 'SYSTEMROOT', 'WINDIR', 'COMSPEC', 'PATHEXT', 'LANG', 'LC_ALL', 'LC_CTYPE', 'TZ'})
# Network reachability is host configuration, not builder context: without these a
# reviewer behind a corporate proxy/private CA cannot reach its provider. Matched case-blind.
NETWORK_KEYS = frozenset({'HTTPS_PROXY', 'HTTP_PROXY', 'NO_PROXY', 'ALL_PROXY', 'SSL_CERT_FILE',
                          'SSL_CERT_DIR', 'NODE_EXTRA_CA_CERTS', 'REQUESTS_CA_BUNDLE'})
AUTH_KEYS = {name: p.auth_keys for name, p in PROVIDERS.items()}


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
    p = PROVIDERS[provider]
    auth_keys = p.auth_keys
    env = {key: value for key, value in os.environ.items()
           if key in platform_keys | auth_keys}
    source_home = Path.home()
    source_config = (Path(os.environ.get(p.config_env, str(source_home / p.config_default)))
                     if p.credential_name else None)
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
        if source_config is None:   # a provider with no login (the scripted fixture) gets the bare profile
            yield env
            return
        source = source_config / p.credential_name
        if source.is_symlink():
            raise ValueError('Reviewer credential file must not be a symlink')
        copied = target = None
        warning = p.missing_login_warning(source, env)
        if warning:
            print(warning, file=sys.stderr)
        if source.exists():
            if not source.is_file():
                raise ValueError('Reviewer credential path must be a regular file')
            target = paths[p.config_env] / p.credential_name
            copied = source.read_bytes()
            fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, 'wb') as stream:
                stream.write(copied)
        try:
            yield env
        finally:
            if copied is not None:
                persist_refreshed_credential(source, target, copied)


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


def overflow_match(provider, data):
    """Text that shows a context overflow, or None. Claude: the result envelope dict; Codex: output str."""
    return PROVIDERS[provider].overflow(data)


def bridge_exit_code(a, code):
    """The bridge's own exit code. 3 means a confirmed overflow (marker written) and nothing else:
    a CLI that exits 3 for an unrelated reason is reported as a plain failure (1)."""
    if code == OVERFLOW_EXIT and not getattr(a, 'overflow_confirmed', False):
        return 1
    return code


NOT_APPLICABLE = 'not_applicable'


def sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def validate_provider_flags(a):
    """An AI provider needs a model; the scripted fixture must not claim one, nor tools it cannot honour."""
    if a.provider == 'local':
        a.base_url = check_base_url(a.base_url or DEFAULT_BASE_URL)
    elif a.base_url is not None:
        raise ValueError('--base-url is for --provider local only')
    if PROVIDERS[a.provider].is_ai:
        if a.model is None:
            raise ValueError(f'--model is required for --provider {a.provider}')
        if a.script is not None:
            raise ValueError('--script is for --provider scripted only')
        return
    claimed = [flag for flag, value in (('--model', a.model), ('--effort', a.effort),
                                         ('--strict-routing', a.strict_routing),
                                         ('--allow-command', a.allow_command), ('--read-dir', a.read_dir),
                                         ('--memory-snapshot', a.memory_snapshot),
                                         ('--memory-outbox', a.memory_outbox),
                                         ('--skill-catalog', a.skill_catalog), ('--skill-outbox', a.skill_outbox),
                                         # The receipt always sits where the factory looks for it, so a
                                         # disguised scripted command cannot hide what produced its result.
                                         ('--evidence-file', a.evidence_file)) if value]
    if claimed:
        raise ValueError('a scripted fixture is not an AI model and runs no tools; refusing '
                         + ', '.join(claimed))
    if a.mode == 'compactor':
        raise ValueError('a scripted fixture cannot compact history: --mode compactor is refused')
    script = a.script
    if script is None or not script.is_absolute() or script.is_symlink() or not script.is_file():
        raise ValueError('--provider scripted needs --script, an existing absolute file (not a symlink)')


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


MEMORY_PREFLIGHT_SECONDS = 30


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
    p.add_argument('--provider', required=True, choices=list(PROVIDERS))
    p.add_argument('--mode', required=True, choices=['builder', 'reviewer', 'compactor'])
    p.add_argument('--model', help='model id (required for AI providers; refused for scripted)')
    p.add_argument('--script', type=Path,
                   help='scripted only: the fixture script that stands in for the agent (absolute path)')
    p.add_argument('--base-url',
                   help=f'local only: the model server\'s OpenAI-compatible endpoint (default {DEFAULT_BASE_URL})')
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
    validate_provider_flags(a)
    validate_grants(a)
    if a.result_file.exists() or a.result_file.is_symlink():
        raise ValueError('Result path already exists; stale evidence cannot be reused')
    marker = overflow_path(a)
    if marker.exists() or marker.is_symlink():
        raise ValueError('Overflow marker path already exists; stale evidence cannot be reused')
    is_ai = PROVIDERS[a.provider].is_ai
    if is_ai:
        use_saved_login(a.provider)
    if not a.strict_routing and is_ai:
        return bridge_exit_code(a, run(a, None))
    evidence_path = a.evidence_file or a.result_file.with_name(a.result_file.stem + '.routing.json')
    if evidence_path.exists() or evidence_path.is_symlink():
        raise ValueError('Routing evidence path already exists; stale evidence cannot be reused')
    evidence = {'schema': 1, 'provider': a.provider, 'mode': a.mode, 'requested_model': a.model,
                'requested_effort': a.effort, 'started_at': time.time(), 'outcome': 'error',
                'tool_grants': {'read_dirs': [str(d) for d in a.read_dir], 'commands': list(a.allow_command)}}
    if not is_ai:
        # A scripted run always leaves evidence that says what it was: no model, no tokens, not AI output.
        evidence.update({'ai_generated': False, 'model': NOT_APPLICABLE, 'token_usage': NOT_APPLICABLE,
                         'script': {'path': str(a.script), 'sha256': sha256_file(a.script)}})
    if a.provider == 'local':
        evidence['base_url'] = a.base_url
    if a.memory_snapshot is not None:
        evidence['tool_grants']['memory_tools'] = list(MEMORY_TOOLS)
    if a.skill_catalog is not None:
        evidence['tool_grants']['skill_tools'] = list(SKILL_TOOLS)
    try:
        if is_ai:
            if a.effort is None:
                raise RoutingError('--strict-routing requires --effort')
            PROVIDERS[a.provider].check_request(a)
        code = bridge_exit_code(a, run(a, evidence))
        if not is_ai and sha256_file(a.script) != evidence['script']['sha256']:
            raise ValueError('The scripted fixture changed during the run')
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


def use_saved_login(provider):
    """Fill in the login saved from the dashboard (credentials.py) when the environment has none.

    Set in os.environ, so builders inherit it and reviewer_environment copies it into the fresh
    profile like an exported variable. Only the variable's name is ever printed.
    """
    try:
        variable = credentials.apply(os.environ, provider)
    except credentials.CredentialError as exc:
        print(f'agent_bridge: warning: saved login not used: {exc}', file=sys.stderr)
        return None
    if variable:
        print(f'agent_bridge: using the {provider} login saved in the dashboard ({variable})', file=sys.stderr)
    return variable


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
    provider = PROVIDERS[a.provider]
    with profile as env, tempfile.TemporaryDirectory(prefix='infra-memory-mcp-') as mcp_folder:
        if evidence is not None and not provider.reports_served_models:
            evidence['served_models_verified'] = False
        outcome = provider.execute(a, prompt, env, evidence, mcp_folder)
        if outcome.code is not None:
            return outcome.code
        if evidence is not None and provider.reports_served_models and outcome.served is None:
            raise RoutingError(f'{provider.label} reported no model usage; the served model cannot be checked')
        if evidence is not None and outcome.served is not None:
            # Strict routing stays here, in the core: no provider can skip the served-model check.
            check_served(a.model, outcome.served)
            evidence['served_models_verified'] = True
        output = outcome.output
        if not isinstance(output, str):
            raise ValueError(f'{provider.label} did not return a textual final result')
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
