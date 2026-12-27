"""The Codex CLI provider (``codex exec``)."""
import json
from pathlib import Path
import re
import tempfile

from code_factory.providers.common import Outcome, Provider, RoutingError, mcp_servers, resolve_cli, stream_output, write_overflow

CODEX_EFFORTS = ('low', 'medium', 'high')             # Codex model_reasoning_effort values used here
CODEX_OVERFLOW = re.compile(r'context_length_exceeded', re.IGNORECASE)
CODEX_MATCH_BYTES = 4 * 1024     # only the last few KB are searched for an overflow


def codex_memory_config(a):
    out = []
    for name, (command, args) in mcp_servers(a).items():
        # JSON strings and arrays are valid TOML values, so -c takes them as they are.
        out += ['-c', f'mcp_servers.{name}.command={json.dumps(command)}',
                '-c', f'mcp_servers.{name}.args={json.dumps(args)}']
    return out


class Codex(Provider):
    name, label = 'codex', 'Codex'
    auth_keys = frozenset({'OPENAI_API_KEY', 'CODEX_API_KEY'})
    config_env, config_default, credential_name = 'CODEX_HOME', '.codex', 'auth.json'
    reports_served_models = False   # Codex reports no per-run model usage here; the requested pair is recorded as is

    def check_request(self, a):
        if a.effort not in CODEX_EFFORTS:
            raise RoutingError(f'effort {a.effort!r} is not supported for codex ({", ".join(CODEX_EFFORTS)})')

    def overflow(self, data):
        found = CODEX_OVERFLOW.search(data) if isinstance(data, str) else None
        return found.group(0)[:200] if found else None

    def codex_args(self, a, env):
        """Extra ``-c`` overrides this provider needs (the local provider points Codex at its server)."""
        return []

    def execute(self, a, prompt, env, evidence, mcp_folder):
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
            args[2:2] = self.codex_args(a, env)
            returncode, tail = stream_output(args, prompt.encode('utf-8'), env)
            a.cli_exit_code = returncode
            if returncode:
                matched = self.overflow(tail[-CODEX_MATCH_BYTES:].decode('utf-8', 'replace'))
                return Outcome(code=write_overflow(a, matched) if matched else returncode)
            if final.is_symlink():
                raise ValueError('CLI result must not be a symlink')
            return Outcome(output=final.read_text(encoding='utf-8'))
