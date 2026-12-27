"""The console's folder rules (docs/decisions/ADR-007-console-feature-folders.md)."""
import os
from pathlib import Path
import re
import unittest

CONSOLE = Path(__file__).resolve().parents[1] / 'control-plane'
FEATURES = ('agents', 'assembly-line', 'factory-floor', 'human-gate', 'ledger', 'settings')
# from '…', import '…', import('…'), export … from '…', vi.mock('…')
IMPORT = re.compile(r"""(?:\bfrom\s+|\bimport\s*\(?\s*|\bvi\.mock\(\s*)['"]([^'"]+)['"]""")


def sources(folder):
    return sorted(p for p in (CONSOLE / folder).rglob('*') if p.suffix in ('.ts', '.tsx'))


def targets(path, text=None):
    """Every local module a file imports, as a path relative to the console ('features/ledger/x')."""
    out = []
    for target in IMPORT.findall(path.read_text(encoding='utf-8') if text is None else text):
        if target.startswith('@/'):
            out.append(target[2:])
        elif target.startswith('.'):
            out.append(Path(os.path.normpath(path.parent / target)).relative_to(CONSOLE).as_posix())
    return out


class ConsoleLayoutTests(unittest.TestCase):
    def test_each_view_has_its_feature_folder(self):
        self.assertEqual(sorted(p.name for p in (CONSOLE / 'features').iterdir() if p.is_dir()), list(FEATURES))
        self.assertFalse(set(FEATURES) & {p.name for p in (CONSOLE / 'components').iterdir()})

    def test_a_feature_imports_no_other_feature_and_no_route(self):
        for feature in FEATURES:
            for path in sources('features/' + feature):
                for target in targets(path):
                    with self.subTest(file=str(path.relative_to(CONSOLE)), target=target):
                        if target.startswith('features/'):
                            self.assertTrue(target.startswith('features/' + feature + '/'))
                        self.assertFalse(target.startswith('app/'))

    def test_shared_code_imports_no_feature_and_no_route(self):
        for folder in ('components', 'lib'):
            for path in sources(folder):
                for target in targets(path):
                    with self.subTest(file=str(path.relative_to(CONSOLE)), target=target):
                        self.assertFalse(target.startswith(('features/', 'app/')))

    def test_every_view_page_uses_its_feature(self):
        pages = {'gate': 'human-gate', 'floor': 'factory-floor', 'line': 'assembly-line', 'ledger': 'ledger',
                 'agents': 'agents'}
        for route, feature in pages.items():
            with self.subTest(route):
                found = targets(CONSOLE / 'app' / route / 'page.tsx')
                self.assertTrue(any(t.startswith('features/' + feature + '/') for t in found), found)

    def test_the_import_scan_sees_every_form(self):
        sample = CONSOLE / 'features' / 'agents' / 'x.tsx'
        text = ("import { A } from '../ledger/audit-log';\nimport '@/features/ledger/b';\n"
                "const c = import('./c');\nvi.mock('@/lib/api');\nexport { d } from \"@/components/ui/d\";\n")
        self.assertEqual(targets(sample, text), ['features/ledger/audit-log', 'features/ledger/b', 'features/agents/c',
                                                 'lib/api', 'components/ui/d'])


if __name__ == '__main__':
    unittest.main()
