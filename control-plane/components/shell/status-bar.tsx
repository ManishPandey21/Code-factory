'use client';

import { useAgents, useApiShapeError, useSnapshot } from '@/lib/api';
import { cn } from '@/lib/utils';


function Pulse({ tone, label }: { tone: 'live' | 'ok' | 'fail' | 'idle'; label: string }) {
  const color = { live: 'bg-live', ok: 'bg-ok', fail: 'bg-fail', idle: 'bg-faint' }[tone];
  return (
    <span className="flex items-center gap-2 text-xs text-muted">
      <span className={cn('size-2 rounded-full', color, tone === 'live' && 'animate-heartbeat')} aria-hidden />
      {label}
    </span>
  );
}

export function StatusBar({ title }: { title: string }) {
  const snapshot = useSnapshot();
  const agents = useAgents();
  const [controller, autopilot] = agents.data?.controller ?? [];
  const shape = useApiShapeError();
  const offline = snapshot.isError && !shape;
  const lastStop = autopilot?.last_event?.event === 'stop' ? autopilot.last_event.reason : null;
  return (
    <header className="flex h-12 shrink-0 items-center gap-6 border-b border-line bg-panel px-5">
      <h1 className="text-sm font-semibold">{title}</h1>
      <div className="ml-auto flex items-center gap-5" role="status" aria-live="polite">
        {shape ? (
          <span title={shape.message}>
            <Pulse tone="fail" label={`Unexpected API response · ${shape.endpoint} · showing last good data`} />
          </span>
        ) : offline ? (
          <Pulse tone="fail" label="Factory API unreachable · showing last data" />
        ) : (
          <>
            <Pulse tone={controller?.status === 'active' ? 'live' : 'idle'} label={`Controller ${controller?.status ?? '…'}`} />
            <Pulse
              tone={autopilot?.status === 'active' ? 'live' : 'idle'}
              label={autopilot?.status === 'active' ? 'Autopilot running' : lastStop ? `Autopilot halted · ${lastStop.split(':')[0]}` : 'Autopilot idle'}
            />
          </>
        )}
      </div>
    </header>
  );
}
