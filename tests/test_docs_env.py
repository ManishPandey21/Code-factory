"""docs/CONFIGURATION.md lists every environment variable the factory reads, and only those."""
from pathlib import Path
import re
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / 'docs' / 'CONFIGURATION.md'
# Read for process plumbing (finding executables, the home directory, the proxy), not configuration.
IGNORED = {'PATH', 'HOME', 'USERPROFILE', 'SYSTEMROOT', 'SystemRoot', 'WINDIR', 'COMSPEC', 'ComSpec',
           'PATHEXT', 'LANG', 'LC_ALL', 'LC_CTYPE', 'TZ'}
READ = re.compile(r"""(?:\benviron\.(?:get|setdefault|pop)\(|\benviron\[|os\.getenv\(|\benv\.get\()\s*['"]([A-Z][A-Z0-9_]*)['"]"""
                  r"""|['"]([A-Z][A-Z0-9_]*)['"]\s+(?:not\s+)?in\s+os\.environ\b""")


def names_read(text: str) -> set[str]:
    """Variable names a source text looks up directly in an environment mapping."""
    return {a or b for a, b in READ.findall(text)}
CONSOLE_READ = re.compile(r'process\.env\.([A-Z][A-Z0-9_]*)')


def factory_sources():
    out = subprocess.run(['git', '-C', str(ROOT), 'ls-files', '*.py'], capture_output=True, text=True,
                         check=True).stdout.split()
    return [ROOT / p for p in out if not p.startswith(('tests/', 'examples/'))]


def console_sources():
    out = subprocess.run(['git', '-C', str(ROOT), 'ls-files', 'control-plane/*.ts', 'control-plane/*.tsx'],
                         capture_output=True, text=True, check=True).stdout.split()
    return [ROOT / p for p in out]


def read_variables():
    """Direct lookups in factory code and the console, plus the key sets the bridge and the
    cold workspace forward or strip (credentials, proxy and CA settings, model overrides)."""
    import sys
    sys.path.insert(0, str(ROOT))
    import agent_bridge
    import cold_workspace
    names = set(agent_bridge.MODEL_OVERRIDES) | set(agent_bridge.PLATFORM_KEYS) | set(agent_bridge.NETWORK_KEYS)
    names |= {key for keys in agent_bridge.AUTH_KEYS.values() for key in keys}
    names |= set(cold_workspace.MINIMAL_ENV_KEYS)
    for path in factory_sources():
        names.update(names_read(path.read_text(encoding='utf-8')))
    for path in console_sources():
        names.update(CONSOLE_READ.findall(path.read_text(encoding='utf-8')))
    return names - IGNORED


def documented_variables():
    names = set()
    for line in DOC.read_text(encoding='utf-8').splitlines():
        if line.startswith('| `'):
            names.update(re.findall(r'`([A-Z][A-Z0-9_]*)`', line.split('|')[1]))
    return names


class DocsEnvTests(unittest.TestCase):
    def test_scanner_sees_every_lookup_form(self):
        text = ("os.environ.get('A1')\nos.environ['A2']\nos.getenv('A3')\nenv.get('A4')\n"
                "os.environ.setdefault('A5', '')\nif 'A6' in os.environ: pass\nenviron.get('A7')\n"
                "'A8' not in os.environ\n")
        self.assertEqual(names_read(text), {f'A{i}' for i in range(1, 9)})

    def test_every_environment_variable_is_documented(self):
        missing = sorted(read_variables() - documented_variables())
        self.assertEqual(missing, [], f'add these to the table in {DOC.relative_to(ROOT)}')

    def test_documented_variables_exist(self):
        corpus = '\n'.join(p.read_text(encoding='utf-8', errors='replace') for p in
                           [*factory_sources(), *console_sources()])
        stale = sorted(n for n in documented_variables() if n not in corpus)
        self.assertEqual(stale, [], 'documented variables the code never names')


if __name__ == '__main__':
    unittest.main()
