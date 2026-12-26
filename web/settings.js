'use strict';
// Model logins for the built-in dashboard. The key is sent once and never read back: the API
// reports only which kind is saved and when.
const el = id => document.getElementById(id);
const HINTS = {
  oauth_token: 'Run `claude setup-token` in a terminal, sign in, and paste the token it prints (sk-ant-oat…). Uses your Claude subscription.',
  api_key_claude: 'A Claude Console API key (sk-ant-api…). Billed to that Console organization.',
  api_key_codex: 'An OpenAI API key. codex exec reads it as CODEX_API_KEY. A ChatGPT sign-in stays in ~/.codex/auth.json and needs no key here.',
};
const NAMES = { claude: 'Claude', codex: 'Codex' };
function node(tag, props, ...children) {
  const n = document.createElement(tag);
  Object.assign(n, props || {});
  n.append(...children);
  return n;
}
async function call(method, body) {
  const response = await fetch('/api/credentials', {
    method, cache: 'no-store',
    headers: body ? { 'Content-Type': 'application/json', 'X-Factory-Write': '1' } : {},
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
  return data;
}
function when(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? '' : ` on ${d.toLocaleString()}`;
}
function card(p) {
  const saved = p.saved;
  const badge = node('span', { className: saved ? 'badge on' : 'badge',
    textContent: saved ? `Saved: ${p.kinds.find(k => k.kind === saved.kind)?.label ?? saved.kind}${when(saved.saved_at)}` : 'Nothing saved' });
  const message = node('p', { role: 'status' });
  const value = node('input', { type: 'password', autocomplete: 'off', spellcheck: false, required: true,
    placeholder: saved ? 'Paste a new key to replace the saved one' : 'Paste the key or token' });
  value.setAttribute('aria-label', `${NAMES[p.provider]} key or token`);
  const hint = node('p', { className: 'hint' });
  const choices = node('fieldset');
  const pick = () => choices.querySelector('input:checked')?.value;
  const showHint = () => { const k = pick(); hint.textContent = HINTS[k === 'api_key' ? `api_key_${p.provider}` : k] || ''; };
  p.kinds.forEach((k, i) => {
    const radio = node('input', { type: 'radio', name: `kind-${p.provider}`, value: k.kind,
      checked: saved ? saved.kind === k.kind : i === 0 });
    radio.addEventListener('change', showHint);
    choices.append(node('label', {}, radio, `${k.label} → ${k.variable}`));
  });
  choices.prepend(node('legend', { className: 'hint', textContent: 'Type' }));
  showHint();
  const saveButton = node('button', { type: 'submit', textContent: saved ? 'Replace' : 'Save' });
  const clearButton = node('button', { type: 'button', className: 'secondary', textContent: 'Remove saved login', disabled: !saved });
  const form = node('form', {}, choices, value, hint, node('div', { className: 'row' }, saveButton, clearButton), message);
  const run = async (body, done) => {
    saveButton.disabled = clearButton.disabled = true;
    message.className = ''; message.textContent = 'Saving…';
    try { render(await call('POST', body)); flash(p.provider, done); }
    catch (e) { message.className = 'error'; message.textContent = e.message; saveButton.disabled = false; clearButton.disabled = !saved; }
  };
  form.addEventListener('submit', event => {
    event.preventDefault();
    const v = value.value; value.value = '';
    run({ action: 'save', provider: p.provider, kind: pick(), value: v }, 'Saved. New agent runs will use it.');
  });
  clearButton.addEventListener('click', () => run({ action: 'clear', provider: p.provider }, 'Removed.'));
  const env = p.environment.length
    ? node('p', { className: 'hint', textContent: `Set where this dashboard runs: ${p.environment.join(', ')}. Runs started from that environment use it instead of a saved login.` })
    : '';
  return node('section', { className: 'provider', id: `provider-${p.provider}` },
    node('h2', {}, NAMES[p.provider] || p.provider, badge), env, form);
}
function flash(provider, text) { const m = document.querySelector(`#provider-${provider} [role=status]`); if (m) { m.className = 'ok'; m.textContent = text; } }
function render(data) {
  el('providers').replaceChildren(...data.providers.map(card));
  el('file').textContent = `Saved in ${data.file}` + (data.problem ? ` · ${data.problem}` : '');
  el('connection').textContent = 'Connected'; el('connection').className = 'connected';
}
call('GET').then(render).catch(e => { el('connection').textContent = `Cannot reach the factory: ${e.message}`; el('connection').className = 'disconnected'; });
