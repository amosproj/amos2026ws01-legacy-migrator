import { afterEach, describe, expect, it, vi } from 'vitest';
import { getIngestionStages, getIngestionStatus, startIngestion } from './ingestionApi';

afterEach(() => {
  vi.restoreAllMocks();
});

describe('ingestion API', () => {
  it('parses available stages and status from the backend', async () => {
    vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(new Response(JSON.stringify({ stages: ['step-05', 'step-06'] })))
      .mockResolvedValueOnce(new Response(JSON.stringify({
        status: 'success',
        stepId: 'step-06',
        snapshotId: 'snapshot-123',
        entityCount: 12,
        relationshipCount: 8,
        error: null,
      })));

    await expect(getIngestionStages()).resolves.toEqual(['step-05', 'step-06']);
    await expect(getIngestionStatus()).resolves.toMatchObject({
      status: 'success',
      stepId: 'step-06',
      snapshotId: 'snapshot-123',
      entityCount: 12,
      relationshipCount: 8,
    });
  });

  it('starts ingestion using the camel-case request contract', async () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify({
        status: 'running',
        stepId: 'step-05',
        snapshotId: null,
        entityCount: null,
        relationshipCount: null,
        error: null,
      })),
    );

    await expect(startIngestion('step-05')).resolves.toMatchObject({
      status: 'running',
      stepId: 'step-05',
    });

    expect(fetchSpy).toHaveBeenCalledWith('/api/ingestion', expect.objectContaining({
      method: 'POST',
      body: JSON.stringify({ stepId: 'step-05' }),
    }));
  });

  it('rejects malformed stage and status payloads', async () => {
    vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(new Response(JSON.stringify({ stages: ['step-05', 'invalid'] })))
      .mockResolvedValueOnce(new Response(JSON.stringify({
        status: 'success',
        stepId: 'step-05',
        snapshotId: null,
        entityCount: -1,
        relationshipCount: 1,
        error: null,
      })));

    await expect(getIngestionStages()).rejects.toThrow('Backend returned an invalid ingestion stage list.');
    await expect(getIngestionStatus()).rejects.toThrow('Backend returned an invalid ingestion status.');
  });
});
