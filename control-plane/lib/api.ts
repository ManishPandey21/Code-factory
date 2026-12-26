'use client';

import { notifyManager, useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useCallback, useSyncExternalStore } from 'react';
import type { AuditFilters, FloorWindow, LoginKind, ProviderLogin, RunLog } from './types';
import * as schema from './schemas';
import { ApiShapeError, validate, type Check } from './validate';

// All requests go to this app's own server route, which proxies to the
// factory's loopback API. The browser never talks to the factory directly.
// Every response is checked against its shape (lib/schemas.ts) before a component sees it;
// a mismatch is an ApiShapeError that names the endpoint and the field.
async function get<T>(path: string, check: Check<T>): Promise<T> {
  const response = await fetch(`/api/factory/${path}`, { cache: 'no-store' });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.error ?? `HTTP ${response.status}`);
  }
  return validate(path.split('?')[0], check, await response.json());
}

// The ledger changes only through factory commands; a short poll is cheap and
// matches the existing dashboard's two-second cadence.
export const POLL_MS = 3000;

export function useGateQueue() {
  return useQuery({ queryKey: ['queue'], queryFn: () => get('queue', schema.queueResponse), refetchInterval: POLL_MS });
}

export function useTicket(id: string | null) {
  return useQuery({
    queryKey: ['ticket', id],
    queryFn: () => get(`ticket?id=${encodeURIComponent(id ?? '')}`, schema.ticketDetail),
    enabled: Boolean(id),
    refetchInterval: POLL_MS * 2,
  });
}

export function useGoal(id: string | null) {
  return useQuery({
    queryKey: ['goal', id],
    queryFn: () => get(`goal?id=${encodeURIComponent(id ?? '')}`, schema.goalDetail),
    enabled: Boolean(id),
    refetchInterval: POLL_MS * 2,
  });
}

export function useSnapshot() {
  return useQuery({ queryKey: ['snapshot'], queryFn: () => get('snapshot?limit=1', schema.snapshot), refetchInterval: POLL_MS });
}

export function useGraph() {
  return useQuery({ queryKey: ['graph'], queryFn: () => get('graph', schema.graphResponse), refetchInterval: POLL_MS });
}

export function useFloor(window: FloorWindow) {
  return useQuery({
    queryKey: ['floor', window],
    queryFn: () => get(`floor?window=${window}`, schema.floorResponse),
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
      return get(`audit?${params}`, schema.auditResponse);
    },
    getNextPageParam: (last) => last.next_before,
    refetchInterval: POLL_MS,
    placeholderData: (previous) => previous,
  });
}

export function useWorktrees() {
  return useQuery({ queryKey: ['worktrees'], queryFn: () => get('worktrees', schema.worktreesResponse), refetchInterval: POLL_MS * 3 });
}

export function useAuditEvent(sequence: number) {
  return useQuery({ queryKey: ['audit-event', sequence], queryFn: () => get(`audit?sequence=${sequence}`, schema.auditEvent), staleTime: Infinity });
}

export function useAgents() {
  return useQuery({ queryKey: ['agents'], queryFn: () => get('agents', schema.agentsResponse), refetchInterval: POLL_MS });
}

export function useRuns() {
  return useQuery({ queryKey: ['runs'], queryFn: () => get('runs', schema.runsResponse), refetchInterval: POLL_MS });
}

/** One run file's tail. Polls fast only while the run is live. */
export function useRunLog(directory: string, prefix: string, kind: RunLog['kind'], live: boolean) {
  return useQuery({
    queryKey: ['run-log', directory, prefix, kind],
    queryFn: () => get(`run-log?${new URLSearchParams({ dir: directory, run: prefix, kind })}`, schema.runLog),
    refetchInterval: live ? 1500 : false,
    enabled: Boolean(directory && prefix),
    retry: false,
  });
}

/** Saved model logins (Settings). Polled slowly: they change only when someone saves one. */
export function useCredentials() {
  return useQuery({ queryKey: ['credentials'], queryFn: () => get('credentials', schema.credentialsResponse), refetchInterval: POLL_MS * 10 });
}

export type CredentialChange =
  | { action: 'save'; provider: ProviderLogin['provider']; kind: LoginKind['kind']; value: string }
  | { action: 'clear'; provider: ProviderLogin['provider'] };

/**
 * The console's one write: save or clear a model login. The key goes to this app's server route
 * once and is never read back; the answer is the same status `useCredentials` shows.
 */
export function useSaveCredential() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (change: CredentialChange) => {
      const response = await fetch('/api/factory/credentials', {
        method: 'POST',
        cache: 'no-store',
        headers: { 'Content-Type': 'application/json', 'X-Factory-Write': '1' },
        body: JSON.stringify(change),
      });
      const body = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(body.error ?? `HTTP ${response.status}`);
      return validate('credentials', schema.credentialsResponse, body);
    },
    onSuccess: (data) => client.setQueryData(['credentials'], data),
  });
}

/** The first query whose last response had the wrong shape, or null; the status bar shows it. */
export function useApiShapeError(): ApiShapeError | null {
  const cache = useQueryClient().getQueryCache();
  const subscribe = useCallback((notify: () => void) => cache.subscribe(notifyManager.batchCalls(notify)), [cache]);
  const current = useCallback(() => {
    // Only queries a screen still shows: a page left behind keeps its error in the cache.
    const error = cache.getAll().filter((q) => q.getObserversCount() > 0).map((q) => q.state.error)
      .find((e) => e instanceof ApiShapeError);
    return (error as ApiShapeError | undefined) ?? null;
  }, [cache]);
  return useSyncExternalStore(subscribe, current, () => null);
}

