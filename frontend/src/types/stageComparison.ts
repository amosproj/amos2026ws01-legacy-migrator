/**
 * Response of `POST /api/comparison` (#161): the #131 stage comparison
 * (`backend/app/stage_compare.py`, `StageComparison`) as serialized by alias.
 * Only the fields the frontend displays are typed.
 */

export type ChangeStatus =
  | 'added'
  | 'removed'
  | 'modified'
  | 'moved'
  | 'moved_modified'
  | 'unchanged';

export type FileCategory = 'deployment' | 'db_access' | 'config' | 'code';

/** Count per status; the backend serializes the keys in camelCase (`movedModified`). */
export interface ChangeCounts {
  added: number;
  removed: number;
  modified: number;
  moved: number;
  movedModified: number;
  unchanged: number;
}

export interface StageComparisonRequest {
  earlierStage: string;
  laterStage: string;
}

/** One side of the comparison; `snapshotId` is null when the stage could not be loaded. */
export interface StageRef {
  stage: string | null;
  snapshotId: string | null;
}

export interface SymbolRef {
  repoId: string | null;
  qualifiedName: string;
}

export interface FileChange {
  repoId: string;
  path: string;
  previousPath: string | null;
  status: ChangeStatus;
  category: FileCategory;
  earlierEvidence: string | null;
  laterEvidence: string | null;
}

export interface SymbolChange {
  /** Null for external symbols, which belong to no component. */
  repoId: string | null;
  qualifiedName: string;
  previousQualifiedName: string | null;
  kind: string;
  path: string | null;
  previousPath: string | null;
  status: ChangeStatus;
  earlierEvidence: string[];
  laterEvidence: string[];
}

export interface RelationshipChange {
  relationshipType: string;
  source: SymbolRef;
  target: SymbolRef;
  /** Relationships are compared as a set, so they are only ever added or removed. */
  status: 'added' | 'removed';
  earlierCount: number;
  laterCount: number;
  earlierEvidence: string[];
  laterEvidence: string[];
}

export interface ComponentSummary {
  repoId: string;
  status: ChangeStatus;
  earlierCommitSha: string | null;
  laterCommitSha: string | null;
  files: ChangeCounts;
  symbols: ChangeCounts;
  relationships: ChangeCounts;
  changedFilesByCategory: Partial<Record<FileCategory, ChangeCounts>>;
}

export interface ReadyStageComparison {
  state: 'ready';
  earlier: StageRef;
  later: StageRef;
  problems: string[];
  components: ComponentSummary[];
  unattributedSymbols: ChangeCounts;
  unattributedRelationships: ChangeCounts;
  files: FileChange[];
  symbols: SymbolChange[];
  relationships: RelationshipChange[];
  earlierUnmappedRelationships: number;
  laterUnmappedRelationships: number;
}

/** At least one stage could not be loaded; the backend sends no partial result. */
export interface InsufficientStageComparison {
  state: 'insufficient_data';
  earlier: StageRef;
  later: StageRef;
  problems: string[];
}

export type StageComparison = ReadyStageComparison | InsufficientStageComparison;
