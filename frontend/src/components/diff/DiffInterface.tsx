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
import { ApiError, isAbortError } from '../../services/http';
import { compareStages } from '../../services/stageComparisonApi';
import type {
  ChangeCounts,
  ChangeStatus,
  ComponentSummary,
  FileCategory,
  FileChange,
  ReadyStageComparison,
  RelationshipChange,
  StageComparison,
  StageRef,
  SymbolChange,
} from '../../types/stageComparison';

interface BadgeStyle {
  label: string;
  badgeClasses: string;
  dotClasses: string;
}

const STATUS_ORDER: readonly ChangeStatus[] = [
  'added',
  'removed',
  'modified',
  'moved',
  'moved_modified',
  'unchanged',
];

const STATUS_BADGES: Record<ChangeStatus, BadgeStyle> = {
  added: {
    label: 'Added',
    badgeClasses: 'bg-[#eff6ff] text-[#1e40af] border-[#bfdbfe]',
    dotClasses: 'bg-[#2563eb]',
  },
  removed: {
    label: 'Removed',
    badgeClasses: 'bg-[#fef2f2] text-[#991b1b] border-[#fecaca]',
    dotClasses: 'bg-[#dc2626]',
  },
  modified: {
    label: 'Modified',
    badgeClasses: 'bg-[#fffbeb] text-[#92400e] border-[#fde68a]',
    dotClasses: 'bg-[#d97706]',
  },
  moved: {
    label: 'Moved',
    badgeClasses: 'bg-[#fafafa] text-[#171717] border-[#d4d4d4]',
    dotClasses: 'bg-[#171717]',
  },
  moved_modified: {
    label: 'Moved + modified',
    badgeClasses: 'bg-[#f5f3ff] text-[#5b21b6] border-[#ddd6fe]',
    dotClasses: 'bg-[#7c3aed]',
  },
  unchanged: {
    label: 'Unchanged',
    badgeClasses: 'bg-[#f5f5f5] text-[#525252] border-[#e5e5e5]',
    dotClasses: 'bg-[#a3a3a3]',
  },
};

// Counts come with camelCase keys while statuses keep the backend's snake_case values.
const COUNT_KEY: Record<ChangeStatus, keyof ChangeCounts> = {
  added: 'added',
  removed: 'removed',
  modified: 'modified',
  moved: 'moved',
  moved_modified: 'movedModified',
  unchanged: 'unchanged',
};

// Relationships are compared as counts per key: they can only be added, removed or unchanged.
const RELATIONSHIP_STATUSES: ReadonlySet<ChangeStatus> = new Set(['added', 'removed', 'unchanged']);

const CATEGORY_LABELS: Record<FileCategory, string> = {
  deployment: 'Deployment',
  db_access: 'Database access',
  config: 'Configuration',
  code: 'Code',
};

const SERVICE_UNAVAILABLE_MESSAGE =
  'The stage comparison is unavailable (HTTP 503): the server cannot read the analyzed stages from the graph database. Ask an administrator to check the Neo4j connection.';

type RequestState =
  | { status: 'loading' }
  | { status: 'error'; message: string }
  | { status: 'done'; result: StageComparison };

interface ComponentChanges {
  files: FileChange[];
  symbols: SymbolChange[];
  relationships: RelationshipChange[];
}

function describeRequestError(error: unknown): string {
  if (error instanceof ApiError && error.status === 503) {
    return error.detail
      ? `${SERVICE_UNAVAILABLE_MESSAGE} Details: ${error.detail}`
      : SERVICE_UNAVAILABLE_MESSAGE;
  }
  return error instanceof Error ? error.message : 'The comparison could not be completed.';
}

function changedCount(counts: ChangeCounts): number {
  return counts.added + counts.removed + counts.modified + counts.moved + counts.movedModified;
}

/** Groups the change lists by component; `null` collects external symbols and their relationships. */
function groupByComponent(result: ReadyStageComparison): Map<string | null, ComponentChanges> {
  const groups = new Map<string | null, ComponentChanges>();
  const groupFor = (repoId: string | null) => {
    let group = groups.get(repoId);
    if (!group) {
      group = { files: [], symbols: [], relationships: [] };
      groups.set(repoId, group);
    }
    return group;
  };
  for (const file of result.files) groupFor(file.repoId).files.push(file);
  for (const symbol of result.symbols) groupFor(symbol.repoId).symbols.push(symbol);
  // Same attribution as the backend's counts: the source's component, else the target's.
  for (const relationship of result.relationships) {
    groupFor(relationship.source.repoId ?? relationship.target.repoId).relationships.push(
      relationship,
    );
  }
  return groups;
}

function shortSha(sha: string): string {
  return sha.slice(0, 8);
}

/** Evidence reads `git:<repo>@<full sha>:<path>[#Lx-Ly]`; shorten the SHA for display only. */
function shortEvidence(evidence: string): string {
  return evidence.replace(/@([0-9a-f]{40})(?=:)/, (_match, sha: string) => `@${shortSha(sha)}`);
}

/** Compares the earlier and later stage of the active migration comparison with the backend's stage comparison. */
export const DiffInterface: React.FC = () => {
  const { comparison } = useComparison();
  const earlierStage = comparison.legacy.stepId;
  const laterStage = comparison.target.stepId;
  const requestKey = `${earlierStage}:${laterStage}`;

  // One entry per stage pair, so switching comparisons never shows another pair's result.
  const [requests, setRequests] = useState<Record<string, RequestState>>({});
  const controllersRef = useRef(new Map<string, AbortController>());

  useEffect(() => {
    const controllers = controllersRef.current;
    return () => {
      controllers.forEach((controller) => controller.abort());
      controllers.clear();
    };
  }, []);

  const activeRequest = requests[requestKey];
  const isLoading = activeRequest?.status === 'loading';
  const result = activeRequest?.status === 'done' ? activeRequest.result : undefined;

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (isLoading) return;

    const key = requestKey;
    const controller = new AbortController();
    controllersRef.current.set(key, controller);
    setRequests((prev) => ({ ...prev, [key]: { status: 'loading' } }));

    try {
      const comparisonResult = await compareStages(
        { earlierStage, laterStage },
        controller.signal,
      );
      setRequests((prev) => ({ ...prev, [key]: { status: 'done', result: comparisonResult } }));
    } catch (error: unknown) {
      if (isAbortError(error)) return;
      setRequests((prev) => ({
        ...prev,
        [key]: { status: 'error', message: describeRequestError(error) },
      }));
    } finally {
      if (controllersRef.current.get(key) === controller) {
        controllersRef.current.delete(key);
      }
    }
  };

  return (
    <section className="max-w-5xl mx-auto w-full space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <div className="w-8 h-8 rounded-[6px] bg-[#171717] text-white flex items-center justify-center">
            <GitCompare className="w-4 h-4" />
          </div>
          <div>
            <h1 className="text-lg font-semibold tracking-tight">Stage comparison</h1>
            <p className="text-xs text-[#737373]">
              Compare all components of two analyzed migration stages, with commit-pinned source
              evidence.
            </p>
          </div>
        </div>
        <span className="text-xs font-mono text-[#525252] bg-[#ffffff] border border-[#ebebeb] px-2.5 py-1 rounded-[5px]">
          {comparison.title}
        </span>
      </div>

      <form
        onSubmit={submit}
        aria-label="Stage comparison"
        className="border border-[#ebebeb] bg-[#ffffff] rounded-[6px] p-4 flex flex-wrap items-center justify-between gap-3"
      >
        <div className="flex flex-wrap items-stretch gap-2 text-xs font-mono">
          <StageCard
            role="Earlier stage"
            stage={result?.earlier ?? { stage: earlierStage, snapshotId: null }}
            compared={Boolean(result)}
          />
          <span aria-hidden="true" className="self-center text-[#a3a3a3]">
            →
          </span>
          <StageCard
            role="Later stage"
            stage={result?.later ?? { stage: laterStage, snapshotId: null }}
            compared={Boolean(result)}
          />
        </div>

        <button
          type="submit"
          disabled={isLoading}
          className="h-9 px-3.5 rounded-[5px] bg-[#171717] hover:bg-[#333333] text-white text-xs font-medium flex items-center justify-center gap-1.5 disabled:opacity-30 transition-colors shrink-0"
        >
          {isLoading ? (
            <Loader2 className="w-3.5 h-3.5 animate-spin" />
          ) : (
            <Play className="w-3.5 h-3.5" />
          )}
          Compare stages
        </button>
      </form>

      {activeRequest?.status === 'error' && (
        <div
          role="alert"
          className="flex items-center gap-2 p-3 rounded-[6px] bg-[#fef2f2] border border-[#fecaca] text-xs text-[#991b1b]"
        >
          <AlertTriangle className="w-4 h-4 shrink-0" />
          <span>{activeRequest.message}</span>
        </div>
      )}

      {isLoading && (
        <div
          role="status"
          className="flex items-center justify-center gap-2 p-10 border border-[#ebebeb] bg-[#ffffff] rounded-[6px] text-xs font-mono text-[#737373]"
        >
          <Loader2 className="w-4 h-4 animate-spin" />
          <span>
            Comparing {earlierStage} and {laterStage}...
          </span>
        </div>
      )}

      {result?.state === 'insufficient_data' && <InsufficientDataNotice problems={result.problems} />}
      {result?.state === 'ready' && <ComparisonResult result={result} />}
    </section>
  );
};

function StageCard({
  role,
  stage,
  compared,
}: {
  role: string;
  stage: StageRef;
  compared: boolean;
}) {
  let snapshotText = 'Snapshot known after comparing';
  if (stage.snapshotId) {
    snapshotText = `Snapshot ${shortSha(stage.snapshotId)}`;
  } else if (compared) {
    snapshotText = 'Snapshot not available';
  }
  return (
    <div className="rounded-[5px] border border-[#ebebeb] bg-[#fafafa] px-2.5 py-1.5 space-y-0.5">
      <div className="text-[10px] uppercase tracking-wider text-[#737373]">{role}</div>
      <div className="text-[#171717] font-semibold">{stage.stage ?? 'Unknown stage'}</div>
      <div title={stage.snapshotId ?? undefined} className="text-[#525252]">
        {snapshotText}
      </div>
    </div>
  );
}

function InsufficientDataNotice({ problems }: { problems: string[] }) {
  return (
    <div
      role="alert"
      className="flex gap-2 p-3 rounded-[6px] bg-[#fffbeb] border border-[#fde68a] text-xs text-[#92400e]"
    >
      <AlertTriangle className="w-4 h-4 shrink-0" />
      <div className="space-y-1">
        <p className="font-medium">
          Insufficient data: these stages cannot be compared, so no changes are shown.
        </p>
        <ul className="list-disc pl-4 font-mono space-y-0.5">
          {problems.map((problem, index) => (
            <li key={`${index}-${problem}`}>{problem}</li>
          ))}
        </ul>
      </div>
    </div>
  );
}

function ComparisonResult({ result }: { result: ReadyStageComparison }) {
  const changesByComponent = useMemo(() => groupByComponent(result), [result]);
  const unattributed = changesByComponent.get(null);
  const unmapped = result.earlierUnmappedRelationships + result.laterUnmappedRelationships;

  return (
    <div className="space-y-3">
      <div className="p-4 rounded-[6px] border border-[#dbeafe] bg-[#eff6ff] text-sm">
        <span className="block text-[10px] uppercase tracking-wider font-mono text-[#2563eb]">
          Comparison summary
        </span>
        <p className="mt-1">
          {result.components.length} components · {result.files.length} changed files ·{' '}
          {result.symbols.length} changed symbols · {result.relationships.length} changed
          relationships
        </p>
      </div>

      {result.problems.map((problem, index) => (
        <Notice key={`${index}-${problem}`}>{problem}</Notice>
      ))}
      {unmapped > 0 && (
        <Notice>
          {unmapped} relationships could not be mapped to known symbols (earlier:{' '}
          {result.earlierUnmappedRelationships}, later: {result.laterUnmappedRelationships}). They
          are not compared and not shown as changes.
        </Notice>
      )}

      {result.components.map((component) => (
        <ComponentCard
          key={component.repoId}
          component={component}
          changes={changesByComponent.get(component.repoId)}
        />
      ))}

      {unattributed && (
        <article
          aria-label="External symbols"
          className="border border-[#ebebeb] bg-[#ffffff] rounded-[6px] p-4 space-y-3"
        >
          <div className="flex items-start gap-2 text-xs text-[#525252]">
            <Info className="w-4 h-4 text-[#737373] shrink-0 mt-0.5" />
            <div>
              <h2 className="font-mono font-semibold text-[#171717]">External symbols</h2>
              <p>Symbols outside every component (e.g. library types) and their relationships.</p>
            </div>
          </div>
          <CountsTable
            caption="External symbols change counts"
            symbols={result.unattributedSymbols}
            relationships={result.unattributedRelationships}
          />
          <ChangeLists changes={unattributed} />
        </article>
      )}
    </div>
  );
}

function Notice({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex gap-2 p-3 rounded-[6px] bg-[#fffbeb] border border-[#fde68a] text-xs text-[#92400e]">
      <AlertTriangle className="w-4 h-4 shrink-0" />
      <span>{children}</span>
    </div>
  );
}

function StatusBadge({ status }: { status: ChangeStatus }) {
  const badge = STATUS_BADGES[status];
  return (
    <span
      className={`inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full border text-[10px] font-mono font-medium shrink-0 ${badge.badgeClasses}`}
    >
      <span className={`w-1.5 h-1.5 rounded-full ${badge.dotClasses}`} />
      {badge.label}
    </span>
  );
}

function ComponentCard({
  component,
  changes,
}: {
  component: ComponentSummary;
  changes?: ComponentChanges;
}) {
  const categories = Object.entries(component.changedFilesByCategory)
    .map(([category, counts]) => [category as FileCategory, changedCount(counts)] as const)
    .filter(([, changed]) => changed > 0);

  return (
    <article
      aria-label={component.repoId}
      className="border border-[#ebebeb] bg-[#ffffff] rounded-[6px] p-4 space-y-3"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-sm font-mono font-semibold text-[#171717] break-all">
          {component.repoId}
        </h2>
        <StatusBadge status={component.status} />
      </div>

      <div className="flex flex-wrap items-center gap-2 text-xs font-mono text-[#525252]">
        <CommitChip label="Earlier" sha={component.earlierCommitSha} />
        <span aria-hidden="true" className="text-[#a3a3a3]">
          →
        </span>
        <CommitChip label="Later" sha={component.laterCommitSha} />
      </div>

      <CountsTable
        caption={`${component.repoId} change counts`}
        files={component.files}
        symbols={component.symbols}
        relationships={component.relationships}
      />

      {categories.length > 0 && (
        <ul aria-label="Changed files by category" className="flex flex-wrap gap-2 text-[11px] font-mono">
          {categories.map(([category, changed]) => (
            <li
              key={category}
              className="px-2 py-0.5 rounded-[4px] bg-[#fafafa] border border-[#ebebeb] text-[#525252]"
            >
              {CATEGORY_LABELS[category]}: {changed}
            </li>
          ))}
        </ul>
      )}

      {changes && <ChangeLists changes={changes} />}
    </article>
  );
}

function CommitChip({ label, sha }: { label: string; sha: string | null }) {
  return (
    <span className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-[4px] bg-[#fafafa] border border-[#ebebeb]">
      <span className="text-[#737373]">{label}:</span>
      {sha ? (
        <span title={sha} className="inline-flex items-center gap-1 text-[#171717]">
          <GitCommitHorizontal className="w-3 h-3" />
          {shortSha(sha)}
        </span>
      ) : (
        <span className="text-[#737373]">not in stage</span>
      )}
    </span>
  );
}

function CountsTable({
  caption,
  files,
  symbols,
  relationships,
}: {
  caption: string;
  files?: ChangeCounts;
  symbols: ChangeCounts;
  relationships: ChangeCounts;
}) {
  const rows: [string, ChangeCounts, boolean][] = [
    ...(files ? [['Files', files, false] as [string, ChangeCounts, boolean]] : []),
    ['Symbols', symbols, false],
    ['Relationships', relationships, true],
  ];
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-xs font-mono text-[#525252]">
        <caption className="sr-only">{caption}</caption>
        <thead>
          <tr className="text-[10px] uppercase tracking-wider text-[#737373]">
            <th scope="col" className="text-left font-medium py-1 pr-3">
              Level
            </th>
            {STATUS_ORDER.map((status) => (
              <th key={status} scope="col" className="text-right font-medium py-1 px-2">
                {STATUS_BADGES[status].label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map(([level, counts, isRelationship]) => (
            <tr key={level} className="border-t border-[#ebebeb]">
              <th scope="row" className="text-left font-medium text-[#171717] py-1 pr-3">
                {level}
              </th>
              {STATUS_ORDER.map((status) => (
                <td key={status} className="text-right py-1 px-2">
                  {isRelationship && !RELATIONSHIP_STATUSES.has(status)
                    ? '–'
                    : counts[COUNT_KEY[status]]}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function ChangeLists({ changes }: { changes: ComponentChanges }) {
  return (
    <div className="space-y-2">
      {changes.files.length > 0 && (
        <ChangeSection title="Changed files" count={changes.files.length}>
          {changes.files.map((file) => (
            <li key={`${file.previousPath ?? ''}->${file.path}`} className="py-2 space-y-1">
              <div className="flex flex-wrap items-center gap-2">
                <StatusBadge status={file.status} />
                <span className="text-[10px] font-mono text-[#525252] px-1.5 py-0.5 rounded-[3px] bg-[#fafafa] border border-[#ebebeb]">
                  {CATEGORY_LABELS[file.category]}
                </span>
                <FileCode2 className="w-3.5 h-3.5 text-[#737373] shrink-0" />
                <code className="break-all">{file.path}</code>
              </div>
              {file.previousPath && (
                <p className="text-[11px] text-[#737373]">
                  Previously <code className="break-all">{file.previousPath}</code>
                </p>
              )}
              <Evidence
                earlier={file.earlierEvidence ? [file.earlierEvidence] : []}
                later={file.laterEvidence ? [file.laterEvidence] : []}
              />
            </li>
          ))}
        </ChangeSection>
      )}

      {changes.symbols.length > 0 && (
        <ChangeSection title="Changed symbols" count={changes.symbols.length}>
          {changes.symbols.map((symbol) => (
            <li key={`${symbol.repoId ?? ''}:${symbol.qualifiedName}`} className="py-2 space-y-1">
              <div className="flex flex-wrap items-center gap-2">
                <StatusBadge status={symbol.status} />
                <span className="text-[10px] font-mono text-[#525252]">{symbol.kind}</span>
                <code className="break-all">{symbol.qualifiedName}</code>
              </div>
              {symbol.previousQualifiedName && (
                <p className="text-[11px] text-[#737373]">
                  Previously <code className="break-all">{symbol.previousQualifiedName}</code>
                </p>
              )}
              <Evidence earlier={symbol.earlierEvidence} later={symbol.laterEvidence} />
            </li>
          ))}
        </ChangeSection>
      )}

      {changes.relationships.length > 0 && (
        <ChangeSection title="Changed relationships" count={changes.relationships.length}>
          {changes.relationships.map((relationship) => (
            <li
              key={`${relationship.relationshipType}:${relationship.source.repoId ?? ''}:${relationship.source.qualifiedName}->${relationship.target.repoId ?? ''}:${relationship.target.qualifiedName}`}
              className="py-2 space-y-1"
            >
              <div className="flex flex-wrap items-center gap-2">
                <StatusBadge status={relationship.status} />
                <span className="text-[10px] font-mono font-semibold text-[#171717]">
                  {relationship.relationshipType}
                </span>
                <span className="text-[10px] font-mono text-[#737373]">
                  {relationship.earlierCount} → {relationship.laterCount}
                </span>
              </div>
              <p className="text-[11px] text-[#525252] break-all">
                <code>{relationship.source.qualifiedName}</code>
                <span className="text-[#a3a3a3]"> → </span>
                <code>{relationship.target.qualifiedName}</code>
              </p>
              <Evidence earlier={relationship.earlierEvidence} later={relationship.laterEvidence} />
            </li>
          ))}
        </ChangeSection>
      )}
    </div>
  );
}

function ChangeSection({
  title,
  count,
  children,
}: {
  title: string;
  count: number;
  children: React.ReactNode;
}) {
  return (
    <details className="group border border-[#ebebeb] rounded-[6px] bg-white overflow-hidden">
      <summary className="flex items-center gap-2 px-3 py-2 cursor-pointer list-none text-xs font-medium">
        <ChevronDown className="w-3.5 h-3.5 group-open:rotate-180 transition-transform shrink-0" />
        {title} ({count})
      </summary>
      <ul className="px-3 pb-2 divide-y divide-[#ebebeb] text-xs">{children}</ul>
    </details>
  );
}

function Evidence({ earlier, later }: { earlier: string[]; later: string[] }) {
  if (earlier.length === 0 && later.length === 0) {
    return <p className="text-[11px] text-[#737373]">No source evidence recorded.</p>;
  }
  return (
    <dl className="grid grid-cols-[auto_1fr] gap-x-2 gap-y-0.5 text-[11px] font-mono">
      {earlier.length > 0 && <EvidenceRow label="Earlier evidence" items={earlier} />}
      {later.length > 0 && <EvidenceRow label="Later evidence" items={later} />}
    </dl>
  );
}

function EvidenceRow({ label, items }: { label: string; items: string[] }) {
  return (
    <>
      <dt className="text-[#737373]">{label}</dt>
      <dd className="min-w-0 space-y-0.5">
        {items.map((item, index) => (
          <code key={`${index}-${item}`} title={item} className="block break-all text-[#525252]">
            {shortEvidence(item)}
          </code>
        ))}
      </dd>
    </>
  );
}
