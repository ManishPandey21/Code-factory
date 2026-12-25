import { cn } from '@/lib/utils';

/** Stat tile: label · value · one line of context. Values use proportional figures. */
export function StatTile({
  label, value, context, tone, missing, className,
}: {
  label: string;
  value: React.ReactNode;
  context?: React.ReactNode;
  tone?: 'gate' | 'fail';
  /** For metrics the factory does not record: says so instead of showing a number. */
  missing?: boolean;
  className?: string;
}) {
  return (
    <div className={cn('flex min-w-0 flex-col gap-1 rounded-lg border border-line bg-panel px-4 py-3.5', missing && 'border-dashed', className)}>
      <div className="flex items-center gap-1.5 text-xs text-muted">
        {tone && <span className={cn('size-1.5 rounded-full', tone === 'gate' ? 'bg-gate' : 'bg-fail')} aria-hidden />}
        {label}
      </div>
      <div className={cn('font-semibold tracking-tight', missing ? 'py-1 text-sm text-faint' : 'text-2xl text-ink')}>{value}</div>
      {context && <div className="truncate text-[11px] text-faint">{context}</div>}
    </div>
  );
}
