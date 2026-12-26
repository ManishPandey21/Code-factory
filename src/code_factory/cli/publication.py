"""Guarded draft-PR publication and standing-policy approval."""
from __future__ import annotations
import json
import re
from pathlib import Path
import subprocess
import time
from code_factory import review_policy
from code_factory.ticket_controls import require_unheld

from code_factory.runtime import FactoryError, TransientError, config_hash, diff_paths, dirty, git, invoke, protected, require_committed_config, within
from code_factory.records import connect, update
from code_factory.evidence import verify_candidate


def publish(repo, home, c, ticket_id, execute):
    with connect(home) as con:
        require_unheld(con, ticket_id)
        row = con.execute('SELECT * FROM tickets WHERE id=?', (ticket_id,)).fetchone()
        from code_factory.issue_intake import issue_link
        source_issue = issue_link(con, ticket_id)
    if source_issue:
        from code_factory.issue_intake import origin_repository
        if origin_repository(repo) != source_issue['repository']:
            raise FactoryError('Linked issue repository no longer matches origin')
    if not row or row['state'] != 'READY':
        raise FactoryError('Only READY tickets may be published')
    verify_candidate(repo, c, row)  # refuses a stale candidate
    checks = json.loads(row['checks_json'])
    head, base, branch = row['head_sha'], row['base_sha'], row['branch']
    work = Path(row['worktree'])
    from code_factory.ledger_chain import anchor_text, publication_anchor
    try:
        anchor = publication_anchor(home / 'ledger.sqlite3')
    except ValueError as exc:
        raise FactoryError(str(exc)) from exc
    print(json.dumps({'dry_run': not execute, 'ticket': ticket_id, 'head': head, 'base': base, 'branch': branch, 'draft': True,
                      'source_issue': source_issue['url'] if source_issue else None,
                      'ledger_anchor': f"{anchor['sequence']}:{anchor['hash']}" if anchor['hash'] else None}), flush=True)
    if not execute:
        return 0
    logs = home / 'logs' / ('publish-' + ticket_id + '-' + str(time.time_ns()))
    logs.mkdir(parents=True)
    pushed = False
    try:
        def remote(args, output):
            # stdout is parsed, so stderr (SSH host-key warnings, gh update notices) is kept apart.
            try:
                invoke(args, repo, output, c['timeout_seconds'], split_stderr=True)
            except (FactoryError, OSError, subprocess.SubprocessError) as exc:
                raise TransientError(f'{args[0]} {args[1]} failed: {exc}') from exc
        def verify_remote_base(label):
            output = logs / ('remote-base-' + label + '.txt')
            remote_ref = c['base_ref'] if c['base_ref'].startswith('refs/heads/') else 'refs/heads/' + c['base_ref']
            remote(['git', 'ls-remote', '--exit-code', 'origin', remote_ref], output)
            lines = output.read_text(encoding='utf-8').splitlines()
            expected = base + '\t' + remote_ref
            if lines != [expected]:
                raise FactoryError('Origin base differs from reviewed base; fresh checks/review required')
        verify_remote_base('before')
        # Revalidate all risk, approval, review and test artifacts after remote access.
        reviewed = verify_candidate(repo, c, row)
        if dirty(work) or git(work, 'rev-parse', 'HEAD') != head or git(repo, 'rev-parse', c['base_ref']) != base:
            raise FactoryError('Snapshot changed during publication checks')
        remote(['git', 'push', 'origin', head + ':refs/heads/' + branch], logs / 'push.log')
        pushed = True
        verify_remote_base('after-push')
        gh_repository = ['--repo', 'github.com/' + source_issue['repository']] if source_issue else []
        def lookup_pr(filename):
            output = logs / filename
            remote(['gh', 'pr', 'list', '--state', 'open', '--head', branch, '--base', c['base_ref'],
                    '--json', 'url,isDraft,headRefOid', *gh_repository], output)
            results = json.loads(output.read_text(encoding='utf-8'))
            if source_issue and (not isinstance(results, list) or any(
                    not isinstance(pr, dict) or not isinstance(pr.get('url'), str) or
                    not re.fullmatch(r'https://github\.com/' + re.escape(source_issue['repository']) +
                                     r'/pull/[1-9][0-9]*', pr['url'], re.I) for pr in results)):
                raise FactoryError('Draft PR repository differs from linked issue/origin')
            return results
        prs = lookup_pr('pr-lookup.json')
        if prs:
            if len(prs) != 1 or not prs[0]['isDraft'] or prs[0]['headRefOid'] != head:
                raise FactoryError('Existing PR is not a unique draft at the reviewed commit')
            url = prs[0]['url']
        else:
            t = json.loads(row['ticket'])
            body = logs / 'pr-body.md'
            body.write_text(f"Ticket: {ticket_id}\n\nCandidate: {head}\nBase: {base}\n\n"
                            'LOCAL verification only: independently executed policy-selected tests and every policy-selected cold review passed on this exact commit.\n\n'
                            'Evidence digests: ' + ', '.join(checks['cold'].values()) + '\n\n' +
                            scripted_notice(reviewed) +
                            'This draft requires human review and merge. No automatic merge is enabled.\n\n' +
                            anchor_text(anchor) +
                            ('\nRefs ' + source_issue['url'] + '\n' if source_issue else ''), encoding='utf-8')
            remote(['gh', 'pr', 'create', '--draft', '--base', c['base_ref'], '--head', branch,
                    '--title', (ticket_id + ': ' + t['title']).replace('\n', ' ')[:200], '--body-file', str(body), *gh_repository],
                   logs / 'pr-create.log')
            prs = lookup_pr('pr-verify.json')
            if len(prs) != 1 or not prs[0]['isDraft'] or prs[0]['headRefOid'] != head:
                raise FactoryError('Draft creation result could not be verified')
            url = prs[0]['url']
        verify_remote_base('after-pr')
        if dirty(work) or git(work, 'rev-parse', 'HEAD') != head or git(repo, 'rev-parse', c['base_ref']) != base:
            raise FactoryError('Local snapshot changed during publication; remote draft may exist')
        verify_candidate(repo, c, row)
        update(home, ticket_id, 'READY', pr_url=url, error=None)
        print(json.dumps({'draft_pr': url, 'head': head}))
        return 0
    except TransientError as exc:
        # A network/auth/CLI failure says nothing about the candidate. Keep READY so the
        # owner can fix the transport and rerun publish, which re-validates everything.
        message = ('Publication incomplete: branch was pushed but the draft PR is unconfirmed; rerun publish. ' if pushed
                   else 'Publication did not start. ') + str(exc) + ' Local verification retained.'
        update(home, ticket_id, 'READY', error=message)
        raise TransientError(message)
    except Exception as exc:
        message = ('Publication partial: branch was pushed; inspect remote/PR before retry. ' if pushed else 'Publication failed before confirmed push. ') + str(exc)
        update(home, ticket_id, 'BLOCKED', error=message)
        raise FactoryError(message)


def policy_approve(repo, home, c, args):
    """Sign off a risk gate under the committed approval_policy. Caller holds the lock."""
    from code_factory import approval_policy
    if args.execute:
        require_committed_config(repo, c)
    with connect(home) as con:
        require_unheld(con, args.ticket)
        row = con.execute('SELECT * FROM tickets WHERE id=?', (args.ticket,)).fetchone()
        table = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='repair_requests'").fetchone()
        repaired = bool(table and con.execute('SELECT 1 FROM repair_requests WHERE ticket_id=?', (args.ticket,)).fetchone())
    if not row or row['state'] != 'AWAITING_HUMAN' or row['head_sha'] != args.head:
        raise FactoryError('Policy approval requires the exact AWAITING_HUMAN candidate')
    review = verify_candidate(repo, c, row, require_approval=False)
    risk = review.get('risk') or {}
    if risk.get('digest') != args.risk_digest:
        raise FactoryError('Risk digest changed')
    policy = c.get('approval_policy')
    files = diff_paths(Path(row['worktree']), row['base_sha'], row['head_sha'])
    def guarded(path):
        return protected(path) or any(within(path, x) for x in c.get('protected_paths', []))
    scripted = [k for k, r in (review.get('lenses') or {}).items() if review_policy.scripted_routing(r)]
    reasons = approval_policy.decide(policy, risk, files, json.loads(row['ticket']), repaired,
                                     guarded, review_policy.matches, scripted)
    decision = {'dry_run': not args.execute, 'ticket': args.ticket, 'head': args.head,
                'risk_level': risk.get('level'), 'approve': not reasons, 'declined_because': reasons}
    print(json.dumps(decision), flush=True)
    if reasons:
        raise FactoryError('Standing approval policy declined: ' + '; '.join(reasons))
    if not args.execute:
        return 0
    review['human_approval'] = {
        'head': args.head, 'risk_digest': args.risk_digest, 'policy': config_hash(c), 'decided_by': 'policy',
        'reviewer': 'standing policy authored by ' + policy['author'].strip(),
        'note': f"Risk {risk['level']} within policy maximum {policy['max_level']}. Policy intent: {policy['note'].strip()}",
        'at': time.time()}
    update(home, args.ticket, 'READY', review_json=json.dumps(review), error=None)
    print(json.dumps({'id': args.ticket, 'head': args.head, 'state': 'READY', 'decided_by': 'policy'}))
    return 0


def scripted_notice(review):
    """Say plainly which reviews came from a scripted fixture: they are not AI reviews."""
    lenses = sorted(k for k, r in (review.get('lenses') or {}).items() if review_policy.scripted_routing(r))
    names = [lens + ' review' for lens in lenses]
    if review_policy.scripted_routing(review.get('risk')):
        names.append('risk assessment')
    if not names:
        return ''
    return ('SCRIPTED FIXTURE, NOT AN AI MODEL: the ' + ', '.join(names) + (' were' if len(names) > 1 else ' was') +
            ' produced by a scripted fixture, not by an AI reviewer.\n\n')

