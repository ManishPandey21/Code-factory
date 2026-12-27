import { NextResponse } from 'next/server';

// Server-side proxy to the factory's loopback ledger API (python factory.py dashboard).
// Only these read-only endpoints are reachable with GET.
const ALLOWED = new Set(['snapshot', 'agents', 'queue', 'ticket', 'goal', 'goals', 'graph', 'floor', 'audit', 'worktrees', 'runs', 'run-log', 'credentials']);
// The one write: saving or clearing a model login (Settings). It never touches the ledger.
const WRITABLE = new Set(['credentials']);
const MAX_BODY = 16_384;
const FACTORY_API = process.env.FACTORY_API_URL ?? 'http://127.0.0.1:8765';

export const dynamic = 'force-dynamic';

// The console serves the ledger, diffs, prompts and logs. Like the factory API it
// answers only loopback names, so a LAN peer or a DNS-rebinding page gets nothing
// even if the server is started on another interface.
const LOOPBACK = /^(?:127\.0\.0\.1|localhost|\[::1\])(?::\d{1,5})?$/i;

function refused() {
  return NextResponse.json({ error: 'The control plane answers loopback, same-origin requests only' }, { status: 403 });
}

const unreachable = () => NextResponse.json(
  { error: `Factory API unreachable at ${FACTORY_API}. Start it with: python factory.py dashboard --repo PATH` },
  { status: 502 },
);

export async function GET(request: Request, context: { params: Promise<{ path: string[] }> }) {
  const host = request.headers.get('host') ?? '';
  const site = request.headers.get('sec-fetch-site');
  if (!LOOPBACK.test(host) || (site !== null && site !== 'same-origin' && site !== 'none')) {
    return refused();
  }
  const { path } = await context.params;
  const endpoint = path.join('/');
  if (!ALLOWED.has(endpoint)) {
    return NextResponse.json({ error: 'Unknown endpoint' }, { status: 404 });
  }
  const query = new URL(request.url).search;
  try {
    const upstream = await fetch(`${FACTORY_API}/api/${endpoint}${query}`, {
      cache: 'no-store',
      signal: AbortSignal.timeout(10_000),
    });
    const body = await upstream.text();
    return new NextResponse(body, {
      status: upstream.status,
      headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
    });
  } catch {
    return unreachable();
  }
}

// A write must come from this console's own page: a loopback host, a browser that says the
// request is same-origin, an Origin naming this host, and the console's own header. A JSON body
// with a custom header from any other site needs a CORS preflight, which this route never grants.
export async function POST(request: Request, context: { params: Promise<{ path: string[] }> }) {
  const host = request.headers.get('host') ?? '';
  const origin = request.headers.get('origin');
  if (!LOOPBACK.test(host) || request.headers.get('sec-fetch-site') !== 'same-origin'
      || origin === null || origin !== `http://${host}` || request.headers.get('x-factory-write') !== '1'
      || (request.headers.get('content-type') ?? '').split(';')[0].trim() !== 'application/json') {
    return refused();
  }
  const { path } = await context.params;
  const endpoint = path.join('/');
  if (!WRITABLE.has(endpoint)) {
    return NextResponse.json({ error: 'Unknown endpoint' }, { status: 404 });
  }
  const body = await request.text();
  if (!body || body.length > MAX_BODY) {
    return NextResponse.json({ error: 'Send a JSON body of at most 16 KB' }, { status: 400 });
  }
  try {
    const upstream = await fetch(`${FACTORY_API}/api/${endpoint}`, {
      method: 'POST',
      cache: 'no-store',
      headers: { 'Content-Type': 'application/json', 'X-Factory-Write': '1' },
      body,
      signal: AbortSignal.timeout(10_000),
    });
    return new NextResponse(await upstream.text(), {
      status: upstream.status,
      headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
    });
  } catch {
    return unreachable();
  }
}
