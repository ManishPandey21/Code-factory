"""The scripted provider: a deterministic fixture script stands in for an agent. It is not an AI model.

Used to prove a project's tickets, verification, review, risk and approval gates end to end
without a signed-in agent CLI, for example by ``scripts/sample_app_pilot.py --agents scripted``.
The bridge core records every scripted run as ``provider: scripted`` with ``ai_generated: false``
and model identity and token usage as ``not_applicable``. It never invents a model name or usage.

The fixture runs as ``python SCRIPT MODE`` in the agent's working folder (a reviewer's runs inside
the same disposable profile an AI reviewer gets). It reads the prompt on stdin and prints its
final answer on stdout: a builder prints a summary, a reviewer prints the review JSON. Anything
on stderr goes to the run log. A nonzero exit is a failed run, like a failed CLI.
"""
import subprocess
import sys

from code_factory.providers.common import Outcome, Provider, report_cli_failure


class Scripted(Provider):
    name, label = 'scripted', 'Scripted fixture'
    is_ai = False                 # the core then refuses model/effort/routing flags and tool grants
    reports_served_models = False

    def overflow(self, data):
        return None               # a fixture has no context window

    def execute(self, a, prompt, env, evidence, mcp_folder):
        args = [sys.executable, str(a.script), a.mode]
        result = subprocess.run(args, input=prompt, text=True, stdout=subprocess.PIPE, env=env, encoding='utf-8')
        a.cli_exit_code = result.returncode
        if result.returncode:
            report_cli_failure(self.name, result.returncode, None, result.stdout)
            return Outcome(code=result.returncode)
        return Outcome(output=result.stdout)
