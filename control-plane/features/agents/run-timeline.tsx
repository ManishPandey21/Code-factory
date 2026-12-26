'use client';

import { useEffect, useMemo, useRef, useState } from 'react';
import type { AgentRun } from '@/lib/types';
import { cn } from '@/lib/utils';
import { OUTCOME, outcomeOf, seconds } from './run-outcome';

const ROW = 30;
const LABEL_W = 168;
const MIN_BAR = 6;

function tickTimes(from: number, to: number) {
  const span = Math.max(1, to - from);
  const steps = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 21600, 43200, 86400];
  const step = steps.find((s) => span / s <= 6) ?? 86400;
  const first = Math.ceil(from / step) * step;
  return Array.from({ length: Math.floor((to - first) / step) + 1 }, (_, i) => first + i * step);
}

function label(t: number, span: number) {
  const d = new Date(t * 1000);
  return span > 86400
    ? d.toLocaleString(undefined, { weekday: 'short', hour: '2-digit', minute: '2-digit' })
    : d.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit', second: span < 600 ? '2-digit' : undefined });
}

/** Gantt of agent runs: one row per agent, one bar per run, coloured by outcome. */
export function RunTimeline({ runs, selected, onSelect }: { runs: AgentRun[]; selected: string | null; onSelect: (id: string) => void }) {
  const ref = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(900);
  const [hover, setHover] = useState<{ run: AgentRun; x: number; y: number } | null>(null);
  useEffect(() => {
    if (!ref.current) return;
    const o = new ResizeObserver(([e]) => setWidth(e.contentRect.width));
    o.observe(ref.current);
    return () => o.disconnect();
  }, []);

  const now = Date.now() / 1000;
  const { lanes, from, to } = useMemo(() => {
    const order = (a: string) => (a.startsWith('reviewer') ? 1 : a === 'risk_assessor' ? 2 : 0);
    const keys = [...new Set(runs.map((r) => r.agent))].sort((a, b) => order(a) - order(b) || a.localeCompare(b));
    const start = Math.min(...runs.map((r) => r.started));
    const end = Math.max(...runs.map((r) => r.finished ?? now));
    const pad = Math.max(1, (end - start) * 0.03);
    return { lanes: keys, from: start - pad, to: end + pad };
  }, [runs, now]);

  const plotW = Math.max(200, width - LABEL_W - 16);
  const x = (t: number) => LABEL_W + ((t - from) / (to - from)) * plotW;
  const height = lanes.length * ROW + 28;

  return (
    <div ref={ref} className="relative" onMouseLeave={() => setHover(null)}>
      <svg width={width} height={height} role="img" aria-label={`Timeline of ${runs.length} agent runs`}>
        {tickTimes(from, to).map((t) => (
          <g key={t}>
            <line x1={x(t)} x2={x(t)} y1={0} y2={lanes.length * ROW} stroke="var(--color-chart-grid)" />
            <text x={x(t)} y={height - 8} textAnchor="middle" className="fill-faint font-mono text-[10px]">{label(t, to - from)}</text>
          </g>
        ))}
        {lanes.map((agent, i) => (
          <g key={agent}>
            <line x1={0} x2={width} y1={(i + 1) * ROW} y2={(i + 1) * ROW} stroke="var(--color-chart-grid)" />
            <text x={4} y={i * ROW + ROW / 2} dy="0.32em" className="fill-muted font-mono text-[11px]">{agent}</text>
          </g>
        ))}
        {runs.map((r) => {
          const lane = lanes.indexOf(r.agent);
          const x0 = x(r.started);
          const w = Math.max(MIN_BAR, x(r.finished ?? now) - x0);
          const o = outcomeOf(r);
          const isSel = r.id === selected;
          return (
            <g key={r.id} className="cursor-pointer" onClick={() => onSelect(r.id)}
              onMouseEnter={() => setHover({ run: r, x: x0 + w / 2, y: lane * ROW })}>
              <rect x={x0 - 3} y={lane * ROW + 2} width={w + 6} height={ROW - 4} fill="transparent" />
              <rect
                x={x0} y={lane * ROW + 8} width={w} height={ROW - 16} rx={3}
                fill={OUTCOME[o].fill}
                stroke={isSel ? 'var(--color-ink)' : 'var(--color-panel)'} strokeWidth={2}
                className={cn(o === 'running' && 'motion-safe:animate-heartbeat')}
              />
            </g>
          );
        })}
      </svg>
      {hover && (
        <div
          className="pointer-events-none absolute z-10 w-64 rounded-md border border-line-strong bg-raised p-2.5 text-xs shadow-lg"
          style={{ left: hover.x < width / 2 ? hover.x + 12 : Math.max(0, hover.x - 12 - 256), top: hover.y + ROW }}
        >
          <div className="flex items-center gap-2">
            <span className="size-2 rounded-sm" style={{ background: OUTCOME[outcomeOf(hover.run)].fill }} />
            <span className="font-mono text-ink">{hover.run.ticket}</span>
            <span className="text-muted">{hover.run.role}{hover.run.lens ? ` · ${hover.run.lens}` : ''}</span>
          </div>
          <div className="mt-1 text-muted">{hover.run.summary ?? (hover.run.status === 'running' ? 'running now' : 'no result recorded')}</div>
          <div className="mt-1 font-mono text-[10px] text-faint">
            {new Date(hover.run.started * 1000).toLocaleTimeString()} · {seconds(hover.run.seconds)}
            {hover.run.current_attempt ? '' : ' · earlier attempt'}
          </div>
        </div>
      )}
    </div>
  );
}
