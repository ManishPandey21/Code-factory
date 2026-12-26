"""What every provider shares: the result contract, CLI lookup, streaming, overflow markers, MCP servers."""
import contextlib
from dataclasses import dataclass
import json
import os
import shutil
import subprocess
import sys
import threading

from code_factory import HOME

EFFORTS = ('low', 'medium', 'high', 'xhigh', 'max')   # Claude Code CLI `--effort` levels, in order
OVERFLOW_EXIT = 3
CODEX_TAIL_BYTES = 64 * 1024     # kept from the end of streamed (Codex) output


class RoutingError(ValueError):
    """The requested model/effort cannot be honoured exactly; the run must not proceed."""


@dataclass
class Outcome:
    """What ``Provider.execute`` hands back to the bridge core.

    ``code`` set: the run ended with that exit code (a CLI failure or a confirmed overflow) and
    there is no result. Otherwise ``output`` is the final answer and ``served`` the per-model
    usage the CLI reported, or None when the provider reports none (the core then records
    ``served_models_verified: false``).
    """
    code: int = None
    output: object = None
    served: dict = None


class Provider:
    """One agent CLI. The bridge core (agent_bridge.py) validates grants, builds the reviewer's
    disposable profile, runs the MCP preflights, checks the served model under strict routing,
    writes routing evidence and saves the result; a provider only says how to run its CLI.

    Attributes: ``name`` (the ``--provider`` value), ``label`` (for messages), ``auth_keys``
    (environment variables that carry its login into a reviewer profile), ``config_env`` and
    ``config_default`` (where its config folder is), ``credential_name`` (the login file copied
    into the profile), ``reports_served_models`` and ``is_ai``. A provider with ``is_ai = False``
    (the scripted fixture) runs no model: the core refuses model, effort and routing flags and tool
    grants for it, and always writes routing evidence that says so.
    """
    name = label = config_env = config_default = credential_name = None
    auth_keys = frozenset()
    reports_served_models = False
    is_ai = True

    def check_request(self, a):
        """Under strict routing: raise RoutingError if the model/effort pair cannot be honoured."""

    def missing_login_warning(self, source, env):
        """A warning to print when no login reaches a reviewer profile, or None."""
        return None

    def overflow(self, data):
        """Text that shows a context overflow, or None."""
        raise NotImplementedError

    def execute(self, a, prompt, env, evidence, mcp_folder):
        """Run the CLI once and return an Outcome. ``env`` is None for builders (inherit)."""
        raise NotImplementedError


def resolve_cli(name, env=None):
    """Full path of an agent CLI, so Windows npm shims (claude.cmd, codex.cmd) launch without a shell.

    subprocess without a shell finds only .exe files on Windows; shutil.which also honours PATHEXT.
    Falls back to the bare name, so a missing CLI still fails with the usual FileNotFoundError.
    """
    path = (env if env is not None else os.environ).get('PATH')
    return shutil.which(name, path=path) or name


def report_cli_failure(provider, returncode, envelope, stdout):
    """Put what a failed CLI said into the run log; stdout is otherwise only parsed, never logged."""
    said = envelope.get('result') if isinstance(envelope, dict) else None
    if not isinstance(said, str) or not said.strip():
        said = (stdout or '').strip()[-1500:]
    print(f'agent_bridge: {provider} exited {returncode}: ' + (said.strip() or '(no output)'), file=sys.stderr)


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


MEMORY_SERVER = 'factory_memory'
MEMORY_TOOLS = ('RecallMemory', 'RecordMemory')
SKILL_SERVER = 'factory_skills'
SKILL_TOOLS = ('Skill', 'SkillTool')
BRIDGE_DIR = HOME   # memory_mcp.py and skill_mcp.py are started by their names in the checkout root, like agent_bridge.py


def memory_server(a):
    """The command that starts this run's memory MCP server (see memory_mcp.py)."""
    script = BRIDGE_DIR / 'memory_mcp.py'
    return sys.executable, [str(script), '--snapshot', str(a.memory_snapshot), '--outbox', str(a.memory_outbox)]


def skill_server(a):
    """The command that starts this run's on-demand skill MCP server (see skill_mcp.py)."""
    script = BRIDGE_DIR / 'skill_mcp.py'
    return sys.executable, [str(script), '--catalog', str(a.skill_catalog), '--outbox', str(a.skill_outbox)]


def mcp_servers(a):
    """Every MCP server this run gets, by name: (command, args)."""
    out = {}
    if a.memory_snapshot is not None:
        out[MEMORY_SERVER] = memory_server(a)
    if a.skill_catalog is not None:
        out[SKILL_SERVER] = skill_server(a)
    return out
