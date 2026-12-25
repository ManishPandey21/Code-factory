'use client';

import Link from 'next/link';
import { ArrowUpRight, FileCode2, History, MessageSquareText, ScrollText, ShieldCheck, Users, X } from 'lucide-react';
import { useTicket } from '@/lib/api';
import type { GraphNode } from '@/lib/types';
import { Badge, stateTone } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { relativeTime, shortSha } from '@/lib/utils';
import { HolderAvatar, holderLabel, PHASE_STYLE } from './node-card';

function Tail({ name, text }: { name: string; text: string | null | undefined }) {
  return (
    <div>
      <div className="mb-1 font-mono text-[11px] text-muted">{name}</div>
      {text ? (
        <pre className="max-h-72 overflow-auto rounded border border-line bg-canvas p-3 font-mono text-[11px] leading-relaxed text-ink/80">{text}</pre>
      ) : (
        <p className="rounded border border-dashed border-line p-3 text-xs text-faint">Not recorded for this ticket.</p>
      )}
    </div>
  );
}

/** Drill-down for one DAG node: ledger entries, the builder's prompt and output, and sandbox logs. */
export function TicketDrawer({ node, onClose }: { node: GraphNode; onClose: () => void }) {
  const { data: detail, isLoading } = useTicket(node.id);
  const tails = detail?.logs.tails ?? {};
  const otherLogs = Object.keys(tails).filter((k) => k !== 'builder.log' && k !== 'builder-prompt.txt');
  const s = PHASE_STYLE[node.phase];
  return (
    <aside aria-label={`Ticket ${node.id}`} className="flex h-full w-[420px] shrink-0 flex-col border-l border-line bg-panel">
      <div className="flex items-start gap-3 border-b border-line px-5 py-4">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <span className="font-mono text-xs text-faint">{node.id}</span>
            <Badge tone={stateTone(node.state)}>{node.state}</Badge>
            {s.label.toUpperCase().replace(' ', '_') !== node.state && <span className={`font-mono text-[10px] uppercase ${s.text}`}>{s.label}</span>}
          </div>
          <h2 className="mt-1 text-[15px] font-semibold leading-snug">{node.title}</h2>
        </div>
        <Button size="icon" variant="ghost" onClick={onClose} aria-label="Close panel"><X className="size-4" /></Button>
      </div>

      {node.holder && (
        <div className="flex items-center gap-3 border-b border-line px-5 py-3">
          <HolderAvatar holder={node.holder} size="md" />
          <div className="min-w-0 flex-1 text-xs">
            <div className="text-ink">Held by <span className="font-medium">{holderLabel(node.holder)}</span> <span className="font-mono text-faint">{node.holder.key}</span></div>
            <div className="truncate text-faint">{node.hold_reason ?? node.holder.reason}</div>
          </div>
          {node.needs_human && (
            <Button asChild size="sm" variant="escalate">
              <Link href={`/gate?ticket=${encodeURIComponent(node.id)}`}><ShieldCheck className="size-3.5" /> Open in Human Gate</Link>
            </Button>
          )}
        </div>
      )}

      <dl className="grid grid-cols-[6.5rem_1fr] gap-y-1 border-b border-line px-5 py-3 font-mono text-[11px]">
        <dt className="text-faint">Head</dt><dd className="text-muted">{shortSha(node.head)}</dd>
        <dt className="text-faint">Depends on</dt>
        <dd className="text-muted">
          {node.depends_on.length ? node.depends_on.map((d) => (
            <span key={d} className={node.unmet.includes(d) ? 'text-gate' : 'text-ok'}>{d}{node.unmet.includes(d) ? ' (not merged)' : ' ✓'} </span>
          )) : 'nothing'}
        </dd>
        <dt className="text-faint">Attempts</dt><dd className="text-muted">{node.attempts}</dd>
        <dt className="text-faint">Risk</dt><dd className="text-muted">{node.risk ?? '—'}</dd>
        {node.pr_url && (<><dt className="text-faint">Draft PR</dt><dd><a className="inline-flex items-center gap-1 text-live hover:underline" href={node.pr_url} target="_blank" rel="noreferrer">open <ArrowUpRight className="size-3" /></a></dd></>)}
        {node.error && (<><dt className="text-faint">Error</dt><dd className="whitespace-pre-wrap text-fail">{node.error}</dd></>)}
      </dl>

      <Tabs defaultValue="ledger" className="flex min-h-0 flex-1 flex-col">
        <TabsList>
          <TabsTrigger value="ledger"><History /> Ledger</TabsTrigger>
          <TabsTrigger value="prompt"><MessageSquareText /> Prompt &amp; output</TabsTrigger>
          <TabsTrigger value="logs"><ScrollText /> Logs</TabsTrigger>
          <TabsTrigger value="agents"><Users /> Agents</TabsTrigger>
        </TabsList>
        {isLoading || !detail ? (
          <p className="p-5 text-sm text-faint">Reading the ledger…</p>
        ) : (
          <>
            <TabsContent value="ledger" className="p-5">
              <Link href={`/ledger?ticket=${encodeURIComponent(node.id)}`} className="mb-3 inline-block text-[11px] text-live hover:underline">Open in Ledger &amp; Audit →</Link>
              <ol className="relative space-y-3 border-l border-line pl-4">
                {detail.events.slice().reverse().map((e) => (
                  <li key={e.sequence} className="relative">
                    <span className="absolute -left-[21px] top-1 size-2 rounded-full bg-line-strong ring-2 ring-panel" aria-hidden />
                    <div className="flex items-center gap-2">
                      <span className="font-mono text-[10px] text-faint">#{e.sequence}</span>
                      <Badge tone={stateTone(e.state)}>{e.state}</Badge>
                      <span className="ml-auto font-mono text-[10px] text-faint" title={new Date(e.at * 1000).toISOString()}>{relativeTime(e.at)}</span>
                    </div>
                    {Object.keys(e.details).length > 0 && (
                      <pre className="mt-1.5 overflow-x-auto rounded bg-canvas/60 p-2 font-mono text-[10.5px] leading-relaxed text-muted">{JSON.stringify(e.details, null, 1)}</pre>
                    )}
                  </li>
                ))}
              </ol>
            </TabsContent>
            <TabsContent value="prompt" className="space-y-4 p-5">
              <Tail name="builder-prompt.txt · what the builder was asked" text={tails['builder-prompt.txt']} />
              <Tail name="builder.log · what it answered (last lines)" text={tails['builder.log']} />
            </TabsContent>
            <TabsContent value="logs" className="space-y-4 p-5">
              {otherLogs.length ? otherLogs.map((k) => <Tail key={k} name={k} text={tails[k]} />)
                : <p className="text-xs text-faint">No review or risk logs recorded.</p>}
              <p className="flex items-center gap-1.5 font-mono text-[10px] text-faint"><FileCode2 className="size-3" /> {detail.logs.directory ?? 'no log directory'}</p>
            </TabsContent>
            <TabsContent value="agents" className="p-5">
              <div className="mb-1.5 font-mono text-[10px] uppercase tracking-widest text-faint">Agents that worked on it</div>
              <ul className="space-y-1.5 font-mono text-xs">
                {node.agents.map((a) => <li key={a} className="rounded border border-line px-3 py-2 text-ink">{a}</li>)}
                {!node.agents.length && <li className="text-faint">No agent has worked on this ticket yet.</li>}
              </ul>
              {Object.keys(node.verdicts).length > 0 && (
                <>
                  <div className="mb-1.5 mt-4 font-mono text-[10px] uppercase tracking-widest text-faint">Review verdicts</div>
                  <ul className="space-y-1 font-mono text-xs">
                    {Object.entries(node.verdicts).map(([lens, v]) => (
                      <li key={lens} className="flex items-center gap-2"><span className="w-24 text-muted">{lens}</span><Badge tone={stateTone(v ?? '')}>{v ?? 'not run'}</Badge></li>
                    ))}
                  </ul>
                </>
              )}
              <p className="mt-4 text-[11px] leading-relaxed text-faint">
                Subagent budget is 0: these agents do not spawn helpers. Token use and per-tool-call traces are not instrumented yet.
              </p>
            </TabsContent>
          </>
        )}
      </Tabs>
    </aside>
  );
}
