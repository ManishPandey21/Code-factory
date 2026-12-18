'use client';

import { useEffect, useMemo, useState } from 'react';
import Link from 'next/link';
import { GitBranch, Goal, Loader2, Search } from 'lucide-react';
import { useGraph } from '@/lib/api';
import type { GraphGoal, GraphResponse, Phase } from '@/lib/types';
import { Badge } from '@/components/ui/badge';
import { Input } from '@/components/ui/field';
import { cn } from '@/lib/utils';
import { DagCanvas } from './dag-canvas';
import { relayer, type LineItem } from './layout';
import { PHASE_STYLE } from './node-card';
import { TicketDrawer } from './ticket-drawer';

const PHASES: Phase[] = ['pending', 'in_progress', 'blocked', 'done', 'failed'];

/** Everything upstream and downstream of a ticket: what it waits on and what waits on it. */
function lineage(graph: GraphResponse, id: string) {
  const up = new Map<string, string[]>(); const down = new Map<string, string[]>();
  for (const e of graph.edges) {
    up.set(e.to, [...(up.get(e.to) ?? []), e.from]);
    down.set(e.from, [...(down.get(e.from) ?? []), e.to]);
  }
  const seen = new Set([id]);
  for (const map of [up, down]) {
    const stack = [id];
    while (stack.length) for (const next of map.get(stack.pop()!) ?? []) if (!seen.has(next)) { seen.add(next); stack.push(next); }
  }
  return seen;
}

const GOAL_TONE: Record<GraphGoal['state'], 'live' | 'gate' | 'ok' | 'neutral'> = {
  OPEN: 'live', COMPLETE_PROPOSED: 'gate', CLOSED: 'ok', ABANDONED: 'neutral',
};

interface Group { goal: GraphGoal | null; items: LineItem[] }

/** One lane per goal (its tickets and pending proposals), then tickets that belong to no goal. */
function groups(data: GraphResponse): Group[] {
  const goals = data.goals ?? [];
  if (!goals.length) return [{ goal: null, items: data.nodes }];
  const known = new Set(goals.map((g) => g.id));
  const out: Group[] = goals
    .map((g) => ({ goal: g, items: relayer<LineItem>([...data.nodes.filter((n) => n.goal === g.id), ...data.proposals.filter((p) => p.goal === g.id)]) }))
    .filter((g) => g.items.length || g.goal.state === 'OPEN' || g.goal.state === 'COMPLETE_PROPOSED');
  const rest = data.nodes.filter((n) => !n.goal || !known.has(n.goal));
  if (rest.length) out.push({ goal: null, items: relayer<LineItem>(rest) });
  return out;
}

function GoalHeader({ goal, items }: Group) {
  if (!goal) {
    return <div className="flex items-center gap-2 px-5 pb-1 pt-4 text-xs font-semibold text-muted">No goal <span className="font-normal text-faint">· tickets added by hand</span></div>;
  }
  const proposals = items.length - goal.tickets.length;
  return (
    <div className="flex flex-wrap items-center gap-x-2 gap-y-1 px-5 pb-1 pt-4">
      <Goal className="size-3.5 text-live" aria-hidden />
      <span className="font-mono text-xs font-semibold text-ink">{goal.id}</span>
      <Badge tone={GOAL_TONE[goal.state]}>{goal.state.replace('_', ' ')}</Badge>
      <span className="min-w-0 max-w-[60ch] truncate text-xs text-muted" title={goal.objective ?? undefined}>{goal.objective}</span>
      <span className="font-mono text-[10px] text-faint">
        {goal.tickets.length} ticket{goal.tickets.length === 1 ? '' : 's'} · {proposals} proposed · planner runs {goal.planner_runs}
      </span>
      {goal.state === 'COMPLETE_PROPOSED' && (
        <Link href={`/gate?ticket=${encodeURIComponent(`goal:${goal.id}`)}`} className="text-[11px] text-gate hover:underline">Confirm in Human Gate →</Link>
      )}
    </div>
  );
}

export function AssemblyLine() {
  const { data, isLoading, error } = useGraph();
  const [selected, setSelected] = useState<string | null>(null);
  const [phases, setPhases] = useState<Set<Phase>>(new Set());
  const [query, setQuery] = useState('');

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setSelected(null); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);
  useEffect(() => { if (selected && data && !data.nodes.some((n) => n.id === selected)) setSelected(null); }, [data, selected]);

  const counts = useMemo(() => {
    const c = Object.fromEntries(PHASES.map((p) => [p, 0])) as Record<Phase, number>;
    data?.nodes.forEach((n) => { c[n.phase] += 1; });
    return c;
  }, [data]);

  const highlight = useMemo(() => {
    if (!data) return null;
    const q = query.trim().toLowerCase();
    if (selected) return lineage(data, selected);
    if (!phases.size && !q) return null;
    const proposals = phases.size ? [] : (data.proposals ?? []).filter((n) => !q || `${n.id} ${n.title}`.toLowerCase().includes(q));
    return new Set([...data.nodes
      .filter((n) => (!phases.size || phases.has(n.phase)) && (!q || `${n.id} ${n.title}`.toLowerCase().includes(q)))
      .map((n) => n.id), ...proposals.map((n) => n.id)]);
  }, [data, selected, phases, query]);

  const node = data?.nodes.find((n) => n.id === selected) ?? null;
  const toggle = (p: Phase) => setPhases((prev) => { const next = new Set(prev); next.has(p) ? next.delete(p) : next.add(p); return next; });

  return (
    <div className="flex min-h-0 flex-1">
      <div className="flex min-w-0 flex-1 flex-col">
        <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-line bg-panel/60 px-5 py-2.5">
          {PHASES.map((p) => (
            <button
              key={p} type="button" onClick={() => toggle(p)} aria-pressed={phases.has(p)}
              className={cn(
                'flex h-7 items-center gap-2 rounded-md border px-2.5 text-xs',
                phases.has(p) ? 'border-line-strong bg-raised text-ink' : 'border-line text-muted hover:text-ink',
              )}
            >
              <span className={cn('size-2 rounded-full', PHASE_STYLE[p].dot)} />
              {PHASE_STYLE[p].label}
              <span className="font-mono text-[11px] text-faint">{counts[p]}</span>
            </button>
          ))}
          <div className="relative ml-2 w-56">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-faint" />
            <Input aria-label="Find ticket" placeholder="Find ticket" value={query} onChange={(e) => setQuery(e.target.value)} className="h-7 pl-8 text-xs" />
          </div>
          <div className="ml-auto flex items-center gap-4 font-mono text-[10px] text-faint">
            <span className="flex items-center gap-1.5"><svg width="22" height="6" aria-hidden><line x1="0" y1="3" x2="22" y2="3" className="stroke-ok/60" strokeWidth="1.5" /></svg>dependency merged</span>
            <span className="flex items-center gap-1.5"><svg width="22" height="6" aria-hidden><line x1="0" y1="3" x2="22" y2="3" className="stroke-zinc-500" strokeWidth="1.5" strokeDasharray="5 4" /></svg>waiting on merge</span>
            <span className="flex items-center gap-1.5"><span className="h-3 w-5 rounded-sm border border-dashed border-gate/60" aria-hidden />proposed, awaits your approval</span>
          </div>
        </div>
        <div className="min-h-0 flex-1 overflow-auto bg-[radial-gradient(circle,rgb(63_63_70/0.35)_1px,transparent_1px)] [background-size:20px_20px]">
          {isLoading ? (
            <div className="grid h-full place-items-center text-sm text-faint"><Loader2 className="size-5 motion-safe:animate-spin" /></div>
          ) : error && !data ? (
            <div className="grid h-full place-items-center p-10 text-center text-sm text-faint">{(error as Error).message}</div>
          ) : data && !(data.goals ?? []).length && data.nodes.length ? (
            <DagCanvas nodes={data.nodes} edges={data.edges} selected={selected} highlight={highlight} onSelect={(id) => setSelected((s) => (s === id ? null : id))} />
          ) : data && (data.goals ?? []).length ? (
            <div className="divide-y divide-line/60 pb-4">
              {groups(data).map((g) => (
                <section key={g.goal?.id ?? '(none)'} aria-label={g.goal ? `Goal ${g.goal.id}` : 'Tickets without a goal'}>
                  <GoalHeader {...g} />
                  {g.items.length ? (
                    <DagCanvas fill={false} nodes={g.items} edges={data.edges} selected={selected} highlight={highlight} onSelect={(id) => setSelected((s) => (s === id ? null : id))} />
                  ) : (
                    <p className="px-5 pb-3 pt-1 text-xs text-faint">No tickets or proposals yet. Autopilot wakes the planner when the goal changes.</p>
                  )}
                </section>
              ))}
            </div>
          ) : (
            <div className="grid h-full place-items-center p-10 text-center">
              <div><GitBranch className="mx-auto mb-3 size-8 text-faint" /><p className="text-sm">No tickets in the ledger yet.</p><p className="mt-1 text-xs text-faint">Tickets appear here after <span className="font-mono">factory.py add</span>.</p></div>
            </div>
          )}
        </div>
        {data && data.edges.some((e) => !e.known) && (
          <p className="border-t border-line px-5 py-1.5 text-[11px] text-gate">Some tickets depend on IDs the ledger does not hold; they will wait until those exist and merge.</p>
        )}
      </div>
      {node && <TicketDrawer key={node.id} node={node} onClose={() => setSelected(null)} />}
    </div>
  );
}
