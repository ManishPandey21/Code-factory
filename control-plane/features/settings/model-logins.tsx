'use client';

import { useState } from 'react';
import { KeyRound } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/field';
import { useCredentials, useSaveCredential } from '@/lib/api';
import type { LoginKind, ProviderLogin } from '@/lib/types';
import { cn } from '@/lib/utils';

const NAMES: Record<ProviderLogin['provider'], string> = { claude: 'Claude', codex: 'Codex' };

function hint(provider: ProviderLogin['provider'], kind: LoginKind['kind']) {
  if (kind === 'oauth_token') {
    return 'Run `claude setup-token` in a terminal, approve it in the browser, and paste the token it prints (sk-ant-oat…). Uses your Claude subscription.';
  }
  return provider === 'claude'
    ? 'A Claude Console API key (sk-ant-api…). Usage is billed to that Console organization.'
    : 'An OpenAI API key; codex exec reads it as CODEX_API_KEY. A ChatGPT sign-in lives in ~/.codex/auth.json and needs nothing here.';
}

function savedAt(iso: string | null) {
  if (!iso) return '';
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? '' : ` · ${date.toLocaleString()}`;
}

function ProviderCard({ login }: { login: ProviderLogin }) {
  const save = useSaveCredential();
  const [kind, setKind] = useState<LoginKind['kind']>(login.saved?.kind ?? login.kinds[0]?.kind ?? 'api_key');
  const [value, setValue] = useState('');
  const [done, setDone] = useState<string | null>(null);
  const name = NAMES[login.provider] ?? login.provider;
  const savedLabel = login.kinds.find((k) => k.kind === login.saved?.kind)?.label;

  const submit = (event: React.FormEvent) => {
    event.preventDefault();
    const secret = value;
    setValue('');           // never keep the key in the page longer than the request
    setDone(null);
    save.mutate({ action: 'save', provider: login.provider, kind, value: secret },
      { onSuccess: () => setDone('Saved. New agent runs will use it.') });
  };

  return (
    <section aria-labelledby={`login-${login.provider}`} className="rounded-lg border border-line bg-panel p-5">
      <div className="flex items-center gap-3">
        <KeyRound className="size-4 text-muted" aria-hidden />
        <h2 id={`login-${login.provider}`} className="text-sm font-semibold">{name}</h2>
        <span className={cn('rounded-full border px-2 py-0.5 text-[11px]',
          login.saved ? 'border-ok/50 text-ok' : 'border-line-strong text-faint')}>
          {login.saved ? `Saved: ${savedLabel ?? login.saved.kind}${savedAt(login.saved.saved_at)}` : 'Nothing saved'}
        </span>
      </div>
      {login.environment.length > 0 && (
        <p className="mt-3 text-xs leading-relaxed text-gate">
          {login.environment.join(', ')} {login.environment.length > 1 ? 'are' : 'is'} set where the factory API runs.
          Runs started from that environment use it instead of a saved login.
        </p>
      )}
      <form onSubmit={submit} className="mt-4 grid max-w-xl gap-3">
        {login.kinds.length > 1 && (
          <fieldset className="flex flex-wrap gap-4 text-xs text-muted">
            <legend className="sr-only">Type of login</legend>
            {login.kinds.map((k) => (
              <label key={k.kind} className="flex items-center gap-2">
                <input type="radio" name={`kind-${login.provider}`} value={k.kind} checked={kind === k.kind}
                  onChange={() => setKind(k.kind)} />
                {k.label} <span className="font-mono text-faint">→ {k.variable}</span>
              </label>
            ))}
          </fieldset>
        )}
        {login.kinds.length === 1 && (
          <p className="text-xs text-muted">{login.kinds[0].label} <span className="font-mono text-faint">→ {login.kinds[0].variable}</span></p>
        )}
        <Input type="password" autoComplete="off" spellCheck={false} required value={value}
          onChange={(e) => setValue(e.target.value)} aria-label={`${name} key or token`}
          placeholder={login.saved ? 'Paste a new key to replace the saved one' : 'Paste the key or token'}
          className="font-mono" />
        <p className="text-xs leading-relaxed text-faint">{hint(login.provider, kind)}</p>
        <div className="flex gap-2">
          <Button type="submit" size="sm" disabled={save.isPending || !value.trim()}>
            {login.saved ? 'Replace' : 'Save'}
          </Button>
          <Button type="button" size="sm" variant="outline" disabled={save.isPending || !login.saved}
            onClick={() => { setDone(null); save.mutate({ action: 'clear', provider: login.provider }, { onSuccess: () => setDone('Removed.') }); }}>
            Remove saved login
          </Button>
        </div>
        <p role="status" className={cn('text-xs', save.isError ? 'text-fail' : 'text-ok')}>
          {save.isPending ? 'Saving…' : save.isError ? save.error.message : done}
        </p>
      </form>
    </section>
  );
}

export function ModelLogins() {
  const { data, error, isLoading } = useCredentials();
  return (
    <div className="min-h-0 flex-1 overflow-y-auto p-6">
      <div className="mx-auto max-w-3xl space-y-5">
        <div>
          <h2 className="text-base font-semibold">Model logins</h2>
          <p className="mt-1 text-sm leading-relaxed text-muted">
            The key or token the planner, builders and reviewers use when the factory starts without one in its
            environment. An exported variable always wins. Keys are saved in a file only your user can read, outside
            every repository, and are never shown again, logged or written to the ledger.
          </p>
        </div>
        {isLoading && <p className="text-sm text-faint">Loading…</p>}
        {error && <p className="text-sm text-fail">{error.message}</p>}
        {data?.providers.map((login) => <ProviderCard key={login.provider} login={login} />)}
        {data && (
          <p className="text-xs text-faint">
            Saved in <span className="font-mono">{data.file}</span>
            {data.problem && <span className="text-fail"> · {data.problem}</span>}
          </p>
        )}
      </div>
    </div>
  );
}
