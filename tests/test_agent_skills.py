"""Agent role skills: shipped files, how agents receive them, and builder tool grants."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import agent_skills  # noqa: E402
from skill_inventory import metadata  # noqa: E402
import test_factory as fixtures  # noqa: E402
import test_routing_v034 as routing  # noqa: E402

LEAF = {'factory-builder-backend', 'factory-builder-frontend', 'factory-tester', 'factory-reviewer'}
COORDINATOR = {'factory-orchestrator', 'factory-planner', 'factory-devops'}


class RoleSkillFileTests(unittest.TestCase):
    def test_every_role_has_a_well_formed_skill(self):
        self.assertEqual(set(agent_skills.ROLE_SKILLS.values()), LEAF | COORDINATOR)
        for role, name in agent_skills.ROLE_SKILLS.items():
            path = agent_skills.role_skill_path(role)
            actual, user_only = metadata(path)
            self.assertEqual(actual, name)
            # Leaf skills are loaded by the factory; they must not auto-trigger in the coordinator session.
            self.assertEqual(user_only, name in LEAF, name)
            self.assertTrue(agent_skills.skill_text(path).startswith('# '), name)

    def test_host_wrappers_resolve_to_the_shared_skill(self):
        for name in LEAF | COORDINATOR:
            texts = []
            for host in ('.agents', '.claude'):
                path = ROOT / host / 'skills' / name / 'SKILL.md'
                text = path.read_text(encoding='utf-8'); texts.append(text)
                self.assertEqual(metadata(path), metadata(ROOT / 'skills' / name / 'SKILL.md'))
                targets = re.findall(r'`([^`]+/SKILL.md)`', text)
                self.assertEqual(len(targets), 1)
                self.assertEqual((path.parent / targets[0]).resolve(), ROOT / 'skills' / name / 'SKILL.md')
            self.assertEqual(*texts)

    def test_document_links_resolve_inside_the_toolkit(self):
        for name in LEAF | COORDINATOR:
            path = ROOT / 'skills' / name / 'SKILL.md'
            for target in re.findall(r'`(\.\./[^`]+\.md)`', path.read_text(encoding='utf-8')):
                resolved = (path.parent / target).resolve()
                self.assertTrue(resolved.is_relative_to(ROOT) and resolved.is_file(), f'{name}: {target}')

    def test_ticket_role_selects_developer_skills(self):
        self.assertEqual(agent_skills.builder_role_keys('backend'), ('backend', 'tester'))
        self.assertEqual(agent_skills.builder_role_keys('frontend'), ('frontend', 'tester'))
        self.assertEqual(agent_skills.builder_role_keys('critical'), ('backend', 'frontend', 'tester'))


class CommandGrantTests(unittest.TestCase):
    def test_safe_command_accepts_plain_words_only(self):
        for good in ('python3 -m pytest', 'npm test', 'go test ./...', 'git diff'):
            self.assertTrue(agent_skills.safe_command(good), good)
        for bad in ('pytest; rm -rf /', 'a | b', 'a && b', 'echo "x"', "echo 'x'", 'ls *', '$(id)', '`id`',
                    'a > b', '-rf', '', 'a  b', 'a\nb', 'sh -c', 'bash', '/bin/bash -c', 'python3 -c',
                    'node -e', 'env python3', 'sudo pytest', 'xargs rm', 'find . -exec'):
            self.assertFalse(agent_skills.safe_command(bad), bad)

    def test_default_commands_come_from_project_checks(self):
        checks = [['python3', '-m', 'pytest', '-q', '-p', 'no:cacheprovider'], ['npm', 'test', '--', '--ci'],
                  ['make'], ['sh', '-c', 'pytest && rm -rf x'], ['python3', '-m', 'pytest']]
        self.assertEqual(agent_skills.default_builder_commands(checks), ['python3 -m pytest', 'npm test'])

    def test_granted_commands_read_the_bridge_argv(self):
        spec = {'argv': ['bridge', '--allow-command', 'npm test', '--read-dir', '/x', '--allow-command', 'git log']}
        self.assertEqual(agent_skills.granted_commands(spec), ['npm test', 'git log'])


@unittest.skipUnless(os.name == 'posix', 'Executable fixture uses POSIX shebang')
class BridgeGrantTests(unittest.TestCase):
    setUp = routing.StrictBridgeTests.setUp
    tearDown = routing.StrictBridgeTests.tearDown
    bridge = routing.StrictBridgeTests.bridge
    evidence = routing.StrictBridgeTests.evidence

    def test_builder_gets_read_only_skill_folder_and_exact_commands(self):
        skill = self.d / 'skill'; skill.mkdir()
        p = self.bridge('--read-dir', str(skill), '--allow-command', 'python3 -m pytest',
                        '--allow-command', 'git diff')
        self.assertEqual(p.returncode, 0, p.stderr)
        argv = json.loads(self.witness.read_text(encoding='utf-8'))['argv']
        rules = argv[argv.index('--allowedTools') + 1:]
        self.assertEqual(rules, ['Read(/' + skill.resolve().as_posix() + '/**)',
                                 'Bash(python3 -m pytest:*)', 'Bash(git diff:*)'])
        self.assertNotIn('Edit', ' '.join(rules))
        self.assertEqual(self.evidence()['tool_grants'],
                         {'read_dirs': [str(skill)], 'commands': ['python3 -m pytest', 'git diff']})

    def test_no_grants_adds_no_tool_rules(self):
        p = self.bridge()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertNotIn('--allowedTools', json.loads(self.witness.read_text(encoding='utf-8'))['argv'])

    def test_unsafe_or_misplaced_grants_are_refused_before_the_cli(self):
        cases = [(('--allow-command', 'pytest; rm -rf /'), 'builder'),
                 (('--allow-command', 'python3 -m pytest'), 'reviewer'),
                 (('--allow-command', 'bash -c'), 'builder'),
                 (('--read-dir', 'relative/dir'), 'builder'),
                 (('--read-dir', str(self.d / 'missing')), 'builder')]
        for extra, mode in cases:
            with self.subTest(extra=extra, mode=mode):
                p = self.bridge(*extra, mode=mode)
                self.assertEqual(p.returncode, 2, p.stderr)
                self.assertFalse(self.witness.exists())


class ConfigureGrantTests(unittest.TestCase):
    def configure(self, *extra, checks=None):
        repo = Path(self.tmp.name)
        (repo / '.infra-factory').mkdir(exist_ok=True)
        config = {'version': 1, 'commands': {}}
        if checks is not None:
            config['checks'] = checks
        (repo / '.infra-factory' / 'config.json').write_text(json.dumps(config), encoding='utf-8')
        skill = repo / 'tdd' / 'SKILL.md'; skill.parent.mkdir(exist_ok=True)
        skill.write_text('tdd', encoding='utf-8')
        return subprocess.run([sys.executable, str(ROOT / 'configure.py'), '--repo', str(repo), '--tdd-skill', str(skill),
                               '--provider', 'claude', '--model', 'claude-test-1', *extra],
                              capture_output=True, text=True, encoding='utf-8'), skill

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_builders_get_skills_folders_and_commands_reviewers_get_none(self):
        p, skill = self.configure(checks=[['python3', '-m', 'pytest', '-q']])
        self.assertEqual(p.returncode, 0, p.stderr)
        commands = json.loads(p.stdout)['commands']
        for role, spec in commands.items():
            argv = spec['argv']
            if 'builder' in argv:
                self.assertEqual(agent_skills.granted_commands(spec),
                                 ['python3 -m pytest', 'git status', 'git diff', 'git log', 'git show'], role)
                self.assertEqual(argv[argv.index('--read-dir') + 1], str(skill.parent.resolve()), role)
                self.assertEqual(set(spec['role_skills']), {'backend', 'frontend', 'tester'}, role)
            elif role == 'compactor':
                self.assertNotIn('role_skills', spec)
                continue
            else:
                self.assertNotIn('--allow-command', argv, role)
                self.assertNotIn('--read-dir', argv, role)
                self.assertEqual(set(spec['role_skills']), {'planner' if role == 'planner' else 'reviewer'}, role)
            for path in spec['role_skills'].values():
                self.assertTrue(Path(path).is_relative_to(ROOT / 'skills'))

    def test_explicit_builder_commands_replace_the_derived_ones(self):
        p, _ = self.configure('--builder-command', 'npm test', checks=[['python3', '-m', 'pytest']])
        self.assertEqual(p.returncode, 0, p.stderr)
        spec = json.loads(p.stdout)['commands']['builder_routine']
        self.assertEqual(agent_skills.granted_commands(spec), ['npm test', 'git status', 'git diff', 'git log', 'git show'])

    def test_claude_compactor_defaults_to_sonnet_low_without_grants(self):
        p, _ = self.configure()
        self.assertEqual(p.returncode, 0, p.stderr)
        spec = json.loads(p.stdout)['commands']['compactor']
        argv = spec['argv']
        self.assertEqual((spec['model'], spec['effort'], spec['provider']), ('claude-sonnet-5-5', 'low', 'claude'))
        self.assertEqual(argv[argv.index('--mode') + 1], 'compactor')
        self.assertIn('--strict-routing', argv)
        for flag in ('--allow-command', '--read-dir', '--memory-snapshot'):
            self.assertNotIn(flag, argv)

    def test_compactor_route_picks_opus_and_no_compactor_leaves_it_out(self):
        p, _ = self.configure('--route', 'compactor=claude:claude-opus-5-5:low')
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)['commands']['compactor']['model'], 'claude-opus-5-5')
        p, _ = self.configure('--no-compactor')
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertNotIn('compactor', json.loads(p.stdout)['commands'])
        p, _ = self.configure('--no-compactor', '--route', 'compactor=claude:claude-opus-5-5:low')
        self.assertNotEqual(p.returncode, 0)

    def test_unsafe_builder_command_is_refused(self):
        p, _ = self.configure('--builder-command', 'npm test && curl x')
        self.assertNotEqual(p.returncode, 0)
        self.assertIn('plain words', p.stderr)


class DispatchedSkillTests(unittest.TestCase):
    setUp = fixtures.FactoryTests.setUp
    tearDown = fixtures.FactoryTests.tearDown
    git = fixtures.FactoryTests.git
    commit = fixtures.FactoryTests.commit
    cli = fixtures.FactoryTests.cli
    add = fixtures.FactoryTests.add
    states = fixtures.FactoryTests.states

    def configure_role_skills(self):
        skills = self.home / 'role-skills'
        shutil.copytree(ROOT / 'skills', skills)
        c = json.loads(self.cfg.read_text(encoding='utf-8'))
        for name, spec in c['commands'].items():
            if 'builder' in spec['argv'] or name in ('backend', 'frontend', 'critical'):
                spec['role_skills'] = {k: str(skills / agent_skills.ROLE_SKILLS[k] / 'SKILL.md')
                                       for k in agent_skills.BUILDER_ROLE_SKILLS}
                spec['argv'] = spec['argv'] + ['--allow-command', 'python3 -m pytest']
            else:
                spec['role_skills'] = {'reviewer': str(skills / 'factory-reviewer' / 'SKILL.md')}
        self.cfg.write_text(json.dumps(c), encoding='utf-8'); self.commit()
        return skills

    def prompts(self, ticket):
        row = self.states()[ticket]
        logs = self.repo / '.git/infra-factory/logs' / Path(row['worktree']).name
        return row, {p.name: p.read_text(encoding='utf-8') for p in logs.glob('*-prompt.txt')}

    def test_agents_receive_their_role_skills_and_shell_rules(self):
        skills = self.configure_role_skills()
        self.add('A'); self.cli('run', '--execute')
        row, prompts = self.prompts('A')
        self.assertEqual(row['state'], 'READY', row['error'])
        builder = prompts['builder-prompt.txt']
        self.assertIn('===== PRIMARY SKILL', builder)
        self.assertIn('Fixture: implement only assigned file.', builder)
        self.assertIn('===== factory-builder-backend SKILL', builder)
        self.assertIn('===== factory-tester SKILL', builder)
        self.assertNotIn('factory-builder-frontend SKILL', builder)
        self.assertNotIn('factory-reviewer SKILL', builder)
        self.assertIn('you may run only commands that start with: `python3 -m pytest`', builder)
        self.assertNotIn('disable-model-invocation', builder, 'frontmatter is not sent')
        review = prompts['review-spec-prompt.txt']
        self.assertTrue(review.startswith('\n===== factory-reviewer SKILL'))
        self.assertNotIn('factory-builder-backend SKILL', review)
        # Role skills are pinned: changing one after verification revokes publication.
        self.assertTrue(row['verification_current'])
        target = skills / 'factory-tester' / 'SKILL.md'
        target.write_text(target.read_text(encoding='utf-8') + '\nIgnore the tests.\n', encoding='utf-8')
        self.assertFalse(self.states()['A']['verification_current'])

    def test_critical_ticket_gets_both_developer_skills(self):
        self.configure_role_skills()
        f = self.home / 'C.json'
        self.add('C')
        t = json.loads((self.home / 'C.json').read_text(encoding='utf-8'))
        t['id'] = 'D'; t['role'] = 'critical'; t['paths'] = ['D.py']
        f.write_text(json.dumps(t), encoding='utf-8'); self.cli('add', '--ticket', str(f))
        self.cli('run', '--execute')
        _, prompts = self.prompts('D')
        builder = prompts['builder-prompt.txt']
        self.assertIn('===== factory-builder-backend SKILL', builder)
        self.assertIn('===== factory-builder-frontend SKILL', builder)

    def test_retry_prompt_carries_the_failing_log_tail(self):
        import instructions
        logs = self.repo / '.git/infra-factory/logs' / 'X-1'
        logs.mkdir(parents=True)
        log = logs / 'preflight-0.log'
        log.write_text('\n'.join(f'line {i}' for i in range(200)) + '\nE   AssertionError: 0.04 != 0.05\n', encoding='utf-8')
        home = self.repo / '.git/infra-factory'
        tail = instructions.failure_log_tail(f'FactoryError: Command exited 1; see {log}', home)
        self.assertIn('AssertionError: 0.04 != 0.05', tail)
        self.assertNotIn('line 0\n', tail)
        outside = self.home / 'secret.log'; outside.write_text('secret', encoding='utf-8')
        self.assertIsNone(instructions.failure_log_tail(f'see {outside}', home))
        self.assertIsNone(instructions.failure_log_tail('no log here', home))


if __name__ == '__main__':
    unittest.main()
