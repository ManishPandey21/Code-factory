#!/usr/bin/env python3
"""Check or regenerate SHA256SUMS: every tracked file except SHA256SUMS itself.

    python scripts/checksums.py --check   # exit 1, listing missing:/extra:/changed: paths
    python scripts/checksums.py --write   # regenerate (same bytes as the old
                                          # git ls-files | LC_ALL=C sort | sha256sum pipeline)

The manifest uses `sha256sum` format (digest, two spaces, path, LF) sorted by byte
order of the path. It hashes the working-tree bytes of each tracked file.
"""
import argparse
import hashlib
import subprocess
import sys
from pathlib import Path

MANIFEST = 'SHA256SUMS'


def tracked(root):
    out = subprocess.run(['git', 'ls-files', '-z'], cwd=root, check=True, capture_output=True).stdout
    paths = [p for p in out.split(b'\0') if p and p != MANIFEST.encode()]
    return sorted(set(paths))


def digest(root, raw):
    h = hashlib.sha256()
    with open(Path(root) / raw.decode('utf-8', 'surrogateescape'), 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def current(root):
    """Return ({path: sha256}, [paths tracked but deleted from disk])."""
    digests, deleted = {}, []
    for p in tracked(root):
        try:
            digests[p] = digest(root, p)
        except FileNotFoundError:
            deleted.append(p)
    return digests, deleted


def read_manifest(root):
    listed = {}
    data = (Path(root) / MANIFEST).read_bytes()
    for line in data.split(b'\n'):
        if not line:
            continue
        d, sep, path = line.partition(b'  ')
        listed[path] = d.decode('ascii', 'replace')
    return listed


def show(raw):
    return raw.decode('utf-8', 'replace')


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--write', action='store_true')
    ap.add_argument('--root', default=str(Path(__file__).resolve().parent.parent))
    args = ap.parse_args(argv)
    root = Path(args.root)
    try:
        now, deleted = current(root)
    except (OSError, subprocess.CalledProcessError) as exc:
        print(f'error: cannot read tracked files: {exc}', file=sys.stderr)
        return 2
    if args.write:
        if deleted:
            for p in deleted:
                print(f'error: {show(p)} is tracked but deleted from disk: '
                      f'git rm it or restore it, then rerun --write', file=sys.stderr)
            return 2
        body = b''.join(d.encode() + b'  ' + p + b'\n' for p, d in sorted(now.items()))
        (root / MANIFEST).write_bytes(body)
        print(f'wrote {MANIFEST}: {len(now)} files')
        return 0
    try:
        listed = read_manifest(root)
    except OSError as exc:
        print(f'error: cannot read {MANIFEST}: {exc}', file=sys.stderr)
        return 2
    problems = [f'missing: {show(p)}' for p in sorted(set(now) - set(listed))]
    problems += [f'extra: {show(p)}' for p in sorted(set(listed) - set(now))]
    problems += [f'changed: {show(p)}' for p in sorted(set(now) & set(listed)) if now[p] != listed[p]]
    problems += [f'changed: {show(p)} (deleted from disk)' for p in sorted(deleted)]
    if problems:
        print('\n'.join(problems))
        print(f'{MANIFEST} is out of date: run python scripts/checksums.py --write', file=sys.stderr)
        return 1
    print(f'OK: {MANIFEST} matches {len(now)} tracked files')
    return 0


if __name__ == '__main__':
    sys.exit(main())
