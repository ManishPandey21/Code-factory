import { StatusBar } from '@/components/shell/status-bar';
import { AssemblyLine } from '@/features/assembly-line/assembly-line';

export const metadata = { title: 'Assembly Line · Code Factory' };

export default function LinePage() {
  return (
    <>
      <StatusBar title="Assembly Line" />
      <AssemblyLine />
    </>
  );
}
