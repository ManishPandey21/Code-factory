'use client';

import { useState } from 'react';
import type { FloorResponse } from '@/lib/types';

// Order keeps validated neighbours apart; pending (gray) is context and goes last.
const PARTS = [
  { key: 'progress', label: 'In progress', states: ['RUNNING', 'REVIEWING'], fill: 'var(--color-chart-progress)', ink: '#0b0b0b' },
  { key: 'ready', label: 'Ready', states: ['READY'], fill: 'var(--color-chart-pass)', ink: '#0b0b0b' },
  { key: 'human', label: 'Waiting on you', states: ['AWAITING_HUMAN', 'HELD'], fill: 'var(--color-chart-human)', ink: '#0b0b0b' },
  { key: 'blocked', label: 'Blocked', states: ['BLOCKED'], fill: 'var(--color-chart-fail)', ink: '#ffffff' },
  { key: 'pending', label: 'Pending', states: ['PENDING'], fill: 'var(--color-chart-context)', ink: '#ffffff' },
] as const;

/** Tall segmented bar: open work right now, by who or what it is waiting on. */
export function WipBar({ wip }: { wip: FloorResponse['wip'] }) {
  const [hover, setHover] = useState<string | null>(null);
  const parts = PARTS.map((p) => ({ ...p, value: p.states.reduce((sum, s) => sum + (wip[s as keyof typeof wip] ?? 0), 0) }));
  const open = parts.reduce((s, p) => s + p.value, 0);
  const closed = (wip.MERGED ?? 0) + (wip.REJECTED ?? 0);
  if (!open) return <p className="py-6 text-sm text-faint">No open tickets.{closed ? ` ${closed} closed.` : ''}</p>;
  const shown = parts.filter((p) => p.value > 0);
  return (
    <div>
      <div className="flex h-7 gap-[2px]" role="img" aria-label={shown.map((p) => `${p.label} ${p.value}`).join(', ')}>
        {shown.map((p) => {
          const share = p.value / open;
          return (
            <div
              key={p.key}
              tabIndex={0}
              onMouseEnter={() => setHover(p.key)} onMouseLeave={() => setHover(null)}
              onFocus={() => setHover(p.key)} onBlur={() => setHover(null)}
              aria-label={`${p.label}: ${p.value} of ${open} (${Math.round(share * 100)}%)`}
              className="flex min-w-0 items-center rounded px-2 text-xs font-semibold outline-none focus-visible:ring-2 focus-visible:ring-ink"
              style={{ flexGrow: p.value, flexBasis: 0, background: p.fill, color: p.ink, opacity: hover && hover !== p.key ? 0.5 : 1 }}
            >
              {share >= 0.08 && <span className="truncate tabular-nums">{p.value}</span>}
            </div>
          );
        })}
      </div>
      <ul className="mt-3 flex flex-wrap gap-x-4 gap-y-1.5 text-xs text-muted">
        {shown.map((p) => (
          <li key={p.key} className="flex items-center gap-1.5">
            <span className="size-2 rounded-sm" style={{ background: p.fill }} aria-hidden />
            {p.label}
            {hover === p.key && <span className="font-mono text-ink">{p.value} · {Math.round((p.value / open) * 100)}%</span>}
          </li>
        ))}
      </ul>
      <p className="mt-2 text-[11px] text-faint">{open} open · {closed} closed (merged or rejected) · Waiting on you includes held tickets</p>
    </div>
  );
}
