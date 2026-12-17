'use client';

import Link from 'next/link';
import { useState } from 'react';
import { ArrowRight, Loader2, Table2 } from 'lucide-react';
import { useFloor } from '@/lib/api';
import type { FloorResponse, FloorWindow } from '@/lib/types';
import { Badge, stateTone } from '@/components/ui/badge';
import { cn, relativeTime } from '@/lib/utils';
import { clock, duration } from './format';
import { OutcomesChart, OUTCOMES } from './outcomes-chart';
import { StatTile } from './stat-tile';
import { WipBar } from './wip-bar';

const WINDOWS: { value: FloorWindow; label: string; name: string }[] = [
  { value: 3600, label: '1h', name: 'last hour' },
  { value: 86400, label: '24h', name: 'last 24 hours' },
  { value: 604800, label: '7d', name: 'last 7 days' },
];

function Card({ title, aside, children, className }: { title: string; aside?: React.ReactNode; children: React.ReactNode; className?: string }) {
  return (
    <section className={cn('rounded-lg border border-line bg-panel', className)}>
      <header className="flex items-center gap-3 border-b border-line px-4 py-2.5">
        <h2 className="text-xs font-semibold">{title}</h2>
        <div className="ml-auto flex items-center gap-2">{aside}</div>
      </header>
      <div className="p-4">{children}</div>
    </section>
  );
}

function Heartbeat({ data }: { data: FloorResponse }) {
  const hb = data.heartbeat;
  const ap = hb.autopilot_last;
  const rows = [
    { label: 'Controller', on: hb.controller_active, text: hb.controller_active ? 'holding the coordinator lock' : 'idle' },
    { label: 'Autopilot', on: hb.autopilot_active, text: hb.autopilot_active ? 'running' : ap?.event === 'stop' ? `halted · ${(ap.reason ?? '').split(':')[0]}` : 'idle' },
  ];
  return (
    <div className="flex h-full flex-col justify-between gap-3 rounded-lg border border-line bg-panel px-4 py-3.5">
      <div className="text-xs text-muted">Heartbeat</div>
      <ul className="space-y-2 text-[13px]">
        {rows.map((r) => (
          <li key={r.label} className="flex items-center gap-2">
            <span className={cn('size-2 rounded-full', r.on ? 'bg-live motion-safe:animate-heartbeat' : 'bg-faint')} aria-hidden />
            <span className="w-20 text-muted">{r.label}</span>
            <span className="truncate text-ink">{r.text}</span>
          </li>
        ))}
      </ul>
      <div className="font-mono text-[11px] text-faint">last ledger change {relativeTime(hb.last_event_at)}</div>
    </div>
  );
}

function OutcomesTable({ data }: { data: FloorResponse }) {
  const rows = data.series.filter((b) => b.passed + b.to_human + b.failed > 0);
  if (!rows.length) return <p className="text-sm text-faint">No state changes in this window.</p>;
  return (
    <table className="w-full text-left text-xs">
      <thead className="font-mono text-[10px] uppercase tracking-wider text-faint">
        <tr className="border-b border-line"><th className="py-1.5 font-medium">From</th>{OUTCOMES.map((o) => <th key={o.key} className="py-1.5 text-right font-medium">{o.label}</th>)}</tr>
      </thead>
      <tbody className="divide-y divide-line font-mono tabular-nums">
        {rows.map((b) => (
          <tr key={b.start}><td className="py-1.5 text-muted">{clock(b.start, data.window_seconds)}</td>{OUTCOMES.map((o) => <td key={o.key} className="py-1.5 text-right text-ink">{b[o.key]}</td>)}</tr>
        ))}
      </tbody>
    </table>
  );
}

export function FactoryFloor() {
  const [window, setWindow] = useState<FloorWindow>(86400);
  const [table, setTable] = useState(false);
  const { data, isLoading, error, isFetching } = useFloor(window);
  const name = WINDOWS.find((w) => w.value === window)!.name;

  if (isLoading) return <div className="grid flex-1 place-items-center"><Loader2 className="size-5 text-faint motion-safe:animate-spin" /></div>;
  if (!data) return <div className="grid flex-1 place-items-center p-10 text-center text-sm text-faint">{(error as Error | null)?.message ?? 'No data'}</div>;

  const t = data.throughput;
  const gate = data.waiting_on_human;
  return (
    <div className="min-h-0 flex-1 overflow-y-auto">
      <div className="mx-auto max-w-[1400px] space-y-4 p-5">
        <div className="flex items-center gap-3">
          <div role="radiogroup" aria-label="Time range" className="flex rounded-md border border-line bg-panel p-0.5">
            {WINDOWS.map((w) => (
              <button
                key={w.value} type="button" role="radio" aria-checked={window === w.value} onClick={() => setWindow(w.value)}
                className={cn('h-6 rounded px-2.5 font-mono text-[11px]', window === w.value ? 'bg-raised text-ink' : 'text-muted hover:text-ink')}
              >{w.label}</button>
            ))}
          </div>
          <span className="text-xs text-faint">Throughput over the {name} · {data.total_tickets} tickets in the ledger</span>
          {isFetching && <Loader2 className="size-3.5 text-faint motion-safe:animate-spin" aria-label="Refreshing" />}
        </div>

        <div className="grid grid-cols-[minmax(260px,1.2fr)_minmax(240px,1fr)_repeat(3,minmax(150px,1fr))] gap-3">
          <Link href="/gate" className="group flex flex-col justify-between rounded-lg border border-gate/40 bg-gate/[0.05] px-5 py-4 hover:bg-gate/[0.09]">
            <div className="text-xs text-gate">Waiting on you</div>
            <div className="text-5xl font-semibold tracking-tight text-ink">{gate.count}</div>
            <div className="flex items-center gap-1 text-[11px] text-muted">
              {gate.oldest_seconds !== null ? `oldest risk decision waiting ${duration(gate.oldest_seconds)}` : 'no risk decisions open'}
              <ArrowRight className="ml-auto size-3.5 transition-transform group-hover:translate-x-0.5" />
            </div>
          </Link>
          <Heartbeat data={data} />
          <StatTile label="Reached READY" value={t.ready} context={t.ready ? `${t.first_pass} of ${t.ready} on the first pass` : `none in the ${name}`} />
          <StatTile label="Median intent → READY" value={duration(t.median_lead_seconds)} context={t.lead_samples ? `${t.lead_samples} ticket${t.lead_samples === 1 ? '' : 's'}, from add to first READY` : 'no tickets reached READY'} />
          <StatTile label="Blocked or rejected" value={t.failed} tone={t.failed ? 'fail' : undefined} context="distinct tickets" />
        </div>

        <div className="grid grid-cols-[repeat(3,minmax(150px,1fr))_repeat(2,minmax(150px,1fr))] gap-3">
          <StatTile label="Median human decision time" value={duration(t.median_human_wait_seconds)} context={t.human_wait_samples ? `${t.human_wait_samples} decision${t.human_wait_samples === 1 ? '' : 's'} made` : 'no decisions made'} />
          <StatTile label="Merged" value={t.merged} context="detected from base-branch ancestry" />
          <StatTile label="Median READY → merge" value={duration(t.median_merge_wait_seconds)} context={t.merge_samples ? `${t.merge_samples} merge${t.merge_samples === 1 ? '' : 's'}` : 'nothing merged'} />
          <StatTile missing label="Token burn & cost" value="Not instrumented" context="the factory does not record LLM usage yet" />
          <StatTile missing label="Sandbox CPU / RAM" value="Not instrumented" context="builders run as plain processes" />
        </div>

        <div className="grid grid-cols-[2fr_1fr] gap-3">
          <Card
            title="Pipeline outcomes"
            aside={(
              <>
                {!table && (
                  <ul className="flex gap-3 text-[11px] text-muted">
                    {OUTCOMES.map((o) => <li key={o.key} className="flex items-center gap-1.5"><span className="size-2 rounded-sm" style={{ background: o.fill }} aria-hidden />{o.label}</li>)}
                  </ul>
                )}
                <button type="button" onClick={() => setTable((v) => !v)} aria-pressed={table}
                  className={cn('flex h-6 items-center gap-1 rounded px-2 text-[11px]', table ? 'bg-raised text-ink' : 'text-muted hover:text-ink')}>
                  <Table2 className="size-3.5" /> Table
                </button>
              </>
            )}
          >
            {table ? <OutcomesTable data={data} /> : <OutcomesChart series={data.series} bucketSeconds={data.bucket_seconds} window={data.window_seconds} />}
            <p className="mt-2 text-[11px] text-faint">Counts ledger state changes into each outcome per {duration(data.bucket_seconds)}. Holds and repair receipts are not state changes.</p>
          </Card>
          <Card title="Open work now"><WipBar wip={data.wip} /></Card>
        </div>

        <Card title="Recent state changes" aside={<Link href="/line" className="text-[11px] text-live hover:underline">Assembly line →</Link>}>
          {data.recent.length ? (
            <ol className="divide-y divide-line">
              {data.recent.map((e) => (
                <li key={e.sequence} className="flex items-center gap-3 py-1.5 text-xs">
                  <span className="w-12 font-mono text-[10px] text-faint">#{e.sequence}</span>
                  <span className="w-8 font-mono text-faint">{e.ticket}</span>
                  <span className="min-w-0 flex-1 truncate text-ink/90">{e.title}</span>
                  {e.previous && <Badge tone={stateTone(e.previous)} className="opacity-60">{e.previous}</Badge>}
                  <ArrowRight className="size-3 text-faint" aria-label="to" />
                  <Badge tone={stateTone(e.state)}>{e.state}</Badge>
                  <span className="w-16 text-right font-mono text-[10px] text-faint">{relativeTime(e.at)}</span>
                </li>
              ))}
            </ol>
          ) : <p className="text-sm text-faint">No ledger activity yet.</p>}
        </Card>
      </div>
    </div>
  );
}
