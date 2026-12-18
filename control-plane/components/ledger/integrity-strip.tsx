'use client';

import { useState } from 'react';
import { Check, CircleAlert, CircleDashed, Copy, ShieldAlert, ShieldCheck } from 'lucide-react';
import type { AuditResponse } from '@/lib/types';
import { cn } from '@/lib/utils';

const LABEL: Record<string, string> = {
  hash_chain: 'Hash chain intact',
  sequence_contiguous: 'No deleted events',
  time_monotonic: 'Time never steps back',
  states_match_events: 'States match events',
  tickets_have_add_event: 'Every ticket was added',
};

/** What can be verified about the ledger, and what cannot. */
export function IntegrityStrip({ integrity }: { integrity: AuditResponse['integrity'] }) {
  const [copied, setCopied] = useState(false);
  const failing = integrity.checks.filter((c) => !c.ok).length;
  return (
    <div className={cn('rounded-lg border bg-panel', failing ? 'border-fail/50' : 'border-line')}>
      <div className="flex flex-wrap items-center gap-x-5 gap-y-2 px-4 py-3">
        <span className="text-xs font-semibold">Ledger checks</span>
        {integrity.checks.map((c) => (
          <span key={c.id} title={c.detail} className="flex items-center gap-1.5 text-xs">
            {c.pending ? <CircleDashed className="size-3.5 text-gate" aria-label="not yet sealed" />
              : c.ok ? <Check className="size-3.5 text-ok" aria-label="passed" />
              : <CircleAlert className="size-3.5 text-fail" aria-label="failed" />}
            <span className={c.pending ? 'text-gate' : c.ok ? 'text-muted' : 'text-fail'}>
              {c.pending ? (integrity.chain.status === 'empty' ? 'Hash chain: no events yet' : 'Hash chain: not sealed yet') : LABEL[c.id] ?? c.id}
            </span>
          </span>
        ))}
        <span className="ml-auto flex items-center gap-2 font-mono text-[11px] text-faint">
          chain head #{integrity.digest_through}
          <code className="rounded bg-canvas px-1.5 py-0.5 text-muted">{integrity.digest ? `${integrity.digest.slice(0, 16)}…` : 'none yet'}</code>
          <button
            type="button" aria-label="Copy chain head as SEQUENCE:HASH" title="Copy as SEQUENCE:HASH for ledger-verify --expect"
            disabled={!integrity.digest}
            onClick={async () => { await navigator.clipboard.writeText(`${integrity.digest_through}:${integrity.digest}`); setCopied(true); setTimeout(() => setCopied(false), 1500); }}
            className="rounded p-1 hover:bg-raised hover:text-ink"
          >
            {copied ? <Check className="size-3.5 text-ok" /> : <Copy className="size-3.5" />}
          </button>
        </span>
      </div>
      {integrity.chain.status === 'unsealed' && (
        <p className="border-t border-gate/30 bg-gate/[0.06] px-4 py-2 text-xs text-gate">
          {integrity.checks.find((c) => c.id === 'hash_chain')?.detail}. Any write seals it, for example a hold and release.
        </p>
      )}
      {failing > 0 && (
        <ul className="space-y-0.5 border-t border-fail/30 bg-fail/[0.05] px-4 py-2 text-xs text-fail">
          {integrity.checks.filter((c) => !c.ok).map((c) => <li key={c.id}>{c.detail}</li>)}
        </ul>
      )}
      <p className="flex items-start gap-2 border-t border-line px-4 py-2 text-[11px] leading-relaxed text-faint">
        {integrity.tamper_evident
          ? <ShieldCheck className="mt-px size-3.5 shrink-0 text-ok" />
          : <ShieldAlert className={cn('mt-px size-3.5 shrink-0', integrity.chain.status === 'broken' ? 'text-fail' : 'text-gate')} />}
        <span>
          Each event carries the hash of the one before it, so an edited, deleted or inserted event breaks the chain.
          Someone who can rewrite the ledger file could recompute every later hash, so copy the head, keep it outside
          the ledger, and later run{' '}
          <code className="text-muted">factory.py ledger-verify --expect SEQUENCE:HASH</code>.
          {integrity.chain.backfilled > 0 && ` ${integrity.chain.backfilled} event(s) written before the chain existed were sealed when it was adopted.`}
        </span>
      </p>
    </div>
  );
}
