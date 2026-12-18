import { StatusBar } from '@/components/shell/status-bar';
import { FactoryFloor } from '@/components/floor/factory-floor';

export const metadata = { title: 'Factory Floor · Code Factory' };

export default function FloorPage() {
  return (
    <>
      <StatusBar title="Factory Floor" />
      <FactoryFloor />
    </>
  );
}
