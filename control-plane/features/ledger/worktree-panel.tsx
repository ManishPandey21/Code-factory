'use client';

import { FolderGit2, Loader2 } from 'lucide-react';
import { useWorktrees } from '@/lib/api';
import type { WorktreeStatus } from '@/lib/types';
import { cn, shortSha } from '@/lib/utils';

const STATUS: Record<WorktreeStatus['status'], { label: string; dot: string; text: string; hint: string }> = {
  active: { label: 'Active', dot: 'bg-live motion-safe:animate-heartbeat', text: 'text-live', hint: 'the builder or reviewers are using it now' },
  retained: { label: 'Clean', dot: 'bg-ok', text: 'text-ok', hint: 'matches the recorded candidate, no local changes' },
  dirty: { label: 'Dirty', dot: 'bg-gate', text: 'text-gate', hint: 'files changed after the candidate was recorded' },
  drifted: { label: 'Drifted', dot: 'bg-gate', text: 'text-gate', hint: 'HEAD differs from the candidate the ledger recorded' },
  missing: { label: 'Missing', dot: 'bg-fail', text: 'text-fail', hint: 'the factory never removes worktrees; something else did' },
  prunable: { label: 'Prunable', dot: 'bg-fail', text: 'text-fail', hint: 'git considers it stale' },
};

export function WorktreePanel() {
  const { data, isLoading } = useWorktrees();
  return (
    <aside aria-label="Worktrees" className="flex w-[360px] shrink-0 flex-col border-l border-line bg-panel">
      <div className="flex items-center gap-2 border-b border-line px-4 py-2.5">
        <FolderGit2 className="size-4 text-muted" />
        <h2 className="text-xs font-semibold">Worktrees</h2>
        <span className="ml-auto font-mono text-[11px] text-faint">{data?.worktrees.length ?? '…'}</span>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto">
        {isLoading || !data ? (
          <div className="grid place-items-center p-8"><Loader2 className="size-4 text-faint motion-safe:animate-spin" /></div>
        ) : (
          <>
            <ul className="divide-y divide-line">
              {data.worktrees.map((w) => {
                const s = STATUS[w.status];
                return (
                  <li key={w.ticket} className="px-4 py-3" title={s.hint}>
                    <div className="flex items-center gap-2">
                      <span className={cn('size-2 rounded-full', s.dot)} aria-hidden />
                      <span className={cn('font-mono text-[10px] font-semibold uppercase tracking-wider', s.text)}>{s.label}</span>
                      <span className="font-mono text-xs text-faint">{w.ticket}</span>
                      <span className="truncate text-xs text-ink/90">{w.title}</span>
                    </div>
                    <dl className="mt-1.5 grid grid-cols-[4.5rem_1fr] gap-y-0.5 pl-4 font-mono text-[10.5px]">
                      <dt className="text-faint">branch</dt><dd className="truncate text-muted">{w.branch ?? '—'}</dd>
                      <dt className="text-faint">head</dt>
                      <dd className={w.worktree_head && w.recorded_head && w.worktree_head !== w.recorded_head ? 'text-gate' : 'text-muted'}>
                        {shortSha(w.worktree_head)}{w.recorded_head && w.worktree_head !== w.recorded_head ? ` (ledger ${shortSha(w.recorded_head)})` : ''}
                      </dd>
                      {w.dirty_files ? (<><dt className="text-faint">changed</dt><dd className="text-gate">{w.dirty_files} file{w.dirty_files === 1 ? '' : 's'}</dd></>) : null}
                    </dl>
                  </li>
                );
              })}
              {!data.worktrees.length && <li className="p-4 text-xs text-faint">No ticket has a worktree yet.</li>}
            </ul>
            {(data.earlier_attempts.length > 0 || data.orphans.length > 0) && (
              <div className="border-t border-line px-4 py-3 text-xs">
                {data.earlier_attempts.length > 0 && (
                  <>
                    <div className="mb-1 font-mono text-[10px] uppercase tracking-widest text-faint">Earlier attempts</div>
                    <ul className="mb-2 space-y-0.5 font-mono text-[10.5px] text-muted">
                      {data.earlier_attempts.map((e) => <li key={e.path} className="truncate" title={e.path}>{e.ticket} · {e.branch}</li>)}
                    </ul>
                  </>
                )}
                {data.orphans.length > 0 && (
                  <>
                    <div className="mb-1 font-mono text-[10px] uppercase tracking-widest text-gate">Not in the ledger</div>
                    <ul className="space-y-0.5 font-mono text-[10.5px] text-gate">
                      {data.orphans.map((o) => <li key={o.path} className="truncate" title={o.path}>{o.branch ?? o.path}</li>)}
                    </ul>
                  </>
                )}
              </div>
            )}
          </>
        )}
      </div>
    </aside>
  );
}
