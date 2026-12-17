import { PlannedView } from '@/components/shell/planned-view';
export default function Page() {
  return <PlannedView title="Agents & Sandboxes" summary="Builder, review lenses and risk assessor from the factory config, with the ticket each is working on, plus builder and reviewer log tails." source="/api/agents, /api/ticket logs" gaps={['per-tool-call trace', 'sandbox CPU/RAM']} />;
}
