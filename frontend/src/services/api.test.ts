import { afterEach, describe, expect, it, vi } from 'vitest';
import { checkBackendHealth, submitMigrationQuery } from './api';
import { ApiError, BACKEND_UNREACHABLE_MESSAGE } from './http';

function ndjsonBody(lines: string[], trailingNewline = true): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder();
  const text = lines.join('\n') + (trailingNewline && lines.length > 0 ? '\n' : '');
  return new ReadableStream({
    start(controller) {
      controller.enqueue(encoder.encode(text));
      controller.close();
    },
  });
}

const noopCallbacks = { onThinking: () => {}, onDelta: () => {} };

describe('Frontend API Service', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.useRealTimers();
  });

  describe('checkBackendHealth', () => {
    it('returns backendAvailable=true and clears timeout when /api/health responds 200', async () => {
      const clearTimeoutSpy = vi.spyOn(globalThis, 'clearTimeout');
      vi.spyOn(globalThis, 'fetch').mockResolvedValue(
        new Response(
          JSON.stringify({
            status: 'ok',
            service: 'sunsettracker-backend',
            version: '0.2.0',
            model: 'openai-compatible (qwen3.5:0.8b)',
          }),
          { status: 200 },
        ),
      );

      const status = await checkBackendHealth();
      expect(status.backendAvailable).toBe(true);
      expect(status.model).toBe('openai-compatible (qwen3.5:0.8b)');
      expect(status.message).toContain('sunsettracker-backend v0.2.0');
      expect(clearTimeoutSpy).toHaveBeenCalledTimes(1);
    });

    it('returns backendAvailable=false fallback and clears timeout when fetch fails', async () => {
      const clearTimeoutSpy = vi.spyOn(globalThis, 'clearTimeout');
      vi.spyOn(globalThis, 'fetch').mockRejectedValue(new Error('Connection refused'));

      const status = await checkBackendHealth();
      expect(status.backendAvailable).toBe(false);
      expect(status.model).toBe('none');
      expect(status.message).toContain('Backend Offline');
      expect(clearTimeoutSpy).toHaveBeenCalledTimes(1);
    });

    it('returns backendAvailable=false fallback on non-2xx responses', async () => {
      vi.spyOn(globalThis, 'fetch').mockResolvedValue(
        new Response(JSON.stringify({ detail: 'Service unavailable' }), { status: 503 }),
      );

      const status = await checkBackendHealth();
      expect(status.backendAvailable).toBe(false);
      expect(status.model).toBe('none');
      expect(status.message).toContain('Backend Offline');
    });

    it('returns backendAvailable=false fallback on invalid or non-object JSON', async () => {
      vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
        new Response('not-json', { status: 200 }),
      );
      await expect(checkBackendHealth()).resolves.toMatchObject({
        backendAvailable: false,
        model: 'none',
      });

      vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
        new Response(JSON.stringify(['unexpected']), { status: 200 }),
      );
      await expect(checkBackendHealth()).resolves.toMatchObject({
        backendAvailable: false,
        model: 'none',
      });
    });

    it('aborts and returns offline fallback on 2500ms timeout', async () => {
      vi.useFakeTimers();
      const clearTimeoutSpy = vi.spyOn(globalThis, 'clearTimeout');
      vi.spyOn(globalThis, 'fetch').mockImplementation((_input, init) => {
        return new Promise((_resolve, reject) => {
          init?.signal?.addEventListener('abort', () => {
            reject(new DOMException('The operation was aborted.', 'AbortError'));
          });
        });
      });

      const pending = checkBackendHealth();
      await vi.advanceTimersByTimeAsync(2500);
      const status = await pending;

      expect(status.backendAvailable).toBe(false);
      expect(status.model).toBe('none');
      expect(status.message).toContain('Backend Offline');
      expect(clearTimeoutSpy).toHaveBeenCalledTimes(1);
    });
  });

  describe('submitMigrationQuery', () => {
    it('streams the answer without creating evidence from legacy model labels', async () => {
      vi.spyOn(globalThis, 'fetch').mockResolvedValue(
        new Response(
          ndjsonBody([
            JSON.stringify({ type: 'sources', text: JSON.stringify(['llm:mock']) }),
            JSON.stringify({ type: 'content', text: 'Catalog service ' }),
            JSON.stringify({ type: 'content', text: 'was migrated.' }),
          ]),
          { status: 200 },
        ),
      );

      const deltas: string[] = [];
      const res = await submitMigrationQuery(
        { query: 'Tell me about catalog', stepId: 'step-06' },
        { ...noopCallbacks, onDelta: (t) => deltas.push(t) },
      );

      expect(res.answer).toBe('Catalog service was migrated.');
      expect(deltas).toEqual(['Catalog service ', 'was migrated.']);
      expect(res.stepId).toBe('step-06');
      expect(res.evidence).toEqual([]);
    });

    it('streams thinking deltas and reports them in the response', async () => {
      vi.spyOn(globalThis, 'fetch').mockResolvedValue(
        new Response(
          ndjsonBody([
            JSON.stringify({ type: 'sources', text: JSON.stringify(['llm:mock']) }),
            JSON.stringify({ type: 'thinking', text: 'Let me' }),
            JSON.stringify({ type: 'thinking', text: ' check' }),
            JSON.stringify({ type: 'content', text: 'Yes.' }),
          ]),
          { status: 200 },
        ),
      );

      const thinking: string[] = [];
      const deltas: string[] = [];
      const res = await submitMigrationQuery(
        { query: 'anything', stepId: 'step-06' },
        { onThinking: (t) => thinking.push(t), onDelta: (t) => deltas.push(t) },
      );

      expect(thinking).toEqual(['Let me', ' check']);
      expect(deltas).toEqual(['Yes.']);
      expect(res.thinking).toBe('Let me check');
    });

    it('validates evidence and preserves distinct symbols sharing a pinned URL in stream order', async () => {
      const position = {
        stage: 'step-06',
        repoId: 'legacy-example-catalog-service',
        path: 'src/main/java/com/ibm/catalog/CategoryResource.java',
        commitSha: '474422cf156eb9bcce4267578b089a15edcc3733',
        startLine: 17,
        endLine: 17,
      };
      const validUrl = `https://github.com/legacy-modernization-example/${position.repoId}/blob/${position.commitSha}/${position.path}#L17-L17`;
      const validItem = {
        position,
        githubUrl: validUrl,
        fragment: '@Path("/CustomerOrderServicesWeb/jaxrs/Category")',
        symbol: {
          snapshotId: 'catalog-snapshot',
          observationId: 'category-resource',
          name: 'CategoryResource',
          kind: 'class',
          sourceStatus: 'source_backed',
        },
      };
      const secondItem = {
        ...validItem,
        symbol: {
          ...validItem.symbol,
          observationId: 'list-categories',
          name: 'listCategories',
          kind: 'method',
        },
      };
      const fragmentOnly = { position, githubUrl: validUrl, fragment: validItem.fragment };

      vi.spyOn(globalThis, 'fetch').mockResolvedValue(
        new Response(
          ndjsonBody([
            JSON.stringify({
              type: 'evidence',
              text: JSON.stringify([
                validItem,
                validItem,
                fragmentOnly,
                fragmentOnly,
                secondItem,
                {
                  ...validItem,
                  position: { ...position, startColumn: -1 },
                  symbol: { ...validItem.symbol, observationId: 'invalid-column' },
                },
                { ...validItem, githubUrl: validUrl.replace('github.com', 'evil.example.com') },
                { ...validItem, position: { ...position, commitSha: 'not-a-sha' } },
                { ...validItem, githubUrl: validUrl.replace('#L17-L17', '#L99-L99') },
              ]),
            }),
            JSON.stringify({
              type: 'evidence',
              text: JSON.stringify([
                {
                  ...validItem,
                  position: { ...position, extra: true },
                  symbol: { ...validItem.symbol, githubUrl: 'https://example.com' },
                },
                fragmentOnly,
              ]),
            }),
            JSON.stringify({ type: 'content', text: 'Found it.' }),
          ]),
          { status: 200 },
        ),
      );

      const res = await submitMigrationQuery(
        { query: 'Where is CategoryResource?', stepId: 'step-06' },
        noopCallbacks,
      );

      expect(res.evidence).toEqual([validItem, fragmentOnly, secondItem]);
    });

    it('flushes a trailing NDJSON line at EOF without a trailing newline', async () => {
      vi.spyOn(globalThis, 'fetch').mockResolvedValue(
        new Response(
          ndjsonBody(
            [
              JSON.stringify({ type: 'content', text: 'First ' }),
              JSON.stringify({ type: 'content', text: 'Second' }),
            ],
            false,
          ),
          { status: 200 },
        ),
      );

      const deltas: string[] = [];
      const res = await submitMigrationQuery(
        { query: 'EOF flush', stepId: 'step-06' },
        { ...noopCallbacks, onDelta: (t) => deltas.push(t) },
      );

      expect(deltas).toEqual(['First ', 'Second']);
      expect(res.answer).toBe('First Second');
    });

    it('throws a visible error on an error stream event', async () => {
      vi.spyOn(globalThis, 'fetch').mockResolvedValue(
        new Response(
          ndjsonBody([
            JSON.stringify({ type: 'sources', text: JSON.stringify([]) }),
            JSON.stringify({ type: 'error', text: 'LLM provider request failed' }),
          ]),
          { status: 200 },
        ),
      );

      await expect(
        submitMigrationQuery({ query: 'anything', stepId: 'step-06' }, noopCallbacks),
      ).rejects.toThrow('LLM provider request failed');
    });

    it('rejects malformed NDJSON stream events at the API boundary', async () => {
      vi.spyOn(globalThis, 'fetch').mockResolvedValue(
        new Response(ndjsonBody([JSON.stringify({ type: 'content', text: 42 })]), {
          status: 200,
        }),
      );

      await expect(
        submitMigrationQuery({ query: 'malformed-event', stepId: 'step-06' }, noopCallbacks),
      ).rejects.toThrow('Backend returned an invalid stream event.');
    });

    it('throws on empty answers and missing response bodies', async () => {
      vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
        new Response(ndjsonBody([JSON.stringify({ type: 'thinking', text: 'Only thinking' })]), {
          status: 200,
        }),
      );
      await expect(
        submitMigrationQuery({ query: 'empty', stepId: 'step-06' }, noopCallbacks),
      ).rejects.toThrow('Backend returned an empty answer.');

      vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(new Response(null, { status: 200 }));
      await expect(
        submitMigrationQuery({ query: 'no-body', stepId: 'step-06' }, noopCallbacks),
      ).rejects.toThrow('Backend returned no response body.');
    });

    it('throws an unreachable-backend error with cause when the backend is offline', async () => {
      const cause = new TypeError('Failed to fetch');
      vi.spyOn(globalThis, 'fetch').mockRejectedValue(cause);

      let caught: unknown;
      try {
        await submitMigrationQuery(
          { query: 'Which parts are decommissioned?', stepId: 'step-06' },
          noopCallbacks,
        );
      } catch (err) {
        caught = err;
      }

      expect(caught).toBeInstanceOf(Error);
      expect((caught as Error).message).toBe(BACKEND_UNREACHABLE_MESSAGE);
      expect((caught as Error).cause).toBe(cause);
    });

    it('throws ApiError for string, {code, message}, and 422 validation error responses', async () => {
      vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
        new Response(JSON.stringify({ detail: 'LLM provider request failed' }), { status: 502 }),
      );
      await expect(
        submitMigrationQuery({ query: 'a', stepId: 'step-06' }, noopCallbacks),
      ).rejects.toThrow('Backend returned HTTP 502: LLM provider request failed');

      vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
        new Response(
          JSON.stringify({ detail: { code: 'commit_sha_mismatch', message: 'Stale revision' } }),
          { status: 404 },
        ),
      );
      let codeErr: unknown;
      try {
        await submitMigrationQuery({ query: 'b', stepId: 'step-06' }, noopCallbacks);
      } catch (err) {
        codeErr = err;
      }
      expect(codeErr).toBeInstanceOf(ApiError);
      expect((codeErr as ApiError).code).toBe('commit_sha_mismatch');
      expect((codeErr as ApiError).message).toBe('Backend returned HTTP 404: Stale revision');

      vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            detail: [{ loc: ['body', 'query'], msg: 'String should have at least 1 character' }],
          }),
          { status: 422 },
        ),
      );
      await expect(
        submitMigrationQuery({ query: '', stepId: 'step-06' }, noopCallbacks),
      ).rejects.toThrow('Backend returned HTTP 422: body.query: String should have at least 1 character');
    });

    it('propagates AbortError untouched during fetch', async () => {
      const abortErr = new DOMException('Aborted', 'AbortError');
      vi.spyOn(globalThis, 'fetch').mockRejectedValue(abortErr);

      const controller = new AbortController();
      controller.abort();

      let caught: unknown;
      try {
        await submitMigrationQuery(
          { query: 'cancelled', stepId: 'step-06' },
          noopCallbacks,
          controller.signal,
        );
      } catch (err) {
        caught = err;
      }

      expect(caught).toBe(abortErr);
      expect(caught).toBeInstanceOf(DOMException);
      expect((caught as DOMException).name).toBe('AbortError');
    });

    it('propagates AbortError untouched during mid-stream reader.read()', async () => {
      const encoder = new TextEncoder();
      const abortErr = new DOMException('Stream aborted', 'AbortError');
      const controller = new AbortController();

      vi.spyOn(globalThis, 'fetch').mockImplementation((_input, init) => {
        const stream = new ReadableStream<Uint8Array>({
          start(streamController) {
            streamController.enqueue(
              encoder.encode(`${JSON.stringify({ type: 'content', text: 'Partial ' })}\n`),
            );
            init?.signal?.addEventListener('abort', () => {
              streamController.error(abortErr);
            });
          },
        });
        return Promise.resolve(new Response(stream, { status: 200 }));
      });

      const deltas: string[] = [];
      const pending = submitMigrationQuery(
        { query: 'mid-stream abort', stepId: 'step-06' },
        {
          onThinking: () => {},
          onDelta: (text) => {
            deltas.push(text);
            controller.abort();
          },
        },
        controller.signal,
      );

      let caught: unknown;
      try {
        await pending;
      } catch (err) {
        caught = err;
      }

      expect(deltas).toEqual(['Partial ']);
      expect(caught).toBe(abortErr);
      expect(caught).toBeInstanceOf(DOMException);
      expect((caught as DOMException).name).toBe('AbortError');
    });
  });
});
