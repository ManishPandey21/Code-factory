import { clsx, type ClassValue } from 'clsx';
import { twMerge } from 'tailwind-merge';

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

/** POSIX shell quoting: safe to paste into bash/zsh. */
export function shellQuote(arg: string): string {
  if (/^[A-Za-z0-9_\-./:=@%+,]+$/.test(arg)) return arg;
  return `'${arg.replace(/'/g, `'\\''`)}'`;
}

/** Fill {reviewer}/{note}/{reason} placeholders the factory API leaves in command templates. */
export function renderCommand(argv: string[], values: Record<string, string>): string {
  return argv.map((a) => shellQuote(a.replace(/^\{(\w+)\}$/, (_, k: string) => values[k] ?? `<${k}>`))).join(' ');
}

export function relativeTime(epochSeconds: number | null | undefined): string {
  if (!epochSeconds) return '—';
  const seconds = Math.max(0, Math.round(Date.now() / 1000 - epochSeconds));
  if (seconds < 60) return `${seconds}s ago`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ago`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)}h ago`;
  return `${Math.floor(seconds / 86400)}d ago`;
}

export const shortSha = (sha: string | null | undefined) => (sha ? sha.slice(0, 10) : 'no candidate');
