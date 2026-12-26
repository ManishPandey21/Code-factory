'use client';

import { Fragment, useEffect, useState } from 'react';
import Link from 'next/link';
import { useSearchParams } from 'next/navigation';
import { ArrowRight, Bot, ChevronRight, Cpu, Eye, GitMerge, Hammer, Loader2, Search, ShieldCheck, UserRound, Users, X } from 'lucide-react';
import { useAudit, useAuditEvent } from '@/lib/api';
import type { AuditEvent, AuditFilters } from '@/lib/types';
import { Badge, stateTone } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/field';
import { cn } from '@/lib/utils';
import { IntegrityStrip } from './integrity-strip';

function actorIcon(actor: string) {
  const kind = actor.split(':')[0];
  return ({ coordinator: Users, controller: Cpu, builder: Hammer, reviewers: Eye, policy: ShieldCheck,
    human: UserRound, operator: UserRound, git: GitMerge, autopilot: Bot } as Record<string, React.ElementType>)[kind] ?? Cpu;
}

function actorLabel(actor: string) {
  const [kind, rest] = actor.split(/:(.*)/s);
  if (kind === 'human') return rest;
  if (kind === 'reviewers') return `reviewers (${rest.split(',').join(', ')})`;
  if (kind === 'policy') return 'standing policy';
  return kind;
}

function timestamp(at: number) {
  const d = new Date(at * 1000);
  const pad = (n: number, w = 2) => String(n).padStart(w, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}.${pad(d.getMilliseconds(), 3)}`;
}

/** Recorded payloads nest JSON as strings (review_json, checks_json); show them decoded. Truncated ones stay strings. */
function expand(value: unknown): unknown {
  if (typeof value === 'string' && /^[[{]/.test(value)) {
    try { return expand(JSON.parse(value)); } catch { return value; }
  }
  if (Array.isArray(value)) return value.map(expand);
  if (value && typeof value === 'object') return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, expand(v)]));
  return value;
}

function Payload({ sequence }: { sequence: number }) {
  const { data, isLoading, error } = useAuditEvent(sequence);
  if (isLoading) return <p className="py-2 text-xs text-faint">Loading the recorded payload…</p>;
  if (!data) return <p className="py-2 text-xs text-fail">{(error as Error | null)?.message ?? 'Event not found'}</p>;
  return (
    <pre className="max-h-96 overflow-auto whitespace-pre-wrap break-all rounded border border-line bg-canvas p-3 font-mono text-[11px] leading-relaxed text-ink/80">
      {JSON.stringify(expand(data.details), null, 2)}
    </pre>
  );
}

function Select({ label, value, onChange, options }: { label: string; value: string; onChange: (v: string) => void; options: Record<string, number> }) {
  return (
    <select
      aria-label={label} value={value} onChange={(e) => onChange(e.target.value)}
      className="h-7 rounded-md border border-line bg-canvas px-2 text-xs text-ink focus-visible:outline-2 focus-visible:outline-live"
    >
      <option value="">All {label.toLowerCase()}s</option>
      {Object.entries(options).sort(([a], [b]) => a.localeCompare(b, undefined, { numeric: true })).map(([k, n]) => (
        <option key={k} value={k}>{k} ({n})</option>
      ))}
    </select>
  );
}

function Row({ e, open, onToggle }: { e: AuditEvent; open: boolean; onToggle: () => void }) {
  const Icon = actorIcon(e.actor);
  return (
    <Fragment>
      <tr onClick={onToggle} className={cn('cursor-pointer align-top hover:bg-raised/50', open && 'bg-raised/60')}>
        <td className="py-2 pl-4 pr-2">
          <button type="button" aria-expanded={open} aria-label={`Event ${e.sequence} payload`} className="flex items-center gap-1 font-mono text-[11px] text-faint" onClick={(ev) => { ev.stopPropagation(); onToggle(); }}>
            <ChevronRight className={cn('size-3 transition-transform', open && 'rotate-90')} />#{e.sequence}
          </button>
        </td>
        <td className="px-2 py-2 font-mono text-[11px] tabular-nums text-muted" title={new Date(e.at * 1000).toISOString()}>{timestamp(e.at)}</td>
        <td className="px-2 py-2"><Badge className="max-w-full truncate">{e.type}</Badge></td>
        <td className="px-2 py-2 font-mono text-xs text-ink" title={e.title ?? undefined}>{e.ticket}</td>
        <td className="px-2 py-2">
          <span className="flex min-w-0 items-center gap-1.5 text-xs text-muted" title={actorLabel(e.actor)}><Icon className="size-3.5 shrink-0 text-faint" /><span className="truncate">{actorLabel(e.actor)}</span></span>
        </td>
        <td className="px-2 py-2">
          <span className="flex flex-wrap items-center gap-1">
            {e.previous && e.previous !== e.state && <><Badge tone={stateTone(e.previous)} className="opacity-60">{e.previous}</Badge><ArrowRight className="size-3 text-faint" /></>}
            <Badge tone={stateTone(e.state)}>{e.state}</Badge>
          </span>
        </td>
        <td className="py-2 pl-2 pr-4 text-xs text-ink/90"><span className="line-clamp-2">{e.summary}</span></td>
      </tr>
      {open && (
        <tr className="bg-canvas/60">
          <td colSpan={7} className="px-4 pb-3 pt-1">
            <div className="flex items-center gap-3 pb-1.5 text-[11px] text-faint">
              <span>Recorded payload</span>
              <Link href={`/ledger?ticket=${encodeURIComponent(e.ticket)}`} className="text-live hover:underline">All events for {e.ticket}</Link>
              <Link href="/line" className="text-live hover:underline">Assembly line</Link>
            </div>
            <Payload sequence={e.sequence} />
          </td>
        </tr>
      )}
    </Fragment>
  );
}

export function AuditLog() {
  const params = useSearchParams();
  const [filters, setFilters] = useState<AuditFilters>({ q: '', ticket: params.get('ticket') ?? '', type: '', actor: '' });
  const [search, setSearch] = useState('');
  const [open, setOpen] = useState<Set<number>>(new Set());
  useEffect(() => { setFilters((f) => ({ ...f, ticket: params.get('ticket') ?? f.ticket })); }, [params]);
  useEffect(() => { const t = setTimeout(() => setFilters((f) => ({ ...f, q: search })), 250); return () => clearTimeout(t); }, [search]);

  const query = useAudit(filters);
  const pages = query.data?.pages ?? [];
  const head = pages[0];
  const events = pages.flatMap((p) => p.events);
  const set = (k: keyof AuditFilters) => (v: string) => setFilters((f) => ({ ...f, [k]: v }));
  const active = Object.values(filters).some(Boolean);
  const toggle = (seq: number) => setOpen((s) => { const n = new Set(s); n.has(seq) ? n.delete(seq) : n.add(seq); return n; });

  if (query.isLoading) return <div className="grid flex-1 place-items-center"><Loader2 className="size-5 text-faint motion-safe:animate-spin" /></div>;
  if (!head) return <div className="grid flex-1 place-items-center p-10 text-center text-sm text-faint">{(query.error as Error | null)?.message ?? 'No data'}</div>;

  return (
    <div className="flex min-h-0 min-w-0 flex-1 flex-col">
      <div className="space-y-3 border-b border-line p-4">
        <IntegrityStrip integrity={head.integrity} />
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative w-72">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-faint" />
            <Input aria-label="Search events" placeholder="Search summaries, payloads, titles" value={search} onChange={(e) => setSearch(e.target.value)} className="h-7 pl-8 text-xs" />
          </div>
          <Select label="Ticket" value={filters.ticket} onChange={set('ticket')} options={head.facets.ticket} />
          <Select label="Event type" value={filters.type} onChange={set('type')} options={head.facets.type} />
          <Select label="Agent" value={filters.actor} onChange={set('actor')} options={head.facets.actor} />
          {active && (
            <Button size="sm" variant="ghost" onClick={() => { setSearch(''); setFilters({ q: '', ticket: '', type: '', actor: '' }); }}>
              <X className="size-3.5" /> Clear
            </Button>
          )}
          <span className="ml-auto font-mono text-[11px] text-faint">
            {head.matched === head.total ? `${head.total} events` : `${head.matched} of ${head.total} events`}
            {query.isFetching && !query.isFetchingNextPage && <Loader2 className="ml-2 inline size-3 motion-safe:animate-spin" />}
          </span>
        </div>
      </div>
      <div className="min-h-0 flex-1 overflow-auto">
        <table className="w-full table-fixed border-collapse text-left">
          <colgroup>
            <col className="w-[72px]" /><col className="w-[168px]" /><col className="w-[100px]" /><col className="w-[52px]" />
            <col className="w-[172px]" /><col className="w-[228px]" /><col />
          </colgroup>
          <thead className="sticky top-0 z-10 bg-panel font-mono text-[10px] uppercase tracking-wider text-faint shadow-[0_1px_0_0_var(--color-line)]">
            <tr>
              <th className="py-2 pl-4 pr-2 font-medium">Seq</th>
              <th className="px-2 py-2 font-medium">Timestamp</th>
              <th className="px-2 py-2 font-medium">Event type</th>
              <th className="px-2 py-2 font-medium">Ticket</th>
              <th className="px-2 py-2 font-medium">Agent</th>
              <th className="px-2 py-2 font-medium">State</th>
              <th className="py-2 pl-2 pr-4 font-medium">Payload summary</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {events.map((e) => <Row key={e.sequence} e={e} open={open.has(e.sequence)} onToggle={() => toggle(e.sequence)} />)}
          </tbody>
        </table>
        {!events.length && <p className="p-8 text-center text-sm text-faint">No events match these filters.</p>}
        {query.hasNextPage && (
          <div className="p-4 text-center">
            <Button variant="outline" size="sm" onClick={() => query.fetchNextPage()} disabled={query.isFetchingNextPage}>
              {query.isFetchingNextPage ? <Loader2 className="size-3.5 motion-safe:animate-spin" /> : null} Load older events
            </Button>
          </div>
        )}
      </div>
    </div>
  );
}
