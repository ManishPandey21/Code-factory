"""The README title and CHANGELOG agree on the released version (docs/RELEASING.md)."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
VERSION_HEADING = re.compile(r'^(#{1,6}) (\d+)\.(\d+)\.(\d+)\b', re.M)


def released_versions(changelog_text: str) -> list[str]:
    """Version headings (X.Y.Z) in file order."""
    return ['.'.join(m.group(2, 3, 4)) for m in VERSION_HEADING.finditer(changelog_text)]


class VersioningTests(unittest.TestCase):
    def setUp(self):
        self.changelog = (ROOT / 'CHANGELOG.md').read_text(encoding='utf-8')
        self.readme = (ROOT / 'README.md').read_text(encoding='utf-8')

    def test_changelog_versions_are_top_level_and_descending(self):
        levels = {m.group(0): m.group(1) for m in VERSION_HEADING.finditer(self.changelog)}
        nested = sorted(h for h, level in levels.items() if level != '##')
        self.assertEqual(nested, [], 'every version heading is a level-2 heading under # Changelog')
        versions = [tuple(map(int, v.split('.'))) for v in released_versions(self.changelog)]
        self.assertTrue(versions, 'no version headings')
        self.assertEqual(versions, sorted(versions, reverse=True), 'versions must strictly descend')
        self.assertEqual(len(versions), len(set(versions)), 'a version appears twice')

    def test_unreleased_is_first(self):
        headings = re.findall(r'^(#{1,6} .*)$', self.changelog, re.M)
        self.assertEqual(headings[:2], ['# Changelog', '## Unreleased'])

    def test_readme_title_matches_latest_release(self):
        title = self.readme.splitlines()[0]
        m = re.search(r'\b(\d+\.\d+\.\d+)\b', title)
        self.assertIsNotNone(m, 'README title carries no X.Y.Z version')
        self.assertEqual(m.group(1), released_versions(self.changelog)[0])

    def test_released_versions_reads_headings_in_order(self):
        text = '# Changelog\n\n## Unreleased\n\n- x\n\n## 1.2.0 — b\n\n- 1.10.0 in prose\n\n## 1.1.9\n'
        self.assertEqual(released_versions(text), ['1.2.0', '1.1.9'])


if __name__ == '__main__':
    unittest.main()
