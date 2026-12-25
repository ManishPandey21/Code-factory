'use client';

import { useEffect, useRef, useState } from 'react';
import type { FloorBucket } from '@/lib/types';
import { clock, ticks } from './format';

export const OUTCOMES = [
  { key: 'passed', label: 'Passed review (READY or merged)', fill: 'var(--color-chart-pass)' },
  { key: 'to_human', label: 'Sent to a person', fill: 'var(--color-chart-human)' },
  { key: 'failed', label: 'Blocked or rejected', fill: 'var(--color-chart-fail)' },
] as const;

const H = 200;
const M = { top: 12, right: 8, bottom: 26, left: 32 };
const GAP = 2;

function useWidth<T extends HTMLElement>() {
  const ref = useRef<T>(null);
  const [width, setWidth] = useState(640);
  useEffect(() => {
    if (!ref.current) return;
    const observer = new ResizeObserver(([entry]) => setWidth(entry.contentRect.width));
    observer.observe(ref.current);
    return () => observer.disconnect();
  }, []);
  return [ref, width] as const;
}

/** A rect with 4px rounded top corners and a square base (the data-end is the top). */
function topRounded(x: number, y: number, w: number, h: number, r: number) {
  const rr = Math.min(r, h, w / 2);
  return `M${x},${y + h} V${y + rr} Q${x},${y} ${x + rr},${y} H${x + w - rr} Q${x + w},${y} ${x + w},${y + rr} V${y + h} Z`;
}

/**
 * Pipeline outcomes per time bucket: state changes into READY/MERGED, into
 * AWAITING_HUMAN, and into BLOCKED/REJECTED, stacked on one baseline.
 */
export function OutcomesChart({ series, bucketSeconds, window }: { series: FloorBucket[]; bucketSeconds: number; window: number }) {
  const [ref, width] = useWidth<HTMLDivElement>();
  const [hover, setHover] = useState<number | null>(null);
  const totals = series.map((b) => b.passed + b.to_human + b.failed);
  const axis = ticks(Math.max(...totals, 0));
  const top = axis[axis.length - 1];
  const plotW = Math.max(100, width - M.left - M.right);
  const plotH = H - M.top - M.bottom;
  const band = plotW / series.length;
  const barW = Math.min(24, band * 0.62);
  const y = (v: number) => M.top + plotH - (v / top) * plotH;
  const labelEvery = Math.ceil(series.length / 6);
  const empty = totals.every((t) => t === 0);
  const h = hover !== null ? series[hover] : null;

  return (
    <div ref={ref} className="relative" onMouseLeave={() => setHover(null)}>
      <svg width={width} height={H} role="img" aria-label={`Pipeline outcomes per ${Math.round(bucketSeconds / 60)} minutes`}>
        {axis.map((t) => (
          <g key={t}>
            <line x1={M.left} x2={M.left + plotW} y1={y(t)} y2={y(t)} stroke={t === 0 ? 'var(--color-chart-axis)' : 'var(--color-chart-grid)'} strokeWidth={1} />
            <text x={M.left - 8} y={y(t)} dy="0.32em" textAnchor="end" className="fill-faint font-mono text-[10px] tabular-nums">{t}</text>
          </g>
        ))}
        {series.map((b, i) => {
          const x = M.left + i * band + (band - barW) / 2;
          let base = y(0);
          const parts = OUTCOMES.map((o) => ({ ...o, value: b[o.key] })).filter((p) => p.value > 0);
          return (
            <g key={b.start}>
              {parts.map((p, j) => {
                const h0 = y(0) - y(p.value);
                const segH = Math.max(1, h0 - (j < parts.length - 1 ? GAP : 0));
                const yTop = base - h0;
                const d = j === parts.length - 1 ? topRounded(x, yTop, barW, segH, 4) : `M${x},${yTop + (h0 - segH)} h${barW} v${segH} h${-barW} Z`;
                base = yTop;
                return <path key={p.key} d={d} fill={p.fill} opacity={hover === null || hover === i ? 1 : 0.45} />;
              })}
              {i % labelEvery === 0 && (
                <text x={M.left + i * band + band / 2} y={H - 8} textAnchor="middle" className="fill-faint font-mono text-[10px]">{clock(b.start, window)}</text>
              )}
              {/* Hit target: the whole band, taller than the mark. */}
              <rect x={M.left + i * band} y={M.top} width={band} height={plotH} fill="transparent" onMouseEnter={() => setHover(i)} />
            </g>
          );
        })}
        {empty && <text x={M.left + plotW / 2} y={M.top + plotH / 2} textAnchor="middle" className="fill-faint text-xs">No state changes in this window</text>}
      </svg>
      {h && hover !== null && (
        <div
          className="pointer-events-none absolute top-1 z-10 w-56 rounded-md border border-line-strong bg-raised p-2.5 text-xs shadow-lg"
          style={{ left: (() => { const cx = M.left + hover * band + band / 2; return cx < width / 2 ? cx + 16 : Math.max(0, cx - 16 - 224); })() }}
        >
          <div className="mb-1.5 font-mono text-[10px] text-faint">{clock(h.start, window)} – {clock(h.start + bucketSeconds, window)}</div>
          {OUTCOMES.map((o) => (
            <div key={o.key} className="flex items-center gap-2 py-0.5">
              <span className="size-2 rounded-sm" style={{ background: o.fill }} />
              <span className="flex-1 text-muted">{o.label}</span>
              <span className="font-mono tabular-nums text-ink">{h[o.key]}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
