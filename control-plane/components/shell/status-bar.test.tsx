import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { StatusBar } from './status-bar';

function serve(bodies: Record<string, unknown>) {
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    const endpoint = url.replace('/api/factory/', '').split('?')[0];
    return new Response(JSON.stringify(bodies[endpoint] ?? {}), { status: 200 });
  }));
}

function show() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><StatusBar title="Gate" /></QueryClientProvider>);
}

const AGENTS = {
  agents: [], subagent_budget: 0, configuration_loaded: true, not_instrumented: [],
  controller: [{ key: 'controller', kind: 'controller', status: 'idle', detail: '' },
               { key: 'autopilot', kind: 'autopilot', status: 'idle', detail: '', last_event: null }],
};

describe('StatusBar', () => {
  afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

  it('names the endpoint when a response has the wrong shape', async () => {
    serve({ snapshot: { coordinator_locked: false, recorded_at: 1, tickets: 'none' }, agents: AGENTS });
    show();
    const label = await screen.findByText('Unexpected API response · snapshot · showing last good data');
    expect(label.closest('[title]')?.getAttribute('title')).toBe(
      'Unexpected response from the factory API (snapshot): snapshot.tickets should be an array, got string "none"');
    expect(screen.queryByText(/Factory API unreachable/)).toBeNull();
  });

  it('shows the controller when every response fits', async () => {
    serve({ snapshot: { coordinator_locked: false, recorded_at: 1, tickets: [] }, agents: AGENTS });
    show();
    expect(await screen.findByText('Controller idle')).toBeTruthy();
    expect(screen.queryByText(/Unexpected API response/)).toBeNull();
  });
});
