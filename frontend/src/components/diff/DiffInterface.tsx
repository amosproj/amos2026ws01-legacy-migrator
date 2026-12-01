import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  ChevronDown,
  FileCode2,
  GitCommitHorizontal,
  GitCompare,
  Info,
  Loader2,
  Play,
} from 'lucide-react';
import { useComparison } from '../../context/comparisonContext';
import { pairComparisonMembers } from '../../services/comparisons';
import { explainDiff } from '../../services/diffApi';
import type { ComponentComparisonPair, SnapshotMember } from '../../types/comparison';
import type { DiffExplanation, DiffFile } from '../../types/diff';
import { SnapshotSummary } from '../common/SnapshotSummary';

interface BadgeStyle {
  label: string;
  badgeClasses: string;
  dotClasses: string;
}

const FILE_ORIGIN_BADGES: Record<DiffFile['status'], BadgeStyle> = {
  added: {
    label: 'Target System Only',
    badgeClasses: 'bg-[#eff6ff] text-[#1e40af] border-[#bfdbfe]',
    dotClasses: 'bg-[#2563eb]',
  },
  deleted: {
    label: 'Legacy System Only',
    badgeClasses: 'bg-[#f5f5f5] text-[#525252] border-[#e5e5e5]',
    dotClasses: 'bg-[#737373]',
  },
  modified: {
    label: 'Legacy → Target',
    badgeClasses: 'bg-[#fafafa] text-[#171717] border-[#d4d4d4]',
    dotClasses: 'bg-[#171717]',
  },
};

function getPairStatusMeta(pair: ComponentComparisonPair): BadgeStyle {
  if (pair.presence === 'both') {
    if (pair.sameRepository) {
      return {
        label: 'Legacy & Target · Same Repo',
        badgeClasses: 'bg-[#eff6ff] text-[#1e40af] border-[#bfdbfe]',
        dotClasses: 'bg-[#2563eb]',
      };
    }
    return {
      label: 'Legacy & Target · Different Repos',
      badgeClasses: 'bg-[#fffbeb] text-[#92400e] border-[#fde68a]',
      dotClasses: 'bg-[#d97706]',
    };
  }
  if (pair.presence === 'target_only') {
    return {
      label: 'Target System Only',
      badgeClasses: 'bg-[#eff6ff] text-[#1e40af] border-[#bfdbfe]',
      dotClasses: 'bg-[#2563eb]',
    };
  }
  return {
    label: 'Legacy System Only',
    badgeClasses: 'bg-[#f5f5f5] text-[#525252] border-[#e5e5e5]',
    dotClasses: 'bg-[#737373]',
  };
}

/** Displays Git commit comparisons and snapshot membership driven by the active migration comparison. */
export const DiffInterface: React.FC = () => {
  const { comparison } = useComparison();
  const pairs = useMemo(() => pairComparisonMembers(comparison), [comparison]);

  const [selectedPairKeys, setSelectedPairKeys] = useState<Record<string, string>>({});
  const [explanationsByKey, setExplanationsByKey] = useState<Record<string, DiffExplanation>>({});
  const [errorsByKey, setErrorsByKey] = useState<Record<string, string | null>>({});
  const [loadingKeys, setLoadingKeys] = useState<Record<string, boolean>>({});
  const [expandedFilesByKey, setExpandedFilesByKey] = useState<
    Record<string, Record<string, boolean>>
  >({});

  const isMountedRef = useRef(true);
  useEffect(() => {
    isMountedRef.current = true;
    return () => {
      isMountedRef.current = false;
    };
  }, []);

  const selectedKey = selectedPairKeys[comparison.id];
  const activePair = pairs.find((pair) => pair.key === selectedKey) ?? pairs[0];
  const activeCacheKey = activePair ? `${comparison.id}:${activePair.key}` : '';

  const sameRepoLegacy =
    activePair?.presence === 'both' && activePair.sameRepository ? activePair.legacy : undefined;
  const sameRepoTarget =
    activePair?.presence === 'both' && activePair.sameRepository ? activePair.target : undefined;
  const canExplainGitDiff = Boolean(sameRepoLegacy && sameRepoTarget);

  const activeExplanation = activeCacheKey ? explanationsByKey[activeCacheKey] : undefined;
  const activeError = activeCacheKey ? (errorsByKey[activeCacheKey] ?? null) : null;
  const isActiveLoading = activeCacheKey ? Boolean(loadingKeys[activeCacheKey]) : false;
  const activeExpandedPaths = activeCacheKey ? (expandedFilesByKey[activeCacheKey] ?? {}) : {};

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!sameRepoLegacy || !sameRepoTarget || !activeCacheKey || loadingKeys[activeCacheKey]) {
      return;
    }

    const targetCacheKey = activeCacheKey;
    setErrorsByKey((prev) => ({ ...prev, [targetCacheKey]: null }));
    setExplanationsByKey((prev) => {
      if (!(targetCacheKey in prev)) return prev;
      const next = { ...prev };
      delete next[targetCacheKey];
      return next;
    });
    setLoadingKeys((prev) => ({ ...prev, [targetCacheKey]: true }));

    try {
      const explanation = await explainDiff({
        repository: sameRepoLegacy.fullName,
        provider: sameRepoLegacy.provider,
        base: sameRepoLegacy.commitSha,
        head: sameRepoTarget.commitSha,
      });
      if (!isMountedRef.current) return;
      setExplanationsByKey((prev) => ({ ...prev, [targetCacheKey]: explanation }));
    } catch (requestError: unknown) {
      if (!isMountedRef.current) return;
      const message =
        requestError instanceof Error
          ? requestError.message
          : 'The comparison could not be completed.';
      setErrorsByKey((prev) => ({ ...prev, [targetCacheKey]: message }));
    } finally {
      if (isMountedRef.current) {
        setLoadingKeys((prev) => ({ ...prev, [targetCacheKey]: false }));
      }
    }
  };

  const toggleFileDetails = (filePath: string) => {
    if (!activeCacheKey) return;
    const targetCacheKey = activeCacheKey;
    setExpandedFilesByKey((prev) => {
      const currentForKey = prev[targetCacheKey] ?? {};
      return {
        ...prev,
        [targetCacheKey]: {
          ...currentForKey,
          [filePath]: !currentForKey[filePath],
        },
      };
    });
  };

  const activePairStatus = activePair ? getPairStatusMeta(activePair) : null;

  return (
    <section className="max-w-5xl mx-auto w-full space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <div className="w-8 h-8 rounded-[6px] bg-[#171717] text-white flex items-center justify-center">
            <GitCompare className="w-4 h-4" />
          </div>
          <div>
            <h1 className="text-lg font-semibold tracking-tight">Change explanations</h1>
            <p className="text-xs text-[#737373]">
              Inspect Legacy System vs. Target System snapshots and explain same-repository commit diffs.
            </p>
          </div>
        </div>
        <span className="text-xs font-mono text-[#525252] bg-[#ffffff] border border-[#ebebeb] px-2.5 py-1 rounded-[5px]">
          {comparison.title}
        </span>
      </div>

      <SnapshotSummary comparison={comparison} />

      {activePair && activePairStatus && (
        <div className="border border-[#ebebeb] bg-[#ffffff] rounded-[6px] p-4 space-y-4">
          <div className="flex flex-wrap items-end justify-between gap-3">
            <label className="text-xs font-mono text-[#525252] flex-1 min-w-[240px]">
              Component comparison
              <select
                aria-label="Component comparison"
                value={activePair.key}
                onChange={(event) =>
                  setSelectedPairKeys((prev) => ({
                    ...prev,
                    [comparison.id]: event.target.value,
                  }))
                }
                className="mt-1 block w-full border border-[#ebebeb] rounded-[5px] px-2.5 py-2 text-xs font-mono bg-[#ffffff] text-[#171717] focus:ring-1 focus:ring-[#171717] outline-none"
              >
                {pairs.map((pair) => (
                  <option key={pair.key} value={pair.key}>
                    {`${pair.component} (${getPairStatusMeta(pair).label})`}
                  </option>
                ))}
              </select>
            </label>

            <span
              data-testid="pair-status-badge"
              className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full border text-[11px] font-mono font-medium ${activePairStatus.badgeClasses}`}
            >
              <span className={`w-1.5 h-1.5 rounded-full ${activePairStatus.dotClasses}`} />
              {activePairStatus.label}
            </span>
          </div>

          {canExplainGitDiff && sameRepoLegacy && sameRepoTarget ? (
            <form
              onSubmit={submit}
              className="flex flex-wrap items-center justify-between gap-3 pt-3 border-t border-[#ebebeb]"
            >
              <div className="space-y-1 text-xs font-mono min-w-0">
                <div className="text-[#171717] font-semibold truncate">
                  {sameRepoLegacy.fullName}
                </div>
                <div className="flex flex-wrap items-center gap-2 text-[#525252]">
                  <RevisionChip label="Legacy" member={sameRepoLegacy} />
                  <span className="text-[#a3a3a3]">→</span>
                  <RevisionChip label="Target" member={sameRepoTarget} />
                </div>
              </div>

              <button
                type="submit"
                disabled={isActiveLoading}
                className="h-9 px-3.5 rounded-[5px] bg-[#171717] hover:bg-[#333333] text-white text-xs font-medium flex items-center justify-center gap-1.5 disabled:opacity-30 transition-colors shrink-0"
              >
                {isActiveLoading ? (
                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                ) : (
                  <Play className="w-3.5 h-3.5" />
                )}
                Explain changes
              </button>
            </form>
          ) : (
            <NonSameRepoCard pair={activePair} statusMeta={activePairStatus} />
          )}
        </div>
      )}

      {canExplainGitDiff && activeError && (
        <div
          role="alert"
          className="flex items-center gap-2 p-3 rounded-[6px] bg-[#fef2f2] border border-[#fecaca] text-xs text-[#991b1b]"
        >
          <AlertTriangle className="w-4 h-4 shrink-0" />
          <span>{activeError}</span>
        </div>
      )}

      {canExplainGitDiff && isActiveLoading && (
        <div className="flex items-center justify-center gap-2 p-10 border border-[#ebebeb] bg-[#ffffff] rounded-[6px] text-xs font-mono text-[#737373]">
          <Loader2 className="w-4 h-4 animate-spin" />
          <span>Analyzing changed files...</span>
        </div>
      )}

      {canExplainGitDiff && activeExplanation && (
        <DiffResult
          result={activeExplanation}
          expandedPaths={activeExpandedPaths}
          onToggleFile={toggleFileDetails}
        />
      )}
    </section>
  );
};

function RevisionChip({ label, member }: { label: string; member: SnapshotMember }) {
  return (
    <span className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-[4px] bg-[#fafafa] border border-[#ebebeb]">
      <span className="text-[#737373]">{label}:</span>
      {member.ref && <span className="text-[#171717] font-medium">{member.ref}</span>}
      <span title={member.commitSha} className="inline-flex items-center gap-1 text-[#525252]">
        <GitCommitHorizontal className="w-3 h-3" />
        {member.commitSha.slice(0, 8)}
      </span>
    </span>
  );
}

function NonSameRepoCard({
  pair,
  statusMeta,
}: {
  pair: ComponentComparisonPair;
  statusMeta: BadgeStyle;
}) {
  const slots = [
    {
      title: 'Legacy System',
      member: pair.legacy,
      emptyText: 'Not present in Legacy System snapshot.',
      badgeClasses: 'bg-[#f5f5f5] text-[#525252] border-[#e5e5e5]',
    },
    {
      title: 'Target System',
      member: pair.target,
      emptyText: 'Not present in Target System snapshot.',
      badgeClasses: 'bg-[#eff6ff] text-[#1e40af] border-[#bfdbfe]',
    },
  ];

  return (
    <div
      data-testid="non-same-repo-card"
      className="pt-3 border-t border-[#ebebeb] space-y-3"
    >
      <div className="flex items-start gap-2 p-3 rounded-[5px] bg-[#fafafa] border border-[#ebebeb] text-xs text-[#525252]">
        <Info className="w-4 h-4 text-[#737373] shrink-0 mt-0.5" />
        <div className="space-y-1">
          <div className="font-mono font-medium text-[#171717]">
            {pair.component} · {statusMeta.label}
          </div>
          <p>
            Single-repository Git diff only applies when both snapshots point to commits in the same
            repository.
          </p>
        </div>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
        {slots.map((slot) => (
          <div
            key={slot.title}
            className="rounded-[5px] border border-[#ebebeb] bg-[#fafafa] p-3 space-y-1.5 text-xs font-mono"
          >
            <span
              className={`inline-flex items-center px-2 py-0.5 rounded-full border text-[10px] uppercase tracking-wider font-medium ${slot.badgeClasses}`}
            >
              {slot.title}
            </span>
            {slot.member ? (
              <div className="space-y-1 pt-1">
                <div className="text-[#171717] font-semibold break-all">
                  {slot.member.fullName}
                </div>
                <div className="flex flex-wrap items-center gap-2 text-[#525252]">
                  {slot.member.ref && (
                    <span className="px-1.5 py-0.5 rounded-[3px] bg-[#ffffff] border border-[#ebebeb]">
                      {slot.member.ref}
                    </span>
                  )}
                  <span
                    title={slot.member.commitSha}
                    className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded-[3px] bg-[#ffffff] border border-[#ebebeb]"
                  >
                    <GitCommitHorizontal className="w-3 h-3" />
                    {slot.member.commitSha.slice(0, 8)}
                  </span>
                </div>
              </div>
            ) : (
              <p className="text-[#737373] pt-1 font-sans">{slot.emptyText}</p>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}

function DiffResult({
  result,
  expandedPaths,
  onToggleFile,
}: {
  result: DiffExplanation;
  expandedPaths: Record<string, boolean>;
  onToggleFile: (path: string) => void;
}) {
  return (
    <div className="space-y-3">
      <div className="flex items-start justify-between gap-4 p-4 rounded-[6px] border border-[#dbeafe] bg-[#eff6ff]">
        <div>
          <span className="text-[10px] uppercase tracking-wider font-mono text-[#2563eb]">
            Comparison summary
          </span>
          <p className="mt-1 text-sm leading-relaxed">{result.summary}</p>
        </div>
        <span className="shrink-0 text-[10px] uppercase font-mono font-semibold px-2 py-1 rounded-[4px] bg-white border border-[#bfdbfe]">
          {result.risk} risk
        </span>
      </div>

      {result.warnings.map((warning, index) => (
        <div
          key={`${index}-${warning}`}
          className="flex gap-2 p-3 rounded-[6px] bg-[#fffbeb] border border-[#fde68a] text-xs text-[#92400e]"
        >
          <AlertTriangle className="w-4 h-4 shrink-0" />
          <span>{warning}</span>
        </div>
      ))}

      <div className="space-y-2">
        {result.files.map((file) => {
          const originBadge = FILE_ORIGIN_BADGES[file.status] ?? FILE_ORIGIN_BADGES.modified;
          const isOpen = Boolean(expandedPaths[file.path]);
          return (
            <details
              key={file.path}
              open={isOpen}
              className="group border border-[#ebebeb] rounded-[6px] bg-white overflow-hidden"
            >
              <summary
                onClick={(event) => {
                  event.preventDefault();
                  onToggleFile(file.path);
                }}
                className="flex flex-wrap items-center gap-2 px-3 py-3 cursor-pointer list-none text-xs"
              >
                <ChevronDown className="w-3.5 h-3.5 group-open:rotate-180 transition-transform shrink-0" />
                <FileCode2 className="w-3.5 h-3.5 text-[#737373] shrink-0" />
                <code className="flex-1 min-w-0 truncate">{file.path}</code>
                <span
                  data-testid="diff-file-origin-badge"
                  className={`inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full border text-[10px] font-mono font-medium shrink-0 ${originBadge.badgeClasses}`}
                >
                  <span className={`w-1.5 h-1.5 rounded-full ${originBadge.dotClasses}`} />
                  {originBadge.label}
                </span>
                <span className="text-[#059669] font-mono">+{file.additions}</span>
                <span className="text-[#dc2626] font-mono">-{file.deletions}</span>
                <span className="text-[#737373] capitalize font-mono">{file.status}</span>
              </summary>
              <div className="px-10 pb-3 space-y-2">
                <p className="text-xs text-[#525252]">{file.explanation}</p>
                <pre className="p-3 rounded-[4px] bg-[#171717] text-[#f5f5f5] text-[11px] overflow-x-auto">
                  <code>{file.patch}</code>
                </pre>
              </div>
            </details>
          );
        })}
      </div>
    </div>
  );
}
