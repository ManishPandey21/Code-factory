"""Controller-side knowledge derived from recorded candidates."""
from pathlib import Path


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
                if test['status'] == 'passed' and test['id'].split('::', 1)[0] in added_files:
                    found.add(test['id'])
    return sorted(found)
