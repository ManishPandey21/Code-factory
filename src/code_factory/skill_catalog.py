"""On-demand skills: the owner's catalog, the per-run snapshot for skill_mcp.py, and what a run invoked.

Configuration (both optional, in .infra-factory/config.json):

* ``on_demand_skills``: absolute SKILL.md paths a builder may load with the Skill tool. Each must
  have a name and a one-line description, and must not be user-invoked only.
* ``skill_mcps``: the MCP servers skills may declare in their ``mcps`` frontmatter, by name:
  ``{"name": {"command": "...", "args": [...], "env_keys": ["TOKEN_NAME"]}}``. A skill that names a
  server not listed here is refused when the configuration is loaded.

A builder command offers the tools when its argv carries ``--skill-catalog {skill_catalog}
--skill-outbox {skill_outbox}`` (``configure.py --on-demand-skill`` adds them).
"""
import hashlib
import json
from pathlib import Path
import re

from code_factory.skill_inventory import NAME, manifest

MAX_SKILLS = 50
ENV_KEY = re.compile(r'[A-Z_][A-Z0-9_]{0,63}')
OUTBOX_BYTES = 256 * 1024


class SkillConfigError(ValueError):
    pass


def offered(spec):
    return isinstance(spec, dict) and '{skill_catalog}' in spec.get('argv', [])


def validate_settings(c):
    """Check on_demand_skills and skill_mcps; returns the parsed manifests by name."""
    paths = c.get('on_demand_skills', [])
    servers = c.get('skill_mcps', {})
    if not isinstance(paths, list) or len(paths) > MAX_SKILLS:
        raise SkillConfigError(f'on_demand_skills must be a list of at most {MAX_SKILLS} SKILL.md paths')
    if not isinstance(servers, dict):
        raise SkillConfigError('skill_mcps must be an object')
    for name, spec in servers.items():
        if not NAME.fullmatch(name) or not isinstance(spec, dict) or set(spec) - {'command', 'args', 'env_keys'}:
            raise SkillConfigError(f'skill_mcps.{name}: give command, and optionally args and env_keys')
        if not isinstance(spec.get('command'), str) or not spec['command']:
            raise SkillConfigError(f'skill_mcps.{name}.command must be a nonempty string')
        if not isinstance(spec.get('args', []), list) or not all(isinstance(a, str) for a in spec.get('args', [])):
            raise SkillConfigError(f'skill_mcps.{name}.args must be a list of strings')
        keys = spec.get('env_keys', [])
        if not isinstance(keys, list) or not all(isinstance(k, str) and ENV_KEY.fullmatch(k) for k in keys):
            raise SkillConfigError(f'skill_mcps.{name}.env_keys must be a list of environment variable names')
    found = {}
    for raw in paths:
        path = Path(raw) if isinstance(raw, str) else None
        if path is None or not path.is_absolute() or path.name != 'SKILL.md' or path.is_symlink() or not path.is_file():
            raise SkillConfigError(f'on_demand_skills entry must be an existing absolute SKILL.md: {raw!r}')
        try:
            meta = manifest(path)
        except (OSError, ValueError) as exc:
            raise SkillConfigError(str(exc)) from None
        if meta['name'] != path.parent.name:
            raise SkillConfigError(f'skill name {meta["name"]!r} does not match its folder: {path}')
        if meta['user_invoked_only']:
            raise SkillConfigError(f'skill {meta["name"]} is user-invoked only and cannot be loaded by an agent')
        if not meta['description']:
            raise SkillConfigError(f'skill {meta["name"]} needs a description so an agent can choose it')
        if meta['name'] in found:
            raise SkillConfigError(f'two on-demand skills are named {meta["name"]}')
        missing = [s for s in meta['mcps'] if s not in servers]
        if missing:
            raise SkillConfigError(f'skill {meta["name"]} declares MCP servers not in skill_mcps: {", ".join(missing)}')
        found[meta['name']] = {**meta, 'path': str(path.resolve())}
    return found


def catalog(c):
    """The per-run catalog skill_mcp.py reads: every on-demand skill with its SHA-256, and the servers they use."""
    skills = validate_settings(c)
    entries = []
    for name in sorted(skills):
        meta = skills[name]
        sha = hashlib.sha256(Path(meta['path']).read_bytes()).hexdigest()
        entries.append({k: meta[k] for k in ('name', 'description', 'license', 'compatibility', 'mcps', 'path')}
                       | {'sha256': sha})
    used = sorted({s for e in entries for s in e['mcps']})
    servers = {s: dict(c['skill_mcps'][s]) for s in used}
    return {'schema': 1, 'skills': entries, 'servers': servers}


def write(path, data):
    Path(path).write_text(json.dumps(data, indent=1, sort_keys=True), encoding='utf-8')


def read_outbox(outbox):
    """What a run did with its skills: the skills invoked (name, sha256) and a count of forwarded tool calls."""
    path = Path(outbox) / 'skills.jsonl'
    if not path.exists():
        return {'invoked': [], 'calls': 0, 'failed_calls': 0}
    if path.is_symlink() or not path.is_file() or path.stat().st_size > OUTBOX_BYTES:
        raise ValueError('skill outbox log is not a regular file of acceptable size')
    invoked, calls, failed = [], 0, 0
    for line in path.read_text(encoding='utf-8').splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        if event.get('event') == 'invoked' and isinstance(event.get('skill'), str) and NAME.fullmatch(event['skill']):
            if event['skill'] not in [i['skill'] for i in invoked]:
                invoked.append({'skill': event['skill'], 'sha256': str(event.get('sha256', ''))[:64]})
        elif event.get('event') == 'call':
            calls += 1
            failed += 0 if event.get('ok') else 1
    return {'invoked': invoked, 'calls': calls, 'failed_calls': failed}


def invoked_before(home, tid):
    """Names of the on-demand skills earlier runs of this ticket invoked, in first-invocation order."""
    from code_factory.records import connect
    with connect(home) as con:
        rows = con.execute('SELECT details FROM events WHERE ticket_id=? ORDER BY sequence', (tid,)).fetchall()
    names = []
    for row in rows:
        try:
            details = json.loads(row['details'])
        except ValueError:
            continue
        if isinstance(details, dict) and details.get('action') == 'skills_invoked':
            for item in details.get('invoked') or []:
                name = item.get('skill') if isinstance(item, dict) else None
                if isinstance(name, str) and name not in names:
                    names.append(name)
    return names
