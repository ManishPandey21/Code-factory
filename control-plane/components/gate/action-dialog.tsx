'use client';

import { useEffect, useMemo, useState } from 'react';
import { Check, Copy, Terminal } from 'lucide-react';
import type { TicketDetail } from '@/lib/types';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog';
import { Input, Label, Textarea } from '@/components/ui/field';
import { renderCommand, shortSha } from '@/lib/utils';

export type GateAction = 'approve' | 'reject' | 'escalate';

const COPY: Record<GateAction, { title: string; body: string; confirm: string }> = {
  approve: {
    title: 'Approve & resume',
    body: 'Records your approval for this exact candidate and risk assessment. The ticket moves to READY and autopilot can publish it as a draft PR. Nothing merges.',
    confirm: 'I read the diff, the checks and the risk rationale for this head.',
  },
  reject: {
    title: 'Reject & reroute to planner',
    body: 'Marks the ticket REJECTED and drops the candidate. To retry the intent, the planner (your coordinator session) writes a new ticket that supersedes this one.',
    confirm: 'I understand the candidate is discarded and must be re-planned.',
  },
  escalate: {
    title: 'Escalate to senior engineer',
    body: 'Puts the ticket on hold with your reason. Autopilot leaves it alone until someone releases the hold.',
    confirm: 'I named who should look at this and why.',
  },
};

export function CopyBlock({ command }: { command: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="rounded-md border border-line bg-canvas">
      <div className="flex items-center gap-2 border-b border-line px-3 py-1.5 font-mono text-[10px] uppercase tracking-widest text-faint">
        <Terminal className="size-3" /> Run in the repository
        <Button
          size="sm" variant="ghost" className="ml-auto h-6"
          onClick={async () => { await navigator.clipboard.writeText(command); setCopied(true); setTimeout(() => setCopied(false), 1500); }}
        >
          {copied ? <Check className="size-3.5 text-ok" /> : <Copy className="size-3.5" />} {copied ? 'Copied' : 'Copy'}
        </Button>
      </div>
      <pre className="overflow-x-auto whitespace-pre-wrap break-all p-3 font-mono text-[12px] leading-relaxed text-ink">{command}</pre>
    </div>
  );
}

/**
 * What the person reviewed when the dialog opened. The copy-ready command is rendered from this,
 * never from the live detail, so a refresh can't retarget it at a candidate nobody looked at.
 */
export interface DialogSnapshot {
  head: string | null;
  riskDigest: string | null;
  holdVersion: number | null;
  /** The action's command template as captured at open time, placeholders unfilled. */
  command: string;
  /** The same template as argv, filled with the reviewer's fields when rendered. */
  argv: string[];
}

function templateFor(action: GateAction, detail: TicketDetail): string[] | undefined {
  return action === 'approve' ? detail.commands.approve : action === 'reject' ? detail.commands.reject : detail.commands.hold;
}

function snapshotOf(action: GateAction, detail: TicketDetail): DialogSnapshot | null {
  const argv = templateFor(action, detail);
  if (!argv) return null;
  return {
    head: detail.head ?? null,
    riskDigest: detail.risk?.digest ?? null,
    holdVersion: detail.hold_version ?? null,
    command: renderCommand(argv, {}),
    argv,
  };
}

/** Only the fields the action is bound to: approve to head and risk digest, reject to head, escalate to hold version. */
function changed(action: GateAction, snapshot: DialogSnapshot, detail: TicketDetail): boolean {
  const live = snapshotOf(action, detail);
  if (!live) return true;
  if (action === 'escalate') return snapshot.holdVersion !== live.holdVersion;
  if (snapshot.head !== live.head) return true;
  return action === 'approve' && snapshot.riskDigest !== live.riskDigest;
}

export function ActionDialog({
  action, detail, onOpenChange,
}: { action: GateAction | null; detail: TicketDetail; onOpenChange: (open: boolean) => void }) {
  const [reviewer, setReviewer] = useState('');
  const [note, setNote] = useState('');
  const [confirmed, setConfirmed] = useState(false);

  // Snapshot on open: a new action or a new ticket starts a fresh review.
  const openKey = action ? `${action}:${detail.id}` : null;
  const [opened, setOpened] = useState<{ key: string | null; snapshot: DialogSnapshot | null }>({ key: null, snapshot: null });
  if (opened.key !== openKey) {
    setOpened({ key: openKey, snapshot: action ? snapshotOf(action, detail) : null });
    setConfirmed(false);
    setNote('');
  }
  const snapshot = opened.key === openKey ? opened.snapshot : null;
  // No snapshot but a live command means one appeared after opening: that is a change too.
  const stale = Boolean(action && (snapshot ? changed(action, snapshot, detail) : templateFor(action, detail)));
  // A confirmation was given for the reviewed candidate; it does not carry over to a changed one.
  if (stale && confirmed) setConfirmed(false);

  useEffect(() => { setReviewer(localStorage.getItem('cf.reviewer') ?? ''); }, []);

  const needsReviewer = action === 'approve';
  const ready = !stale && confirmed && note.trim().length > 0 && (!needsReviewer || reviewer.trim().length > 0);

  const command = useMemo(() => {
    if (!snapshot || !ready) return null;
    const reason = action === 'escalate' ? `Escalated to senior engineer: ${note.trim()}` : note.trim();
    return renderCommand(snapshot.argv, { reviewer: reviewer.trim(), note: note.trim(), reason });
  }, [snapshot, ready, action, note, reviewer]);

  if (!action) return null;
  const copy = COPY[action];
  const reviewAgain = () => { setOpened({ key: openKey, snapshot: snapshotOf(action, detail) }); setConfirmed(false); };
  return (
    <Dialog open onOpenChange={onOpenChange}>
      <DialogContent className="max-w-xl">
        <DialogTitle>{copy.title} · <span className="font-mono">{detail.id}</span></DialogTitle>
        <DialogDescription>{copy.body}</DialogDescription>

        {!templateFor(action, detail) ? (
          <p className="rounded border border-gate/30 bg-gate/[0.06] p-3 text-sm text-gate">
            The factory offers no {action} command for this ticket in state {detail.state}. It may have moved on since you opened it.
          </p>
        ) : (
          <form className="space-y-4" onSubmit={(e) => e.preventDefault()}>
            <div className="font-mono text-[11px] text-faint">
              Bound to head {shortSha(snapshot?.head)} · risk {detail.risk?.level ?? '—'}
              {action === 'escalate' && <> · hold version {snapshot?.holdVersion ?? '—'}</>}
            </div>
            {stale && (
              <div role="alert" className="flex items-center gap-3 rounded border border-gate/30 bg-gate/[0.06] p-3 text-sm text-gate">
                <span>Candidate changed — review again. The factory refreshed this ticket after you opened the dialog; your confirmation was cleared.</span>
                <Button type="button" size="sm" variant="ghost" className="ml-auto shrink-0" onClick={reviewAgain}>Review again</Button>
              </div>
            )}
            {needsReviewer && (
              <div className="space-y-1.5">
                <Label htmlFor="reviewer">Reviewer</Label>
                <Input id="reviewer" value={reviewer} autoComplete="name"
                  onChange={(e) => { setReviewer(e.target.value); localStorage.setItem('cf.reviewer', e.target.value); }} />
              </div>
            )}
            <div className="space-y-1.5">
              <Label htmlFor="note">{action === 'approve' ? 'Approval note (recorded in the ledger)' : action === 'reject' ? 'Why reject? (recorded in the ledger; used for the replacement ticket)' : 'Who should look, and why?'}</Label>
              <Textarea id="note" rows={3} value={note} onChange={(e) => setNote(e.target.value)} autoFocus />
            </div>
            <label className="flex items-start gap-2.5 text-[13px] text-muted">
              <input type="checkbox" checked={confirmed} disabled={stale} onChange={(e) => setConfirmed(e.target.checked)} className="mt-0.5 size-4 accent-amber-500" />
              {copy.confirm}
            </label>
            {command ? <CopyBlock command={command} /> : !stale && (
              <p className="text-xs text-faint">Fill in the fields and confirm to get the command.</p>
            )}
            {action === 'reject' && command && (
              <p className="text-xs leading-relaxed text-faint">
                Then ask the coordinator session to re-plan: it writes a new ticket naming <span className="font-mono">{detail.id}</span> as superseded, with your reason.
              </p>
            )}
          </form>
        )}
        <p className="text-[11px] leading-relaxed text-faint">
          The control plane is read-only. It never runs commands; the factory checks the head, digest and hold version when you do.
        </p>
      </DialogContent>
    </Dialog>
  );
}
