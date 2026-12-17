import { NextResponse } from 'next/server';

// Server-side proxy to the factory's loopback ledger API (python factory.py dashboard).
// Only these read-only endpoints are reachable, and only with GET.
const ALLOWED = new Set(['snapshot', 'agents', 'queue', 'ticket', 'graph', 'floor', 'audit', 'worktrees', 'runs', 'run-log']);
const FACTORY_API = process.env.FACTORY_API_URL ?? 'http://127.0.0.1:8765';

export const dynamic = 'force-dynamic';

export async function GET(request: Request, context: { params: Promise<{ path: string[] }> }) {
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
    return NextResponse.json(
      { error: `Factory API unreachable at ${FACTORY_API}. Start it with: python factory.py dashboard --repo PATH` },
      { status: 502 },
    );
  }
}
