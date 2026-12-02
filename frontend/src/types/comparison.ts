import type { RepositoryProvider } from './diff';

export type AppView = 'chat' | 'diff' | 'arc42';

export interface AppViewDefinition {
  id: AppView;
  path: string;
  label: string;
}

export type SnapshotOrigin = 'legacy' | 'target';

export interface SnapshotMember {
  component: string;
  repoId: string;
  fullName: string;
  provider: RepositoryProvider;
  commitSha: string;
  ref?: string;
}

export interface SystemSnapshot {
  id: string;
  label: string;
  stepId: string;
  members: SnapshotMember[];
}

export interface MigrationComparison {
  id: string;
  title: string;
  summary: string;
  legacy: SystemSnapshot;
  target: SystemSnapshot;
}

export interface ComponentComparisonPair {
  key: string;
  component: string;
  presence: 'both' | 'legacy_only' | 'target_only';
  sameRepository: boolean;
  legacy?: SnapshotMember;
  target?: SnapshotMember;
}

export interface EvidenceOriginMatch {
  origin: SnapshotOrigin | 'external';
  component?: string;
  snapshotLabel?: string;
}
