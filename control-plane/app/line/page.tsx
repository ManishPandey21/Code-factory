import { PlannedView } from '@/components/shell/planned-view';
export default function Page() {
  return <PlannedView title="Assembly Line" summary="The ticket dependency graph. Node colour follows ledger state; clicking a node opens the same ticket detail the Human Gate uses." source="/api/snapshot (depends_on), /api/ticket" />;
}
