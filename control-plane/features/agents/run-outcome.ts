import type { AgentRun } from '@/lib/types';

/** Outcome classes for run bars. Uses the validated chart tokens; text never wears these. */
export const OUTCOME = {
  passed: { label: 'Passed / candidate written / low risk', fill: 'var(--color-chart-pass)' },
  human: { label: 'Risk needs a person', fill: 'var(--color-chart-human)' },
  rejected: { label: 'Changes required / inconclusive', fill: 'var(--color-chart-fail)' },
  running: { label: 'Running', fill: 'var(--color-chart-progress)' },
  no_result: { label: 'No result recorded', fill: 'var(--color-chart-context)' },
} as const;

export type Outcome = keyof typeof OUTCOME;

export function outcomeOf(run: AgentRun): Outcome {
  if (run.status === 'running') return 'running';
  if (run.status === 'no_result') return 'no_result';
  if (run.role === 'review') return run.verdict === 'PASS' ? 'passed' : 'rejected';
  if (run.role === 'risk') return run.verdict === 'low' ? 'passed' : 'human';
  return 'passed';
}

export function seconds(s: number | null | undefined): string {
  if (s === null || s === undefined) return '—';
  if (s < 1) return `${Math.round(s * 1000)} ms`;
  if (s < 60) return `${s.toFixed(1)} s`;
  if (s < 3600) return `${Math.floor(s / 60)} min ${Math.round(s % 60)} s`;
  return `${(s / 3600).toFixed(1)} h`;
}
