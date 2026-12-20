import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  MONOLITH_EARLIER_SHA,
  insufficientComparisonPayload,
  jsonResponse,
  readyComparisonPayload,
} from '../test/stageComparisonFixtures';
import { ApiError, BACKEND_UNREACHABLE_MESSAGE } from './http';
import {
  INVALID_STAGE_COMPARISON_MESSAGE,
  compareStages,
  parseStageComparison,
} from './stageComparisonApi';

const request = { earlierStage: 'step-05', laterStage: 'step-06' };

afterEach(() => {
  vi.restoreAllMocks();
});

describe('compareStages', () => {
  it('posts both stages to /api/comparison and returns the parsed ready comparison', async () => {
    const fetchSpy = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValue(jsonResponse(readyComparisonPayload()));
    const controller = new AbortController();

    const result = await compareStages(request, controller.signal);

    expect(fetchSpy).toHaveBeenCalledWith('/api/comparison', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(request),
      signal: controller.signal,
    });
    if (result.state !== 'ready') throw new Error('expected a ready comparison');
    expect(result.earlier).toEqual({
      stage: 'step-05',
      snapshotId: '9bb94aae47580d0b594e9ce76f92a3243a574159f98f0481670aba3ffa0d3c0e',
    });
    expect(result.components[0]).toMatchObject({
      repoId: 'legacy-example-monolith',
      status: 'modified',
      earlierCommitSha: MONOLITH_EARLIER_SHA,
      files: { removed: 1, moved: 20, movedModified: 9 },
    });
    expect(Object.keys(result.components[0].changedFilesByCategory)).toEqual([
      'code',
      'db_access',
      'deployment',
    ]);
    expect(result.files[0]).toEqual({
      repoId: 'legacy-example-monolith',
      path: 'src/main/java/org/pwte/example/domain/AbstractCustomer.java',
      previousPath: 'CustomerOrderServices/ejbModule/org/pwte/example/domain/AbstractCustomer.java',
      status: 'moved',
      category: 'code',
      earlierEvidence: `git:legacy-example-monolith@${MONOLITH_EARLIER_SHA}:CustomerOrderServices/ejbModule/org/pwte/example/domain/AbstractCustomer.java`,
      laterEvidence:
        'git:legacy-example-monolith@73ab85cde6ed245fb199373fe4c3d726f3e1eb4b:src/main/java/org/pwte/example/domain/AbstractCustomer.java',
    });
    expect(result.symbols[1]).toMatchObject({ repoId: null, kind: 'external', laterEvidence: [] });
    expect(result.relationships[0]).toMatchObject({
      relationshipType: 'CALLS',
      status: 'added',
      earlierCount: 0,
      laterCount: 1,
    });
    expect(result.laterUnmappedRelationships).toBe(2);
  });

  it('keeps only stages and problems for insufficient_data, never change lists', () => {
    const payload = {
      ...insufficientComparisonPayload(),
      // Even if a body carried changes here, they must not reach the UI.
      files: readyComparisonPayload().files,
    };

    expect(parseStageComparison(payload)).toEqual({
      state: 'insufficient_data',
      earlier: { stage: 'step-05', snapshotId: null },
      later: { stage: 'step-06', snapshotId: null },
      problems: ['step-06: no analyzed run for this stage'],
    });
  });

  it.each([
    ['a non-object body', []],
    ['an unknown state', { ...readyComparisonPayload(), state: 'partial' }],
    ['a missing component list', { ...readyComparisonPayload(), components: undefined }],
    [
      'an unknown change status',
      {
        ...readyComparisonPayload(),
        files: [{ ...readyComparisonPayload().files[0], status: 'renamed' }],
      },
    ],
    [
      'an unknown file category',
      {
        ...readyComparisonPayload(),
        files: [{ ...readyComparisonPayload().files[0], category: 'docs' }],
      },
    ],
    [
      'a negative count',
      { ...readyComparisonPayload(), laterUnmappedRelationships: -1 },
    ],
    [
      'a modified relationship',
      {
        ...readyComparisonPayload(),
        relationships: [{ ...readyComparisonPayload().relationships[0], status: 'modified' }],
      },
    ],
    [
      'non-string evidence',
      {
        ...readyComparisonPayload(),
        symbols: [{ ...readyComparisonPayload().symbols[0], laterEvidence: [42] }],
      },
    ],
    ['missing problems in insufficient_data', { ...insufficientComparisonPayload(), problems: null }],
  ])('rejects %s at the API boundary', async (_case, payload) => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(jsonResponse(payload));

    await expect(compareStages(request)).rejects.toThrow(INVALID_STAGE_COMPARISON_MESSAGE);
  });

  it('throws ApiError with status and detail for 503 (graph database not reachable)', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      jsonResponse({ detail: 'The graph database is not reachable; the stage comparison is unavailable.' }, 503),
    );

    const error = await compareStages(request).catch((caught: unknown) => caught);

    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).status).toBe(503);
    expect((error as ApiError).detail).toBe('The graph database is not reachable; the stage comparison is unavailable.');
  });

  it('reports an unreachable backend instead of returning mock data', async () => {
    vi.spyOn(globalThis, 'fetch').mockRejectedValue(new TypeError('Failed to fetch'));

    await expect(compareStages(request)).rejects.toThrow(BACKEND_UNREACHABLE_MESSAGE);
  });
});
