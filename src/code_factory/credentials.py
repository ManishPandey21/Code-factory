"""Model logins saved from the dashboard, for agent runs started without them in the environment.

On macOS the Claude CLI keeps a claude.ai login in the Keychain, which a reviewer's fresh profile
(and often the planner and builders started from another terminal) cannot read; the documented
fix was to export ``CLAUDE_CODE_OAUTH_TOKEN`` in the same terminal. This module keeps one saved
login per provider in a per-user file outside every repository, and ``agent_bridge`` puts it into
the run's environment when none of that provider's login variables is set already: a variable set
in the environment always wins.

What can be saved, and the variable each becomes (the names the CLIs document):

* Claude ``oauth_token``: a ``claude setup-token`` subscription token -> ``CLAUDE_CODE_OAUTH_TOKEN``
* Claude ``api_key``: a Claude Console API key -> ``ANTHROPIC_API_KEY``
* Codex ``api_key``: an OpenAI API key -> ``CODEX_API_KEY`` (what ``codex exec`` reads)

A provider holds one saved login: saving another replaces it, so the Claude CLI's own precedence
(an API key beats a setup token) never picks one the operator did not mean.

The file is written with mode 0600 in a 0700 folder, atomically, and never through a symlink.
Nothing here returns, logs or records a saved value: ``status`` reports only which kind is saved
and when. This is a convenience against retyping exports, not a secret store: any process running
as the same user can read the file, as it can read ``~/.claude/.credentials.json``.
"""
from __future__ import annotations
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import tempfile

ENV_PATH = 'CODE_FACTORY_CREDENTIALS'   # overrides where the file lives (tests, unusual setups)
SCHEMA = 1

# provider -> kind -> (environment variable, label shown to the operator)
KINDS = {
    'claude': {'oauth_token': ('CLAUDE_CODE_OAUTH_TOKEN', 'Setup token (claude setup-token)'),
               'api_key': ('ANTHROPIC_API_KEY', 'Claude Console API key')},
    'codex': {'api_key': ('CODEX_API_KEY', 'OpenAI API key')},
}
# Every variable that already carries a provider's login; any of them set means "leave it alone".
# The same names agent_bridge copies into a reviewer's profile (providers/*.py auth_keys).
LOGIN_VARS = {'claude': ('ANTHROPIC_API_KEY', 'CLAUDE_CODE_OAUTH_TOKEN'),
              'codex': ('CODEX_API_KEY', 'OPENAI_API_KEY')}
# Known prefixes, used only to catch a value pasted under the wrong kind.
PREFIXES = {('claude', 'oauth_token'): 'sk-ant-oat', ('claude', 'api_key'): 'sk-ant-api'}
VALUE = re.compile(r'[\x21-\x7e]{20,4096}')   # printable ASCII, no spaces: every key and token format


class CredentialError(ValueError):
    """A request to save or clear a login that cannot be honoured; the message is safe to show."""


def path(env=None):
    env = os.environ if env is None else env
    if env.get(ENV_PATH):
        return Path(env[ENV_PATH])
    if os.name == 'nt' and env.get('APPDATA'):
        return Path(env['APPDATA']) / 'code-factory' / 'credentials.json'
    base = Path(env['XDG_CONFIG_HOME']) if env.get('XDG_CONFIG_HOME') else Path.home() / '.config'
    return base / 'code-factory' / 'credentials.json'


def _load(file):
    if file.is_symlink():
        raise CredentialError(f'{file} is a symlink; refusing to read saved logins through it')
    try:
        data = json.loads(file.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        raise CredentialError(f'{file} is unreadable; remove it and save the login again')
    if not isinstance(data, dict) or data.get('schema') != SCHEMA or not isinstance(data.get('providers'), dict):
        raise CredentialError(f'{file} is not a saved-login file this factory understands')
    out = {}
    for provider, entry in data['providers'].items():
        if (provider in KINDS and isinstance(entry, dict) and entry.get('kind') in KINDS[provider]
                and isinstance(entry.get('value'), str) and VALUE.fullmatch(entry['value'])):
            out[provider] = entry
    return out


def _store(file, providers):
    file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if file.is_symlink():
        raise CredentialError(f'{file} is a symlink; refusing to write saved logins through it')
    fd, tmp = tempfile.mkstemp(prefix='.credentials-', dir=file.parent)
    try:
        os.chmod(tmp, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump({'schema': SCHEMA, 'providers': providers}, stream, indent=2, sort_keys=True)
        os.replace(tmp, file)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def validate(provider, kind, value):
    """The cleaned value, or CredentialError with a message that never repeats the value."""
    if provider not in KINDS:
        raise CredentialError(f'unknown provider {provider!r}; expected one of: {", ".join(KINDS)}')
    if kind not in KINDS[provider]:
        raise CredentialError(f'{provider} takes one of: {", ".join(KINDS[provider])}')
    if not isinstance(value, str):
        raise CredentialError('the key must be text')
    value = value.strip()
    if not VALUE.fullmatch(value):
        raise CredentialError('that does not look like a key or token: expected 20 to 4096 printable '
                              'characters with no spaces')
    for (p, k), prefix in PREFIXES.items():
        if p == provider and k != kind and value.startswith(prefix):
            raise CredentialError(f'that looks like a {KINDS[p][k][1]}, not a {KINDS[provider][kind][1]}; '
                                  'pick the matching type')
    return value


def save(provider, kind, value, env=None):
    value = validate(provider, kind, value)
    file = path(env)
    providers = _load(file)
    providers[provider] = {'kind': kind, 'value': value,
                           'saved_at': datetime.now(timezone.utc).isoformat(timespec='seconds')}
    _store(file, providers)
    return status(env)


def clear(provider, env=None):
    if provider not in KINDS:
        raise CredentialError(f'unknown provider {provider!r}; expected one of: {", ".join(KINDS)}')
    file = path(env)
    providers = _load(file)
    if providers.pop(provider, None) is not None:
        _store(file, providers)
    return status(env)


def status(env=None):
    """What is saved and what the environment already carries, by name only (never a value)."""
    env = os.environ if env is None else env
    file = path(env)
    try:
        saved, problem = _load(file), None
    except CredentialError as exc:
        saved, problem = {}, str(exc)
    out = []
    for provider, kinds in KINDS.items():
        entry = saved.get(provider)
        out.append({
            'provider': provider,
            'kinds': [{'kind': k, 'variable': var, 'label': label} for k, (var, label) in kinds.items()],
            'saved': ({'kind': entry['kind'], 'variable': kinds[entry['kind']][0],
                       'saved_at': entry.get('saved_at') if isinstance(entry.get('saved_at'), str) else None}
                      if entry else None),
            'environment': [v for v in LOGIN_VARS[provider] if env.get(v)],
        })
    return {'file': str(file), 'problem': problem, 'providers': out}


def apply(env, provider):
    """Put the saved login for ``provider`` into ``env`` (a mutable mapping) unless one is set.

    Returns the variable it set, or None. A broken or symlinked file raises CredentialError, but
    only when the environment carries no login, so a stray file never blocks a working setup.
    """
    if provider not in KINDS or any(env.get(v) for v in LOGIN_VARS[provider]):
        return None
    entry = _load(path(env)).get(provider)
    if entry is None:
        return None
    variable = KINDS[provider][entry['kind']][0]
    env[variable] = entry['value']
    return variable
