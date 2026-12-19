import { useEffect, useMemo, useRef, useState } from 'react';
import type { Core, StylesheetJson } from 'cytoscape';
import type { SymbolNeighbor, SymbolSummary } from '../../types/chat';
import { buildEgoGraph } from './egoGraphElements';

interface EgoGraphProps {
  symbol: SymbolSummary;
  neighbors: SymbolNeighbor[];
  onSelect: (symbol: SymbolSummary) => void;
  className?: string;
}

const MAX_INITIAL_ZOOM = 1.5;

const graphStyle: StylesheetJson = [
  {
    selector: 'node',
    style: {
      label: 'data(label)',
      'font-size': 9,
      color: '#171717',
      'text-valign': 'bottom',
      'text-margin-y': 4,
      'text-wrap': 'ellipsis',
      'text-max-width': '110px',
      width: 18,
      height: 18,
      'background-color': '#ffffff',
      'border-width': 2,
      'border-color': '#737373',
    },
  },
  { selector: 'node.center', style: { width: 28, height: 28, 'background-color': '#171717', 'border-color': '#171717', 'font-weight': 'bold' } },
  { selector: 'node.external', style: { 'border-style': 'dashed' } },
  { selector: 'node.unresolved', style: { 'border-style': 'dotted', color: '#737373' } },
  {
    selector: 'edge',
    style: {
      label: 'data(label)',
      'font-size': 7,
      color: '#737373',
      'text-rotation': 'autorotate',
      'text-background-color': '#ffffff',
      'text-background-opacity': 1,
      'text-background-padding': '1px',
      width: 1,
      'line-color': '#a3a3a3',
      'target-arrow-color': '#a3a3a3',
      'target-arrow-shape': 'triangle',
      'arrow-scale': 0.8,
      'curve-style': 'bezier',
    },
  },
];

/**
 * Draws the selected symbol and its direct neighbours with Cytoscape.js.
 * Cytoscape is loaded on demand, so the chat does not pay for it until a graph is shown.
 * The canvas is not accessible to screen readers; the list view stays the accessible alternative.
 */
export function EgoGraph({ symbol, neighbors, onSelect, className }: EgoGraphProps) {
  const container = useRef<HTMLDivElement>(null);
  const onSelectRef = useRef(onSelect);
  const [status, setStatus] = useState<'loading' | 'ready' | 'failed'>('loading');
  const elements = useMemo(() => buildEgoGraph(symbol, neighbors), [symbol, neighbors]);

  useEffect(() => {
    onSelectRef.current = onSelect;
  }, [onSelect]);

  useEffect(() => {
    let cy: Core | undefined;
    let cancelled = false;
    const symbols = new Map(neighbors.map(({ symbol: neighbor }) => [neighbor.observationId, neighbor]));

    import('cytoscape')
      .then(({ default: cytoscape }) => {
        if (cancelled || !container.current) return;
        cy = cytoscape({
          container: container.current,
          elements,
          style: graphStyle,
          layout: {
            name: 'concentric',
            concentric: (node) => (node.hasClass('center') ? 2 : 1),
            levelWidth: () => 1,
            // Labels are up to 110px wide; this spacing keeps neighbouring labels apart.
            minNodeSpacing: 100,
            padding: 20,
          },
          minZoom: 0.3,
          maxZoom: 3,
        });
        // With few neighbours the fit zooms in so far that labels overlap; start at most slightly enlarged.
        if (cy.zoom() > MAX_INITIAL_ZOOM) {
          cy.zoom(MAX_INITIAL_ZOOM);
          cy.center();
        }
        cy.on('tap', 'node.neighbor', (event) => {
          const neighbor = symbols.get(event.target.id());
          if (neighbor) onSelectRef.current(neighbor);
        });
        cy.on('mouseover', 'node.neighbor', () => { if (container.current) container.current.style.cursor = 'pointer'; });
        cy.on('mouseout', 'node.neighbor', () => { if (container.current) container.current.style.cursor = ''; });
        setStatus('ready');
      })
      .catch(() => { if (!cancelled) setStatus('failed'); });

    return () => {
      cancelled = true;
      cy?.destroy();
    };
  }, [elements, neighbors]);

  return (
    <div className={`relative ${className ?? ''}`}>
      <div
        ref={container}
        role="img"
        aria-label={`Graph of ${symbol.name} and ${neighbors.length} direct neighbours`}
        className="h-full w-full"
      />
      {status === 'loading' && <p role="status" className="absolute inset-0 grid place-items-center text-[#737373]">Loading graph…</p>}
      {status === 'failed' && <p role="status" className="absolute inset-0 grid place-items-center text-[#737373]">Could not load the graph. Use the list instead.</p>}
    </div>
  );
}
