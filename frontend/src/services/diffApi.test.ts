import { afterEach, describe, expect, it, vi } from 'vitest';
import { explainDiff, listRepositories } from './diffApi';
import { ApiError, BACKEND_UNREACHABLE_MESSAGE } from './http';

describe('Diff API service', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  describe('listRepositories', () => {
    it('normalizes live-backend repository payloads with numeric id and omitted url', async () => {
      const fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValue(
        new Response(
          JSON.stringify([
            {
              id: 2,
              provider: 'github',
              providerLabel: 'GitHub',
              fullName: 'amosproj/amos2026ws01-legacy-migrator',
              description: null,
              defaultBranch: 'main',
              branches: ['main', 'develop'],
              isPrivate: false,
            },
          ]),
          { status: 200 },
        ),
      );

      const repos = await listRepositories();
      expect(fetchSpy).toHaveBeenCalledWith('/api/repositories', { signal: undefined });
      expect(repos).toEqual([
        {
          id: '2',
          provider: 'github',
          fullName: 'amosproj/amos2026ws01-legacy-migrator',
          defaultBranch: 'main',
          branches: ['main', 'develop'],
        },
      ]);
      expect('url' in repos[0]).toBe(false);
      expect('description' in repos[0]).toBe(false);
    });

    it('falls back to [defaultBranch] when branches is omitted or empty', async () => {
      vi.spyOn(globalThis, 'fetch').mockResolvedValue(
        new Response(
          JSON.stringify([
            {
              id: 1,
              provider: 'github',
              fullName: 'amosproj/omitted-branches',
              defaultBranch: 'main',
            },
            {
              id: 'repo-2',
              provider: 'gitlab',
              fullName: 'amosproj/empty-branches',
              defaultBranch: 'develop',
              branches: [],
              url: 'https://gitlab.example.com/amosproj/empty-branches',
            },
          ]),
          { status: 200 },
        ),
      );

      await expect(listRepositories()).resolves.toEqual([
        {
          id: '1',
          provider: 'github',
          fullName: 'amosproj/omitted-branches',
          defaultBranch: 'main',
          branches: ['main'],
        },
        {
          id: 'repo-2',
          provider: 'gitlab',
          fullName: 'amosproj/empty-branches',
          defaultBranch: 'develop',
          branches: ['develop'],
          url: 'https://gitlab.example.com/amosproj/empty-branches',
        },
      ]);
    });

    it('rejects invalid repository payloads at the API boundary', async () => {
      vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
        new Response(JSON.stringify({ not: 'an-array' }), { status: 200 }),
      );
      await expect(listRepositories()).rejects.toThrow(
        'The repository service returned an invalid list.',
      );

      vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
        new Response(
          JSON.stringify([
            { id: 1, provider: 'svn', fullName: 'amosproj/bad-provider', defaultBranch: 'main' },
          ]),
          { status: 200 },
        ),
      );
      await expect(listRepositories()).rejects.toThrow(
        'The repository service returned an invalid list.',
      );

      vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
        new Response(JSON.stringify([{ id: 1, provider: 'github', defaultBranch: 'main' }]), {
          status: 200,
        }),
      );
      await expect(listRepositories()).rejects.toThrow(
        'The repository service returned an invalid list.',
      );
    });

    it('throws ApiError on HTTP error responses instead of falling back to mocks', async () => {
      vi.spyOn(globalThis, 'fetch').mockResolvedValue(
        new Response(JSON.stringify({ detail: 'Repository catalog unavailable' }), { status: 500 }),
      );

      let caught: unknown;
      try {
        await listRepositories();
      } catch (err) {
        caught = err;
      }

      expect(caught).toBeInstanceOf(ApiError);
      expect((caught as ApiError).status).toBe(500);
      expect((caught as ApiError).message).toBe(
        'Backend returned HTTP 500: Repository catalog unavailable',
      );
    });

    it('throws unreachable-backend error when offline instead of returning mock data', async () => {
      vi.spyOn(globalThis, 'fetch').mockRejectedValue(new TypeError('Failed to fetch'));

      await expect(listRepositories()).rejects.toThrow(BACKEND_UNREACHABLE_MESSAGE);
    });

    it('propagates AbortError untouched when signal is aborted', async () => {
      const abortErr = new DOMException('Aborted', 'AbortError');
      vi.spyOn(globalThis, 'fetch').mockRejectedValue(abortErr);

      const controller = new AbortController();
      controller.abort();

      await expect(listRepositories(controller.signal)).rejects.toBe(abortErr);
    });
  });

  describe('explainDiff', () => {
    const sampleRequest = {
      repository: 'amosproj/example',
      provider: 'github' as const,
      base: 'main',
      head: 'feature',
    };

    it('posts to /api/diff/explain and returns the validated DiffExplanation', async () => {
      const validExplanation = {
        summary: 'Moves account lookups to the target API.',
        risk: 'low' as const,
        files: [
          {
            path: 'src/AccountService.java',
            status: 'modified' as const,
            additions: 10,
            deletions: 4,
            explanation: 'Delegates to CatalogClient.',
            patch: '- old()\n+ new()',
          },
        ],
        warnings: ['Check fallback timeout.'],
      };

      const fetchSpy = vi
        .spyOn(globalThis, 'fetch')
        .mockResolvedValue(new Response(JSON.stringify(validExplanation), { status: 200 }));

      const controller = new AbortController();
      const result = await explainDiff(sampleRequest, controller.signal);

      expect(fetchSpy).toHaveBeenCalledWith('/api/diff/explain', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(sampleRequest),
        signal: controller.signal,
      });
      expect(result).toEqual(validExplanation);
    });

    it('rejects invalid explanation payloads at the API boundary', async () => {
      vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            summary: 'Broken risk',
            risk: 'critical',
            files: [],
            warnings: [],
          }),
          { status: 200 },
        ),
      );
      await expect(explainDiff(sampleRequest)).rejects.toThrow(
        'The comparison service returned an invalid explanation.',
      );

      vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            summary: 'Negative additions',
            risk: 'low',
            files: [
              {
                path: 'a.ts',
                status: 'added',
                additions: -1,
                deletions: 0,
                explanation: 'x',
                patch: 'y',
              },
            ],
            warnings: [],
          }),
          { status: 200 },
        ),
      );
      await expect(explainDiff(sampleRequest)).rejects.toThrow(
        'The comparison service returned an invalid explanation.',
      );
    });

    it('throws ApiError for non-2xx diff responses', async () => {
      vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
        new Response(JSON.stringify({ detail: 'GitHub token is missing.' }), { status: 401 }),
      );
      await expect(explainDiff(sampleRequest)).rejects.toThrow(
        'Backend returned HTTP 401: GitHub token is missing.',
      );

      vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
        new Response(JSON.stringify({ detail: 'Internal error' }), { status: 500 }),
      );
      let caught: unknown;
      try {
        await explainDiff(sampleRequest);
      } catch (err) {
        caught = err;
      }
      expect(caught).toBeInstanceOf(ApiError);
      expect((caught as ApiError).status).toBe(500);
      expect((caught as ApiError).message).toBe('Backend returned HTTP 500: Internal error');
    });

    it('throws unreachable-backend error when offline instead of returning mock data', async () => {
      vi.spyOn(globalThis, 'fetch').mockRejectedValue(new Error('Backend offline'));

      await expect(explainDiff(sampleRequest)).rejects.toThrow(BACKEND_UNREACHABLE_MESSAGE);
    });

    it('propagates AbortError untouched when signal is aborted before or during body read', async () => {
      const abortErr = new DOMException('Aborted', 'AbortError');
      vi.spyOn(globalThis, 'fetch').mockRejectedValueOnce(abortErr);

      const controller = new AbortController();
      controller.abort();

      await expect(explainDiff(sampleRequest, controller.signal)).rejects.toBe(abortErr);

      const encoder = new TextEncoder();
      const bodyAbortErr = new DOMException('Body aborted', 'AbortError');
      const bodyController = new AbortController();
      vi.spyOn(globalThis, 'fetch').mockImplementationOnce((_input, init) => {
        const stream = new ReadableStream<Uint8Array>({
          start(streamController) {
            streamController.enqueue(encoder.encode('{"summary":'));
            init?.signal?.addEventListener('abort', () => {
              streamController.error(bodyAbortErr);
            });
          },
        });
        return Promise.resolve(new Response(stream, { status: 200 }));
      });

      const pending = explainDiff(sampleRequest, bodyController.signal);
      bodyController.abort();

      await expect(pending).rejects.toBe(bodyAbortErr);
    });
  });
});
