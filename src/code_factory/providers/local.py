"""A local model (Ollama, vLLM, llama.cpp) as the coding agent, run through the Codex CLI.

Codex is the agent harness: it reads files, edits them in its sandbox and runs the granted
commands. Only the model is local. The bridge points Codex at an OpenAI-compatible server with
``-c`` overrides (a ``factory_local`` model provider using the Responses API), so nothing in the
user's ``~/.codex/config.toml`` is needed or read, and no OpenAI login is used. Ollama, vLLM and
llama.cpp's ``llama-server`` all serve ``/v1/responses`` and ``/v1/models``.

Under strict routing the bridge first asks the server's ``/v1/models`` whether it serves the
requested model, and refuses the run if not. Codex reports no per-run model usage, so evidence
records ``served_models_verified: false`` as it does for Codex, plus the endpoint and that check.
"""
import ipaddress
import json
import os
import urllib.error
import urllib.parse
import re
import urllib.request

from code_factory.providers.codex import CODEX_EFFORTS, CODEX_OVERFLOW, Codex
from code_factory.providers.common import RoutingError

DEFAULT_BASE_URL = 'http://localhost:11434/v1'   # Ollama's OpenAI-compatible endpoint
PROVIDER_ID = 'factory_local'                      # the Codex model-provider id the bridge defines per run
API_KEY_ENV = 'FACTORY_LOCAL_API_KEY'              # optional: a server started with an API key (vllm --api-key)
MODELS_TIMEOUT_SECONDS = 10
MODELS_MAX_BYTES = 1024 * 1024
# How each server reports a prompt past the model's context (Codex's own marker, vLLM, llama.cpp).
# Ollama truncates instead of failing, so give it a large enough context (docs/LOCAL_MODELS.md).
LOCAL_OVERFLOW = re.compile(CODEX_OVERFLOW.pattern + r'|maximum context length|exceeds the available context size',
                            re.IGNORECASE)


def check_base_url(url):
    """The endpoint as given, without a trailing slash; ValueError for anything but a plain http(s) URL."""
    parts = urllib.parse.urlsplit(url or '')
    if parts.scheme not in ('http', 'https') or not parts.hostname:
        raise ValueError(f'--base-url must be an http:// or https:// URL, e.g. {DEFAULT_BASE_URL}')
    if parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError('--base-url must not carry credentials, a query or a fragment; '
                         f'put an API key in {API_KEY_ENV}')
    if any(ch.isspace() or ch in '"\\' for ch in url):
        raise ValueError('--base-url must not contain spaces, quotes or backslashes')
    return url.rstrip('/')


def is_loopback(url):
    host = urllib.parse.urlsplit(url).hostname or ''
    if host == 'localhost':
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def served_model_ids(base_url, api_key=None):
    """The model ids the server lists at ``{base_url}/models`` (OpenAI format: {"data": [{"id": ...}]})."""
    request = urllib.request.Request(base_url + '/models', headers={'Accept': 'application/json'})
    if api_key:
        request.add_header('Authorization', 'Bearer ' + api_key)
    # A proxy set for the internet must not intercept a server on this machine.
    handlers = [urllib.request.ProxyHandler({})] if is_loopback(base_url) else []
    opener = urllib.request.build_opener(*handlers)
    try:
        with opener.open(request, timeout=MODELS_TIMEOUT_SECONDS) as response:
            body = response.read(MODELS_MAX_BYTES + 1)
    except (urllib.error.URLError, OSError) as exc:
        raise RoutingError(f'the local model server at {base_url} did not answer /models ({exc}); '
                           'is it running?') from None
    if len(body) > MODELS_MAX_BYTES:
        raise RoutingError(f'{base_url}/models answered with more than {MODELS_MAX_BYTES} bytes')
    try:
        data = json.loads(body.decode('utf-8'))
        ids = [str(m['id']) for m in data['data'] if isinstance(m, dict) and 'id' in m]
    except (ValueError, KeyError, TypeError):
        raise RoutingError(f'{base_url}/models did not return an OpenAI-style model list') from None
    return ids


def local_provider_config(base_url, env):
    """Codex ``-c`` overrides that define and select the local model provider for this run only."""
    keys = {'name': 'Local model', 'base_url': base_url, 'wire_api': 'responses'}
    if env.get(API_KEY_ENV):
        keys['env_key'] = API_KEY_ENV
    out = ['-c', f'model_provider={json.dumps(PROVIDER_ID)}']
    for key, value in keys.items():
        out += ['-c', f'model_providers.{PROVIDER_ID}.{key}={json.dumps(value)}']
    return out


class Local(Codex):
    name, label = 'local', 'Local model'
    auth_keys = frozenset({API_KEY_ENV})
    # A local server needs no login file: the reviewer profile gets an empty CODEX_HOME.
    config_env, config_default, credential_name = 'CODEX_HOME', '.codex', None
    reports_served_models = False

    def check_request(self, a):
        if a.effort not in CODEX_EFFORTS:
            raise RoutingError(f'effort {a.effort!r} is not supported for local ({", ".join(CODEX_EFFORTS)})')
        if not a.model or any(ch.isspace() or ch in '"\\' for ch in a.model) or a.model.startswith('-'):
            raise RoutingError(f'model {a.model!r} is not an explicit model id')

    def missing_login_warning(self, source, env):
        return None

    def overflow(self, data):
        found = LOCAL_OVERFLOW.search(data) if isinstance(data, str) else None
        return found.group(0)[:200] if found else None

    def codex_args(self, a, env):
        return local_provider_config(a.base_url, os.environ if env is None else env)

    def execute(self, a, prompt, env, evidence, mcp_folder):
        if evidence is not None:
            key = (os.environ if env is None else env).get(API_KEY_ENV)
            ids = served_model_ids(a.base_url, key)
            evidence['local_endpoint'] = {'base_url': a.base_url, 'loopback': is_loopback(a.base_url),
                                          'api_key_used': bool(key), 'model_listed': a.model in ids}
            if a.model not in ids:
                raise RoutingError(f'{a.base_url} does not serve model {a.model!r} (it lists: '
                                   f'{", ".join(sorted(ids)[:20]) or "none"})')
        return super().execute(a, prompt, env, evidence, mcp_folder)
