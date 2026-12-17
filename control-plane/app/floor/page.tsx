import { PlannedView } from '@/components/shell/planned-view';
export default function Page() {
  return <PlannedView title="Factory Floor" summary="Heartbeat, tickets finished in 24h, time from READY to merge, and a pipeline-health sparkline from ledger events." source="/api/snapshot, ledger events" gaps={['LLM token burn and cost', 'sandbox CPU/RAM']} />;
}
