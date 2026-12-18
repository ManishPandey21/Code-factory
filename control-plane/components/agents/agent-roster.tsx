'use client';

import { Bot, Cpu, Eye, Hammer, Lightbulb, ShieldAlert } from 'lucide-react';
import type { AgentRoute, AgentRun, AgentsResponse } from '@/lib/types';
import { cn, relativeTime } from '@/lib/utils';
import { seconds } from './run-outcome';

const KIND = {
  builder: { icon: Hammer, label: 'Builder' },
  reviewer: { icon: Eye, label: 'Review lens' },
  risk_assessor: { icon: ShieldAlert, label: 'Risk assessor' },
  planner: { icon: Lightbulb, label: 'Planner · proposes, never approves' },
} as const;

function median(values: number[]) {
  if (!values.length) return null;
  const v = [...values].sort((a, b) => a - b);
  const m = Math.floor(v.length / 2);
  return v.length % 2 ? v[m] : (v[m - 1] + v[m]) / 2;
}

/** The planner works per goal, not per ticket: its runs come from the goal ledger events. */
function PlannerRuns({ agent }: { agent: AgentRoute }) {
  const runs = agent.runs ?? [];
  const failed = runs.filter((r) => r.outcome === 'failed').length;
  return (
    <>
      <dl className="grid grid-cols-2 gap-x-3 gap-y-1 text-[11px]">
        <dt className="text-faint">Runs</dt><dd className="text-muted">{runs.length}{failed ? <span className="text-fail"> · {failed} failed</span> : null}</dd>
        <dt className="text-faint">Goals</dt><dd className="truncate text-muted">{agent.assigned.join(', ') || '—'}</dd>
      </dl>
      {runs.length > 0 && (
        <ol className="space-y-1 border-t border-line pt-2">
          {runs.slice(-4).reverse().map((r) => (
            <li key={`${r.goal}:${r.run}`} className="flex items-baseline gap-2 text-[11px]" title={r.error ?? undefined}>
              <span className="shrink-0 font-mono text-ink">{r.goal} #{r.run}</span>
              <span className={cn('min-w-0 flex-1 truncate', r.outcome === 'failed' ? 'text-fail' : 'text-muted')}>
                {r.outcome === 'failed' ? (r.error ?? 'failed') : r.proposals.length ? `proposed ${r.proposals.join(', ')}` : 'proposed nothing'}
              </span>
              <span className="shrink-0 font-mono text-[10px] text-faint">{relativeTime(r.at)}</span>
            </li>
          ))}
        </ol>
      )}
    </>
  );
}

function AgentCard({ agent, runs }: { agent: AgentRoute; runs: AgentRun[] }) {
  const k = KIND[agent.kind];
  const Icon = k.icon;
  const mine = runs.filter((r) => r.agent === agent.key);
  const last = mine[mine.length - 1];
  const live = agent.status === 'active' || mine.some((r) => r.status === 'running');
  const current = mine.filter((r) => r.status === 'running').map((r) => r.ticket);
  const verdicts = mine.reduce<Record<string, number>>((acc, r) => (r.verdict ? { ...acc, [r.verdict]: (acc[r.verdict] ?? 0) + 1 } : acc), {});
  return (
    <div className={cn('flex min-w-0 flex-col gap-2 rounded-lg border bg-panel p-3.5', live ? 'border-live/50' : 'border-line')}>
      <div className="flex items-center gap-2">
        <span className={cn('grid size-7 place-items-center rounded-full ring-1', live ? 'bg-live/15 text-live ring-live/40' : 'bg-zinc-800 text-muted ring-line-strong')}>
          <Icon className="size-3.5" />
        </span>
        <div className="min-w-0">
          <div className="truncate font-mono text-[13px] text-ink">{agent.key}</div>
          <div className="text-[10px] uppercase tracking-wider text-faint">{k.label}</div>
        </div>
        <span className={cn('ml-auto flex items-center gap-1.5 text-[11px]', live ? 'text-live' : 'text-faint')}>
          <span className={cn('size-1.5 rounded-full', live ? 'bg-live motion-safe:animate-heartbeat' : 'bg-faint')} />
          {live ? 'working' : 'idle'}
        </span>
      </div>
      <div className="truncate font-mono text-[11px] text-muted" title={`${agent.provider} ${agent.model ?? ''} ${agent.effort ?? ''}`}>
        {agent.provider}{agent.model ? ` · ${agent.model}` : ''}{agent.effort ? ` · ${agent.effort}` : ''}
      </div>
      {agent.kind === 'planner' ? <PlannerRuns agent={agent} /> : (
      <dl className="grid grid-cols-2 gap-x-3 gap-y-1 text-[11px]">
        <dt className="text-faint">Now on</dt>
        <dd className={current.length || agent.active.length ? 'text-live' : 'text-faint'}>{[...new Set([...current, ...agent.active])].join(', ') || 'nothing'}</dd>
        <dt className="text-faint">Runs</dt><dd className="text-muted">{mine.length}{mine.length ? ` · median ${seconds(median(mine.map((r) => r.seconds ?? 0)))}` : ''}</dd>
        <dt className="text-faint">Tickets</dt><dd className="truncate text-muted">{agent.assigned.join(', ') || '—'}</dd>
        <dt className="text-faint">Last run</dt><dd className="text-muted">{last ? `${last.ticket} · ${relativeTime(last.finished ?? last.started)}` : '—'}</dd>
      </dl>
      )}
      {Object.keys(verdicts).length > 0 && (
        <div className="flex flex-wrap gap-1.5 font-mono text-[10px] text-faint">
          {Object.entries(verdicts).map(([v, n]) => <span key={v} className="rounded bg-canvas px-1.5 py-0.5">{v} ×{n}</span>)}
        </div>
      )}
    </div>
  );
}

export function AgentRoster({ agents, runs }: { agents: AgentsResponse; runs: AgentRun[] }) {
  const [controller, autopilot] = agents.controller;
  return (
    <div className="space-y-3">
      <div className="grid grid-cols-[repeat(auto-fill,minmax(240px,1fr))] gap-3">
        {agents.agents.map((a) => <AgentCard key={a.key} agent={a} runs={runs} />)}
      </div>
      <div className="flex flex-wrap items-center gap-x-6 gap-y-1 rounded-lg border border-line bg-panel/60 px-4 py-2.5 text-xs">
        {[controller, autopilot].filter(Boolean).map((c) => (
          <span key={c.key} className="flex items-center gap-2" title={c.detail}>
            {c.key === 'autopilot' ? <Bot className="size-3.5 text-faint" /> : <Cpu className="size-3.5 text-faint" />}
            <span className="font-mono text-ink">{c.key}</span>
            <span className={c.status === 'active' ? 'text-live' : 'text-faint'}>{c.status}</span>
            <span className="text-faint">· deterministic, not an LLM</span>
          </span>
        ))}
        <span className="ml-auto text-faint">Subagent budget <span className="font-mono text-ink">{agents.subagent_budget}</span>: agents never spawn helpers</span>
      </div>
    </div>
  );
}
