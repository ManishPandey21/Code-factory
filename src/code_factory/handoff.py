"""Optional builder handoff: read, validate and always remove .factory-handoff.json."""
from __future__ import annotations
import json
import os
from pathlib import Path
import shutil
import stat

HANDOFF_NAME = '.factory-handoff.json'
MAX_BYTES = 8192
MAX_ITEMS = 20
MAX_TEXT = 300


def _text_list(value, name):
    if not isinstance(value, list) or len(value) > MAX_ITEMS:
        return f'{name} must be a list of at most {MAX_ITEMS} strings'
    if any(not isinstance(x, str) or len(x) > MAX_TEXT for x in value):
        return f'{name} entries must be strings of at most {MAX_TEXT} characters'
    return None


def _validate(data):
    if not isinstance(data, dict):
        return 'handoff must be a JSON object'
    if data.get('schema') != 1 or isinstance(data.get('schema'), bool):
        return 'handoff schema must be 1'
    if not isinstance(data.get('summary'), str) or len(data['summary']) > MAX_TEXT:
        return f'summary must be a string of at most {MAX_TEXT} characters'
    return _text_list(data.get('interfaces'), 'interfaces') or _text_list(data.get('caveats'), 'caveats')


def read_handoff(work: Path) -> tuple[dict | None, str | None]:
    """Return (handoff, error). The entry is removed whatever it was; a link is never followed."""
    path = Path(work) / HANDOFF_NAME
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return None, None
    except OSError as exc:
        return None, f'handoff unreadable: {exc.__class__.__name__}'
    try:
        if not stat.S_ISREG(info.st_mode):
            return None, 'handoff must be a regular file'
        if info.st_size > MAX_BYTES:
            return None, f'handoff exceeds {MAX_BYTES} bytes'
        with open(path, 'rb') as handle:
            raw = handle.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            return None, f'handoff exceeds {MAX_BYTES} bytes'
        try:
            data = json.loads(raw.decode('utf-8'))
        except (UnicodeDecodeError, ValueError):
            return None, 'handoff is not valid UTF-8 JSON'
        error = _validate(data)
        return (None, error) if error else (data, None)
    except OSError as exc:
        return None, f'handoff unreadable: {exc.__class__.__name__}'
    finally:
        try:
            if stat.S_ISDIR(os.lstat(path).st_mode):
                shutil.rmtree(path, ignore_errors=True)
            else:
                os.unlink(path)
        except OSError:
            pass
