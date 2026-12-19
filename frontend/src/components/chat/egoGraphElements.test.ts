import { describe, expect, it } from 'vitest';
import type { SymbolSummary } from '../../types/chat';
import { buildEgoGraph, relationshipLabel } from './egoGraphElements';

const symbol = (observationId: string, name: string, sourceStatus: SymbolSummary['sourceStatus'] = 'source_backed'): SymbolSummary => ({
  snapshotId: 'snapshot-1',
  observationId,
  name,
  kind: 'class',
  sourceStatus,
});

const resource = symbol('resource', 'ProductResource');
const service = symbol('service', 'ProductService');
const file = symbol('file', 'ProductResource.java');
const jaxrs = symbol('jaxrs', 'javax.ws.rs.Path', 'external');

describe('buildEgoGraph', () => {
  it('puts the selected symbol in the centre and draws edges in their real direction', () => {
    const elements = buildEgoGraph(resource, [
      { symbol: service, relationships: [{ type: 'CALLS', direction: 'outgoing', label: 'Calls' }] },
      { symbol: file, relationships: [{ type: 'DECLARES', direction: 'incoming', label: 'Declared by' }] },
    ]);

    expect(elements.filter((element) => element.group === 'nodes')).toEqual([
      { group: 'nodes', data: { id: 'resource', label: 'ProductResource', kind: 'class', sourceStatus: 'source_backed' }, classes: 'center source_backed' },
      { group: 'nodes', data: { id: 'service', label: 'ProductService', kind: 'class', sourceStatus: 'source_backed' }, classes: 'neighbor source_backed' },
      { group: 'nodes', data: { id: 'file', label: 'ProductResource.java', kind: 'class', sourceStatus: 'source_backed' }, classes: 'neighbor source_backed' },
    ]);
    expect(elements.filter((element) => element.group === 'edges').map(({ data }) => data)).toEqual([
      { id: 'resource->service:CALLS', source: 'resource', target: 'service', label: 'calls' },
      { id: 'file->resource:DECLARES', source: 'file', target: 'resource', label: 'declares' },
    ]);
  });

  it('keeps one node per neighbour, one edge per type and direction, and marks external symbols', () => {
    const elements = buildEgoGraph(resource, [
      {
        symbol: jaxrs,
        relationships: [
          { type: 'REFERENCES', direction: 'outgoing', label: 'References' },
          { type: 'REFERENCES', direction: 'outgoing', label: 'References' },
          { type: 'REFERENCES', direction: 'incoming', label: 'Referenced by' },
        ],
      },
      { symbol: jaxrs, relationships: [{ type: 'IMPORTS', direction: 'outgoing', label: 'Imports' }] },
    ]);

    const nodes = elements.filter((element) => element.group === 'nodes');
    const edges = elements.filter((element) => element.group === 'edges');
    expect(nodes.map(({ data, classes }) => [data.id, classes])).toEqual([
      ['resource', 'center source_backed'],
      ['jaxrs', 'neighbor external'],
    ]);
    expect(edges.map(({ data }) => data.id)).toEqual([
      'resource->jaxrs:REFERENCES',
      'jaxrs->resource:REFERENCES',
      'resource->jaxrs:IMPORTS',
    ]);
  });

  it('returns only the centre when the symbol has no neighbours', () => {
    expect(buildEgoGraph(resource, []).map(({ data }) => data.id)).toEqual(['resource']);
  });
});

describe('relationshipLabel', () => {
  it('turns relationship types into readable edge labels', () => {
    expect(relationshipLabel('DECLARES_MEMBER')).toBe('declares member');
  });
});
