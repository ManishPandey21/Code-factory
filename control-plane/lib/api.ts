'use client';

import { useInfiniteQuery, useQuery } from '@tanstack/react-query';
import type { AuditEvent, AuditFilters, AuditResponse, WorktreesResponse, FloorResponse, FloorWindow, GraphResponse, QueueResponse, Snapshot, TicketDetail } from './types';

// All requests go to this app's own server route, which proxies to the
// factory's loopback API. The browser never talks to the factory directly.
async function get<T>(path: string): Promise<T> {
  const response = await fetch(`/api/factory/${path}`, { cache: 'no-store' });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.error ?? `HTTP ${response.status}`);
  }
  return response.json() as Promise<T>;
}

// The ledger changes only through factory commands; a short poll is cheap and
// matches the existing dashboard's two-second cadence.
export const POLL_MS = 3000;

export function useGateQueue() {
  return useQuery({ queryKey: ['queue'], queryFn: () => get<QueueResponse>('queue'), refetchInterval: POLL_MS });
}

export function useTicket(id: string | null) {
  return useQuery({
    queryKey: ['ticket', id],
    queryFn: () => get<TicketDetail>(`ticket?id=${encodeURIComponent(id ?? '')}`),
    enabled: Boolean(id),
    refetchInterval: POLL_MS * 2,
  });
}

export function useSnapshot() {
  return useQuery({ queryKey: ['snapshot'], queryFn: () => get<Snapshot>('snapshot?limit=1'), refetchInterval: POLL_MS });
}

export function useGraph() {
  return useQuery({ queryKey: ['graph'], queryFn: () => get<GraphResponse>('graph'), refetchInterval: POLL_MS });
}

export function useFloor(window: FloorWindow) {
  return useQuery({
    queryKey: ['floor', window],
    queryFn: () => get<FloorResponse>(`floor?window=${window}`),
    refetchInterval: POLL_MS,
    placeholderData: (previous) => previous,
  });
}

/** Newest-first ledger pages. Page 1 polls; older pages are fetched on demand with the `before` cursor. */
export function useAudit(filters: AuditFilters) {
  return useInfiniteQuery({
    queryKey: ['audit', filters],
    initialPageParam: null as number | null,
    queryFn: ({ pageParam }) => {
      const params = new URLSearchParams({ limit: '100' });
      for (const [k, v] of Object.entries(filters)) if (v) params.set(k, v);
      if (pageParam !== null) params.set('before', String(pageParam));
      return get<AuditResponse>(`audit?${params}`);
    },
    getNextPageParam: (last) => last.next_before,
    refetchInterval: POLL_MS,
    placeholderData: (previous) => previous,
  });
}

export function useWorktrees() {
  return useQuery({ queryKey: ['worktrees'], queryFn: () => get<WorktreesResponse>('worktrees'), refetchInterval: POLL_MS * 3 });
}

export function useAuditEvent(sequence: number) {
  return useQuery({ queryKey: ['audit-event', sequence], queryFn: () => get<AuditEvent>(`audit?sequence=${sequence}`), staleTime: Infinity });
}
