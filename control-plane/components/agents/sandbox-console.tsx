'use client';

import { useEffect, useRef, useState } from 'react';
import { Terminal } from 'lucide-react';
import { useRunLog } from '@/lib/api';
import type { AgentRun, RunLog } from '@/lib/types';
import { cn } from '@/lib/utils';
import { seconds } from './run-outcome';

const KINDS: { kind: RunLog['kind']; label: string }[] = [
  { kind: 'log', label: 'Output log' },
  { kind: 'prompt', label: 'Prompt' },
  { kind: 'result', label: 'Result' },
];

/** Terminal-style view of one run's files. Follows the tail while the run is live. */
export function SandboxConsole({ run }: { run: AgentRun | null }) {
  const [kind, setKind] = useState<RunLog['kind']>('log');
  const live = run?.status === 'running';
  const { data, isLoading, error } = useRunLog(run?.directory ?? '', run?.prefix ?? '', kind, Boolean(live));
  const pre = useRef<HTMLPreElement>(null);
  useEffect(() => { if (pre.current) pre.current.scrollTop = pre.current.scrollHeight; }, [data?.text]);
  useEffect(() => { if (run && !run.files[kind]) setKind(run.files.log ? 'log' : 'prompt'); }, [run, kind]);

  if (!run) {
    return <div className="grid h-full place-items-center p-8 text-center text-xs text-faint">Pick a run on the timeline to open its sandbox output.</div>;
  }
  const text = kind === 'result' && data?.text ? (() => { try { return JSON.stringify(JSON.parse(data.text), null, 2); } catch { return data.text; } })() : data?.text;
  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex items-center gap-1 border-b border-line px-3 py-1.5">
        <Terminal className="mr-1 size-3.5 text-faint" />
        <span className="mr-2 font-mono text-[11px] text-ink">{run.ticket} · {run.role}{run.lens ? `:${run.lens}` : ''}</span>
        {KINDS.map((k) => (
          <button
            key={k.kind} type="button" onClick={() => setKind(k.kind)} disabled={run.files[k.kind] === undefined}
            aria-pressed={kind === k.kind}
            className={cn('h-6 rounded px-2 text-[11px] disabled:opacity-30', kind === k.kind ? 'bg-raised text-ink' : 'text-muted hover:text-ink')}
          >
            {k.label}{run.files[k.kind] !== undefined ? <span className="ml-1 font-mono text-[10px] text-faint">{Math.ceil((run.files[k.kind] ?? 0) / 1024)}K</span> : null}
          </button>
        ))}
        <span className="ml-auto flex items-center gap-2 font-mono text-[10px] text-faint">
          {live && <span className="flex items-center gap-1 text-live"><span className="size-1.5 rounded-full bg-live motion-safe:animate-heartbeat" />LIVE</span>}
          {seconds(run.seconds)} · {run.directory}
        </span>
      </div>
      <pre
        ref={pre}
        className="min-h-0 flex-1 overflow-auto whitespace-pre-wrap break-words bg-[#060608] p-3 font-mono text-[11.5px] leading-relaxed text-zinc-300"
        aria-live={live ? 'polite' : undefined}
      >
        {isLoading ? 'reading…' : error ? `could not read: ${(error as Error).message}` : text ? text : <span className="text-faint">(empty: this run wrote nothing to its {kind})</span>}
      </pre>
      {data?.truncated && <div className="border-t border-line px-3 py-1 text-[10px] text-gate">Showing the last 64 KB of {Math.ceil(data.bytes / 1024)} KB.</div>}
    </div>
  );
}
