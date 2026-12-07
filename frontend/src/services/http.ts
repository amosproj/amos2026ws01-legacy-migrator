/** Shared backend URL resolution, HTTP error parsing, and typesafe fetch helpers. */

export const BACKEND_UNREACHABLE_MESSAGE =
  'Backend unreachable. Is the backend running on port 8000?';

export type AbortError = (DOMException | Error) & { readonly name: 'AbortError' };
export type JsonParser<T> = (payload: unknown) => T;

/** Narrow an unknown value to a plain key-value record. */
export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

/** Resolve the `/api` base URL from `VITE_BACKEND_URL`, stripping trailing slashes. */
export function buildApiBaseUrl(backendUrl?: string): string {
  const origin = (backendUrl ?? '').trim().replace(/\/+$/, '');
  return origin ? `${origin}/api` : '/api';
}

// In dev/preview, VITE_BACKEND_URL is unset so requests stay relative to `/api` for the Vite proxy.
export const API_BASE_URL = buildApiBaseUrl(import.meta.env.VITE_BACKEND_URL);

/** Build a backend API URL from a relative endpoint path. */
export function apiUrl(path: string, baseUrl: string = API_BASE_URL): string {
  const normalizedPath = path.replace(/^\/+/, '');
  return normalizedPath ? `${baseUrl}/${normalizedPath}` : baseUrl;
}

/** Type guard returning true when `error` represents an aborted fetch or stream read. */
export function isAbortError(error: unknown): error is AbortError {
  return (error instanceof DOMException || error instanceof Error) && error.name === 'AbortError';
}

/** Typed HTTP error carrying status code, extracted detail, and optional backend error code. */
export class ApiError extends Error {
  readonly status: number;
  readonly detail: string;
  readonly code?: string;

  constructor(status: number, detail = '', code?: string) {
    super(detail ? `Backend returned HTTP ${status}: ${detail}` : `Backend returned HTTP ${status}`);
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail;
    this.code = code;
  }
}

function formatValidationEntry(entry: unknown): string {
  if (!isRecord(entry)) {
    return '';
  }
  const msg = typeof entry.msg === 'string' ? entry.msg.trim() : '';
  if (!msg) {
    return '';
  }
  const loc = Array.isArray(entry.loc)
    ? entry.loc
        .filter((part): part is string | number => typeof part === 'string' || typeof part === 'number')
        .map(String)
        .join('.')
    : '';
  return loc ? `${loc}: ${msg}` : msg;
}

/** Extract FastAPI error payloads (string, `{code, message}`, or 422 arrays) into an `ApiError`. */
export async function parseApiError(response: Response): Promise<ApiError> {
  let rawBody: string;
  try {
    rawBody = (await response.text()).trim();
  } catch (error: unknown) {
    if (isAbortError(error)) {
      throw error;
    }
    return new ApiError(response.status);
  }
  if (!rawBody) {
    return new ApiError(response.status);
  }

  let parsed: unknown;
  try {
    parsed = JSON.parse(rawBody);
  } catch {
    return new ApiError(response.status);
  }

  if (!isRecord(parsed)) {
    return new ApiError(response.status);
  }

  const { detail } = parsed;
  if (typeof detail === 'string') {
    return new ApiError(response.status, detail.trim());
  }

  if (Array.isArray(detail)) {
    const formatted = detail.map(formatValidationEntry).filter(Boolean).join('; ');
    return new ApiError(response.status, formatted);
  }

  if (isRecord(detail)) {
    const code = typeof detail.code === 'string' && detail.code.trim() ? detail.code.trim() : undefined;
    const message = typeof detail.message === 'string' ? detail.message.trim() : '';
    return new ApiError(response.status, message, code);
  }

  return new ApiError(response.status);
}

/** Perform a backend fetch request, wrapping network errors and throwing `ApiError` on non-2xx. */
export async function fetchBackend(path: string, init?: RequestInit): Promise<Response> {
  let response: Response;
  try {
    response = await fetch(apiUrl(path), init);
  } catch (error: unknown) {
    if (isAbortError(error)) {
      throw error;
    }
    throw new Error(BACKEND_UNREACHABLE_MESSAGE, { cause: error });
  }

  if (!response.ok) {
    throw await parseApiError(response);
  }

  return response;
}

/** Fetch a backend endpoint, parse its JSON body safely, and narrow it with `parse`. */
export async function fetchJson<T>(
  path: string,
  parse: JsonParser<T>,
  init?: RequestInit,
): Promise<T> {
  const response = await fetchBackend(path, init);
  let payload: unknown;
  try {
    payload = await response.json();
  } catch (error: unknown) {
    if (isAbortError(error)) {
      throw error;
    }
    throw new Error('Backend returned invalid JSON.', { cause: error });
  }
  return parse(payload);
}
