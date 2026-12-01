import type { SourceEvidence } from '../types/chat';
import type {
  ComponentComparisonPair,
  EvidenceOriginMatch,
  MigrationComparison,
  SnapshotMember,
  SystemSnapshot,
} from '../types/comparison';

const GITHUB_ORG = 'legacy-modernization-example';

function githubMember(
  component: string,
  repoId: string,
  commitSha: string,
  ref: string,
): SnapshotMember {
  return {
    component,
    repoId,
    fullName: `${GITHUB_ORG}/${repoId}`,
    provider: 'github',
    commitSha,
    ref,
  };
}

const STEP_01_SNAPSHOT: SystemSnapshot = {
  id: 'step-01',
  label: 'step-01 · WebSphere Traditional Monolith',
  stepId: 'step-01',
  members: [
    githubMember(
      'monolith',
      'legacy-example-monolith',
      '9438b7e13795ebdddff69104f47b25a784cb759d',
      'step-01',
    ),
  ],
};

const STEP_05_SNAPSHOT: SystemSnapshot = {
  id: 'step-05',
  label: 'step-05 · Open Liberty Monolith Baseline',
  stepId: 'step-05',
  members: [
    githubMember(
      'monolith',
      'legacy-example-monolith',
      'fc150cc6abc1b080dfbc557514cd04299b9d031f',
      'step-05',
    ),
    githubMember(
      'frontend-dojo',
      'legacy-example-frontend-dojo',
      'efe22530350e9b533749751c9089734473cd8f1f',
      'step-05',
    ),
    githubMember(
      'proxy',
      'legacy-example-proxy',
      '2345af937539c3ffc16d8761654421ef1de18e54',
      'step-05',
    ),
    githubMember(
      'db2',
      'legacy-example-db2',
      '4f4f3d276f5385c9729d377a8f18d703d86a96d9',
      'step-05',
    ),
  ],
};

const STEP_06_SNAPSHOT: SystemSnapshot = {
  id: 'step-06',
  label: 'step-06 · Catalog Service Extracted',
  stepId: 'step-06',
  members: [
    githubMember(
      'catalog-service',
      'legacy-example-catalog-service',
      '474422cf156eb9bcce4267578b089a15edcc3733',
      'step-06',
    ),
    githubMember(
      'monolith',
      'legacy-example-monolith',
      '73ab85cde6ed245fb199373fe4c3d726f3e1eb4b',
      'step-06',
    ),
    githubMember(
      'frontend-dojo',
      'legacy-example-frontend-dojo',
      '3b8b20d65cc8aa67a14c24bff0fcfca07bca51cb',
      'step-06',
    ),
    githubMember(
      'proxy',
      'legacy-example-proxy',
      'c52d9434aa7cbafbe39e1a19eb9a13a9dc3988ca',
      'step-06',
    ),
    githubMember(
      'db2',
      'legacy-example-db2',
      '129ed26b68bb5f647f5460309cf0fd74641c4a0c',
      'step-06',
    ),
  ],
};

export const DEFAULT_COMPARISON_ID = 'step-05-to-step-06';

export const MIGRATION_COMPARISONS: readonly MigrationComparison[] = [
  {
    id: 'step-05-to-step-06',
    title: 'step-05 → step-06 (Catalog Extraction)',
    summary:
      'Multi-repository stage transition comparing the Open Liberty monolith baseline against the extracted catalog service architecture.',
    legacy: STEP_05_SNAPSHOT,
    target: STEP_06_SNAPSHOT,
  },
  {
    id: 'step-01-to-step-05',
    title: 'step-01 → step-05 (Liberty Baseline)',
    summary:
      'Multi-repository stage transition from the WebSphere Traditional monolith to the modular Open Liberty baseline.',
    legacy: STEP_01_SNAPSHOT,
    target: STEP_05_SNAPSHOT,
  },
  {
    id: 'catalog-monolith-to-service',
    title: 'Catalog: Monolith → Service (Cross-Repo)',
    summary:
      'Cross-repository comparison between the catalog module inside the monolith and the extracted catalog service repository.',
    legacy: {
      id: 'monolith@step-05',
      label: 'monolith@step-05',
      stepId: 'step-05',
      members: [
        githubMember(
          'catalog',
          'legacy-example-monolith',
          'fc150cc6abc1b080dfbc557514cd04299b9d031f',
          'step-05',
        ),
      ],
    },
    target: {
      id: 'catalog-service@step-06',
      label: 'catalog-service@step-06',
      stepId: 'step-06',
      members: [
        githubMember(
          'catalog',
          'legacy-example-catalog-service',
          '474422cf156eb9bcce4267578b089a15edcc3733',
          'step-06',
        ),
      ],
    },
  },
  {
    id: 'monolith-step-05-to-step-06',
    title: 'Monolith: step-05 → step-06 (Same Repo)',
    summary:
      'Same-repository commit comparison tracking monolith changes between step-05 and step-06.',
    legacy: {
      id: 'monolith@step-05',
      label: 'monolith@step-05',
      stepId: 'step-05',
      members: [
        githubMember(
          'monolith',
          'legacy-example-monolith',
          'fc150cc6abc1b080dfbc557514cd04299b9d031f',
          'step-05',
        ),
      ],
    },
    target: {
      id: 'monolith@step-06',
      label: 'monolith@step-06',
      stepId: 'step-06',
      members: [
        githubMember(
          'monolith',
          'legacy-example-monolith',
          '73ab85cde6ed245fb199373fe4c3d726f3e1eb4b',
          'step-06',
        ),
      ],
    },
  },
];

const COMPARISON_BY_ID = new Map<string, MigrationComparison>(
  MIGRATION_COMPARISONS.map((comparison) => [comparison.id, comparison]),
);

const DEFAULT_COMPARISON =
  COMPARISON_BY_ID.get(DEFAULT_COMPARISON_ID) ?? MIGRATION_COMPARISONS[0];

/** Type guard checking whether `id` matches a predefined comparison in `MIGRATION_COMPARISONS`. */
export function isValidComparisonId(id: string | null | undefined): id is string {
  return typeof id === 'string' && COMPARISON_BY_ID.has(id);
}

/** Returns the comparison matching `id`, falling back to `DEFAULT_COMPARISON_ID` on unknown input. */
export function getComparisonById(id: string | null | undefined): MigrationComparison {
  if (typeof id === 'string') {
    const match = COMPARISON_BY_ID.get(id);
    if (match) {
      return match;
    }
  }
  return DEFAULT_COMPARISON;
}

/** Pairs legacy and target snapshot members by `component` name in stable order (legacy first, then target-only). */
export function pairComparisonMembers(
  comparison: MigrationComparison,
): ComponentComparisonPair[] {
  const targetByComponent = new Map<string, SnapshotMember>(
    comparison.target.members.map((member) => [member.component, member]),
  );
  const seenComponents = new Set<string>();
  const pairs: ComponentComparisonPair[] = [];

  for (const legacyMember of comparison.legacy.members) {
    seenComponents.add(legacyMember.component);
    const targetMember = targetByComponent.get(legacyMember.component);
    if (targetMember) {
      pairs.push({
        key: legacyMember.component,
        component: legacyMember.component,
        presence: 'both',
        sameRepository: legacyMember.repoId === targetMember.repoId,
        legacy: legacyMember,
        target: targetMember,
      });
    } else {
      pairs.push({
        key: legacyMember.component,
        component: legacyMember.component,
        presence: 'legacy_only',
        sameRepository: false,
        legacy: legacyMember,
      });
    }
  }

  for (const targetMember of comparison.target.members) {
    if (seenComponents.has(targetMember.component)) {
      continue;
    }
    pairs.push({
      key: targetMember.component,
      component: targetMember.component,
      presence: 'target_only',
      sameRepository: false,
      target: targetMember,
    });
  }

  return pairs;
}

/**
 * Attributes a source evidence item to `legacy`, `target`, or `external` relative to `comparison`.
 * Matches exact `(repoId, commitSha)` first (returning `external` if present in both snapshots),
 * then falls back to `repoId` only when that repository appears exclusively in one snapshot.
 */
export function resolveEvidenceOrigin(
  evidence: Pick<SourceEvidence, 'position'>,
  comparison: MigrationComparison,
): EvidenceOriginMatch {
  const { repoId, commitSha } = evidence.position;

  const exactLegacy = comparison.legacy.members.find(
    (member) => member.repoId === repoId && member.commitSha === commitSha,
  );
  const exactTarget = comparison.target.members.find(
    (member) => member.repoId === repoId && member.commitSha === commitSha,
  );

  if (exactLegacy && exactTarget) {
    return { origin: 'external' };
  }
  if (exactTarget) {
    return {
      origin: 'target',
      component: exactTarget.component,
      snapshotLabel: comparison.target.label,
    };
  }
  if (exactLegacy) {
    return {
      origin: 'legacy',
      component: exactLegacy.component,
      snapshotLabel: comparison.legacy.label,
    };
  }

  const repoLegacy = comparison.legacy.members.find((member) => member.repoId === repoId);
  const repoTarget = comparison.target.members.find((member) => member.repoId === repoId);

  if (repoTarget && !repoLegacy) {
    return {
      origin: 'target',
      component: repoTarget.component,
      snapshotLabel: comparison.target.label,
    };
  }
  if (repoLegacy && !repoTarget) {
    return {
      origin: 'legacy',
      component: repoLegacy.component,
      snapshotLabel: comparison.legacy.label,
    };
  }

  return { origin: 'external' };
}
