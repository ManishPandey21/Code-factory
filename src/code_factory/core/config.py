"""Loading and validating .infra-factory/config.json, and the gates that require it committed."""
from __future__ import annotations
import hashlib
import json

from code_factory import review_policy
from code_factory.skill_inventory import validate_inventory
from code_factory.core.errors import FactoryError
from code_factory.workspace.git import dirty, git


def default_config(repo):
    branch = git(repo, 'symbolic-ref', '--short', 'HEAD')
    codex = {'argv': ['codex', 'exec', '-'], 'stdin_prompt': True, 'model': '', 'primary_skill': ''}
    claude = {'argv': ['claude', '-p'], 'stdin_prompt': True, 'model': '', 'primary_skill': ''}
    return {'version': 1, 'base_ref': branch, 'max_parallel': 2,
            'timeout_seconds': 1800, 'checks': [], 'verification': {},
            'commands': {'backend': codex, 'frontend': claude,
                         'critical': codex, 'reviewer': claude}}


def config_hash(c):
    return hashlib.sha256(json.dumps(c, sort_keys=True).encode(encoding='utf-8')).hexdigest()


def _positive_int(v):
    return isinstance(v, int) and not isinstance(v, bool) and v > 0


def validate_context(c):
    block = c.get('context', {})
    keys = ('max_history_tokens', 'breaker_failures', 'item_soft_cap_tokens')
    if not isinstance(block, dict) or set(block) - set(keys) or not all(_positive_int(v) for v in block.values()):
        raise FactoryError('context must be an object of positive integers: ' + ', '.join(keys))
    for name, spec in c['commands'].items():
        if 'max_history_tokens' in spec and not _positive_int(spec['max_history_tokens']):
            raise FactoryError(f'command {name}: max_history_tokens must be a positive integer')


def validate_strict_command(name, spec):
    """A strict-routing command must name the route its receipt is checked against, and its argv must agree."""
    argv = spec.get('argv')
    if not isinstance(argv, list) or '--strict-routing' not in argv:
        return
    problems = []
    valid = {}
    for field in ('provider', 'model', 'effort'):
        value = spec.get(field)
        if not isinstance(value, str) or not value.strip():
            problems.append(f'commands.{name}.{field} is required (the route the agent must report; '
                            'configure.py writes it)')
        else:
            valid[field] = value

    def after(flag):
        if flag not in argv:
            return None
        i = argv.index(flag)
        return argv[i + 1] if i + 1 < len(argv) else ''

    for flag, field in (('--provider', 'provider'), ('--effort', 'effort')):
        if field in valid and flag in argv and after(flag) != valid[field]:
            problems.append(f'commands.{name}.{field} is {valid[field]!r} but its argv passes {flag} {after(flag)!r}')
    if 'model' in valid and '--model' in argv and after('--model') not in ('{model}', valid['model']):
        problems.append(f"commands.{name}.model is {valid['model']!r} but its argv passes --model "
                        f"{after('--model')!r}; use {{model}} in argv")
    if problems:
        raise FactoryError(f'{CONFIG_PATH}: a command with --strict-routing must carry its route: '
                           + '; '.join(problems))


def validate_scripted_command(name, spec, allow_reviews):
    """A scripted fixture claims no model, and never stands in for independent review unless the
    configuration says so in plain sight."""
    if not review_policy.scripted_command(spec):
        return
    if spec.get('provider') != 'scripted':
        raise FactoryError(f'commands.{name} runs --provider scripted, so its provider must be "scripted"')
    for field in ('model', 'effort'):
        if spec.get(field) not in (None, ''):
            raise FactoryError(f'commands.{name} is a scripted fixture, not an AI model: leave {field} empty '
                               '(it is recorded as not applicable)')
    if '--strict-routing' in (spec.get('argv') or []):
        raise FactoryError(f'commands.{name} is a scripted fixture: strict routing pins an AI model and is refused')
    if review_policy.review_command(name) and allow_reviews is not True:
        raise FactoryError(f'commands.{name} is a scripted fixture, which is not an independent AI review. '
                           'Set "scripted_reviews": true only for demos and tests: those reviews are then '
                           'labelled scripted, and a scripted risk assessment always needs a person.')


def config(repo):
    c = json.loads((repo / '.infra-factory/config.json').read_text(encoding='utf-8'))
    if not isinstance(c, dict) or c.get('version') != 1 or not isinstance(c.get('base_ref'), str):
        raise FactoryError('Invalid config version/base_ref')
    if not isinstance(c.get('timeout_seconds'), (int, float)) or c['timeout_seconds'] <= 0:
        raise FactoryError('timeout_seconds must be positive')
    if not isinstance(c.get('max_parallel'), int) or not 1 <= c['max_parallel'] <= 2:
        raise FactoryError('max_parallel must be 1 or 2')
    if (not isinstance(c.get('commands'), dict) or not all(isinstance(x, dict) for x in c['commands'].values())
            or not isinstance(c.get('checks'), list)):
        raise FactoryError('Config requires a commands object of command objects and a checks array')
    if type(c.get('scripted_reviews', False)) is not bool:
        raise FactoryError('scripted_reviews must be true or false')
    for name, spec in c['commands'].items():
        validate_scripted_command(name, spec, c.get('scripted_reviews'))
        validate_strict_command(name, spec)
    if c.get('workflow', 'classic') not in ('classic', 'egm'):
        raise FactoryError('workflow must be classic or egm')
    if 'skill_inventory' in c:
        validate_inventory(c['skill_inventory'])
    extra = c.get('protected_paths', [])
    if not isinstance(extra, list) or not all(isinstance(x, str) and x.strip() for x in extra):
        raise FactoryError('protected_paths must be a list of nonempty strings')
    validate_context(c)
    policy = review_policy.validate(c.get('review_policy', {}))
    for role in review_policy.required_commands(policy):
        if role not in c['commands']:
            raise FactoryError('Missing required review command: ' + role)
    from code_factory.repair import validate_policy as validate_repair_policy
    validate_repair_policy(c.get('repair_policy'))
    from code_factory.approval_policy import validate as validate_approval_policy
    validate_approval_policy(c.get('approval_policy'), policy)
    from code_factory.project_memory import validate_settings as validate_memory_settings
    validate_memory_settings(c.get('memory'))
    from code_factory.coordinator import validate_settings as validate_coordinator_settings
    validate_coordinator_settings(c)
    from code_factory.skill_catalog import SkillConfigError, validate_settings as validate_skill_settings
    try:
        validate_skill_settings(c)
    except SkillConfigError as exc:
        raise FactoryError(str(exc)) from None
    return c


CONFIG_PATH = '.infra-factory/config.json'


def committed_config(repo, ref):
    """The configuration as committed at `ref`, parsed; None when the file is not in that tree."""
    if not git(repo, 'ls-tree', ref, '--', CONFIG_PATH):
        return None
    try:
        return json.loads(git(repo, 'show', ref + ':' + CONFIG_PATH))
    except ValueError as exc:
        raise FactoryError(f'Committed configuration at {ref} is not valid JSON; fix and commit {CONFIG_PATH}') from exc


# How require_committed_config's refusals begin. A candidate refused only by this gate is not stale:
# rebuilding it would not help, committing the configuration would (autopilot.stale).
CONFIG_GATE = ('Configuration is not committed', 'Configuration differs from the committed one')


# How require_clean_base refuses. Like the configuration gate it describes the base checkout, not the
# candidate: cleaning the checkout fixes it, a rebuild would be refused by the same check.
BASE_GATE = 'Base checkout must be clean and HEAD must equal configured base_ref'


# Refusals that say the base checkout or configuration needs a person, never that a candidate is stale.
SETUP_GATES = (*CONFIG_GATE, BASE_GATE)


# status reports this when a candidate's head is already in the base but reconcile has not recorded it.
UNRECORDED_MERGE = 'Candidate is merged into the base'


def require_clean_base(repo, c):
    """The base_ref commit, once HEAD is at it and the checkout is clean (an untracked config is allowed)."""
    base = git(repo, 'rev-parse', c['base_ref'])
    if git(repo, 'rev-parse', 'HEAD') != base or dirty(repo, allow_config=True):
        raise FactoryError(BASE_GATE)
    return base


def require_committed_config(repo, c, ref='HEAD'):
    """Every --execute operation runs on the committed configuration only.

    The working copy may hold an untracked config during setup (init, status,
    previews), but an approval policy or lowered human_review_levels that was never
    committed must not decide anything. Parsed JSON is compared through config_hash,
    so line endings and key order do not matter.
    """
    committed = committed_config(repo, ref)
    if committed is None:
        raise FactoryError(f'{CONFIG_GATE[0]} at {ref}; commit {CONFIG_PATH} before --execute')
    if config_hash(committed) != config_hash(c):
        raise FactoryError(f'{CONFIG_GATE[1]} at {ref}; '
                           f'commit or revert {CONFIG_PATH} before --execute')


COMPLEXITIES = ('routine', 'complex')


MAX_ATTEMPTS = 3


def attempt_limit(c):
    """All retry/repair/replacement paths share the project's total attempt budget."""
    return min(MAX_ATTEMPTS, (c.get('repair_policy') or {}).get('max_repairs', MAX_ATTEMPTS - 1) + 1)
