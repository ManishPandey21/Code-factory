import { StatusBar } from '@/components/shell/status-bar';
import { AgentsView } from '@/features/agents/agents-view';

export const metadata = { title: 'Agents & Sandboxes · Code Factory' };

export default function AgentsPage() {
  return (
    <>
      <StatusBar title="Agents & Sandboxes" />
      <AgentsView />
    </>
  );
}
