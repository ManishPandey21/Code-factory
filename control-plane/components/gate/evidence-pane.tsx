'use client';

import { useMemo } from 'react';
import { FlaskConical, ShieldAlert } from 'lucide-react';
import type { CheckCounts, TicketDetail } from '@/lib/types';
import { Badge } from '@/components/ui/badge';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { cn } from '@/lib/utils';

function DiffViewer({ patch, truncated }: { patch: string; truncated: boolean }) {
  const lines = useMemo(() => patch.split('\n'), [patch]);
  if (!patch) return <p className="p-5 text-sm text-faint">No candidate diff.</p>;
  return (
    <div className="font-mono text-[12px] leading-[1.6]">
      {lines.map((line, i) => {
        const file = line.startsWith('diff --git');
        const hunk = line.startsWith('@@');
        const add = !file && line.startsWith('+') && !line.startsWith('+++');
        const del = !file && line.startsWith('-') && !line.startsWith('---');
        return (
          <div
            key={i}
            className={cn(
              'flex whitespace-pre',
              file && 'sticky top-0 z-10 mt-2 border-y border-line bg-raised py-1 font-semibold text-ink first:mt-0',
              hunk && 'bg-live/[0.07] text-live',
              add && 'bg-ok/[0.09] text-emerald-300',
              del && 'bg-fail/[0.09] text-rose-300',
              !file && !hunk && !add && !del && 'text-muted',
            )}
          >
            <span className="w-12 shrink-0 select-none pr-3 text-right text-faint/60">{i + 1}</span>
            <span className="pr-4">{line || ' '}</span>
          </div>
        );
      })}
      {truncated && <p className="border-t border-line p-3 text-xs text-gate">Diff truncated at 300 KB. Inspect the full candidate in the worktree.</p>}
    </div>
  );
}

function Count({ c, label }: { c: CheckCounts | null; label: string }) {
  if (!c) return <span className="text-faint">{label}: not run</span>;
  return (
    <span className={c.failed ? 'text-fail' : 'text-ok'}>
      {label}: {c.passed}/{c.total} passed{c.failed ? `, ${c.failed} failed` : ''}{c.skipped ? `, ${c.skipped} skipped` : ''}
    </span>
  );
}

function ChecksTable({ detail }: { detail: TicketDetail }) {
  const rows = Object.entries(detail.review.lenses).flatMap(([lens, l]) => l.checks.map((c) => ({ lens, ...c })));
  if (!rows.length) return <p className="p-5 text-sm text-faint">The controller recorded no checks for this candidate.</p>;
  return (
    <table className="w-full text-left text-xs">
      <thead className="sticky top-0 bg-panel font-mono text-[10px] uppercase tracking-wider text-faint">
        <tr className="border-b border-line">
          <th className="px-4 py-2 font-medium">Check</th>
          <th className="px-4 py-2 font-medium">Lens</th>
          <th className="px-4 py-2 font-medium">On candidate</th>
          <th className="px-4 py-2 font-medium" title="The same check run with the change reverted. It should fail, proving the test can see the change.">Negative control</th>
        </tr>
      </thead>
      <tbody className="divide-y divide-line font-mono">
        {rows.map((r) => {
          const controlProves = r.negative_control ? r.negative_control.failed > 0 : null;
          return (
            <tr key={`${r.lens}:${r.id}`} className="hover:bg-raised/40">
              <td className="px-4 py-2 text-ink">{r.id}</td>
              <td className="px-4 py-2 text-muted">{r.lens}</td>
              <td className="px-4 py-2"><Count c={r.counts} label="tests" /></td>
              <td className="px-4 py-2">
                {controlProves === null ? <span className="text-faint">none</span>
                  : controlProves ? <span className="text-ok">fails without change ✓</span>
                  : <span className="text-gate">passes without change: test may not cover it</span>}
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

function RiskReport({ detail }: { detail: TicketDetail }) {
  const r = detail.risk;
  if (!r) return <p className="p-5 text-sm text-faint">No risk assessment recorded.</p>;
  const tone = r.level === 'high' || r.level === 'critical' ? 'fail' : r.level === 'medium' ? 'gate' : 'ok';
  return (
    <div className="space-y-4 p-5">
      <div className="flex items-center gap-3">
        <ShieldAlert className={cn('size-5', tone === 'fail' ? 'text-fail' : tone === 'gate' ? 'text-gate' : 'text-ok')} />
        <span className="text-lg font-semibold capitalize">{r.level} risk</span>
        {r.requires_human && <Badge tone="gate">human review required</Badge>}
        {r.assessor_requested_human && <Badge tone="fail">assessor asked for a human</Badge>}
      </div>
      <div>
        <div className="mb-1 font-mono text-[10px] uppercase tracking-widest text-faint">Assessor rationale</div>
        <p className="whitespace-pre-wrap text-[13px] leading-relaxed text-ink/90">{r.rationale || 'None given.'}</p>
      </div>
      <dl className="grid grid-cols-[8rem_1fr] gap-y-1.5 font-mono text-[11px]">
        <dt className="text-faint">Risk digest</dt><dd className="break-all text-muted">{r.digest ?? '—'}</dd>
        <dt className="text-faint">Candidate head</dt><dd className="break-all text-muted">{detail.head ?? '—'}</dd>
        <dt className="text-faint">Files</dt><dd className="text-muted">{detail.diff.files.length}</dd>
      </dl>
      <p className="rounded border border-line bg-canvas/40 p-3 text-xs leading-relaxed text-faint">
        The approve command is bound to this head and digest. If the builder pushes a new candidate or the
        assessment changes, the factory refuses the old approval.
      </p>
    </div>
  );
}

function Logs({ detail }: { detail: TicketDetail }) {
  const tails = Object.entries(detail.logs.tails).filter(([, v]) => v);
  if (!tails.length) return <p className="p-5 text-sm text-faint">No sandbox logs recorded{detail.logs.directory ? ` in ${detail.logs.directory}` : ''}.</p>;
  return (
    <div className="space-y-4 p-4">
      {tails.map(([name, text]) => (
        <div key={name}>
          <div className="mb-1 flex items-center gap-2 font-mono text-[11px] text-muted">{name}<span className="text-faint">· last lines</span></div>
          <pre className="max-h-80 overflow-auto rounded border border-line bg-canvas p-3 font-mono text-[11px] leading-relaxed text-ink/80">{text}</pre>
        </div>
      ))}
    </div>
  );
}

/** Right side: what the AI produced. Diff, checks, risk, sandbox logs. */
export function EvidencePane({ detail }: { detail: TicketDetail }) {
  const failing = Object.values(detail.review.lenses).some((l) => l.checks.some((c) => (c.counts?.failed ?? 0) > 0));
  return (
    <Tabs defaultValue="diff" className="flex h-full flex-col">
      <TabsList>
        <TabsTrigger value="diff">Diff <span className="ml-1.5 font-mono text-[10px] text-faint">{detail.diff.files.length} files</span></TabsTrigger>
        <TabsTrigger value="checks"><FlaskConical className="mr-1 size-3.5" />Checks {failing && <span className="ml-1.5 size-1.5 rounded-full bg-fail" />}</TabsTrigger>
        <TabsTrigger value="risk">Risk</TabsTrigger>
        <TabsTrigger value="logs">Logs</TabsTrigger>
      </TabsList>
      <TabsContent value="diff" className="min-h-0 flex-1 overflow-auto">
        {detail.diff.stat && <pre className="border-b border-line bg-canvas/40 px-4 py-2 font-mono text-[11px] text-muted">{detail.diff.stat}</pre>}
        <DiffViewer patch={detail.diff.patch} truncated={detail.diff.truncated} />
      </TabsContent>
      <TabsContent value="checks" className="min-h-0 flex-1 overflow-auto"><ChecksTable detail={detail} /></TabsContent>
      <TabsContent value="risk" className="min-h-0 flex-1 overflow-auto"><RiskReport detail={detail} /></TabsContent>
      <TabsContent value="logs" className="min-h-0 flex-1 overflow-auto"><Logs detail={detail} /></TabsContent>
    </Tabs>
  );
}
