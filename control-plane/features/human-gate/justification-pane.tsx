'use client';

import { Bot, CheckCircle2, CircleDashed, FileText, History, XCircle } from 'lucide-react';
import type { GateItem, TicketDetail } from '@/lib/types';
import { Badge, stateTone } from '@/components/ui/badge';
import { relativeTime } from '@/lib/utils';

function Section({ icon: Icon, title, children }: { icon: React.ElementType; title: string; children: React.ReactNode }) {
  return (
    <section className="border-b border-line px-5 py-4">
      <h3 className="mb-2.5 flex items-center gap-2 font-mono text-[10px] font-semibold uppercase tracking-widest text-faint">
        <Icon className="size-3.5" /> {title}
      </h3>
      {children}
    </section>
  );
}

function findingText(finding: unknown): string {
  if (typeof finding === 'string') return finding;
  if (finding && typeof finding === 'object') {
    const f = finding as Record<string, unknown>;
    return String(f.message ?? f.summary ?? f.finding ?? JSON.stringify(f));
  }
  return String(finding);
}

/** Left side: why the AI is asking. Everything here is read from the ledger. */
export function JustificationPane({ item, detail }: { item: GateItem; detail: TicketDetail }) {
  const t = detail.ticket;
  return (
    <div className="h-full overflow-y-auto">
      <div className="border-b border-gate/30 bg-gate/[0.06] px-5 py-4">
        <div className="mb-1 font-mono text-[10px] font-semibold uppercase tracking-widest text-gate">Why this is waiting on you</div>
        <p className="text-sm font-medium text-ink">{item.need}</p>
        <p className="mt-1 text-[13px] leading-relaxed text-muted">{item.detail}</p>
        {detail.error && <pre className="mt-2 whitespace-pre-wrap rounded border border-fail/30 bg-fail/[0.06] p-2 font-mono text-[11px] text-fail">{detail.error}</pre>}
      </div>

      <Section icon={FileText} title="Ticket intent">
        <p className="text-[13px] leading-relaxed text-ink/90">{t.description || <span className="text-faint">No description recorded.</span>}</p>
        {t.acceptance.length > 0 && (
          <ol className="mt-3 space-y-1.5">
            {t.acceptance.map((a, i) => (
              <li key={i} className="flex gap-2 text-[13px] text-muted">
                <span className="font-mono text-[11px] text-faint">AC{i + 1}</span> {a}
              </li>
            ))}
          </ol>
        )}
        <div className="mt-3 flex flex-wrap gap-1.5">
          {t.paths.map((p) => <Badge key={p}>{p}</Badge>)}
          {t.depends_on.map((d) => <Badge key={d} tone="live">after {d}</Badge>)}
        </div>
      </Section>

      <Section icon={CheckCircle2} title="Review lenses">
        <div className="space-y-2">
          {Object.entries(detail.review.lenses).map(([name, lens]) => (
            <div key={name} className="rounded border border-line bg-canvas/40 p-2.5">
              <div className="flex items-center gap-2">
                {lens.verdict === 'PASS' ? <CheckCircle2 className="size-3.5 text-ok" /> : lens.verdict ? <XCircle className="size-3.5 text-fail" /> : <CircleDashed className="size-3.5 text-faint" />}
                <span className="text-[13px] font-medium capitalize">{name}</span>
                <Badge tone={stateTone(lens.verdict ?? '')} className="ml-auto">{lens.verdict ?? 'not run'}</Badge>
              </div>
              {lens.findings.length > 0 && (
                <ul className="mt-2 space-y-1 border-t border-line pt-2">
                  {lens.findings.map((f, i) => <li key={i} className="text-xs leading-snug text-muted">• {findingText(f)}</li>)}
                </ul>
              )}
            </div>
          ))}
          {Object.keys(detail.review.lenses).length === 0 && <p className="text-xs text-faint">No review recorded for this candidate.</p>}
        </div>
      </Section>

      {detail.autopilot.length > 0 && (
        <Section icon={Bot} title="Autopilot decisions">
          <ol className="space-y-1.5">
            {detail.autopilot.slice(-8).reverse().map((e, i) => (
              <li key={i} className="flex gap-2 font-mono text-[11px]">
                <span className="w-14 shrink-0 text-faint">{relativeTime(e.at)}</span>
                <span className={e.returncode ? 'text-fail' : 'text-muted'}>
                  {e.event} {e.action ?? ''} {e.returncode !== undefined ? `→ exit ${e.returncode}` : ''} {e.reason ?? e.detail ?? ''}
                </span>
              </li>
            ))}
          </ol>
        </Section>
      )}

      <Section icon={History} title="Ledger trail">
        <ol className="relative space-y-2 border-l border-line pl-4">
          {detail.events.slice().reverse().map((e) => (
            <li key={e.sequence} className="relative">
              <span className="absolute -left-[21px] top-1 size-2 rounded-full bg-line-strong ring-2 ring-panel" aria-hidden />
              <div className="flex items-center gap-2">
                <span className="font-mono text-[10px] text-faint">#{e.sequence}</span>
                <Badge tone={stateTone(e.state)}>{e.state}</Badge>
                <span className="ml-auto font-mono text-[10px] text-faint">{relativeTime(e.at)}</span>
              </div>
              {typeof e.details.error === 'string' && <p className="mt-1 text-xs text-muted">{e.details.error}</p>}
            </li>
          ))}
        </ol>
      </Section>
    </div>
  );
}
