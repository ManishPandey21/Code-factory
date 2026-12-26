import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';
import * as schema from './schemas';
import { ApiShapeError, validate, type Check } from './validate';

// Real responses from a factory run, recorded by tests/test_console_contract.py, which also fails
// when the API's fields drift from these files.
const FIXTURES = join(__dirname, 'fixtures', 'api');

const CHECKS: Record<string, [string, Check<unknown>]> = {
  queue: ['queue', schema.queueResponse], 'goal-queue': ['queue', schema.queueResponse],
  'ticket-awaiting-human': ['ticket', schema.ticketDetail], 'ticket-ready': ['ticket', schema.ticketDetail],
  'ticket-blocked': ['ticket', schema.ticketDetail], 'ticket-pending': ['ticket', schema.ticketDetail],
  goal: ['goal', schema.goalDetail], snapshot: ['snapshot', schema.snapshot],
  graph: ['graph', schema.graphResponse], 'goal-graph': ['graph', schema.graphResponse],
  floor: ['floor', schema.floorResponse], audit: ['audit', schema.auditResponse],
  'audit-event': ['audit', schema.auditEvent], worktrees: ['worktrees', schema.worktreesResponse],
  agents: ['agents', schema.agentsResponse], 'goal-agents': ['agents', schema.agentsResponse],
  runs: ['runs', schema.runsResponse], 'run-log': ['run-log', schema.runLog],
};

function fixture(name: string): unknown {
  return JSON.parse(readFileSync(join(FIXTURES, `${name}.json`), 'utf-8'));
}

function shapeError(run: () => unknown): ApiShapeError {
  try {
    run();
  } catch (error) {
    if (error instanceof ApiShapeError) return error;
    throw error;
  }
  throw new Error('expected an ApiShapeError');
}

describe('API response checks', () => {
  it('has a check for every recorded response', () => {
    const files = readdirSync(FIXTURES).filter((f) => f.endsWith('.json')).map((f) => f.slice(0, -5)).sort();
    expect(files).toEqual(Object.keys(CHECKS).sort());
  });

  it.each(Object.entries(CHECKS))('accepts the real %s response', (name, [endpoint, check]) => {
    const data = fixture(name);
    const checked = validate(endpoint, check, data);
    if (name !== 'goal') expect(checked).toEqual(data);   // the goal's INVALID proposals are cleaned: see below
  });

  it('keeps only the usable fields of an INVALID proposal', () => {
    const goal = validate('goal', schema.goalDetail, fixture('goal'));
    const byId = Object.fromEntries(goal.proposals.map((p) => [p.id, p]));
    // What the planner wrote stays readable; a field of the wrong type is left out rather than failing the goal.
    expect(byId['G-X1'].ticket).toEqual({ title: 'half a ticket' });
    expect(byId['G-X1'].derived_from).toEqual([1, null]);
    expect(byId['G-X2'].ticket).toBeNull();
    expect(byId['G-B'].ticket).toEqual((fixture('goal') as { proposals: { id: string; ticket: unknown }[] })
      .proposals.find((p) => p.id === 'G-B')!.ticket);
  });

  it('keeps a failed review whose acceptance tests are malformed', () => {
    const ticket = fixture('ticket-blocked') as { review: { lenses: Record<string, { acceptance_tests: unknown }> } };
    const lens = Object.keys(ticket.review.lenses)[0];
    ticket.review.lenses[lens].acceptance_tests = [{ acceptance: 'first', tests: 'none' }];
    const checked = validate('ticket', schema.ticketDetail, ticket);
    expect(checked.review.lenses[lens].acceptance_tests).toBeUndefined();
  });

  it('names the endpoint and the field that does not fit', () => {
    const data = fixture('queue') as { items: Record<string, unknown>[] };
    data.items[1].priority = 3;
    const error = shapeError(() => validate('queue', schema.queueResponse, data));
    expect(error.message).toBe('Unexpected response from the factory API (queue): queue.items[1].priority should be a string, got number 3');
    expect([error.endpoint, error.path]).toEqual(['queue', 'queue.items[1].priority']);
  });

  it('refuses a missing field, a wrong container and a non-object', () => {
    const ticket = fixture('ticket-ready') as Record<string, unknown>;
    delete ticket.diff;
    expect(shapeError(() => validate('ticket', schema.ticketDetail, ticket)).path).toBe('ticket.diff');
    const graph = fixture('graph') as Record<string, unknown>;
    graph.nodes = {};
    expect(shapeError(() => validate('graph', schema.graphResponse, graph)).message).toContain('graph.nodes should be an array, got an object');
    expect(shapeError(() => validate('runs', schema.runsResponse, '<html>')).message).toContain('runs should be an object');
    expect(shapeError(() => validate('floor', schema.floorResponse, { ...(fixture('floor') as object), now: Number.NaN })).path).toBe('floor.now');
  });

  it('tolerates new fields and new enum values', () => {
    const data = fixture('snapshot') as { tickets: Record<string, unknown>[]; added?: number };
    data.added = 1;
    data.tickets[0].state = 'SOME_NEW_STATE';
    data.tickets[0].extra = { x: 1 };
    expect(validate('snapshot', schema.snapshot, data)).toEqual(data);
  });

  it('tells resolved and unknown record references apart', () => {
    const goal = fixture('goal') as { proposals: { derived: Record<string, unknown>[] }[] };
    const derived = goal.proposals.flatMap((p) => p.derived);
    expect(derived.some((d) => d.found === true) && derived.some((d) => d.found === false)).toBe(true);
    const unknown = derived.find((d) => d.found === false)!;
    unknown.record = { id: 1 };
    expect(shapeError(() => validate('goal', schema.goalDetail, goal)).message).toContain('a resolved or unknown record reference');
  });
});
