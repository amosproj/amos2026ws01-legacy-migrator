import { X } from 'lucide-react';
import { pinnedGithubUrl } from '../../services/api';
import type { SymbolNeighbor, SymbolSummary } from '../../types/chat';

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
  onClose: () => void;
}

export function RelationshipSidebar({ symbol, stage, lookup, onSelect, onRetry, onClose }: RelationshipSidebarProps) {
  const { sourceSpan } = symbol;
  const repoId = sourceSpan?.repoId ?? symbol.repoId;
  const githubUrl = pinnedGithubUrl(symbol.githubUrl, sourceSpan);
  const sourceLocation = sourceSpan && (
    sourceSpan.startLine === sourceSpan.endLine
      ? `${sourceSpan.path}:${sourceSpan.startLine}`
      : `${sourceSpan.path}:${sourceSpan.startLine}–${sourceSpan.endLine}`
  );

  return (
    <aside aria-label="Relationships" className="shrink-0 max-h-[45%] overflow-y-auto border-t border-[#ebebeb] bg-white p-4 text-xs sm:max-h-none sm:w-72 sm:border-t-0 sm:border-l">
      <div className="mb-3 flex items-center justify-between gap-2">
        <h2 className="font-semibold">Relationships</h2>
        <button type="button" onClick={onClose} aria-label="Close relationships" className="rounded p-1 hover:bg-[#f5f5f5]">
          <X className="h-4 w-4" />
        </button>
      </div>
      <h3 className="break-all text-sm font-semibold">{symbol.name}</h3>
      <p className="mt-1 text-[#737373]">{stage ? `${symbol.kind} · ${stage}` : symbol.kind}</p>
      {repoId && <p className="mt-1 break-all font-mono">{repoId}</p>}
      {sourceLocation && (
        <p className="mt-1 break-all font-mono">
          {githubUrl ? (
            <a href={githubUrl} target="_blank" rel="noopener noreferrer" className="text-[#0969da] hover:underline">
              {sourceLocation}
            </a>
          ) : sourceLocation}
        </p>
      )}

      <div className="mt-4 border-t border-[#ebebeb] pt-3">
        {lookup.status === 'loading' && <p role="status">Loading relationships…</p>}
        {(lookup.status === 'missing' || lookup.status === 'failed') && <p role="status">{lookup.message}</p>}
        {lookup.status === 'failed' && (
          <button type="button" onClick={onRetry} className="mt-2 rounded border border-[#d4d4d4] px-2 py-1 hover:bg-[#f5f5f5]">
            Retry
          </button>
        )}
        {lookup.status === 'ready' && (
          lookup.neighbors.length === 0 ? <p role="status">No direct relationships.</p> : (
            <ul className="space-y-2">
              {lookup.neighbors.map(({ symbol: neighbor, relationships }) => (
                <li key={neighbor.observationId}>
                  <button
                    type="button"
                    onClick={() => onSelect(neighbor)}
                    className="w-full break-all rounded border border-[#ebebeb] px-2 py-1.5 text-left hover:bg-[#f5f5f5]"
                  >
                    <span className="block font-medium">{neighbor.name}</span>
                    <span className="block text-[#737373]">{relationships.map(({ label }) => label).join(' · ')}</span>
                  </button>
                </li>
              ))}
            </ul>
          )
        )}
      </div>
    </aside>
  );
}
