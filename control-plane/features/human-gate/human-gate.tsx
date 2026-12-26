'use client';

import { useCallback, useEffect, useState } from 'react';
import { useSearchParams } from 'next/navigation';
import { ArrowUpRight, CheckCheck, Inbox, Loader2, Undo2, UserRoundCog } from 'lucide-react';
import { useGateQueue, useTicket } from '@/lib/api';
import type { GateItem } from '@/lib/types';
import { Badge, stateTone } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Kbd } from '@/components/ui/field';
import { shortSha } from '@/lib/utils';
import { GateQueue } from './gate-queue';
import { JustificationPane } from './justification-pane';
import { EvidencePane } from './evidence-pane';
import { ActionDialog, type GateAction } from './action-dialog';
import { GoalGateDetail } from './goal-detail';

function Empty({ icon: Icon, title, body }: { icon: React.ElementType; title: string; body: string }) {
  return (
    <div className="grid h-full place-items-center p-10 text-center">
      <div className="max-w-sm">
        <Icon className="mx-auto mb-3 size-8 text-faint" />
        <div className="text-sm font-medium">{title}</div>
        <p className="mt-1 text-xs leading-relaxed text-faint">{body}</p>
      </div>
    </div>
  );
}

// Items whose way forward is a CLI step, not a button: their command is shown whatever the buttons offer.
const ALWAYS_HINT = new Set(['Rebuild', 'Record merge', 'Fix base or config']);

function GateDetail({ item, action, setAction }: { item: GateItem; action: GateAction | null; setAction: (a: GateAction | null) => void }) {
  const onAction = setAction;
  const { data: detail, isLoading, error } = useTicket(item.ticket);
  if (isLoading) return <Empty icon={Loader2} title="Loading evidence" body="Reading the ledger, diff and logs for this candidate." />;
  // A failed poll keeps the last good detail on screen; the status bar says why.
  if (!detail) return <Empty icon={Inbox} title="Could not load ticket" body={String(error ?? 'Unknown error')} />;
  const c = detail.commands;
  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex shrink-0 items-center gap-3 border-b border-line px-5 py-3">
        <span className="font-mono text-sm text-faint">{detail.id}</span>
        <h2 className="truncate text-[15px] font-semibold">{detail.ticket.title}</h2>
        <Badge tone={stateTone(detail.state)}>{detail.state}</Badge>
        <span className="ml-auto font-mono text-[11px] text-faint">head {shortSha(detail.head)}</span>
        {detail.pr_url && (
          <a href={detail.pr_url} target="_blank" rel="noreferrer" className="flex items-center gap-1 text-xs text-live hover:underline">
            Draft PR <ArrowUpRight className="size-3" />
          </a>
        )}
      </div>

      <div className="grid min-h-0 flex-1 grid-cols-[minmax(320px,2fr)_3fr] divide-x divide-line">
        <JustificationPane item={item} detail={detail} />
        <EvidencePane detail={detail} />
      </div>

      <div className="flex shrink-0 items-center gap-2 border-t border-line bg-panel px-5 py-3">
        <Button variant="approve" disabled={!c.approve} onClick={() => onAction('approve')}
          title={c.approve ? undefined : 'Approval applies only to tickets awaiting a human risk decision'}>
          <CheckCheck className="size-4" /> Approve & resume <Kbd>A</Kbd>
        </Button>
        <Button variant="reject" disabled={!c.reject} onClick={() => onAction('reject')}>
          <Undo2 className="size-4" /> Reject & reroute to planner <Kbd>R</Kbd>
        </Button>
        <Button variant="escalate" disabled={!c.hold} onClick={() => onAction('escalate')}>
          <UserRoundCog className="size-4" /> Escalate to senior engineer <Kbd>E</Kbd>
        </Button>
        {item.command && (!c.approve || ALWAYS_HINT.has(item.category)) && (
          <span className="ml-auto max-w-md truncate font-mono text-[11px] text-faint" title={item.command}>next: {item.command}</span>
        )}
      </div>
      <ActionDialog action={action} detail={detail} onOpenChange={(open) => !open && setAction(null)} />
    </div>
  );
}

export function HumanGate() {
  const { data, isLoading, error, dataUpdatedAt } = useGateQueue();
  const items = data?.items ?? [];
  // ?ticket=ID (from the Assembly Line) preselects that ticket's first item if it is in the queue.
  const requested = useSearchParams().get('ticket');
  // The selected item's key (ticket and need): one ticket can need several decisions at once.
  const [selected, setSelected] = useState<string | null>(null);

  const [action, setAction] = useState<GateAction | null>(null);
  const openAction = useCallback((a: GateAction) => setAction(a), []);

  useEffect(() => { setAction(null); }, [selected]);

  // Keep a valid selection as the queue changes under us.
  useEffect(() => {
    if (!data) return; // keep a ?ticket= preselection until the queue has loaded
    if (!items.length) { setSelected(null); return; }
    if (selected && items.some((i) => i.key === selected)) return;
    const wanted = !selected && requested ? items.find((i) => i.ticket === requested) : undefined;
    setSelected((wanted ?? items[0]).key);
  }, [data, items, selected, requested]);


  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      const target = e.target as HTMLElement;
      if (target.closest('input, textarea, [role="dialog"]')) return;
      const index = items.findIndex((i) => i.key === selected);
      if (e.key === 'j' || e.key === 'ArrowDown') { e.preventDefault(); setSelected(items[Math.min(items.length - 1, index + 1)]?.key ?? null); }
      else if (e.key === 'k' || e.key === 'ArrowUp') { e.preventDefault(); setSelected(items[Math.max(0, index - 1)]?.key ?? null); }
      else if (e.key === 'a') openAction('approve');
      else if (e.key === 'r') openAction('reject');
      else if (e.key === 'e') openAction('escalate');
    }
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [items, selected, openAction]);

  const current = items.find((i) => i.key === selected) ?? null;
  const counts = items.reduce<Record<string, number>>((acc, i) => ({ ...acc, [i.priority]: (acc[i.priority] ?? 0) + 1 }), {});

  return (
    <div className="grid min-h-0 flex-1 grid-cols-[340px_1fr]">
      <aside className="flex min-h-0 flex-col border-r border-line bg-panel/60">
        <div className="flex items-center gap-2 border-b border-line px-4 py-2.5">
          <span className="text-xs font-semibold">Queue</span>
          <span className="font-mono text-[11px] text-faint">{items.length}</span>
          <span className="ml-auto flex gap-1">
            {counts.critical ? <Badge tone="fail">{counts.critical} P0</Badge> : null}
            {counts.high ? <Badge tone="gate">{counts.high} P1</Badge> : null}
          </span>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto">
          {isLoading ? <Empty icon={Loader2} title="Loading queue" body="" />
            : error && !data ? <Empty icon={Inbox} title="Factory API unreachable" body={`${(error as Error).message}. Start it with: python3 factory.py dashboard --repo <repo>`} />
            : items.length ? <GateQueue items={items} selected={selected} onSelect={setSelected} />
            : <Empty icon={CheckCheck} title="Nothing needs you" body="Every ticket is running, done, or waiting on a dependency." />}
        </div>
        <div className="flex items-center gap-3 border-t border-line px-4 py-2 font-mono text-[10px] text-faint">
          <span><Kbd>J</Kbd>/<Kbd>K</Kbd> move</span>
          <span className="ml-auto">synced {dataUpdatedAt ? new Date(dataUpdatedAt).toLocaleTimeString() : '—'}</span>
        </div>
      </aside>
      <main className="min-h-0 min-w-0">
        {current ? (current.subject
          ? <GoalGateDetail key={current.key} item={current} action={action} setAction={setAction} />
          : <GateDetail key={current.key} item={current} action={action} setAction={setAction} />)
          : <Empty icon={Inbox} title="Select a ticket" body="Pick an item from the queue to see the AI's justification beside the evidence." />}
      </main>
    </div>
  );
}
