"""scripts/checksums.py: SHA256SUMS must list exactly the tracked files."""
import hashlib
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / 'scripts' / 'checksums.py'


def _rm_readonly(func, path, _exc):
    os.chmod(path, stat.S_IWRITE)
    func(path)


def _rmtree(path):
    # git leaves read-only objects on Windows; the handler signature works for onerror and onexc.
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_rm_readonly)
    else:
        shutil.rmtree(path, onerror=_rm_readonly)


class ChecksumsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix='checksums-'))
        self.addCleanup(_rmtree, self.root)
        self.git('init', '-q')
        self.git('config', 'core.autocrlf', 'false')
        self.git('config', 'user.email', 't@example.invalid')
        self.git('config', 'user.name', 't')
        self.put('a.txt', b'alpha\n')
        self.put('sub/b.txt', b'beta\r\n')
        self.put('with space/c d.txt', b'gamma')
        self.put('caf\u00e9.txt', b'delta')
        self.git('add', '-A')

    def git(self, *args):
        subprocess.run(['git', *args], cwd=self.root, check=True, capture_output=True)

    def put(self, rel, data):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)

    def run_script(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), '--root', str(self.root), *args],
                              capture_output=True, text=True, encoding='utf-8')

    def write(self):
        r = self.run_script('--write')
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_check_passes_on_fresh_manifest(self):
        self.write()
        r = self.run_script('--check')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('OK', r.stdout)

    def test_write_format_and_order(self):
        self.write()
        data = (self.root / 'SHA256SUMS').read_bytes()
        self.assertNotIn(b'\r', data)
        paths = ['a.txt', 'caf\u00e9.txt', 'sub/b.txt', 'with space/c d.txt']
        expected = ''.join(
            hashlib.sha256((self.root / p).read_bytes()).hexdigest() + '  ' + p + '\n'
            for p in sorted(paths, key=lambda p: p.encode('utf-8')))
        self.assertEqual(data.decode('utf-8'), expected)

    def test_added_file_is_missing(self):
        self.write()
        self.put('new.txt', b'new')
        self.git('add', 'new.txt')
        r = self.run_script('--check')
        self.assertEqual(r.returncode, 1)
        self.assertIn('missing: new.txt', r.stdout)

    def test_changed_file_is_reported(self):
        self.write()
        self.put('a.txt', b'changed\n')
        r = self.run_script('--check')
        self.assertEqual(r.returncode, 1)
        self.assertIn('changed: a.txt', r.stdout)

    def test_removed_file_is_extra(self):
        self.write()
        self.git('rm', '-q', '-f', 'a.txt')
        r = self.run_script('--check')
        self.assertEqual(r.returncode, 1)
        self.assertIn('extra: a.txt', r.stdout)

    def test_space_in_name(self):
        self.write()
        self.put('with space/c d.txt', b'other')
        r = self.run_script('--check')
        self.assertEqual(r.returncode, 1)
        self.assertIn('changed: with space/c d.txt', r.stdout)

    def test_deleted_from_disk_is_reported(self):
        self.write()
        (self.root / 'a.txt').unlink()
        r = self.run_script('--check')
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn('changed: a.txt (deleted from disk)', r.stdout)

    def test_write_refuses_deleted_file(self):
        self.write()
        before = (self.root / 'SHA256SUMS').read_bytes()
        (self.root / 'a.txt').unlink()
        r = self.run_script('--write')
        self.assertEqual(r.returncode, 2)
        self.assertIn('a.txt', r.stderr)
        self.assertIn('git rm', r.stderr)
        self.assertEqual((self.root / 'SHA256SUMS').read_bytes(), before)

    def test_write_then_check(self):
        self.write()
        self.put('a.txt', b'edit\n')
        self.assertEqual(self.run_script('--check').returncode, 1)
        self.write()
        self.assertEqual(self.run_script('--check').returncode, 0)


if __name__ == '__main__':
    unittest.main()
