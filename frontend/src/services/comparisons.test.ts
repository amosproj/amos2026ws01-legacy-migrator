import { describe, expect, it } from 'vitest';
import {
  DEFAULT_COMPARISON_ID,
  MIGRATION_COMPARISONS,
  getComparisonById,
  isValidComparisonId,
  pairComparisonMembers,
  resolveEvidenceOrigin,
} from './comparisons';

describe('comparisons service', () => {
  it('defines 4 comparisons with real 40-char lowercase SHAs and valid target stepIds', () => {
    expect(MIGRATION_COMPARISONS.map((c) => c.id)).toEqual([
      'step-05-to-step-06',
      'step-01-to-step-05',
      'catalog-monolith-to-service',
      'monolith-step-05-to-step-06',
    ]);
    for (const comparison of MIGRATION_COMPARISONS) {
      expect(comparison.legacy.members.length).toBeGreaterThan(0);
      expect(comparison.target.members.length).toBeGreaterThan(0);
      expect(comparison.target.stepId).toMatch(/^step-[a-z0-9-]+$/);
      for (const member of [...comparison.legacy.members, ...comparison.target.members]) {
        expect(member.commitSha).toMatch(/^[0-9a-f]{40}$/);
      }
    }
  });

  it('covers multi-repo stages, cross-repo components, and same-repo commits using real SHAs', () => {
    const stage56 = getComparisonById('step-05-to-step-06');
    expect(stage56.legacy.members).toHaveLength(4);
    expect(stage56.target.members).toHaveLength(5);
    expect(stage56.legacy.members.find((m) => m.component === 'monolith')?.commitSha).toBe(
      'fc150cc6abc1b080dfbc557514cd04299b9d031f',
    );
    expect(stage56.target.members.find((m) => m.component === 'catalog-service')?.commitSha).toBe(
      '474422cf156eb9bcce4267578b089a15edcc3733',
    );

    const pairs56 = pairComparisonMembers(stage56);
    expect(pairs56.find((p) => p.component === 'monolith')).toMatchObject({
      presence: 'both',
      sameRepository: true,
    });
    expect(pairs56.find((p) => p.component === 'catalog-service')).toMatchObject({
      presence: 'target_only',
      sameRepository: false,
    });

    expect(pairComparisonMembers(getComparisonById('catalog-monolith-to-service'))).toEqual([
      expect.objectContaining({ component: 'catalog', presence: 'both', sameRepository: false }),
    ]);
    expect(pairComparisonMembers(getComparisonById('monolith-step-05-to-step-06'))).toEqual([
      expect.objectContaining({ component: 'monolith', presence: 'both', sameRepository: true }),
    ]);
  });

  it('validates ids and falls back to DEFAULT_COMPARISON_ID on unknown input', () => {
    expect(isValidComparisonId('step-05-to-step-06')).toBe(true);
    expect(isValidComparisonId('nope')).toBe(false);
    expect(getComparisonById('nope').id).toBe(DEFAULT_COMPARISON_ID);
  });

  it('resolves evidence origin by exact (repoId, commitSha), exclusive repo fallback, and external on ambiguity (Review Focus #5)', () => {
    const comparison = getComparisonById('step-05-to-step-06');
    expect(
      resolveEvidenceOrigin(
        {
          position: {
            repoId: 'legacy-example-catalog-service',
            path: 'src/main/java/com/ibm/catalog/CategoryResource.java',
            commitSha: '474422cf156eb9bcce4267578b089a15edcc3733',
            startLine: 17,
            endLine: 17,
          },
        },
        comparison,
      ),
    ).toEqual({
      origin: 'target',
      component: 'catalog-service',
      snapshotLabel: comparison.target.label,
    });

    expect(
      resolveEvidenceOrigin(
        {
          position: {
            repoId: 'legacy-example-monolith',
            path: 'src/main/java/org/pwte/example/resources/CategoryResource.java',
            commitSha: 'fc150cc6abc1b080dfbc557514cd04299b9d031f',
            startLine: 10,
            endLine: 20,
          },
        },
        comparison,
      ),
    ).toEqual({
      origin: 'legacy',
      component: 'monolith',
      snapshotLabel: comparison.legacy.label,
    });

    // Exclusive repo fallback when SHA differs
    expect(
      resolveEvidenceOrigin(
        {
          position: {
            repoId: 'legacy-example-catalog-service',
            path: 'src/Other.java',
            commitSha: 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',
            startLine: 1,
            endLine: 1,
          },
        },
        comparison,
      ),
    ).toEqual({
      origin: 'target',
      component: 'catalog-service',
      snapshotLabel: comparison.target.label,
    });

    // Ambiguous unpinned commit on a repo present in both snapshots -> external
    expect(
      resolveEvidenceOrigin(
        {
          position: {
            repoId: 'legacy-example-monolith',
            path: 'Unpinned.java',
            commitSha: 'ffffffffffffffffffffffffffffffffffffffff',
            startLine: 1,
            endLine: 1,
          },
        },
        comparison,
      ),
    ).toEqual({ origin: 'external' });
  });
});
