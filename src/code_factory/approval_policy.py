"""Standing approval policy: a human-authored rule that may sign off risk gates.

Modelled on ARTEX's turbo mode: the gate stays on, a deterministic rule makes the
routine decisions and each one is recorded as `decided_by: policy`. Anything the
rule does not clearly cover still waits for a person. The policy lives in the
committed project configuration, so builders cannot edit it (protected path),
every approval is bound to the configuration hash, and changing the policy
invalidates earlier candidates.

The controller, never a model, evaluates the rule. A policy can approve at most
`medium` risk, never a critical-role ticket, never a candidate the independent
risk assessor asked a person to see, never a risk assessment made by a scripted
fixture or a candidate reviewed by one, never protected or excluded paths, and never code produced by an automatic repair.
"""
from __future__ import annotations

KEYS = {'author', 'max_level', 'exclude_paths', 'note'}
APPROVABLE = ('low', 'medium')


def validate(policy, review_policy_config):
    if policy is None:
        return None
    if not isinstance(policy, dict) or set(policy) != KEYS:
        raise ValueError('approval_policy requires exactly: ' + ', '.join(sorted(KEYS)))
    if (review_policy_config or {}).get('risk') is None:
        raise ValueError('approval_policy needs review_policy.risk: there is no risk gate to sign off')
    if policy['max_level'] not in APPROVABLE:
        raise ValueError('approval_policy.max_level must be low or medium; high and critical always need a person')
    for key in ('author', 'note'):
        if not isinstance(policy[key], str) or not policy[key].strip():
            raise ValueError(f'approval_policy.{key} must be a nonempty string naming the human owner and intent')
    paths = policy['exclude_paths']
    if not isinstance(paths, list) or not all(isinstance(p, str) and p.strip() for p in paths):
        raise ValueError('approval_policy.exclude_paths must be a list of nonempty glob strings')
    return policy


def decide(policy, risk, files, ticket, repaired, protected, matches, scripted_lenses=()):
    """Return the list of reasons the policy cannot approve; empty means approve."""
    from code_factory.review_policy import LEVELS
    if policy is None:
        return ['no approval_policy is configured']
    reasons = []
    if not isinstance(risk, dict) or not risk.get('requires_human'):
        reasons.append('candidate does not require a risk approval')
        return reasons
    if LEVELS.index(risk['level']) > LEVELS.index(policy['max_level']):
        reasons.append(f"risk level {risk['level']} exceeds policy maximum {policy['max_level']}")
    if (risk.get('assessment') or {}).get('requires_human'):
        reasons.append('the independent risk assessor explicitly asked for a person')
    if risk.get('scripted_assessor') or (risk.get('routing') or {}).get('provider') == 'scripted':
        reasons.append('the risk assessment came from a scripted fixture, not an independent assessor')
    if scripted_lenses:
        reasons.append('reviews came from a scripted fixture, not an AI reviewer: ' + ', '.join(sorted(scripted_lenses)))
    if ticket.get('role') == 'critical':
        reasons.append('critical-role tickets always need a person')
    if repaired:
        reasons.append('candidate was produced by a repair; a person reviews repaired code')
    guarded = [f for f in files if protected(f)]
    if guarded:
        reasons.append('changes protected paths: ' + ', '.join(guarded))
    if policy['exclude_paths'] and matches(files, policy['exclude_paths']):
        reasons.append('changes a path excluded by the policy')
    return reasons
