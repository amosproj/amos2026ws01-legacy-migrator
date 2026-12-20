import React, { useState } from 'react';
import { ExternalLink, GitCommit, FileCode, ChevronDown, ChevronRight, Copy, Check } from 'lucide-react';
import { SourceEvidence } from '../../types/chat';
import type { EvidenceOriginMatch } from '../../types/comparison';

export interface SourceEvidenceCardProps {
  evidence: SourceEvidence;
  originMatch?: EvidenceOriginMatch;
  onExplore: () => void;
}

interface OriginBadgeStyle {
  label: string;
  badgeClasses: string;
  dotClasses: string;
}

function getOriginBadgeStyle(originMatch: EvidenceOriginMatch): OriginBadgeStyle {
  if (originMatch.origin === 'legacy') {
    return {
      label: originMatch.component ? `Legacy System · ${originMatch.component}` : 'Legacy System',
      badgeClasses: 'bg-[#f5f5f5] text-[#525252] border-[#e5e5e5]',
      dotClasses: 'bg-[#737373]',
    };
  }
  if (originMatch.origin === 'target') {
    return {
      label: originMatch.component ? `Target System · ${originMatch.component}` : 'Target System',
      badgeClasses: 'bg-[#eff6ff] text-[#1e40af] border-[#bfdbfe]',
      dotClasses: 'bg-[#2563eb]',
    };
  }
  return {
    label: 'Outside selected snapshots',
    badgeClasses: 'bg-[#fffbeb] text-[#92400e] border-[#fde68a]',
    dotClasses: 'bg-[#d97706]',
  };
}

export const SourceEvidenceCard: React.FC<SourceEvidenceCardProps> = ({
  evidence,
  originMatch,
  onExplore,
}) => {
  const [isExpanded, setIsExpanded] = useState<boolean>(true);
  const [copied, setCopied] = useState<boolean>(false);

  const { position: { repoId, path, commitSha, startLine, endLine }, githubUrl, fragment } = evidence;
  const lines = startLine === endLine ? `${startLine}` : `${startLine}–${endLine}`;
  const originBadge = originMatch ? getOriginBadgeStyle(originMatch) : null;

  const copyPath = () => {
    navigator.clipboard.writeText(`${path}:${startLine}`);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  return (
    <div className="border border-[#ebebeb] bg-[#ffffff] rounded-[6px] overflow-hidden shadow-[0_1px_2px_rgba(0,0,0,0.04)] transition-all hover:border-[#d4d4d4]">
      {/* Header bar */}
      <div className="px-3.5 py-2.5 bg-[#fafafa] flex flex-wrap items-center justify-between gap-2 border-b border-[#ebebeb]">
        <div className="flex items-center gap-2 min-w-0">
          <FileCode className="w-4 h-4 text-[#737373] shrink-0" />
          <button
            onClick={() => setIsExpanded(!isExpanded)}
            aria-expanded={isExpanded}
            className="flex items-center gap-1.5 font-mono text-xs text-[#171717] hover:text-[#000000] font-medium truncate text-left"
            title={path}
          >
            {isExpanded ? <ChevronDown className="w-3.5 h-3.5 text-[#a3a3a3]" /> : <ChevronRight className="w-3.5 h-3.5 text-[#a3a3a3]" />}
            <span className="truncate">{path}</span>
            <span className="text-[#0969da] font-mono font-semibold shrink-0">:{lines}</span>
          </button>
          {evidence.symbol && (
            <span className="text-[11px] font-mono text-[#525252]">
              {evidence.symbol.name} · {evidence.symbol.kind}
            </span>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {originBadge && (
            <span
              data-testid="evidence-origin-badge"
              title={originMatch?.snapshotLabel}
              className={`inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full border text-[11px] font-mono font-medium ${originBadge.badgeClasses}`}
            >
              <span className={`w-1.5 h-1.5 rounded-full ${originBadge.dotClasses}`} />
              <span>{originBadge.label}</span>
            </span>
          )}
          <button
            onClick={copyPath}
            title="Copy path and line"
            className="p-1 text-[#737373] hover:text-[#171717] hover:bg-[#ebebeb] rounded-[4px] transition-colors"
          >
            {copied ? <Check className="w-3.5 h-3.5 text-[#059669]" /> : <Copy className="w-3.5 h-3.5" />}
          </button>
          <a
            href={githubUrl}
            target="_blank"
            rel="noopener noreferrer"
            title="Open on GitHub"
            className="inline-flex items-center gap-1 text-[11px] font-mono font-medium text-[#171717] hover:bg-[#171717] hover:text-[#ffffff] px-2 py-0.5 rounded-[4px] border border-[#d4d4d4] transition-colors"
          >
            <span>GitHub</span>
            <ExternalLink className="w-3 h-3" />
          </a>
          {evidence.symbol ? (
            <button
              type="button"
              onClick={onExplore}
              className="text-[11px] font-mono font-medium text-[#171717] hover:bg-[#171717] hover:text-white px-2 py-0.5 rounded-[4px] border border-[#d4d4d4] transition-colors"
            >
              View Graph Node
            </button>
          ) : (
            <span className="text-[11px] font-mono text-[#737373]">Relationships unavailable</span>
          )}
        </div>
      </div>

      <div className="p-3.5 text-xs space-y-2.5">
        <div className="flex items-center gap-3 text-[11px] font-mono text-[#737373]">
          <span className="inline-flex items-center gap-1">
            <span className="text-[#a3a3a3]">Repo:</span>
            <code className="text-[#171717] bg-[#f5f5f5] border border-[#ebebeb] px-1.5 py-0.5 rounded-[3px]">
              {repoId}
            </code>
          </span>
          <span className="inline-flex items-center gap-1">
            <GitCommit className="w-3 h-3 text-[#a3a3a3]" />
            <span className="text-[#171717]">{commitSha.slice(0, 8)}</span>
          </span>
        </div>

        {/* Terminal code snippet */}
        {isExpanded && (
          <div className="mt-2 pt-1">
            <pre className="p-3 bg-[#0a0a0a] text-[#f5f5f5] rounded-[4px] border border-[#262626] font-mono text-[11px] leading-relaxed overflow-x-auto">
              <code>{fragment}</code>
            </pre>
          </div>
        )}
      </div>
    </div>
  );
};
