import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import type { TicketDetail } from '@/lib/types';
import { ActionDialog, type GateAction } from './action-dialog';

const HEAD_A = 'a'.repeat(40);
const HEAD_B = 'b'.repeat(40);
const DIGEST_A = 'd1'.repeat(32);
const DIGEST_B = 'd2'.repeat(32);

function detail({ head = HEAD_A, digest = DIGEST_A, holdVersion = 0 } = {}): TicketDetail {
  const base = ['python3', '/factory/factory.py'];
  const target = ['--repo', '/repo', '--ticket', 'T1'];
  return {
    id: 'T1', state: 'AWAITING_HUMAN',
    ticket: { id: 'T1', title: 'Widget', description: '', acceptance: [], paths: [], depends_on: [], role: 'backend' },
    attempts: 1, head, base: null, branch: null, worktree: null, error: null, pr_url: null,
    hold_reason: null, hold_version: holdVersion,
    review: { verdict: 'PASS', lenses: {} },
    risk: { level: 'high', requires_human: true, assessor_requested_human: false, rationale: null, digest },
    approval: null,
    context: { breaker: { open: false, failures: 0 }, boundaries: [] },
    diff: { files: [], stat: '', patch: '', truncated: false },
    logs: { directory: null, files: [], tails: {} },
    events: [], autopilot: [],
    commands: {
      approve: [...base, 'approve', ...target, '--head', head, '--risk-digest', digest, '--reviewer', '{reviewer}', '--note', '{note}'],
      reject: [...base, 'reject', ...target, '--expect-head', head, '--reason', '{reason}'],
      hold: [...base, 'hold', ...target, '--hold-version', String(holdVersion), '--reason', '{reason}'],
    },
    not_instrumented: [],
  };
}

function open(action: GateAction, d: TicketDetail) {
  const view = render(<ActionDialog action={action} detail={d} onOpenChange={() => {}} />);
  if (action === 'approve') fireEvent.change(screen.getByLabelText('Reviewer'), { target: { value: 'Dana' } });
  fireEvent.change(screen.getByRole('textbox', { name: /note|reject|look/i }), { target: { value: 'looked at it' } });
  fireEvent.click(screen.getByRole('checkbox'));
  return view;
}

const commandBlock = () => document.querySelector('pre');

beforeEach(() => localStorage.clear());
afterEach(cleanup);

describe('ActionDialog', () => {
  const changes: [GateAction, string, Parameters<typeof detail>[0], string][] = [
    ['approve', 'head', { head: HEAD_B }, HEAD_B],
    ['approve', 'risk digest', { digest: DIGEST_B }, DIGEST_B],
    ['reject', 'head', { head: HEAD_B }, HEAD_B],
    ['escalate', 'hold version', { holdVersion: 1 }, '--hold-version 1 '],
  ];

  it.each(changes)('resets confirmation when head or digest changes on refresh (%s, %s)', (action, _field, live, expected) => {
    const view = open(action, detail());
    expect(commandBlock()?.textContent).toBeTruthy();
    expect(commandBlock()?.textContent).not.toContain(expected);

    view.rerender(<ActionDialog action={action} detail={detail(live)} onOpenChange={() => {}} />);
    expect(commandBlock()).toBeNull();
    expect(screen.getByRole('alert').textContent).toContain('Candidate changed');
    expect((screen.getByRole('checkbox') as HTMLInputElement).checked).toBe(false);

    // Review again binds the dialog to the live candidate; it must be confirmed afresh.
    fireEvent.click(screen.getByRole('button', { name: 'Review again' }));
    expect(screen.queryByRole('alert')).toBeNull();
    expect(commandBlock()).toBeNull();
    fireEvent.click(screen.getByRole('checkbox'));
    expect(commandBlock()?.textContent).toContain(expected);
  });

  it('ignores changes to fields the action does not depend on', () => {
    const view = open('reject', detail());
    view.rerender(<ActionDialog action="reject" detail={detail({ digest: DIGEST_B, holdVersion: 3 })} onOpenChange={() => {}} />);
    expect(screen.queryByRole('alert')).toBeNull();
    expect(commandBlock()?.textContent).toContain(`--expect-head ${HEAD_A}`);
  });

  it('keeps the command through a refresh that changes nothing', () => {
    const view = open('approve', detail());
    const before = commandBlock()?.textContent;
    view.rerender(<ActionDialog action="approve" detail={detail()} onOpenChange={() => {}} />);
    expect(commandBlock()?.textContent).toBe(before);
    expect(before).toContain("--note 'looked at it'");
  });
});
