import type { MouseEvent } from 'react';
import { ArrowDownLeft, ArrowLeft, ArrowUpRight, ExternalLink, X } from 'lucide-react';
import type { SymbolNeighbor, SymbolSummary } from '../../types/chat';

export type RelationshipLookup =
  | { status: 'loading' }
  | { status: 'ready'; neighbors: SymbolNeighbor[]; graphBrowserUrl?: string }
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

const GRAPH_BROWSER_TARGET = 'sunsettracker-neo4j-browser';

/**
 * Open the link in one reused Neo4j Browser tab so its database login survives.
 * Chrome finds a named tab again only while this page stays its opener: with
 * `noopener`, or after clearing `tab.opener`, every click opens a new tab with a
 * new login. The Browser is part of the same local stack, so keeping the opener
 * is acceptable here.
 */
function openInGraphBrowser(event: MouseEvent<HTMLAnchorElement>, url: string) {
  if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  const tab = window.open(url, GRAPH_BROWSER_TARGET);
  if (!tab) return; // Pop-up blocked: let the anchor open a new tab instead.
  event.preventDefault();
  tab.focus();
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

export function RelationshipSidebar({ symbol, stage, lookup, onSelect, onRetry, onBack, onClose }: RelationshipSidebarProps) {
  const repoId = symbol.sourceSpan?.repoId ?? symbol.repoId;
  const graphBrowserUrl = lookup.status === 'ready' ? lookup.graphBrowserUrl : undefined;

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
      {graphBrowserUrl && (
        <a
          href={graphBrowserUrl}
          target="_blank"
          rel="noopener noreferrer"
          onClick={(event) => openInGraphBrowser(event, graphBrowserUrl)}
          className="mt-2 inline-flex items-center gap-1 rounded border border-[#d4d4d4] px-2 py-1 hover:bg-[#f5f5f5]"
        >
          <ExternalLink aria-hidden="true" className="h-3.5 w-3.5" />
          Open {symbol.name} in Neo4j Browser
        </a>
      )}

      <div className="mt-4 border-t border-[#ebebeb] pt-3">
        <h3 className="mb-2 font-semibold">Relationships</h3>
        {lookup.status === 'loading' && <p role="status">Loading relationships…</p>}
        {(lookup.status === 'missing' || lookup.status === 'failed') && <p role="status">{lookup.message}</p>}
        {lookup.status === 'failed' && (
          <button type="button" onClick={onRetry} className="mt-2 rounded border border-[#d4d4d4] px-2 py-1 hover:bg-[#f5f5f5]">
            Retry
          </button>
        )}
        {lookup.status === 'ready' && (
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
    </aside>
  );
}
