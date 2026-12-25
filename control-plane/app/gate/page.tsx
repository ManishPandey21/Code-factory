import { Suspense } from 'react';
import { StatusBar } from '@/components/shell/status-bar';
import { HumanGate } from '@/features/human-gate/human-gate';

export const metadata = { title: 'Human Gate · Code Factory' };

export default function GatePage() {
  return (
    <>
      <StatusBar title="Human Gate" />
      <Suspense>
        <HumanGate />
      </Suspense>
    </>
  );
}
