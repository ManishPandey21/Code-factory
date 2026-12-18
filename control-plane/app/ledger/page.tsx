import { Suspense } from 'react';
import { StatusBar } from '@/components/shell/status-bar';
import { AuditLog } from '@/components/ledger/audit-log';
import { WorktreePanel } from '@/components/ledger/worktree-panel';

export const metadata = { title: 'Ledger & Audit · Code Factory' };

export default function LedgerPage() {
  return (
    <>
      <StatusBar title="Ledger & Audit" />
      <div className="flex min-h-0 flex-1">
        <Suspense>
          <AuditLog />
        </Suspense>
        <WorktreePanel />
      </div>
    </>
  );
}
