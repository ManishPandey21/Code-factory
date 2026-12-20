import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import type { GateItem, TicketDetail } from '@/lib/types';

let search = '';
vi.mock('next/navigation', () => ({ useSearchParams: () => new URLSearchParams(search) }));

function item(ticket: string, need: string, category: string): GateItem {
  return {
    key: `${ticket}:${need}`, ticket, state: 'AWAITING_HUMAN', need, detail: `${ticket} needs ${need}`, command: null,
    category, priority: 'high', title: `Ticket ${ticket}`, role: 'backend', risk: 'high', head: null, attempts: 1, updated: 0,
  };
}

const DEFAULT_ITEMS: GateItem[] = [
  item('T1', 'context breaker open', 'Context breaker'),
  item('T1', 'human risk review', 'Risk approval'),
  item('T2', 'human risk review', 'Risk approval'),
];
let ITEMS = DEFAULT_ITEMS;
let COMMANDS: TicketDetail['commands'] = {};

function detail(id: string): TicketDetail {
  return {
    id, state: 'AWAITING_HUMAN',
    ticket: { id, title: `Ticket ${id}`, description: '', acceptance: [], paths: [], depends_on: [], role: 'backend' },
    attempts: 1, head: null, base: null, branch: null, worktree: null, error: null, pr_url: null,
    hold_reason: null, hold_version: 0,
    review: { verdict: null, lenses: {} }, risk: null, approval: null,
    context: { breaker: { open: false, failures: 0 }, boundaries: [] },
    diff: { files: [], stat: '', patch: '', truncated: false },
    logs: { directory: null, files: [], tails: {} },
    events: [], autopilot: [], commands: COMMANDS, not_instrumented: [],
  };
}

vi.mock('@/lib/api', () => ({
  useGateQueue: () => ({ data: { items: ITEMS }, isLoading: false, error: null, dataUpdatedAt: 0 }),
  useTicket: (id: string | null) => ({ data: id ? detail(id) : undefined, isLoading: false, error: null }),
  useGoal: () => ({ data: undefined, isLoading: true, error: null }),
}));

const { HumanGate } = await import('./human-gate');

const selected = () => screen.getAllByRole('option').map((o) => o.getAttribute('aria-selected') === 'true');
const pane = () => within(screen.getByRole('main'));

beforeEach(() => { search = ''; ITEMS = DEFAULT_ITEMS; COMMANDS = {}; });
afterEach(cleanup);

describe('HumanGate', () => {
  it('two rows for one ticket select independently', () => {
    render(<HumanGate />);
    expect(selected()).toEqual([true, false, false]);
    expect(pane().getByText('context breaker open')).toBeTruthy();

    fireEvent.click(within(screen.getAllByRole('option')[1]).getByRole('button'));
    expect(selected()).toEqual([false, true, false]);
    expect(pane().getByText('human risk review')).toBeTruthy();
    expect(pane().getByText('T1 needs human risk review')).toBeTruthy();

    fireEvent.click(within(screen.getAllByRole('option')[0]).getByRole('button'));
    fireEvent.keyDown(document.body, { key: 'j' });
    expect(selected()).toEqual([false, true, false]);
    fireEvent.keyDown(document.body, { key: 'j' });
    expect(selected()).toEqual([false, false, true]);
    expect(pane().getByText('T2 needs human risk review')).toBeTruthy();
    fireEvent.keyDown(document.body, { key: 'k' });
    expect(selected()).toEqual([false, true, false]);
  });

  it.each([
    ['rebuild against current base', 'Rebuild', 'factory.py refresh --ticket T3 (or rerun autopilot with --execute)'],
    ['record merge', 'Record merge', 'factory.py reconcile --execute (or rerun autopilot with --execute)'],
  ])('shows the next command for a %s item even when approve is offered', (need, category, command) => {
    ITEMS = [{ ...item('T3', need, category), command }];
    COMMANDS = { approve: ['python', 'factory.py', 'approve'] };
    render(<HumanGate />);
    expect(pane().getByText(`next: ${command}`)).toBeTruthy();
  });

  it('?ticket= preselects the first item for that ticket', () => {
    search = 'ticket=T2';
    render(<HumanGate />);
    expect(selected()).toEqual([false, false, true]);
  });
});
