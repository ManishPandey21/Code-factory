import { PlannedView } from '@/components/shell/planned-view';
export default function Page() {
  return <PlannedView title="Ledger & Audit" summary="Searchable, append-only ledger events (sequence, time, state, ticket, details) and each ticket's worktree and branch." source="/api/snapshot events, /api/ticket" />;
}
