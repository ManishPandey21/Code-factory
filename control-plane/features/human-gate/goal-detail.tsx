'use client';

import { useEffect, useMemo, useState } from 'react';
import Link from 'next/link';
import { Ban, CheckCheck, ChevronRight, FileJson, FileText, Goal, Inbox, Link2, Loader2, RotateCcw, Terminal, Undo2 } from 'lucide-react';
import { useGoal } from '@/lib/api';
import type { DecisionCommand, DerivedRecord, GateItem, GoalDetail, Proposal } from '@/lib/types';
import { Badge, stateTone } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog';
import { Input, Kbd, Label, Textarea } from '@/components/ui/field';
import { relativeTime, renderCommand, shellQuote } from '@/lib/utils';
import { CopyBlock, type GateAction } from './action-dialog';

type Decision = 'approve' | 'reject' | 'close' | 'reopen' | 'replan' | 'abandon';

const DECISION: Record<Decision, { title: string; body: string; note: string }> = {
  approve: {
    title: 'Approve plan',
    body: 'Adds the proposed ticket exactly as shown, with the same validation as factory.py add. It becomes a normal PENDING ticket that autopilot can build. Refused if the goal is no longer open, a proposal it depends on is still pending or was rejected, or a ticket it depends on was rejected, superseded or removed since it was proposed.',
    note: 'Approval note (recorded in the ledger)',
  },
  reject: {
    title: 'Reject plan',
    body: 'Records why. The note is shown to the planner on its next run. Proposals that depend on this one become INVALID.',
    note: 'Why reject? (the planner reads this)',
  },
  close: {
    title: 'Close goal',
    body: 'Confirms the planner\'s claim that every acceptance criterion is met. Only a person closes a goal.',
    note: 'Closing note (recorded in the ledger)',
  },
  reopen: {
    title: 'Reopen goal',
    body: 'Sends the goal back to OPEN. The planner wakes again on the next autopilot round.',
    note: 'What is still missing? (the planner reads this)',
  },
  replan: {
    title: 'Replan goal',
    body: 'Asks the planner to plan this OPEN goal again on the next autopilot round, with your note. It does not reset the planner\'s run count: when the budget is spent, add --extra-runs N to the command to grant more runs.',
    note: 'What should the planner do differently? (the planner reads this)',
  },
  abandon: {
    title: 'Abandon goal',
    body: 'Stops planning for this goal. Its tickets stay as they are; its pending proposals become INVALID ("goal abandoned") and leave the queue.',
    note: 'Why abandon?',
  },
};

/** `proposal:G-A` -> ['proposal', 'G-A']; ids never contain ':'. */
function splitSubject(value: string): [string, string] {
  const at = value.indexOf(':');
  return at < 0 ? ['', value] : [value.slice(0, at), value.slice(at + 1)];
}

/** The command as a person types it: placeholders shown as "NAME" and "...". */
function template(argv: DecisionCommand) {
  return argv.map((a) => (a === '{reviewer}' ? '"NAME"' : a === '{note}' ? '"..."' : shellQuote(a))).join(' ');
}

function Section({ icon: Icon, title, id, children }: { icon: React.ElementType; title: string; id?: string; children: React.ReactNode }) {
  return (
    <section id={id} className="border-b border-line px-5 py-4">
      <h3 className="mb-2.5 flex items-center gap-2 font-mono text-[10px] font-semibold uppercase tracking-widest text-faint">
        <Icon className="size-3.5" /> {title}
      </h3>
      {children}
    </section>
  );
}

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

function GoalSection({ goal }: { goal: GoalDetail }) {
  return (
    <Section icon={Goal} title={`Goal ${goal.id}`}>
      <div className="mb-2 flex items-center gap-2">
        <Badge tone={goal.state === 'OPEN' ? 'live' : goal.state === 'CLOSED' ? 'ok' : 'gate'}>{goal.state}</Badge>
        <span className="font-mono text-[11px] text-faint">planner runs {goal.planner_runs}{typeof goal.goal.max_planner_runs === 'number' ? ` of ${goal.goal.max_planner_runs}` : ''}</span>
      </div>
      <p className="text-[13px] leading-relaxed text-ink/90">{goal.goal.objective}</p>
      {goal.goal.acceptance?.length > 0 && (
        <ol className="mt-3 space-y-1.5">
          {goal.goal.acceptance.map((a, i) => (
            <li key={i} className="flex gap-2 text-[13px] text-muted"><span className="font-mono text-[11px] text-faint">AC{i + 1}</span> {a}</li>
          ))}
        </ol>
      )}
      <div className="mt-3 flex flex-wrap gap-1.5">{(goal.goal.paths ?? []).map((p) => <Badge key={p}>{p}</Badge>)}</div>
      {goal.tickets.length > 0 && (
        <ul className="mt-3 space-y-1 border-t border-line pt-3">
          {goal.tickets.map((t) => (
            <li key={t.id} className="flex items-center gap-2 text-xs">
              <Link href={`/ledger?ticket=${encodeURIComponent(t.id)}`} className="font-mono text-live hover:underline">{t.id}</Link>
              <span className="truncate text-muted">{t.title}</span>
              <Badge tone={stateTone(t.state)} className="ml-auto">{t.state}</Badge>
            </li>
          ))}
        </ul>
      )}
    </Section>
  );
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <>
      <dt className="font-mono text-[10px] uppercase tracking-wider text-faint">{label}</dt>
      <dd className="min-w-0 break-words text-ink/90">{children}</dd>
    </>
  );
}

/** One derived_from reference, expandable to the exact ledger row it names. All text renders as text. */
function DerivedEntry({ entry }: { entry: DerivedRecord }) {
  const summary = !entry.found ? 'not found'
    : entry.kind === 'asset' ? `${entry.record.kind} ${entry.record.name}`
    : entry.kind === 'exploration' ? `${entry.record.ticket_id} attempt ${entry.record.attempt}: ${entry.record.outcome}`
    : `${entry.record.title ?? ''} (${entry.record.state})`;
  return (
    <details className="group rounded border border-line bg-canvas/40 text-xs open:bg-canvas/70">
      <summary className="flex cursor-pointer list-none items-center gap-2 px-2 py-1.5 [&::-webkit-details-marker]:hidden">
        <ChevronRight className="size-3 shrink-0 text-faint transition-transform group-open:rotate-90" />
        <span className={`font-mono text-[11px] ${entry.found ? 'text-live' : 'text-muted'}`}>{entry.ref}</span>
        <span className={`truncate ${entry.found ? 'text-muted' : 'text-fail'}`}>{summary}</span>
      </summary>
      <div className="border-t border-line px-3 py-2">
        {!entry.found ? (
          <p className="text-muted">The ledger has no {entry.kind ?? 'record'} with this id. The planner may have named a record that does not exist.</p>
        ) : entry.kind === 'asset' ? (
          <dl className="grid grid-cols-[88px_1fr] gap-x-3 gap-y-1">
            <Field label="kind">{entry.record.kind}</Field>
            <Field label="name"><span className="font-mono">{entry.record.name}</span></Field>
            <Field label="path"><span className="font-mono">{entry.record.path ?? '—'}</span></Field>
            <Field label="source">{entry.record.source}</Field>
            <Field label="status">{entry.record.status}</Field>
            <Field label="ticket"><TicketLink id={entry.record.ticket_id} /></Field>
          </dl>
        ) : entry.kind === 'exploration' ? (
          <dl className="grid grid-cols-[88px_1fr] gap-x-3 gap-y-1">
            <Field label="ticket"><TicketLink id={entry.record.ticket_id} /></Field>
            <Field label="attempt">{entry.record.attempt}</Field>
            <Field label="outcome">{entry.record.outcome}</Field>
            <Field label="verdict">{entry.record.verdict ?? '—'}</Field>
            <Field label="fingerprint"><span className="font-mono">{entry.record.fingerprint}</span></Field>
            <Field label="summary"><span className="whitespace-pre-wrap">{entry.record.summary}</span></Field>
          </dl>
        ) : (
          <dl className="grid grid-cols-[88px_1fr] gap-x-3 gap-y-1">
            <Field label="ticket"><TicketLink id={entry.record.id} /></Field>
            <Field label="title">{entry.record.title ?? '—'}</Field>
            <Field label="state"><Badge tone={stateTone(entry.record.state)}>{entry.record.state}</Badge></Field>
            <Field label="goal">{entry.record.goal ?? '—'}</Field>
          </dl>
        )}
      </div>
    </details>
  );
}

function TicketLink({ id }: { id: string }) {
  return <Link href={`/ledger?ticket=${encodeURIComponent(id)}`} className="font-mono text-live hover:underline">{id}</Link>;
}

function ProposalSections({ proposal }: { proposal: Proposal }) {
  const t = proposal.ticket;
  return (
    <>
      <Section icon={FileText} title={`Proposed ticket ${proposal.id}`}>
        {!t ? <p className="text-xs text-fail">The stored ticket JSON does not parse.</p> : (
          <>
            <p className="text-[13px] font-medium text-ink">{t.title}</p>
            <p className="mt-1 text-[13px] leading-relaxed text-ink/90">{t.description}</p>
            {(t.acceptance ?? []).length > 0 && (
              <ol className="mt-3 space-y-1.5">
                {(t.acceptance ?? []).map((a, i) => (
                  <li key={i} className="flex gap-2 text-[13px] text-muted"><span className="font-mono text-[11px] text-faint">AC{i + 1}</span> {a}</li>
                ))}
              </ol>
            )}
            <div className="mt-3 flex flex-wrap gap-1.5">
              <Badge>{t.role}</Badge>
              {(t.paths ?? []).map((p) => <Badge key={p}>{p}</Badge>)}
              {(t.depends_on ?? []).map((d) => <Badge key={d} tone="live">after {d}</Badge>)}
            </div>
          </>
        )}
      </Section>
      <Section icon={Link2} title="Planner rationale">
        <p className="text-[13px] leading-relaxed text-ink/90">{proposal.rationale}</p>
        <p className="mt-1 font-mono text-[10px] text-faint">planner run {proposal.run} · {relativeTime(proposal.created)}</p>
        <div className="mt-3 text-[11px] text-faint">Derived from</div>
        {(proposal.derived ?? []).length ? (
          <div className="mt-1.5 space-y-1.5">
            {proposal.derived.map((d, i) => <DerivedEntry key={`${i}-${d.ref}`} entry={d} />)}
          </div>
        ) : <p className="mt-1 text-[11px] text-faint">no recorded asset, attempt or ticket</p>}
      </Section>
      {proposal.supersedes.length > 0 && (
        <Section icon={RotateCcw} title="Replaces">
          {proposal.supersedes.map((s) => (
            <div key={s.id} className="mb-2 text-xs">
              <span className="font-mono text-ink">{s.id}</span> <span className="text-muted">{s.title}</span> <Badge tone={stateTone(s.state)}>{s.state}</Badge>
              {s.error && <pre className="mt-1 whitespace-pre-wrap rounded border border-fail/30 bg-fail/[0.06] p-2 font-mono text-[11px] text-fail">{s.error}</pre>}
            </div>
          ))}
        </Section>
      )}
      <Section icon={FileJson} title="Ticket JSON">
        <pre className="max-h-80 overflow-auto rounded border border-line bg-canvas p-3 font-mono text-[11px] leading-relaxed text-ink/80">{JSON.stringify(t, null, 2)}</pre>
      </Section>
    </>
  );
}

function DecisionDialog({ decision, argv, subject, onClose }: { decision: Decision | null; argv: DecisionCommand | undefined; subject: string; onClose: () => void }) {
  const [reviewer, setReviewer] = useState('');
  const [note, setNote] = useState('');
  useEffect(() => { setReviewer(localStorage.getItem('cf.reviewer') ?? ''); }, []);
  useEffect(() => { setNote(''); }, [decision]);
  const command = useMemo(() => (argv && reviewer.trim() && note.trim()
    ? renderCommand(argv, { reviewer: reviewer.trim(), note: note.trim() }) : null), [argv, reviewer, note]);
  if (!decision) return null;
  const copy = DECISION[decision];
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-xl">
        <DialogTitle>{copy.title} · <span className="font-mono">{subject}</span></DialogTitle>
        <DialogDescription>{copy.body}</DialogDescription>
        {!argv ? (
          <p className="rounded border border-gate/30 bg-gate/[0.06] p-3 text-sm text-gate">The factory offers no {decision} command in this state. It may have moved on since you opened it.</p>
        ) : (
          <form className="space-y-4" onSubmit={(e) => e.preventDefault()}>
            <div className="space-y-1.5">
              <Label htmlFor="reviewer">Reviewer</Label>
              <Input id="reviewer" value={reviewer} autoComplete="name"
                onChange={(e) => { setReviewer(e.target.value); localStorage.setItem('cf.reviewer', e.target.value); }} />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="note">{copy.note}</Label>
              <Textarea id="note" rows={3} value={note} onChange={(e) => setNote(e.target.value)} autoFocus />
            </div>
            {command ? <CopyBlock command={command} /> : <p className="text-xs text-faint">Fill in both fields to get the command.</p>}
          </form>
        )}
        <p className="text-[11px] leading-relaxed text-faint">The control plane is read-only. It never runs commands; autopilot and policy can never make this decision for you.</p>
      </DialogContent>
    </Dialog>
  );
}

/** Human Gate detail for a goal or proposal decision. These are not tickets: they read /api/goal. */
export function GoalGateDetail({ item, action, setAction }: { item: GateItem; action: GateAction | null; setAction: (a: GateAction | null) => void }) {
  const [kind, ident] = splitSubject(item.subject ?? item.ticket);
  const goalId = item.goal ?? (kind === 'goal' ? ident : null);
  const { data: goal, isLoading, error } = useGoal(goalId);
  const [decision, setDecision] = useState<Decision | null>(null);

  // Keyboard actions from the queue: A approves or closes, R rejects or reopens, E abandons a goal.
  useEffect(() => {
    if (!action) return;
    setDecision(kind === 'proposal'
      ? (action === 'approve' ? 'approve' : action === 'reject' ? 'reject' : null)
      : (action === 'approve' ? 'close' : action === 'reject' ? 'reopen' : 'abandon'));
    setAction(null);
  }, [action, kind, setAction]);

  if (isLoading) return <Empty icon={Loader2} title="Loading goal" body="Reading the goal, its proposals and its records." />;
  // A failed poll keeps the last good goal on screen; the status bar says why.
  if (!goal) return <Empty icon={Inbox} title="Could not load goal" body={String(error ?? 'Unknown error')} />;
  const proposal = kind === 'proposal' ? goal.proposals.find((p) => p.id === ident) ?? null : null;
  if (kind === 'proposal' && !proposal) return <Empty icon={Inbox} title="Proposal not found" body={`Goal ${goal.id} has no proposal ${ident}.`} />;
  const commands: Partial<Record<Decision, DecisionCommand>> = proposal ? proposal.commands : goal.commands;
  const order: Decision[] = proposal ? ['approve', 'reject'] : ['close', 'reopen', 'replan', 'abandon'];
  const available = order.filter((d) => commands[d]);

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex shrink-0 items-center gap-3 border-b border-line px-5 py-3">
        <span className="font-mono text-sm text-faint">{item.subject}</span>
        <h2 className="truncate text-[15px] font-semibold">{proposal?.ticket?.title ?? goal.goal.objective}</h2>
        <Badge tone={proposal ? 'gate' : goal.state === 'OPEN' ? 'live' : 'gate'}>{proposal?.state ?? goal.state}</Badge>
        <span className="ml-auto font-mono text-[11px] text-faint">goal {goal.id}</span>
      </div>

      <div className="grid min-h-0 flex-1 grid-cols-[minmax(320px,2fr)_3fr] divide-x divide-line">
        <div className="h-full overflow-y-auto">
          <div className="border-b border-gate/30 bg-gate/[0.06] px-5 py-4">
            <div className="mb-1 font-mono text-[10px] font-semibold uppercase tracking-widest text-gate">Why this is waiting on you</div>
            <p className="text-sm font-medium text-ink">{item.need}</p>
            <p className="mt-1 whitespace-pre-wrap text-[13px] leading-relaxed text-muted">{item.detail}</p>
            {item.need === 'planner failed' && (
              <p className="mt-2 text-xs leading-relaxed text-faint">The run counted against the goal&apos;s budget. The planner runs again only after the goal changes; Replan changes it.</p>
            )}
            {item.need === 'planner idle' && (
              <p className="mt-2 text-xs leading-relaxed text-faint">The goal is OPEN but the planner will not run again by itself. Replan it with a note, add a ticket for it, or abandon it.</p>
            )}
          </div>
          <GoalSection goal={goal} />
          <Section icon={Terminal} title="Commands">
            {available.length ? (
              <ul className="space-y-2">
                {available.map((d) => (
                  <li key={d}>
                    <div className="mb-0.5 text-[11px] text-faint">{DECISION[d].title}</div>
                    <pre className="overflow-x-auto whitespace-pre-wrap break-all rounded border border-line bg-canvas p-2 font-mono text-[11px] text-ink">{template(commands[d]!)}</pre>
                  </li>
                ))}
              </ul>
            ) : <p className="text-xs text-faint">No decision is open in this state.</p>}
            <p className="mt-2 text-[11px] text-faint">Run from the factory checkout. Only these commands, with a reviewer and a note, change a goal or proposal.</p>
          </Section>
        </div>
        <div className="h-full overflow-y-auto">
          {proposal ? <ProposalSections proposal={proposal} /> : (
            <Section icon={FileText} title="Proposals for this goal">
              {goal.proposals.length ? (
                <ul className="space-y-1.5">
                  {goal.proposals.map((p) => (
                    <li key={p.id} className="flex items-center gap-2 text-xs">
                      <span className="font-mono text-ink">{p.id}</span>
                      <span className="truncate text-muted">{p.ticket?.title}</span>
                      <Badge tone={p.state === 'APPROVED' ? 'ok' : p.state === 'PROPOSED' ? 'gate' : 'fail'} className="ml-auto">{p.state}</Badge>
                    </li>
                  ))}
                </ul>
              ) : <p className="text-xs text-faint">The planner has proposed nothing for this goal.</p>}
            </Section>
          )}
        </div>
      </div>

      <div className="flex shrink-0 items-center gap-2 border-t border-line bg-panel px-5 py-3">
        {proposal ? (
          <>
            <Button variant="approve" disabled={!commands.approve} onClick={() => setDecision('approve')}><CheckCheck className="size-4" /> Approve plan <Kbd>A</Kbd></Button>
            <Button variant="reject" disabled={!commands.reject} onClick={() => setDecision('reject')}><Undo2 className="size-4" /> Reject with note <Kbd>R</Kbd></Button>
          </>
        ) : (
          <>
            <Button variant="approve" disabled={!commands.close} onClick={() => setDecision('close')}><CheckCheck className="size-4" /> Close goal <Kbd>A</Kbd></Button>
            <Button variant="reject" disabled={!commands.reopen} onClick={() => setDecision('reopen')}><RotateCcw className="size-4" /> Reopen <Kbd>R</Kbd></Button>
            <Button variant="reject" disabled={!commands.replan} onClick={() => setDecision('replan')}><RotateCcw className="size-4" /> Replan</Button>
            <Button variant="escalate" disabled={!commands.abandon} onClick={() => setDecision('abandon')}><Ban className="size-4" /> Abandon <Kbd>E</Kbd></Button>
          </>
        )}
      </div>
      <DecisionDialog decision={decision} argv={decision ? commands[decision] : undefined} subject={item.subject ?? item.ticket} onClose={() => setDecision(null)} />
    </div>
  );
}
