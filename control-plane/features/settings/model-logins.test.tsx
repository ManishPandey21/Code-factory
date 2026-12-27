import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ModelLogins } from './model-logins';

const TOKEN = 'sk-ant-oat01-' + 'a'.repeat(40);

const status = (saved: boolean) => ({
  file: '/home/me/.config/code-factory/credentials.json',
  problem: null,
  providers: [
    {
      provider: 'claude',
      kinds: [
        { kind: 'oauth_token', variable: 'CLAUDE_CODE_OAUTH_TOKEN', label: 'Setup token (claude setup-token)' },
        { kind: 'api_key', variable: 'ANTHROPIC_API_KEY', label: 'Claude Console API key' },
      ],
      saved: saved ? { kind: 'oauth_token', variable: 'CLAUDE_CODE_OAUTH_TOKEN', saved_at: '2026-12-26T21:00:00+00:00' } : null,
      environment: [],
    },
    { provider: 'codex', kinds: [{ kind: 'api_key', variable: 'CODEX_API_KEY', label: 'OpenAI API key' }], saved: null, environment: ['OPENAI_API_KEY'] },
  ],
});

function show() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><ModelLogins /></QueryClientProvider>);
}

describe('ModelLogins', () => {
  afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

  it('saves a setup token with the write header, then clears the field and shows only that one is saved', async () => {
    const fetch = vi.fn(async (_url: string, init?: RequestInit) =>
      new Response(JSON.stringify(status(init?.method === 'POST')), { status: 200 }));
    vi.stubGlobal('fetch', fetch);
    show();
    expect(await screen.findByText('OPENAI_API_KEY is set where the factory API runs.', { exact: false })).toBeTruthy();
    const input = screen.getByLabelText('Claude key or token') as HTMLInputElement;
    expect(input.type).toBe('password');
    fireEvent.change(input, { target: { value: TOKEN } });
    fireEvent.click(screen.getAllByRole('button', { name: 'Save' })[0]);
    await screen.findByText('Saved. New agent runs will use it.');
    const post = fetch.mock.calls.find(([, init]) => init?.method === 'POST');
    expect(post?.[0]).toBe('/api/factory/credentials');
    expect((post?.[1]?.headers as Record<string, string>)['X-Factory-Write']).toBe('1');
    expect(JSON.parse(String(post?.[1]?.body))).toEqual({ action: 'save', provider: 'claude', kind: 'oauth_token', value: TOKEN });
    expect(input.value).toBe('');
    await waitFor(() => expect(screen.getByText(/Saved: Setup token/)).toBeTruthy());
    expect(document.body.textContent).not.toContain(TOKEN);
  });

  it('shows the factory\'s refusal', async () => {
    vi.stubGlobal('fetch', vi.fn(async (_url: string, init?: RequestInit) => init?.method === 'POST'
      ? new Response(JSON.stringify({ error: 'that looks like a Setup token, not a Claude Console API key' }), { status: 400 })
      : new Response(JSON.stringify(status(false)), { status: 200 })));
    show();
    fireEvent.click(await screen.findByLabelText(/Claude Console API key/));
    fireEvent.change(screen.getByLabelText('Claude key or token'), { target: { value: TOKEN } });
    fireEvent.click(screen.getAllByRole('button', { name: 'Save' })[0]);
    expect(await screen.findByText(/looks like a Setup token/)).toBeTruthy();
  });
});
