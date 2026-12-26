'use client';

import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { Bot, Factory, GitBranch, ScrollText, Settings, ShieldCheck } from 'lucide-react';
import { useGateQueue } from '@/lib/api';
import { cn } from '@/lib/utils';

export const VIEWS = [
  { href: '/floor', label: 'Factory Floor', icon: Factory },
  { href: '/line', label: 'Assembly Line', icon: GitBranch },
  { href: '/gate', label: 'Human Gate', icon: ShieldCheck },
  { href: '/agents', label: 'Agents & Sandboxes', icon: Bot },
  { href: '/ledger', label: 'Ledger & Audit', icon: ScrollText },
  { href: '/settings', label: 'Settings', icon: Settings },
] as const;

export function Sidebar() {
  const pathname = usePathname();
  const { data } = useGateQueue();
  const waiting = data?.items.length ?? 0;
  return (
    <nav aria-label="Views" className="flex w-56 shrink-0 flex-col border-r border-line bg-panel">
      <div className="flex h-12 items-center gap-2 border-b border-line px-4">
        <div className="grid size-6 place-items-center rounded bg-ink font-mono text-[11px] font-bold text-canvas">CF</div>
        <div className="leading-tight">
          <div className="text-xs font-semibold">Code Factory</div>
          <div className="font-mono text-[10px] uppercase tracking-widest text-faint">Control plane</div>
        </div>
      </div>
      <ul className="flex-1 space-y-0.5 p-2">
        {VIEWS.map(({ href, label, icon: Icon }) => {
          const active = pathname.startsWith(href);
          return (
            <li key={href}>
              <Link
                href={href}
                aria-current={active ? 'page' : undefined}
                className={cn(
                  'flex h-8 items-center gap-2.5 rounded-md px-2.5 text-[13px] text-muted hover:bg-raised hover:text-ink',
                  active && 'bg-raised text-ink',
                )}
              >
                <Icon className="size-4" />
                <span className="flex-1">{label}</span>
                {href === '/gate' && waiting > 0 && (
                  <span className="rounded bg-gate px-1.5 font-mono text-[10px] font-bold text-canvas">{waiting}</span>
                )}
              </Link>
            </li>
          );
        })}
      </ul>
      <p className="border-t border-line p-4 text-[11px] leading-relaxed text-faint">
        Every decision is a <span className="font-mono text-muted">factory.py</span> command you run and the ledger records.
        Settings only saves model logins.
      </p>
    </nav>
  );
}
