'use client';

import { useMemo } from 'react';
import type { GraphEdge } from '@/lib/types';
import { GAP_X, GAP_Y, isProposal, layout, type LineItem, NODE_H, NODE_W } from './layout';
import { NodeCard, ProposalCard } from './node-card';

/**
 * Adjacent layers: one S-curve. Edges that skip a layer would cut through the
 * nodes in between, so they rise into the gap above the target's row, run
 * along it, and drop into the target.
 */
function edgePath(x1: number, y1: number, x2: number, y2: number, targetTop: number) {
  if (x2 - x1 <= GAP_X + 4) {
    const dx = Math.max(32, (x2 - x1) / 2);
    return `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`;
  }
  const lane = targetTop - GAP_Y / 2;
  const h = GAP_X / 2;
  return `M ${x1} ${y1} C ${x1 + h} ${y1}, ${x1 + h / 2} ${lane}, ${x1 + h} ${lane} `
    + `L ${x2 - h} ${lane} C ${x2 - h / 2} ${lane}, ${x2 - h} ${y2}, ${x2} ${y2}`;
}

export function DagCanvas({
  nodes, edges, selected, highlight, onSelect, fill = true,
}: {
  nodes: LineItem[];
  /** Fill the scroll area (one canvas) or size to content (one canvas per goal). */
  fill?: boolean;
  edges: GraphEdge[];
  selected: string | null;
  /** When set, everything outside this set is dimmed (the selected ticket's lineage, or a filter). */
  highlight: Set<string> | null;
  onSelect: (id: string) => void;
}) {
  const { placed, width, height } = useMemo(() => layout(nodes, edges), [nodes, edges]);
  return (
    <div className="relative" style={fill ? { width, height, minWidth: '100%', minHeight: '100%' } : { width, height }}>
      <svg className="pointer-events-none absolute inset-0" width={width} height={height} aria-hidden>
        <defs>
          {(['met', 'unmet', 'proposed'] as const).map((k) => (
            <marker key={k} id={`arrow-${k}`} viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto">
              <path d="M0,0 L8,4 L0,8 z" className={k === 'met' ? 'fill-ok/70' : k === 'proposed' ? 'fill-gate/60' : 'fill-zinc-500'} />
            </marker>
          ))}
        </defs>
        {edges.filter((e) => e.known).map((e) => {
          const a = placed.get(e.from); const b = placed.get(e.to);
          if (!a || !b) return null;
          const lit = !highlight || (highlight.has(e.from) && highlight.has(e.to));
          const tone = e.proposed ? 'proposed' : e.met ? 'met' : 'unmet';
          return (
            <path
              key={`${e.from}->${e.to}`}
              d={edgePath(a.x + NODE_W, a.y + NODE_H / 2, b.x - 2, b.y + NODE_H / 2, b.y)}
              fill="none"
              strokeWidth={lit && (selected === e.from || selected === e.to) ? 2 : 1.5}
              strokeDasharray={tone === 'met' ? undefined : tone === 'proposed' ? '2 4' : '5 4'}
              className={tone === 'met' ? 'stroke-ok/60' : tone === 'proposed' ? 'stroke-gate/60' : 'stroke-zinc-500'}
              opacity={lit ? 1 : 0.15}
              markerEnd={`url(#arrow-${tone})`}
            />
          );
        })}
      </svg>
      {[...placed.values()].map(({ node, x, y }) => isProposal(node) ? (
        <ProposalCard key={node.id} node={node} x={x} y={y} dimmed={Boolean(highlight && !highlight.has(node.id))} />
      ) : (
        <NodeCard
          key={node.id}
          node={node} x={x} y={y}
          selected={node.id === selected}
          dimmed={Boolean(highlight && !highlight.has(node.id))}
          onSelect={onSelect}
        />
      ))}
    </div>
  );
}
