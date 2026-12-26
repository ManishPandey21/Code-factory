"""Agent role skills shipped with the toolkit, and what each factory agent may do.

The factory starts builder, reviewer and risk agents itself, so it hands them their
role skill directly: the skill text goes into the prompt (an agent CLI may refuse to
read files outside its worktree) and the skill's folder is granted read-only for any
files it references. Coordinator-side roles (orchestrator, planner, DevOps loop) are
ordinary skills the coordinator session loads; see skills/<name>/SKILL.md.
"""
from pathlib import Path
import re

from code_factory.skill_inventory import metadata, skill_files
from code_factory import HOME

SKILLS_ROOT = HOME / 'skills'
ROLE_SKILLS = {
    'orchestrator': 'factory-orchestrator',
    'planner': 'factory-planner',
    'backend': 'factory-builder-backend',
    'frontend': 'factory-builder-frontend',
    'tester': 'factory-tester',
    'reviewer': 'factory-reviewer',
    'devops': 'factory-devops',
}
BUILDER_ROLE_SKILLS = ('backend', 'frontend', 'tester')
REVIEWER_ROLE_SKILLS = ('reviewer',)
PLANNER_ROLE_SKILLS = ('planner',)
MAX_SKILL_BYTES = 64 * 1024
# Read-only Git inspection every builder may run; nothing here writes.
GIT_READ_COMMANDS = ('git status', 'git diff', 'git log', 'git show')
_SAFE_WORD = r'[A-Za-z0-9_./=:@+,%-]+'
SAFE_COMMAND = re.compile(rf'{_SAFE_WORD}(?: {_SAFE_WORD})*')


def role_skill_path(role):
    return SKILLS_ROOT / ROLE_SKILLS[role] / 'SKILL.md'


def role_skills(roles):
    """Absolute paths of the toolkit's skills for these roles, checked to exist and be well formed."""
    paths = {}
    for role in roles:
        path = role_skill_path(role)
        name, _ = metadata(path)
        if name != ROLE_SKILLS[role]:
            raise ValueError(f'Role skill name mismatch: {path}')
        skill_files(path)
        paths[role] = str(path)
    return paths


def skill_text(path):
    """The body of a skill file (without frontmatter), for inclusion in an agent prompt."""
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise ValueError('Skill must be a regular file: ' + str(path))
    data = path.read_bytes()
    if len(data) > MAX_SKILL_BYTES:
        raise ValueError(f'Skill is larger than {MAX_SKILL_BYTES} bytes: {path}')
    text = data.decode('utf-8')
    match = re.match(r'\A---\r?\n.*?\r?\n---\r?\n?', text, re.S)
    return (text[match.end():] if match else text).strip()


def skill_block(label, path):
    return (f'\n===== {label} SKILL ({path}) =====\n' + skill_text(path) +
            f'\n===== END {label} SKILL =====\n')


def builder_role_keys(ticket_role):
    """Developer skill(s) for a ticket: critical tickets get both, then the tester skill."""
    return (('backend', 'frontend') if ticket_role == 'critical' else (ticket_role,)) + ('tester',)


# A prefix starting with one of these, or whose second word hands over code (`python -c`), would
# grant any command at all, so it is never a builder command.
UNSAFE_LEADERS = frozenset({'sh', 'bash', 'zsh', 'dash', 'ksh', 'fish', 'csh', 'tcsh', 'env', 'xargs', 'eval',
                            'exec', 'sudo', 'su', 'doas', 'nohup', 'time', 'timeout', 'nice', 'command', 'busybox',
                            'cmd', 'cmd.exe', 'powershell', 'pwsh', 'find', 'awk', 'sed', 'perl', 'ruby', 'curl', 'wget'})
CODE_FLAGS = frozenset({'-c', '-e', '--eval', '-Command', '/c', '-exec'})


def safe_command(text):
    """A builder command prefix: plain words only, no shell operators, quotes, globs, shells or eval flags."""
    if not isinstance(text, str) or not SAFE_COMMAND.fullmatch(text) or text.startswith('-'):
        return False
    words = text.split(' ')
    return Path(words[0]).name.lower() not in UNSAFE_LEADERS and not CODE_FLAGS & set(words[1:])


def default_builder_commands(checks):
    """Test-runner prefixes derived from the project's preflight checks.

    `python -m pytest ...` gives `python -m pytest`; anything else gives its first two
    words (`npm test`, `go test`). Unsafe or one-word commands are left out: name those
    explicitly with configure.py --builder-command.
    """
    out = []
    for argv in checks or []:
        if not isinstance(argv, list) or len(argv) < 2 or not all(isinstance(a, str) for a in argv):
            continue
        words = argv[:3] if argv[1] == '-m' and len(argv) >= 3 else argv[:2]
        prefix = ' '.join(words)
        if safe_command(prefix) and prefix not in out:
            out.append(prefix)
    return out


def granted_commands(spec):
    """Shell command prefixes a builder spec grants through the agent bridge."""
    argv = spec.get('argv', [])
    return [argv[i + 1] for i, arg in enumerate(argv[:-1]) if arg == '--allow-command']
