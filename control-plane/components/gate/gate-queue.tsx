'use client';

import { AlertOctagon, ClipboardList, Flag, GitPullRequest, Hand, ShieldAlert, Wrench } from 'lucide-react';
import type { GateItem, Priority } from '@/lib/types';
import { Badge } from '@/components/ui/badge';
import { cn, relativeTime } from '@/lib/utils';

const PRIORITY: Record<Priority, { bar: string; label: string }> = {
  critical: { bar: 'bg-fail', label: 'P0' },
  high: { bar: 'bg-gate', label: 'P1' },
  medium: { bar: 'bg-gate/50', label: 'P2' },
  normal: { bar: 'bg-line-strong', label: 'P3' },
};

function CategoryIcon({ category }: { category: string }) {
  const cls = 'size-3.5 shrink-0';
  if (category.startsWith('Escalated')) return <AlertOctagon className={cn(cls, 'text-fail')} />;
  if (category.startsWith('Risk')) return <ShieldAlert className={cn(cls, 'text-gate')} />;
  if (category.startsWith('Held')) return <Hand className={cn(cls, 'text-gate')} />;
  if (category.startsWith('Repaired')) return <Wrench className={cn(cls, 'text-gate')} />;
  if (category === 'Plan approval') return <ClipboardList className={cn(cls, 'text-gate')} />;
  if (category === 'Planner failure') return <AlertOctagon className={cn(cls, 'text-gate')} />;
  if (category === 'Planner idle') return <ClipboardList className={cn(cls, 'text-faint')} />;
  if (category === 'Confirm goal complete') return <Flag className={cn(cls, 'text-ok')} />;
  return <GitPullRequest className={cn(cls, 'text-ok')} />;
}

export function GateQueue({
  items, selected, onSelect,
}: { items: GateItem[]; selected: string | null; onSelect: (id: string) => void }) {
  return (
    <ul role="listbox" aria-label="Approval queue" className="divide-y divide-line">
      {items.map((item) => {
        const active = item.ticket === selected;
        const p = PRIORITY[item.priority];
        return (
          <li key={`${item.ticket}:${item.need}`} role="option" aria-selected={active}>
            <button
              type="button"
              onClick={() => onSelect(item.ticket)}
              className={cn(
                'relative flex w-full flex-col gap-1.5 py-3 pl-4 pr-3 text-left hover:bg-raised/60 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-live',
                active && 'bg-raised',
              )}
            >
              <span className={cn('absolute inset-y-0 left-0 w-1', p.bar)} aria-hidden />
              <span className="flex items-center gap-2">
                <span className="font-mono text-[10px] font-bold text-faint">{p.label}</span>
                <CategoryIcon category={item.category} />
                <span className="truncate text-[11px] font-medium uppercase tracking-wide text-muted">{item.category}</span>
                <span className="ml-auto shrink-0 font-mono text-[10px] text-faint">{relativeTime(item.updated)}</span>
              </span>
              <span className="flex items-baseline gap-2">
                <span className="font-mono text-xs text-faint">{item.ticket}</span>
                <span className={cn('truncate text-[13px]', active ? 'text-ink' : 'text-ink/90')}>{item.title ?? '(untitled)'}</span>
              </span>
              <span className="flex flex-wrap items-center gap-1.5">
                {item.risk && <Badge tone={item.risk === 'low' ? 'neutral' : 'gate'}>risk {item.risk}</Badge>}
                {item.role === 'critical' && <Badge tone="fail">critical role</Badge>}
                {(item.attempts ?? 0) > 0 && <Badge>attempt {item.attempts}</Badge>}
                {item.goal && <Badge tone="live">goal {item.goal}</Badge>}
              </span>
              <span className="line-clamp-2 text-xs leading-snug text-faint">{item.detail}</span>
            </button>
          </li>
        );
      })}
    </ul>
  );
}
