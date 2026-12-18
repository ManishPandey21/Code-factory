import type { GraphEdge, GraphNode, ProposalNode } from '@/lib/types';

export const NODE_W = 240;
export const NODE_H = 112;
export const GAP_X = 80;
export const GAP_Y = 24;
const PAD = 28;

/** A card on the line: a ticket, or a planner proposal still waiting on the owner. */
export type LineItem = GraphNode | ProposalNode;
export const isProposal = (n: LineItem): n is ProposalNode => 'kind' in n && n.kind === 'proposal';

export interface Placed { node: LineItem; x: number; y: number }

/**
 * Longest-path layers within one group (a goal's tickets and proposals), so a
 * group starts at its own first column. Dependencies outside the group are
 * drawn in their own group and do not push this one right.
 */
export function relayer<T extends LineItem>(items: T[]): T[] {
  const byId = new Map(items.map((n) => [n.id, n]));
  const depth = new Map<string, number>();
  const visiting = new Set<string>();
  const visit = (id: string): number => {
    if (depth.has(id)) return depth.get(id)!;
    if (visiting.has(id)) return 0;
    visiting.add(id);
    const deps = byId.get(id)!.depends_on.filter((d) => byId.has(d));
    const d = deps.length ? 1 + Math.max(...deps.map(visit)) : 0;
    visiting.delete(id);
    depth.set(id, d);
    return d;
  };
  return items.map((n) => ({ ...n, layer: visit(n.id) }));
}

/**
 * Layered left-to-right layout. The API gives each node its longest-path layer;
 * within a layer, nodes are ordered by the mean row of their parents (one
 * barycentre pass), which removes most edge crossings in ticket-sized graphs.
 */
export function layout(nodes: LineItem[], edges: GraphEdge[]) {
  const layers = new Map<number, LineItem[]>();
  for (const n of nodes) layers.set(n.layer, [...(layers.get(n.layer) ?? []), n]);
  const parents = new Map<string, string[]>();
  for (const e of edges) if (e.known) parents.set(e.to, [...(parents.get(e.to) ?? []), e.from]);

  const row = new Map<string, number>();
  const placed = new Map<string, Placed>();
  const columns = [...layers.keys()].sort((a, b) => a - b);
  let height = 0;
  for (const layer of columns) {
    const members = layers.get(layer)!;
    const score = (n: LineItem) => {
      const rows = (parents.get(n.id) ?? []).map((p) => row.get(p)).filter((r): r is number => r !== undefined);
      return rows.length ? rows.reduce((a, b) => a + b, 0) / rows.length : Number.MAX_SAFE_INTEGER;
    };
    members.sort((a, b) => score(a) - score(b) || a.id.localeCompare(b.id, undefined, { numeric: true }));
    members.forEach((n, i) => {
      row.set(n.id, i);
      placed.set(n.id, { node: n, x: PAD + layer * (NODE_W + GAP_X), y: PAD + i * (NODE_H + GAP_Y) });
    });
    height = Math.max(height, members.length);
  }
  return {
    placed,
    width: PAD * 2 + columns.length * NODE_W + Math.max(0, columns.length - 1) * GAP_X,
    height: PAD * 2 + height * NODE_H + Math.max(0, height - 1) * GAP_Y,
  };
}
