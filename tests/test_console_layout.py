"""The console's folder rules (docs/decisions/ADR-007-console-feature-folders.md)."""
from pathlib import Path
import re
import unittest

CONSOLE = Path(__file__).resolve().parents[1] / 'control-plane'
FEATURES = ('agents', 'assembly-line', 'factory-floor', 'human-gate', 'ledger')
IMPORT = re.compile(r"""from\s+['"](@/[^'"]+)['"]""")


def sources(folder):
    return sorted(p for p in (CONSOLE / folder).rglob('*') if p.suffix in ('.ts', '.tsx'))


def imports(path):
    return IMPORT.findall(path.read_text(encoding='utf-8'))


class ConsoleLayoutTests(unittest.TestCase):
    def test_each_view_has_its_feature_folder(self):
        self.assertEqual(sorted(p.name for p in (CONSOLE / 'features').iterdir() if p.is_dir()), list(FEATURES))
        self.assertEqual(sorted(p.name for p in (CONSOLE / 'components').iterdir() if p.is_dir()), ['shell', 'ui'])

    def test_a_feature_imports_no_other_feature(self):
        for feature in FEATURES:
            for path in sources('features/' + feature):
                for target in imports(path):
                    with self.subTest(file=str(path.relative_to(CONSOLE)), target=target):
                        if target.startswith('@/features/'):
                            self.assertTrue(target.startswith('@/features/' + feature + '/'))
                        self.assertFalse(target.startswith('@/app/'))

    def test_shared_code_imports_no_feature(self):
        for folder in ('components', 'lib'):
            for path in sources(folder):
                for target in imports(path):
                    with self.subTest(file=str(path.relative_to(CONSOLE)), target=target):
                        self.assertFalse(target.startswith(('@/features/', '@/app/')))

    def test_every_view_page_uses_its_feature(self):
        pages = {'gate': 'human-gate', 'floor': 'factory-floor', 'line': 'assembly-line', 'ledger': 'ledger',
                 'agents': 'agents'}
        for route, feature in pages.items():
            with self.subTest(route):
                targets = imports(CONSOLE / 'app' / route / 'page.tsx')
                self.assertTrue(any(t.startswith('@/features/' + feature + '/') for t in targets), targets)


if __name__ == '__main__':
    unittest.main()
