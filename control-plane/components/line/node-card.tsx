'use client';

import Link from 'next/link';
import { Bot, ClipboardList, Cpu, Eye, Hammer, Lock, UserRound } from 'lucide-react';
import type { GraphNode, Holder, Phase, ProposalNode } from '@/lib/types';
import { cn } from '@/lib/utils';
import { NODE_H, NODE_W } from './layout';

export const PHASE_STYLE: Record<Phase, { label: string; ring: string; dot: string; text: string }> = {
  pending: { label: 'Pending', ring: 'border-line-strong', dot: 'bg-faint', text: 'text-muted' },
  in_progress: { label: 'In progress', ring: 'border-live/70 motion-safe:animate-[nodepulse_2s_ease-in-out_infinite]', dot: 'bg-live', text: 'text-live' },
  blocked: { label: 'Blocked', ring: 'border-gate/70', dot: 'bg-gate', text: 'text-gate' },
  done: { label: 'Done', ring: 'border-ok/50', dot: 'bg-ok', text: 'text-ok' },
  failed: { label: 'Failed', ring: 'border-fail/70', dot: 'bg-fail', text: 'text-fail' },
};

const HOLDER: Record<Holder['kind'], { icon: React.ElementType; tone: string; label: string }> = {
  human: { icon: UserRound, tone: 'bg-gate/15 text-gate ring-gate/40', label: 'You' },
  builder: { icon: Hammer, tone: 'bg-live/15 text-live ring-live/40', label: 'Builder' },
  reviewer: { icon: Eye, tone: 'bg-live/15 text-live ring-live/40', label: 'Reviewers' },
  controller: { icon: Cpu, tone: 'bg-zinc-800 text-muted ring-line-strong', label: 'Controller' },
  autopilot: { icon: Bot, tone: 'bg-zinc-800 text-muted ring-line-strong', label: 'Autopilot' },
};

/** Agent attribution: who holds the ticket right now, as a small avatar. */
export function HolderAvatar({ holder, size = 'sm' }: { holder: Holder; size?: 'sm' | 'md' }) {
  const h = HOLDER[holder.kind];
  const Icon = h.icon;
  return (
    <span
      title={`${h.label} (${holder.key}): ${holder.reason}`}
      className={cn('grid shrink-0 place-items-center rounded-full ring-1', h.tone, size === 'sm' ? 'size-6' : 'size-8')}
    >
      <Icon className={size === 'sm' ? 'size-3.5' : 'size-4'} />
    </span>
  );
}

export const holderLabel = (h: Holder) => HOLDER[h.kind].label;

function VerdictDots({ verdicts }: { verdicts: Record<string, string | null> }) {
  const entries = Object.entries(verdicts);
  if (!entries.length) return null;
  return (
    <span className="flex items-center gap-1" aria-label="Review verdicts">
      {entries.map(([lens, v]) => (
        <span
          key={lens}
          title={`${lens}: ${v ?? 'not run'}`}
          className={cn('size-1.5 rounded-full', v === 'PASS' ? 'bg-ok' : v ? 'bg-fail' : 'bg-faint')}
        />
      ))}
    </span>
  );
}

export function NodeCard({
  node, x, y, selected, dimmed, onSelect,
}: { node: GraphNode; x: number; y: number; selected: boolean; dimmed: boolean; onSelect: (id: string) => void }) {
  const s = PHASE_STYLE[node.phase];
  return (
    <button
      type="button"
      onClick={() => onSelect(node.id)}
      aria-pressed={selected}
      aria-label={`${node.id} ${node.title}, ${node.state}`}
      style={{ left: x, top: y, width: NODE_W, height: NODE_H }}
      className={cn(
        'absolute flex flex-col gap-1.5 rounded-lg border bg-panel p-3 text-left shadow-[0_1px_0_0_rgba(255,255,255,0.03)_inset] transition-[opacity,box-shadow]',
        'hover:bg-raised focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-live',
        s.ring,
        selected && 'bg-raised ring-2 ring-live/60',
        dimmed && 'opacity-30',
      )}
    >
      <span className="flex items-center gap-2">
        <span className={cn('size-2 rounded-full', s.dot, node.phase === 'in_progress' && 'motion-safe:animate-heartbeat')} aria-hidden />
        <span className={cn('font-mono text-[10px] font-semibold uppercase tracking-wider', s.text)}>{node.state.replace('_', ' ')}</span>
        {node.held && <Lock className="size-3 text-gate" aria-label="Held" />}
        <span className="ml-auto font-mono text-[11px] text-faint">{node.id}</span>
      </span>
      <span className="line-clamp-2 text-[13px] font-medium leading-snug text-ink">{node.title}</span>
      <span className="mt-auto flex items-center gap-2">
        {node.holder && <HolderAvatar holder={node.holder} />}
        <span className="min-w-0 flex-1 truncate text-[11px] text-faint">{node.holder?.reason ?? 'closed'}</span>
        <VerdictDots verdicts={node.verdicts} />
        {node.attempts > 1 && <span className="font-mono text-[10px] text-faint">×{node.attempts}</span>}
      </span>
    </button>
  );
}

/**
 * A planner proposal: dashed, because it is not a ticket until the owner
 * approves it. It opens the proposal in the Human Gate.
 */
export function ProposalCard({ node, x, y, dimmed }: { node: ProposalNode; x: number; y: number; dimmed: boolean }) {
  return (
    <Link
      href={`/gate?ticket=${encodeURIComponent(`proposal:${node.id}`)}`}
      aria-label={`Proposal ${node.id} ${node.title ?? ''}, awaiting your approval`}
      title={`Planner run ${node.run}: ${node.rationale}`}
      style={{ left: x, top: y, width: NODE_W, height: NODE_H }}
      className={cn(
        'absolute flex flex-col gap-1.5 rounded-lg border border-dashed border-gate/60 bg-panel/40 p-3 text-left transition-opacity',
        'hover:bg-raised/60 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-live',
        dimmed && 'opacity-30',
      )}
    >
      <span className="flex items-center gap-2">
        <ClipboardList className="size-3 text-gate" aria-hidden />
        <span className="font-mono text-[10px] font-semibold uppercase tracking-wider text-gate">Proposed</span>
        <span className="ml-auto font-mono text-[11px] text-faint">{node.id}</span>
      </span>
      <span className="line-clamp-2 text-[13px] font-medium leading-snug text-ink/80">{node.title ?? '(untitled)'}</span>
      <span className="mt-auto flex items-center gap-2">
        <span className="grid size-6 shrink-0 place-items-center rounded-full bg-gate/15 text-gate ring-1 ring-gate/40"><UserRound className="size-3.5" /></span>
        <span className="min-w-0 flex-1 truncate text-[11px] text-faint">awaits your approval</span>
      </span>
    </Link>
  );
}
