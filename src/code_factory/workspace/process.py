"""Owned child processes: bounded command runs, process-group kills and agent invocation."""
from __future__ import annotations
import contextlib
import json
import os
import signal
import subprocess
import threading

from code_factory.core.errors import FactoryError


CLI_SLOTS = threading.BoundedSemaphore(2)


ACTIVE = set()            # child processes owned by this controller


STOP = threading.Event()  # set by SIGINT/SIGTERM; no further commands start


def command(spec, substitutions):
    if not isinstance(spec, dict) or not isinstance(spec.get('argv'), list) or not spec['argv'] or any(not isinstance(x, str) or not x for x in spec['argv']):
        raise FactoryError('Commands require a nonempty argv array')
    args = []
    for arg in spec['argv']:
        for key, value in substitutions.items():
            arg = arg.replace('{' + key + '}', str(value))
        args.append(arg)
    return args


def kill_tree(p):
    if os.name == 'posix':
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    else:
        p.kill()  # Windows descendants need an external Job Object runner.


def interrupt(signum, frame):
    """SIGINT/SIGTERM: stop launching, kill owned process groups, unwind normally.

    Children run in their own sessions, so they never see a terminal Ctrl-C and
    previously outlived a terminated controller. Unwinding releases the lock and
    lets worker threads record BLOCKED instead of leaving stale RUNNING rows.
    """
    STOP.set()
    for p in list(ACTIVE):
        kill_tree(p)
    raise KeyboardInterrupt


def invoke(args, cwd, log, timeout, prompt=None, env=None, split_stderr=False):
    """Run one bounded command. split_stderr keeps machine-read stdout free of
    warnings/notices (stderr goes to <log>.stderr instead of being merged)."""
    with CLI_SLOTS, open(log, 'ab') as out, contextlib.ExitStack() as stack:
        if STOP.is_set():
            raise FactoryError('Interrupted before command start')
        err = stack.enter_context(open(str(log) + '.stderr', 'ab')) if split_stderr else subprocess.STDOUT
        p = subprocess.Popen(args, cwd=cwd, stdin=subprocess.PIPE if prompt is not None else subprocess.DEVNULL,
                             stdout=out, stderr=err, env=env, start_new_session=(os.name == 'posix'))
        ACTIVE.add(p)
        try:
            if STOP.is_set():
                kill_tree(p)
            p.communicate(prompt.encode(encoding='utf-8') if prompt is not None else None, timeout=timeout)
        except BaseException:
            kill_tree(p)
            p.wait()
            raise
        finally:
            ACTIVE.discard(p)
        if STOP.is_set():
            raise FactoryError('Interrupted by termination signal; its process group was killed')
        if p.returncode:
            raise FactoryError(f'Command exited {p.returncode}; see {log}')


class PromptTooLong(FactoryError):
    """The CLI reported that the prompt exceeded its context window (an overflow marker was written)."""


def overflow_marker(result_path):
    return result_path.with_name(result_path.stem + '.overflow.json')


def _valid_overflow_marker(path):
    try:
        if path.is_symlink() or not path.is_file():
            return False
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return False
    return isinstance(data, dict) and data.get('schema') == 1


def run_agent(spec, wt, prompt_path, result_path, log, timeout, prompt, extra=None):
    # Exactly the prompt's UTF-8 bytes on every platform (text mode would write CRLF on Windows), so a recorded
    # sha256 of the prompt matches the retained file.
    marker = overflow_marker(result_path)
    if os.path.lexists(marker):
        raise FactoryError(f'Stale overflow marker: {marker}')
    prompt_path.write_bytes(prompt.encode('utf-8'))
    args = command(spec, {'worktree': wt, 'prompt_file': prompt_path, 'result_file': result_path,
                          'model': spec.get('model', ''), **(extra or {})})
    try:
        invoke(args, wt, log, timeout, prompt if spec.get('stdin_prompt', False) else None)
    except FactoryError:
        if _valid_overflow_marker(marker):
            raise PromptTooLong(f'Prompt too long for {prompt_path.name}') from None
        raise
