import type {
  ChangeCounts,
  ChangeStatus,
  ComponentSummary,
  FileCategory,
  FileChange,
  RelationshipChange,
  StageComparison,
  StageComparisonRequest,
  StageRef,
  SymbolChange,
  SymbolRef,
} from '../types/stageComparison';
import { fetchJson, isRecord } from './http';

export const INVALID_STAGE_COMPARISON_MESSAGE =
  'The comparison service returned an invalid stage comparison.';

const CHANGE_STATUSES: readonly ChangeStatus[] = [
  'added',
  'removed',
  'modified',
  'moved',
  'moved_modified',
  'unchanged',
];
const FILE_CATEGORIES: readonly FileCategory[] = ['deployment', 'db_access', 'config', 'code'];
const COUNT_KEYS: readonly (keyof ChangeCounts)[] = [
  'added',
  'removed',
  'modified',
  'moved',
  'movedModified',
  'unchanged',
];

function invalid(): never {
  throw new Error(INVALID_STAGE_COMPARISON_MESSAGE);
}

function record(value: unknown): Record<string, unknown> {
  return isRecord(value) ? value : invalid();
}

function string(value: unknown): string {
  return typeof value === 'string' ? value : invalid();
}

function nullableString(value: unknown): string | null {
  return value === null || value === undefined ? null : string(value);
}

function count(value: unknown): number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0
    ? value
    : invalid();
}

function list<T>(value: unknown, parseItem: (item: unknown) => T): T[] {
  return Array.isArray(value) ? value.map(parseItem) : invalid();
}

function changeStatus(value: unknown): ChangeStatus {
  return CHANGE_STATUSES.includes(value as ChangeStatus) ? (value as ChangeStatus) : invalid();
}

function fileCategory(value: unknown): FileCategory {
  return FILE_CATEGORIES.includes(value as FileCategory) ? (value as FileCategory) : invalid();
}

function changeCounts(value: unknown): ChangeCounts {
  const raw = record(value);
  const [added, removed, modified, moved, movedModified, unchanged] = COUNT_KEYS.map((key) =>
    count(raw[key]),
  );
  return { added, removed, modified, moved, movedModified, unchanged };
}

function stageRef(value: unknown): StageRef {
  const raw = record(value);
  return { stage: nullableString(raw.stage), snapshotId: nullableString(raw.snapshotId) };
}

function symbolRef(value: unknown): SymbolRef {
  const raw = record(value);
  return { repoId: nullableString(raw.repoId), qualifiedName: string(raw.qualifiedName) };
}

function fileChange(value: unknown): FileChange {
  const raw = record(value);
  return {
    repoId: string(raw.repoId),
    path: string(raw.path),
    previousPath: nullableString(raw.previousPath),
    status: changeStatus(raw.status),
    category: fileCategory(raw.category),
    earlierEvidence: nullableString(raw.earlierEvidence),
    laterEvidence: nullableString(raw.laterEvidence),
  };
}

function symbolChange(value: unknown): SymbolChange {
  const raw = record(value);
  return {
    repoId: nullableString(raw.repoId),
    qualifiedName: string(raw.qualifiedName),
    previousQualifiedName: nullableString(raw.previousQualifiedName),
    kind: string(raw.kind),
    path: nullableString(raw.path),
    previousPath: nullableString(raw.previousPath),
    status: changeStatus(raw.status),
    earlierEvidence: list(raw.earlierEvidence, string),
    laterEvidence: list(raw.laterEvidence, string),
  };
}

function relationshipChange(value: unknown): RelationshipChange {
  const raw = record(value);
  const status = raw.status === 'added' || raw.status === 'removed' ? raw.status : invalid();
  return {
    relationshipType: string(raw.relationshipType),
    source: symbolRef(raw.source),
    target: symbolRef(raw.target),
    status,
    earlierCount: count(raw.earlierCount),
    laterCount: count(raw.laterCount),
    earlierEvidence: list(raw.earlierEvidence, string),
    laterEvidence: list(raw.laterEvidence, string),
  };
}

function componentSummary(value: unknown): ComponentSummary {
  const raw = record(value);
  const byCategory: ComponentSummary['changedFilesByCategory'] = {};
  for (const [category, counts] of Object.entries(record(raw.changedFilesByCategory))) {
    byCategory[fileCategory(category)] = changeCounts(counts);
  }
  return {
    repoId: string(raw.repoId),
    status: changeStatus(raw.status),
    earlierCommitSha: nullableString(raw.earlierCommitSha),
    laterCommitSha: nullableString(raw.laterCommitSha),
    files: changeCounts(raw.files),
    symbols: changeCounts(raw.symbols),
    relationships: changeCounts(raw.relationships),
    changedFilesByCategory: byCategory,
  };
}

/** Narrow a `POST /api/comparison` body to `StageComparison`, throwing on any unexpected shape. */
export function parseStageComparison(payload: unknown): StageComparison {
  const raw = record(payload);
  const earlier = stageRef(raw.earlier);
  const later = stageRef(raw.later);
  const problems = list(raw.problems, string);

  if (raw.state === 'insufficient_data') {
    // Ignore any lists in this state: missing data must never show up as a change.
    return { state: 'insufficient_data', earlier, later, problems };
  }
  if (raw.state !== 'ready') {
    invalid();
  }
  return {
    state: 'ready',
    earlier,
    later,
    problems,
    components: list(raw.components, componentSummary),
    unattributedSymbols: changeCounts(raw.unattributedSymbols),
    unattributedRelationships: changeCounts(raw.unattributedRelationships),
    files: list(raw.files, fileChange),
    symbols: list(raw.symbols, symbolChange),
    relationships: list(raw.relationships, relationshipChange),
    earlierUnmappedRelationships: count(raw.earlierUnmappedRelationships),
    laterUnmappedRelationships: count(raw.laterUnmappedRelationships),
  };
}

/** Compare two analyzed stages with the backend's #131 stage comparison. */
export async function compareStages(
  request: StageComparisonRequest,
  signal?: AbortSignal,
): Promise<StageComparison> {
  return fetchJson('/comparison', parseStageComparison, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(request),
    signal,
  });
}
