import type { SymbolNeighbor, SymbolSummary } from '../../types/chat';

export interface EgoGraphNode {
  group: 'nodes';
  data: { id: string; label: string; kind: string; sourceStatus: SymbolSummary['sourceStatus'] };
  classes: string;
}

export interface EgoGraphEdge {
  group: 'edges';
  data: { id: string; source: string; target: string; label: string };
}

export type EgoGraphElement = EgoGraphNode | EgoGraphEdge;

/** `CALLS` → `calls`. The type reads correctly along the drawn edge direction. */
export function relationshipLabel(type: string): string {
  return type.toLowerCase().replaceAll('_', ' ');
}

function node(symbol: SymbolSummary, center: boolean): EgoGraphNode {
  return {
    group: 'nodes',
    data: { id: symbol.observationId, label: symbol.name, kind: symbol.kind, sourceStatus: symbol.sourceStatus },
    classes: [center ? 'center' : 'neighbor', symbol.sourceStatus].join(' '),
  };
}

/**
 * Maps the selected symbol and its direct neighbours to graph elements.
 * Each relationship becomes one directed edge; duplicates of the same type
 * and direction collapse into one edge.
 */
export function buildEgoGraph(center: SymbolSummary, neighbors: SymbolNeighbor[]): EgoGraphElement[] {
  const nodes = new Map<string, EgoGraphNode>([[center.observationId, node(center, true)]]);
  const edges = new Map<string, EgoGraphEdge>();

  for (const { symbol, relationships } of neighbors) {
    if (!nodes.has(symbol.observationId)) nodes.set(symbol.observationId, node(symbol, false));
    for (const { type, direction } of relationships) {
      const [source, target] = direction === 'outgoing'
        ? [center.observationId, symbol.observationId]
        : [symbol.observationId, center.observationId];
      const id = `${source}->${target}:${type}`;
      if (!edges.has(id)) edges.set(id, { group: 'edges', data: { id, source, target, label: relationshipLabel(type) } });
    }
  }

  return [...nodes.values(), ...edges.values()];
}
