import { StatusBar } from './status-bar';

/** Honest placeholder: names the data source and what the factory does not record yet. */
export function PlannedView({ title, summary, source, gaps }: { title: string; summary: string; source: string; gaps?: string[] }) {
  return (
    <>
      <StatusBar title={title} />
      <div className="grid flex-1 place-items-center p-10">
        <div className="max-w-lg rounded-lg border border-line bg-panel p-6">
          <div className="mb-2 font-mono text-[10px] uppercase tracking-widest text-faint">Planned view</div>
          <h2 className="text-base font-semibold">{title}</h2>
          <p className="mt-2 text-sm leading-relaxed text-muted">{summary}</p>
          <p className="mt-3 font-mono text-xs text-faint">Data: {source}</p>
          {gaps && gaps.length > 0 && (
            <p className="mt-3 text-xs leading-relaxed text-gate">Not instrumented yet: {gaps.join(', ')}. This view will show them as missing, never as estimates.</p>
          )}
          <p className="mt-4 text-xs text-faint">See docs/CONTROL_PLANE.md for the design.</p>
        </div>
      </div>
    </>
  );
}
