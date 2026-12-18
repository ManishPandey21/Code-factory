import * as React from 'react';
import { cva, type VariantProps } from 'class-variance-authority';
import { cn } from '@/lib/utils';

const badgeVariants = cva(
  'inline-flex items-center gap-1 rounded px-1.5 py-0.5 font-mono text-[10px] font-semibold uppercase tracking-wider ring-1 ring-inset',
  {
    variants: {
      tone: {
        neutral: 'bg-zinc-800/60 text-muted ring-line-strong',
        gate: 'bg-gate/10 text-gate ring-gate/30',
        ok: 'bg-ok/10 text-ok ring-ok/30',
        fail: 'bg-fail/10 text-fail ring-fail/30',
        live: 'bg-live/10 text-live ring-live/30',
      },
    },
    defaultVariants: { tone: 'neutral' },
  },
);

export function Badge({ className, tone, ...props }: React.HTMLAttributes<HTMLSpanElement> & VariantProps<typeof badgeVariants>) {
  return <span className={cn(badgeVariants({ tone }), className)} {...props} />;
}

/** One place maps ledger states to semantic tones, so every view agrees. */
export function stateTone(state: string): VariantProps<typeof badgeVariants>['tone'] {
  switch (state) {
    case 'AWAITING_HUMAN': case 'BLOCKED': return 'gate';
    case 'READY': case 'MERGED': case 'PASS': return 'ok';
    case 'REJECTED': case 'CHANGES_REQUIRED': return 'fail';
    case 'RUNNING': case 'REVIEWING': return 'live';
    default: return 'neutral';
  }
}
