"""Controller-side knowledge derived from recorded candidates."""
import json
from pathlib import Path


def _module(path):
    return path[:-3].replace('/', '.') if path.endswith('.py') else None


def _is_added_test(test_id, added_files):
    if '::' in test_id:
        return test_id.split('::', 1)[0] in added_files
    try:
        parts = json.loads(test_id)
    except ValueError:
        return False
    if not (isinstance(parts, list) and len(parts) >= 2 and all(isinstance(x, str) for x in parts)):
        return False
    for path in added_files:
        module = _module(path)
        if module and (parts[1] == module or parts[1].startswith(module + '.')):
            return True
    return False


def candidate_tests(review, added_files):
    """Test ids from passing evidence reports whose file part is among the added files."""
    from verification_policy import validate_evidence
    found = set()
    lenses = (review or {}).get('lenses')
    for lens in (lenses.values() if isinstance(lenses, dict) else []):
        checks = ((lens or {}).get('evidence') or {}).get('checks')
        for check in (checks if isinstance(checks, list) else []):
            if not isinstance(check, dict) or not check.get('report'):
                continue
            try:
                data = validate_evidence(Path(check['report']), {**check, 'min_tests': check.get('min_tests') or 1})
            except Exception:  # noqa: BLE001 - an unreadable report contributes nothing
                continue
            for test in data['tests']:
                if test['status'] == 'passed' and _is_added_test(test['id'], added_files):
                    found.add(test['id'])
    return sorted(found)
