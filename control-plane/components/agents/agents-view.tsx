'use client';

import { useEffect, useState } from 'react';
import { Loader2, Table2 } from 'lucide-react';
import { useAgents, useRuns } from '@/lib/api';
import type { Invocation } from '@/lib/types';
import { Badge } from '@/components/ui/badge';
import { cn, relativeTime } from '@/lib/utils';
import { AgentRoster } from './agent-roster';
import { OUTCOME, outcomeOf, seconds } from './run-outcome';
import { RunTimeline } from './run-timeline';
import { SandboxConsole } from './sandbox-console';

const INVOCATION_TONE: Record<Invocation['outcome'], 'ok' | 'fail' | 'gate' | 'live' | 'neutral'> = {
  ok: 'ok', failed: 'fail', error: 'gate', interrupted: 'neutral', running: 'live', no_finish: 'neutral',
};
const INVOCATION_LABEL: Record<Invocation['outcome'], string> = {
  ok: 'ok', failed: 'failed', error: 'refused', interrupted: 'interrupted', running: 'running', no_finish: 'no finish',
};

function Card({ title, aside, children, className }: { title: string; aside?: React.ReactNode; children: React.ReactNode; className?: string }) {
  return (
    <section className={cn('flex min-h-0 flex-col rounded-lg border border-line bg-panel', className)}>
      <header className="flex items-center gap-3 border-b border-line px-4 py-2.5">
        <h2 className="text-xs font-semibold">{title}</h2>
        <div className="ml-auto flex items-center gap-3">{aside}</div>
      </header>
      {children}
    </section>
  );
}

export function AgentsView() {
  const agents = useAgents();
  const runsQuery = useRuns();
  const runs = runsQuery.data?.runs ?? [];
  const [selected, setSelected] = useState<string | null>(null);
  const [table, setTable] = useState(false);
  // Default to the live run, else the latest one.
  useEffect(() => {
    if (!runs.length || (selected && runs.some((r) => r.id === selected))) return;
    setSelected((runs.find((r) => r.status === 'running') ?? runs[runs.length - 1]).id);
  }, [runs, selected]);

  if (agents.isLoading || runsQuery.isLoading) return <div className="grid flex-1 place-items-center"><Loader2 className="size-5 text-faint motion-safe:animate-spin" /></div>;
  if (!agents.data || !runsQuery.data) return <div className="grid flex-1 place-items-center p-10 text-sm text-faint">{String(agents.error ?? runsQuery.error ?? 'No data')}</div>;

  const run = runs.find((r) => r.id === selected) ?? null;
  const invocations = runsQuery.data.invocations;
  const outcomes = [...new Set(runs.map(outcomeOf))];

  return (
    <div className="min-h-0 flex-1 overflow-y-auto">
      <div className="mx-auto max-w-[1500px] space-y-4 p-5">
        <AgentRoster agents={agents.data} runs={runs} />

        <Card
          title={`Agent runs (${runs.length})`}
          aside={(
            <>
              {!table && (
                <ul className="flex flex-wrap gap-3 text-[11px] text-muted">
                  {outcomes.map((o) => <li key={o} className="flex items-center gap-1.5"><span className="size-2 rounded-sm" style={{ background: OUTCOME[o].fill }} />{OUTCOME[o].label}</li>)}
                </ul>
              )}
              <button type="button" onClick={() => setTable((v) => !v)} aria-pressed={table}
                className={cn('flex h-6 items-center gap-1 rounded px-2 text-[11px]', table ? 'bg-raised text-ink' : 'text-muted hover:text-ink')}>
                <Table2 className="size-3.5" /> Table
              </button>
            </>
          )}
        >
          <div className="p-4">
            {!runs.length ? <p className="text-sm text-faint">No agent has run yet. Runs appear once <span className="font-mono">factory.py run</span> dispatches a ticket.</p>
              : table ? (
                <div className="max-h-80 overflow-auto">
                  <table className="w-full text-left text-xs">
                    <thead className="sticky top-0 bg-panel font-mono text-[10px] uppercase tracking-wider text-faint">
                      <tr className="border-b border-line"><th className="py-1.5">Started</th><th>Ticket</th><th>Agent</th><th>Role</th><th className="text-right">Duration</th><th className="pl-4">Result</th></tr>
                    </thead>
                    <tbody className="divide-y divide-line">
                      {runs.slice().reverse().map((r) => (
                        <tr key={r.id} onClick={() => setSelected(r.id)} className={cn('cursor-pointer hover:bg-raised/50', r.id === selected && 'bg-raised')}>
                          <td className="py-1.5 font-mono text-[11px] text-muted">{new Date(r.started * 1000).toLocaleTimeString()}</td>
                          <td className="font-mono text-ink">{r.ticket}</td>
                          <td className="font-mono text-muted">{r.agent}</td>
                          <td className="text-muted">{r.role}{r.lens ? ` · ${r.lens}` : ''}</td>
                          <td className="text-right font-mono tabular-nums text-muted">{seconds(r.seconds)}</td>
                          <td className="pl-4 text-ink/90">{r.summary ?? r.status.replace('_', ' ')}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : <RunTimeline runs={runs} selected={selected} onSelect={setSelected} />}
            <p className="mt-2 text-[11px] text-faint">Timing from the {runsQuery.data.timing_source}. Bars have a minimum width; hover for the real duration.</p>
          </div>
        </Card>

        <div className="grid h-[440px] grid-cols-[2fr_1fr] gap-4">
          <Card title="Sandbox console" className="overflow-hidden"><SandboxConsole run={run} /></Card>
          <Card title="Factory commands" aside={<span className="font-mono text-[10px] text-faint">usage trace</span>}>
            <ol className="min-h-0 flex-1 divide-y divide-line overflow-y-auto">
              {invocations.map((i) => (
                <li key={i.invocation} className="flex items-center gap-2 px-4 py-1.5 text-xs">
                  <span className="w-24 truncate font-mono text-ink">{i.command}{i.preview ? <span className="text-faint"> (preview)</span> : null}</span>
                  <Badge tone={INVOCATION_TONE[i.outcome]}>{INVOCATION_LABEL[i.outcome]}</Badge>
                  <span className="ml-auto font-mono text-[10px] tabular-nums text-faint">{i.seconds !== undefined ? seconds(i.seconds) : ''}</span>
                  <span className="w-14 text-right font-mono text-[10px] text-faint">{relativeTime(i.started)}</span>
                </li>
              ))}
              {!invocations.length && <li className="p-4 text-xs text-faint">No usage trace recorded.</li>}
            </ol>
          </Card>
        </div>

        <div className="rounded-lg border border-dashed border-line px-4 py-3 text-xs leading-relaxed text-faint">
          <span className="text-muted">Not instrumented yet:</span> per-tool-call traces inside an agent, LLM tokens and cost, and sandbox CPU/RAM.
          Agents run as plain CLI processes, and the factory keeps only their prompt, output log and result. This view shows those and never estimates the rest.
        </div>
      </div>
    </div>
  );
}
