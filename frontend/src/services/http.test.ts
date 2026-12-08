import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  API_BASE_URL,
  ApiError,
  BACKEND_UNREACHABLE_MESSAGE,
  apiUrl,
  buildApiBaseUrl,
  fetchBackend,
  fetchJson,
  isAbortError,
  isRecord,
  parseApiError,
} from './http';

describe('http service helpers', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllEnvs();
    vi.resetModules();
  });

  describe('buildApiBaseUrl and apiUrl', () => {
    it('defaults to relative /api when VITE_BACKEND_URL is unset or blank', () => {
      expect(buildApiBaseUrl(undefined)).toBe('/api');
      expect(buildApiBaseUrl('')).toBe('/api');
      expect(buildApiBaseUrl('   ')).toBe('/api');
      expect(API_BASE_URL).toBe('/api');
    });

    it('normalizes trailing slashes from configured backend origins', () => {
      expect(buildApiBaseUrl('http://localhost:8000')).toBe('http://localhost:8000/api');
      expect(buildApiBaseUrl('http://localhost:8000/')).toBe('http://localhost:8000/api');
      expect(buildApiBaseUrl('  http://localhost:8000///  ')).toBe('http://localhost:8000/api');
    });

    it('reads VITE_BACKEND_URL from import.meta.env with trailing slashes stripped', async () => {
      vi.stubEnv('VITE_BACKEND_URL', 'http://localhost:8000///');
      vi.resetModules();
      const reloaded = await import('./http');
      expect(reloaded.API_BASE_URL).toBe('http://localhost:8000/api');
      expect(reloaded.apiUrl('/health')).toBe('http://localhost:8000/api/health');
    });

    it('normalizes leading slashes when building endpoint URLs', () => {
      expect(apiUrl('/chat')).toBe('/api/chat');
      expect(apiUrl('chat')).toBe('/api/chat');
      expect(apiUrl('///repositories', 'http://localhost:8000/api')).toBe(
        'http://localhost:8000/api/repositories',
      );
    });
  });

  describe('parseApiError', () => {
    it('extracts string detail payloads', async () => {
      const response = new Response(JSON.stringify({ detail: 'GitHub token is missing.' }), {
        status: 401,
      });

      const error = await parseApiError(response);
      expect(error).toBeInstanceOf(ApiError);
      expect(error.status).toBe(401);
      expect(error.detail).toBe('GitHub token is missing.');
      expect(error.code).toBeUndefined();
      expect(error.message).toBe('Backend returned HTTP 401: GitHub token is missing.');
    });

    it('extracts {code, message} detail objects', async () => {
      const response = new Response(
        JSON.stringify({
          detail: { code: 'commit_sha_mismatch', message: 'Stale commit SHA' },
        }),
        { status: 404 },
      );

      const error = await parseApiError(response);
      expect(error).toBeInstanceOf(ApiError);
      expect(error.status).toBe(404);
      expect(error.code).toBe('commit_sha_mismatch');
      expect(error.detail).toBe('Stale commit SHA');
      expect(error.message).toBe('Backend returned HTTP 404: Stale commit SHA');
    });

    it('formats FastAPI 422 validation arrays', async () => {
      const response = new Response(
        JSON.stringify({
          detail: [
            { loc: ['body', 'query'], msg: 'Field required', type: 'missing' },
            { loc: [], msg: 'Invalid payload' },
          ],
        }),
        { status: 422 },
      );

      const error = await parseApiError(response);
      expect(error).toBeInstanceOf(ApiError);
      expect(error.status).toBe(422);
      expect(error.detail).toBe('body.query: Field required; Invalid payload');
      expect(error.message).toBe('Backend returned HTTP 422: body.query: Field required; Invalid payload');
    });

    it('falls back cleanly on plain text, HTML, and empty error bodies', async () => {
      const plain = await parseApiError(new Response('Internal Server Error', { status: 500 }));
      expect(plain.status).toBe(500);
      expect(plain.detail).toBe('');
      expect(plain.message).toBe('Backend returned HTTP 500');

      const html = await parseApiError(
        new Response('<html><body>502 Bad Gateway</body></html>', { status: 502 }),
      );
      expect(html.status).toBe(502);
      expect(html.detail).toBe('');
      expect(html.message).toBe('Backend returned HTTP 502');

      const empty = await parseApiError(new Response('', { status: 503 }));
      expect(empty.status).toBe(503);
      expect(empty.detail).toBe('');
      expect(empty.message).toBe('Backend returned HTTP 503');
    });

    it('rethrows AbortError untouched and falls back to status-only ApiError on broken error-body streams', async () => {
      const encoder = new TextEncoder();
      const abortErr = new DOMException('Error body read aborted', 'AbortError');
      const controller = new AbortController();

      vi.spyOn(globalThis, 'fetch').mockImplementationOnce((_input, init) => {
        const stream = new ReadableStream<Uint8Array>({
          start(streamController) {
            streamController.enqueue(encoder.encode('{"detail":'));
            init?.signal?.addEventListener('abort', () => {
              streamController.error(abortErr);
            });
          },
        });
        return Promise.resolve(new Response(stream, { status: 502 }));
      });

      const abortedRequest = fetchBackend('/error-aborted', { signal: controller.signal });
      controller.abort();
      await expect(abortedRequest).rejects.toBe(abortErr);

      const brokenStream = new ReadableStream<Uint8Array>({
        start(streamController) {
          streamController.enqueue(encoder.encode('{"detail":'));
          streamController.error(new TypeError('network stream reset'));
        },
      });
      vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
        new Response(brokenStream, { status: 502 }),
      );

      let caught: unknown;
      try {
        await fetchBackend('/error-broken-stream');
      } catch (err) {
        caught = err;
      }
      expect(caught).toBeInstanceOf(ApiError);
      expect((caught as ApiError).status).toBe(502);
      expect((caught as ApiError).detail).toBe('');
      expect((caught as ApiError).message).toBe('Backend returned HTTP 502');
    });
  });

  describe('fetchBackend and fetchJson', () => {
    it('requests the resolved API URL and returns the response on 2xx', async () => {
      const fetchSpy = vi
        .spyOn(globalThis, 'fetch')
        .mockResolvedValue(new Response('ok', { status: 200 }));

      const response = await fetchBackend('/x', { method: 'GET' });
      expect(fetchSpy).toHaveBeenCalledWith('/api/x', { method: 'GET' });
      await expect(response.text()).resolves.toBe('ok');
    });

    it('wraps network errors with BACKEND_UNREACHABLE_MESSAGE and preserves cause', async () => {
      const networkCause = new TypeError('Failed to fetch');
      vi.spyOn(globalThis, 'fetch').mockRejectedValue(networkCause);

      let caught: unknown;
      try {
        await fetchBackend('/x');
      } catch (err) {
        caught = err;
      }

      expect(caught).toBeInstanceOf(Error);
      expect((caught as Error).message).toBe(BACKEND_UNREACHABLE_MESSAGE);
      expect((caught as Error).cause).toBe(networkCause);
    });

    it('rethrows AbortError untouched without wrapping', async () => {
      const abortErr = new DOMException('Aborted', 'AbortError');
      vi.spyOn(globalThis, 'fetch').mockRejectedValue(abortErr);

      await expect(fetchBackend('/x')).rejects.toBe(abortErr);
    });

    it('throws ApiError on non-2xx responses', async () => {
      vi.spyOn(globalThis, 'fetch').mockResolvedValue(
        new Response(JSON.stringify({ detail: { code: 'bad_req', message: 'Bad input' } }), {
          status: 400,
        }),
      );

      let caught: unknown;
      try {
        await fetchBackend('/x');
      } catch (err) {
        caught = err;
      }

      expect(caught).toBeInstanceOf(ApiError);
      expect((caught as ApiError).status).toBe(400);
      expect((caught as ApiError).detail).toBe('Bad input');
      expect((caught as ApiError).code).toBe('bad_req');
    });

    it('parses and narrows JSON in fetchJson and throws on invalid JSON or parser rejection', async () => {
      const parseOkFlag = (payload: unknown): { ok: boolean } => {
        if (!isRecord(payload) || typeof payload.ok !== 'boolean') {
          throw new Error('Unexpected payload shape.');
        }
        return { ok: payload.ok };
      };

      vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
        new Response(JSON.stringify({ ok: true }), { status: 200 }),
      );
      const parsed: { ok: boolean } = await fetchJson('/ok', parseOkFlag);
      expect(parsed).toEqual({ ok: true });

      vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
        new Response(JSON.stringify({ ok: 'nope' }), { status: 200 }),
      );
      await expect(fetchJson('/bad-shape', parseOkFlag)).rejects.toThrow(
        'Unexpected payload shape.',
      );

      vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
        new Response('not-json', { status: 200 }),
      );
      await expect(fetchJson('/bad-json', parseOkFlag)).rejects.toThrow(
        'Backend returned invalid JSON.',
      );
    });

    it('rethrows AbortError untouched when response.json() is aborted mid-body', async () => {
      const encoder = new TextEncoder();
      const abortErr = new DOMException('Body read aborted', 'AbortError');
      const controller = new AbortController();

      vi.spyOn(globalThis, 'fetch').mockImplementation((_input, init) => {
        const stream = new ReadableStream<Uint8Array>({
          start(streamController) {
            streamController.enqueue(encoder.encode('{"ok":'));
            init?.signal?.addEventListener('abort', () => {
              streamController.error(abortErr);
            });
          },
        });
        return Promise.resolve(new Response(stream, { status: 200 }));
      });

      const pending = fetchJson('/partial', (payload) => payload, { signal: controller.signal });
      controller.abort();

      await expect(pending).rejects.toBe(abortErr);
    });
  });

  describe('isAbortError', () => {
    it('identifies DOMException and Error AbortError instances', () => {
      expect(isAbortError(new DOMException('Aborted', 'AbortError'))).toBe(true);
      const err = new Error('Aborted');
      err.name = 'AbortError';
      expect(isAbortError(err)).toBe(true);
    });

    it('rejects non-abort errors and plain objects', () => {
      expect(isAbortError(new Error('Other'))).toBe(false);
      expect(isAbortError(new DOMException('Timeout', 'TimeoutError'))).toBe(false);
      expect(isAbortError(null)).toBe(false);
      expect(isAbortError('AbortError')).toBe(false);
      expect(isAbortError({ name: 'AbortError' })).toBe(false);
    });
  });
});
