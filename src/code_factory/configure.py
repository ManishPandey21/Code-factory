#!/usr/bin/env python3
"""Prepare portable local CLI mappings; preserves existing project checks.

Every agent role gets a pinned model id and an explicit effort, and runs with
``--strict-routing`` (no alias, no fallback, served-model check, routing evidence). Builders are
routed by ticket risk/complexity (builder_routine / builder_complex / builder_critical); critical
tickets may escalate either reviewer lens. Override any role with ``--route ROLE=PROVIDER:MODEL:EFFORT``.
With ``--provider claude`` the context compactor defaults to ``claude-sonnet-5-5`` at low effort;
``--route compactor=claude:claude-opus-5-5:low`` uses Opus 5.5, ``--no-compactor`` leaves it out.

Each agent also gets its role skill from ``skills/`` (backend/frontend builder and tester for builders,
QA reviewer for reviewers and the risk assessor). Builders get read-only access to their skill folders
and may run only the granted shell commands: ``--builder-command`` prefixes (default: test runners
derived from the project's checks) plus read-only git.
"""
import argparse
import json
import re
from code_factory import review_policy
from pathlib import Path
import sys

from code_factory import HOME
from code_factory.skill_inventory import builder_skills
from code_factory.skill_catalog import validate_settings as validate_skill_settings
from code_factory.agent_skills import (BUILDER_ROLE_SKILLS, GIT_READ_COMMANDS, PLANNER_ROLE_SKILLS, REVIEWER_ROLE_SKILLS,
                          default_builder_commands, role_skills, safe_command)

EFFORTS = ('low', 'medium', 'high', 'xhigh', 'max')
CODEX_EFFORTS = ('low', 'medium', 'high')
ROLES = ('builder_routine', 'builder_complex', 'builder_critical', 'reviewer_standards', 'reviewer_spec',
         'reviewer_standards_critical', 'reviewer_spec_critical')
OPTIONAL_ROLES = ('planner', 'compactor')  # read-only goal planner and context summariser (see below)
# The compactor summarises old builder history (docs/CONTEXT_WINDOW.md). With --provider claude it
# defaults to Sonnet 5.5 at low effort; --route compactor=claude:claude-opus-5-5:low picks Opus 5.5.
COMPACTOR_DEFAULT = ('claude', 'claude-sonnet-5-5', 'low')
LEGACY_ALIASES = {'frontend': 'builder_routine', 'backend': 'builder_routine', 'critical': 'builder_critical'}


def parse_route(text):
    try:
        role, rest = text.split('=', 1)
        provider, model, effort = rest.split(':')
    except ValueError:
        raise argparse.ArgumentTypeError('--route takes ROLE=PROVIDER:MODEL:EFFORT') from None
    if role not in ROLES + OPTIONAL_ROLES and role != 'risk_assessor' and not re.fullmatch(r'reviewer_[a-z][a-z0-9_]{0,31}', role):
        raise argparse.ArgumentTypeError(f'unknown role {role!r} (one of {", ".join(ROLES + OPTIONAL_ROLES)})')
    if provider not in ('claude', 'codex'):
        raise argparse.ArgumentTypeError('provider must be claude or codex')
    if not model.strip() or any(ch.isspace() for ch in model) or model.startswith('-'):
        raise argparse.ArgumentTypeError('model must be a nonempty explicit model ID')
    if effort not in (CODEX_EFFORTS if provider == 'codex' else EFFORTS):
        raise argparse.ArgumentTypeError(f'effort {effort!r} is not supported for {provider}')
    return role, (provider, model, effort)


def mapping(bridge, skill, role, provider, model, effort, helpers=None, commands=(), on_demand=()):
    """One agent command. Builders get the primary/helper/role skills, read-only access to those
    skill folders and the granted shell commands; reviewers get the reviewer skill and no shell. The planner
    runs like a reviewer (read-only, no shell, JSON answer) with the planner skill."""
    if role == 'compactor':
        # No skills, no tool grants: it only reads the history it is given and returns a summary.
        return {'argv': [sys.executable, str(bridge), '--provider', provider, '--mode', 'compactor',
                         '--model', '{model}', '--effort', effort, '--strict-routing',
                         '--prompt-file', '{prompt_file}', '--result-file', '{result_file}'],
                'stdin_prompt': False, 'model': model, 'effort': effort, 'provider': provider}
    mode = 'builder' if role.startswith('builder') else 'reviewer'
    d = {'argv': [sys.executable, str(bridge), '--provider', provider, '--mode', mode, '--model', '{model}',
                  '--effort', effort, '--strict-routing', '--prompt-file', '{prompt_file}',
                  '--result-file', '{result_file}'],
         'stdin_prompt': False, 'model': model, 'effort': effort, 'provider': provider}
    if mode == 'builder':
        d['primary_skill'] = str(skill)
        if helpers:
            d['support_skills'] = dict(helpers)
        d['role_skills'] = role_skills(BUILDER_ROLE_SKILLS)
        folders = ([str(Path(skill).parent)] + [str(Path(h).parent) for h in (helpers or {}).values()]
                   + [str(Path(s).parent) for s in on_demand])
        for folder in dict.fromkeys(folders):
            d['argv'] += ['--read-dir', folder]
        for prefix in commands:
            d['argv'] += ['--allow-command', prefix]
        # Project memory tools (RecallMemory / RecordMemory); the controller fills in both per run.
        d['argv'] += ['--memory-snapshot', '{memory_snapshot}', '--memory-outbox', '{memory_outbox}']
        if on_demand:
            # On-demand skills (Skill / SkillTool); the controller writes the catalog and outbox per run.
            d['argv'] += ['--skill-catalog', '{skill_catalog}', '--skill-outbox', '{skill_outbox}']
    else:
        d['role_skills'] = role_skills(PLANNER_ROLE_SKILLS if role == 'planner' else REVIEWER_ROLE_SKILLS)
    return d


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--repo', required=True, type=Path)
    p.add_argument('--tdd-skill', type=Path)
    p.add_argument('--skills-inventory', type=Path, help='verified Matt/Superpowers skill inventory')
    p.add_argument('--provider', choices=['claude', 'codex'], help='default provider for all roles')
    p.add_argument('--model', help='explicit model ID available in your account')
    p.add_argument('--effort', choices=EFFORTS, default='medium')
    p.add_argument('--review-policy', type=Path, help='project specialist and independent risk policy JSON')
    p.add_argument('--egm', action='store_true', help='require approved EGM handoffs for every ticket')
    p.add_argument('--route', action='append', type=parse_route, default=[],
                   help='override one role, e.g. builder_routine=codex:gpt-6.1-sol:medium (repeatable)')
    p.add_argument('--builder-command', action='append', default=[], metavar='PREFIX',
                   help='shell command prefix builders may run, e.g. "python3 -m pytest" (repeatable); '
                        'default: test runners derived from the project checks. Read-only git is always granted')
    p.add_argument('--on-demand-skill', action='append', type=Path, default=[], metavar='SKILL.md',
                   help='skill builders may load with the Skill tool (repeatable); MCP servers it declares '
                        'must be listed in the config\'s skill_mcps')
    p.add_argument('--no-compactor', action='store_true',
                   help='configure no context summariser; history is still snipped, shortened and collapsed')
    p.add_argument('--apply', action='store_true')
    a = p.parse_args(argv)
    for prefix in a.builder_command:
        if not safe_command(prefix):
            p.error(f'--builder-command {prefix!r} must be plain words, without shell operators, quotes or globs')
    helpers = {}
    inventory = None
    if a.skills_inventory:
        if a.tdd_skill:
            p.error('Choose --skills-inventory or --tdd-skill, not both')
        try:
            inventory = json.loads(a.skills_inventory.read_text(encoding='utf-8'))
            skill, helpers = builder_skills(inventory)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            p.error(str(exc))
    else:
        if not a.tdd_skill:
            p.error('Provide --skills-inventory or --tdd-skill')
        skill = a.tdd_skill.expanduser().resolve()
        if not skill.is_file():
            p.error('--tdd-skill must point to the installed TDD SKILL.md')
    path = a.repo.resolve() / '.infra-factory/config.json'
    c = json.loads(path.read_text(encoding='utf-8'))
    bridge = (HOME / 'agent_bridge.py').resolve()
    if bool(a.provider) != bool(a.model):
        p.error('--provider and --model must be supplied together')
    if a.review_policy:
        try:
            c['review_policy'] = review_policy.validate(json.loads(a.review_policy.read_text(encoding='utf-8')))
        except (OSError, ValueError, TypeError) as exc:
            p.error(str(exc))
    roles = ROLES + tuple(review_policy.required_commands(c.get('review_policy', {})))
    routes = {}
    if a.provider:
        for role in roles + OPTIONAL_ROLES:
            if role == 'compactor':
                if a.provider == 'claude':
                    routes[role] = COMPACTOR_DEFAULT
                continue
            try:
                _, route = parse_route(f'{role}={a.provider}:{a.model}:{a.effort}')
            except argparse.ArgumentTypeError as exc:
                p.error(str(exc))
            routes[role] = route
    routes.update(dict(a.route))
    if a.no_compactor:
        if 'compactor' in dict(a.route):
            p.error('--no-compactor conflicts with --route compactor=...')
        routes.pop('compactor', None)
    if set(routes) - set(roles + OPTIONAL_ROLES):
        p.error('Route is not selected by review policy: ' + ', '.join(sorted(set(routes) - set(roles + OPTIONAL_ROLES))))
    missing = set(roles) - set(routes)
    if missing:
        p.error('Choose explicit --provider/--model or --route for every role; missing: ' + ', '.join(sorted(missing)))
    if a.egm:
        c['workflow'] = 'egm'
    if a.on_demand_skill:
        c['on_demand_skills'] = [str(s.expanduser().resolve()) for s in a.on_demand_skill]
    try:
        on_demand = list(validate_skill_settings(c).values())
    except ValueError as exc:
        p.error(str(exc))
    on_demand = [s['path'] for s in on_demand]
    shell = list(dict.fromkeys((a.builder_command or default_builder_commands(c.get('checks'))) +
                               list(GIT_READ_COMMANDS)))
    try:
        commands = {role: mapping(bridge, skill, role, *routes[role], helpers=helpers, commands=shell,
                                  on_demand=on_demand)
                    for role in roles + tuple(r for r in OPTIONAL_ROLES if r in routes)}
    except (OSError, ValueError) as exc:
        p.error(str(exc))
    if inventory is not None:
        c['skill_inventory'] = inventory
    else:
        c.pop('skill_inventory', None)
    for legacy, role in LEGACY_ALIASES.items():   # tickets are still validated by role
        commands[legacy] = commands[role]
    c['commands'] = commands
    print(json.dumps(c, indent=2))
    if a.apply:
        # Explicit backup, never silently overwrite an earlier backup.
        backup = path.with_suffix('.json.before-cli-config')
        if backup.exists():
            p.error('Backup already exists; review configuration manually before repeating --apply')
        backup.write_bytes(path.read_bytes())
        path.write_text(json.dumps(c, indent=2) + '\n', encoding='utf-8')
        print('Saved CLI mappings; review project checks and commit only intended factory configuration.',
              file=sys.stderr)
    return 0


if __name__ == '__main__':
    sys.exit(main())
