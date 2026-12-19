import { useEffect, useState } from 'react';
import { ArrowDownLeft, ArrowLeft, ArrowUpRight, Maximize2, X } from 'lucide-react';
import type { SymbolNeighbor, SymbolSummary } from '../../types/chat';
import { EgoGraph } from './EgoGraph';

export type RelationshipLookup =
  | { status: 'loading' }
  | { status: 'ready'; neighbors: SymbolNeighbor[] }
  | { status: 'missing' | 'failed'; message: string };

interface RelationshipSidebarProps {
  symbol: SymbolSummary;
  stage?: string;
  lookup: RelationshipLookup;
  onSelect: (symbol: SymbolSummary) => void;
  onRetry: () => void;
  onBack?: () => void;
  onClose: () => void;
}

const edgeSections = [
  { direction: 'incoming', title: 'Incoming', Icon: ArrowDownLeft },
  { direction: 'outgoing', title: 'Outgoing', Icon: ArrowUpRight },
];

const sourceStatusLabels = {
  source_backed: 'Source-backed',
  external: 'External symbol',
  unresolved: 'Unresolved symbol',
};

const viewModes = [
  { mode: 'list', label: 'List' },
  { mode: 'graph', label: 'Graph' },
] as const;

type ViewMode = (typeof viewModes)[number]['mode'];

export function RelationshipSidebar({ symbol, stage, lookup, onSelect, onRetry, onBack, onClose }: RelationshipSidebarProps) {
  const repoId = symbol.sourceSpan?.repoId ?? symbol.repoId;
  const [viewMode, setViewMode] = useState<ViewMode>('list');
  const [enlarged, setEnlarged] = useState(false);
  const hasNeighbors = lookup.status === 'ready' && lookup.neighbors.length > 0;

  useEffect(() => {
    if (!enlarged) return;
    const closeOnEscape = (event: KeyboardEvent) => { if (event.key === 'Escape') setEnlarged(false); };
    window.addEventListener('keydown', closeOnEscape);
    return () => window.removeEventListener('keydown', closeOnEscape);
  }, [enlarged]);

  return (
    <aside aria-label="View Graph Node" className="shrink-0 max-h-[50%] overflow-y-auto border-t border-[#ebebeb] bg-white p-4 text-xs sm:max-h-none sm:w-80 sm:border-t-0 sm:border-l lg:w-88">
      <div className="mb-3 flex items-center justify-between gap-2">
        <h2 className="font-semibold">View Graph Node</h2>
        <div className="flex items-center gap-1">
          <button
            type="button"
            onClick={onBack}
            disabled={!onBack}
            className="flex items-center gap-1 rounded px-2 py-1 enabled:hover:bg-[#f5f5f5] disabled:opacity-40"
          >
            <ArrowLeft aria-hidden="true" className="h-3.5 w-3.5" />
            Back
          </button>
          <button type="button" onClick={onClose} aria-label="Close relationships" className="rounded p-1 hover:bg-[#f5f5f5]">
            <X className="h-4 w-4" />
          </button>
        </div>
      </div>
      <h3 className="mb-1 font-medium text-[#737373]">Selected Node</h3>
      <p className="break-all text-sm font-semibold">{symbol.name}</p>
      <p className="mt-1 text-[#737373]">
        {[symbol.kind, stage, sourceStatusLabels[symbol.sourceStatus]].filter(Boolean).join(' · ')}
      </p>
      {repoId && <p className="mt-1 break-all font-mono">{repoId}</p>}

      <div className="mt-4 border-t border-[#ebebeb] pt-3">
        <div className="mb-2 flex items-center justify-between gap-2">
          <h3 className="font-semibold">Relationships</h3>
          {hasNeighbors && (
            <div role="group" aria-label="Relationship view" className="flex rounded border border-[#d4d4d4]">
              {viewModes.map(({ mode, label }) => (
                <button
                  key={mode}
                  type="button"
                  aria-pressed={viewMode === mode}
                  onClick={() => setViewMode(mode)}
                  className="px-2 py-0.5 first:rounded-l last:rounded-r aria-pressed:bg-[#171717] aria-pressed:text-white"
                >
                  {label}
                </button>
              ))}
            </div>
          )}
        </div>
        {lookup.status === 'loading' && <p role="status">Loading relationships…</p>}
        {(lookup.status === 'missing' || lookup.status === 'failed') && <p role="status">{lookup.message}</p>}
        {lookup.status === 'failed' && (
          <button type="button" onClick={onRetry} className="mt-2 rounded border border-[#d4d4d4] px-2 py-1 hover:bg-[#f5f5f5]">
            Retry
          </button>
        )}
        {lookup.status === 'ready' && viewMode === 'graph' && hasNeighbors && (
          <div>
            <EgoGraph symbol={symbol} neighbors={lookup.neighbors} onSelect={onSelect} className="h-72 rounded border border-[#ebebeb]" />
            <button
              type="button"
              onClick={() => setEnlarged(true)}
              className="mt-2 inline-flex items-center gap-1 rounded border border-[#d4d4d4] px-2 py-1 hover:bg-[#f5f5f5]"
            >
              <Maximize2 aria-hidden="true" className="h-3.5 w-3.5" />
              Enlarge graph
            </button>
            <p className="mt-2 text-[#737373]">Click a node to select it. Scroll to zoom, drag to move.</p>
          </div>
        )}
        {lookup.status === 'ready' && (viewMode === 'list' || !hasNeighbors) && (
          lookup.neighbors.length === 0 ? <p role="status">No direct relationships.</p> :
            <div className="space-y-4">
              {edgeSections.map(({ direction, title, Icon }) => {
                const neighbors = lookup.neighbors
                  .map(({ symbol, relationships }) => ({
                    symbol,
                    relationships: relationships.filter((edge) => edge.direction === direction),
                  }))
                  .filter(({ relationships }) => relationships.length > 0);

                return (
                  <section key={direction} aria-label={title}>
                    <h4 className="mb-2 flex items-center gap-1.5 font-semibold">
                      <Icon aria-hidden="true" className="h-4 w-4" />
                      {title}
                    </h4>
                    {neighbors.length === 0 ? <p className="text-[#737373]">No {direction} edges.</p> : (
                      <ul className="space-y-2">
                        {neighbors.map(({ symbol: neighbor, relationships }) => (
                          <li key={neighbor.observationId}>
                            <button
                              type="button"
                              onClick={() => onSelect(neighbor)}
                              className="w-full break-all rounded border border-[#ebebeb] px-2 py-1.5 text-left hover:bg-[#f5f5f5]"
                            >
                              <span className="font-medium">{neighbor.name}</span>
                              <span className="ml-2 text-[#737373]">{neighbor.kind}</span>
                              <span className="block text-[#737373]">
                                {relationships.map(({ label }) => label).join(' · ')}
                              </span>
                            </button>
                          </li>
                        ))}
                      </ul>
                    )}
                  </section>
                );
              })}
            </div>
        )}
      </div>
      {enlarged && viewMode === 'graph' && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4" onClick={() => setEnlarged(false)}>
          <div
            role="dialog"
            aria-modal="true"
            aria-label={`Graph of ${symbol.name}`}
            className="flex h-full max-h-[90vh] w-full max-w-5xl flex-col rounded bg-white p-4"
            onClick={(event) => event.stopPropagation()}
          >
            <div className="mb-2 flex items-center justify-between gap-2">
              <h2 className="text-sm font-semibold">{symbol.name}</h2>
              <div className="flex items-center gap-1">
                <button
                  type="button"
                  onClick={onBack}
                  disabled={!onBack}
                  className="flex items-center gap-1 rounded px-2 py-1 enabled:hover:bg-[#f5f5f5] disabled:opacity-40"
                >
                  <ArrowLeft aria-hidden="true" className="h-3.5 w-3.5" />
                  Back
                </button>
                <button type="button" onClick={() => setEnlarged(false)} aria-label="Close graph" className="rounded p-1 hover:bg-[#f5f5f5]">
                  <X className="h-4 w-4" />
                </button>
              </div>
            </div>
            {lookup.status === 'ready' ? (
              <EgoGraph symbol={symbol} neighbors={lookup.neighbors} onSelect={onSelect} className="min-h-0 flex-1 rounded border border-[#ebebeb]" />
            ) : (
              <p role="status" className="flex-1 grid place-items-center">
                {lookup.status === 'loading' ? 'Loading relationships…' : lookup.message}
              </p>
            )}
          </div>
        </div>
      )}
    </aside>
  );
}
