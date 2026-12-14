import type { QueryRequest, QueryResponse, SourceEvidence, SourceSpan, SymbolNeighbor, SymbolSummary } from '../types/chat';
import { apiUrl, fetchBackend, fetchJson, isRecord } from './http';
import { INITIAL_SUGGESTIONS } from './mockData';

export interface HealthStatus {
  backendAvailable: boolean;
  model: string;
  message: string;
}

export async function checkBackendHealth(): Promise<HealthStatus> {
  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), 2500);

  try {
    const res = await fetch(apiUrl('/health'), { signal: controller.signal });

    if (res.ok) {
      const data: unknown = await res.json();
      if (isRecord(data)) {
        const service = typeof data.service === 'string' ? data.service : 'sunsettracker';
        const version = typeof data.version === 'string' ? data.version : '0.2.0';
        const model = typeof data.model === 'string' ? data.model : 'unknown';
        return {
          backendAvailable: true,
          model,
          message: `FastAPI Backend Connected (${service} v${version})`,
        };
      }
    }
  } catch {
    // Expected during standalone development before backend is running
  } finally {
    clearTimeout(timeoutId);
  }

  return {
    backendAvailable: false,
    model: 'none',
    message: 'Standalone / Mock Mode (Backend Offline)',
  };
}

function isSourceSpan(value: unknown): value is SourceSpan {
  return isRecord(value) &&
    typeof value.repoId === 'string' && !!value.repoId &&
    typeof value.path === 'string' && !!value.path &&
    typeof value.commitSha === 'string' && /^(?:[0-9a-f]{40}|[0-9a-f]{64})$/.test(value.commitSha) &&
    typeof value.startLine === 'number' && Number.isSafeInteger(value.startLine) && value.startLine >= 1 &&
    typeof value.endLine === 'number' && Number.isSafeInteger(value.endLine) && value.endLine >= value.startLine;
}

export function pinnedGithubUrl(githubUrl: unknown, position?: SourceSpan): string | undefined {
  if (typeof githubUrl !== 'string' || !position) return;
  try {
    const url = new URL(githubUrl);
    const [, owner, ...file] = decodeURIComponent(url.pathname).split('/');
    const expectedFile = `${position.repoId}/blob/${position.commitSha}/${position.path}`;
    const start = `#L${position.startLine}`;
    const range = `${start}-L${position.endLine}`;
    if (
      url.origin !== 'https://github.com' || url.username || url.password || !owner ||
      file.join('/') !== expectedFile ||
      (url.hash !== range && !(position.startLine === position.endLine && url.hash === start))
    ) return;
    return url.href;
  } catch {
    return undefined;
  }
}

function isSymbolSummary(value: unknown): value is SymbolSummary {
  return isRecord(value) &&
    typeof value.snapshotId === 'string' && !!value.snapshotId &&
    typeof value.observationId === 'string' && !!value.observationId &&
    typeof value.name === 'string' && typeof value.kind === 'string' &&
    (value.sourceStatus === 'source_backed' || value.sourceStatus === 'external' || value.sourceStatus === 'unresolved') &&
    (value.repoId === undefined || typeof value.repoId === 'string') &&
    (value.sourceSpan === undefined || isSourceSpan(value.sourceSpan)) &&
    (value.githubUrl === undefined || typeof value.githubUrl === 'string');
}

function readEvidence(text: string): SourceEvidence[] {
  const fragments: unknown = JSON.parse(text);
  if (!Array.isArray(fragments)) return [];

  const evidence: SourceEvidence[] = [];
  for (const item of fragments) {
    if (!isRecord(item) || !isRecord(item.position) || typeof item.fragment !== 'string') continue;
    const rawPosition = item.position;
    if (!isSourceSpan(rawPosition)) continue;
    const githubUrl = pinnedGithubUrl(item.githubUrl, rawPosition);
    if (!githubUrl) continue;

    const position: SourceEvidence['position'] = { ...rawPosition };
    if (typeof position.stage !== 'string') delete position.stage;
    const entry: SourceEvidence = { position, githubUrl, fragment: item.fragment };
    if (isSymbolSummary(item.symbol)) entry.symbol = item.symbol;
    evidence.push(entry);
  }
  return evidence;
}

function isSymbolNeighbor(value: unknown): value is SymbolNeighbor {
  return isRecord(value) && isSymbolSummary(value.symbol) && Array.isArray(value.relationships) &&
    value.relationships.every((relationship: unknown) =>
      isRecord(relationship) && typeof relationship.type === 'string' &&
      (relationship.direction === 'incoming' || relationship.direction === 'outgoing') &&
      typeof relationship.label === 'string',
    );
}

export function getSymbolNeighbors(snapshotId: string, observationId: string, signal: AbortSignal) {
  const path = `graph/snapshots/${encodeURIComponent(snapshotId)}/observations/${encodeURIComponent(observationId)}/neighbors`;
  return fetchJson(path, (payload) => {
    if (!isRecord(payload) || !isSymbolSummary(payload.symbol) ||
      !Array.isArray(payload.neighbors) || !payload.neighbors.every(isSymbolNeighbor)) {
      throw new Error('Backend returned invalid symbol relationships.');
    }
    return { symbol: payload.symbol, neighbors: payload.neighbors };
  }, { signal });
}

function parseStreamEvent(line: string): { type: string; text: string } {
  const parsed: unknown = JSON.parse(line);
  if (!isRecord(parsed) || typeof parsed.type !== 'string' || typeof parsed.text !== 'string') {
    throw new Error('Backend returned an invalid stream event.');
  }
  return { type: parsed.type, text: parsed.text };
}

export interface StreamCallbacks {
  onThinking: (text: string) => void;
  onDelta: (text: string) => void;
}

/**
 * Submit a migration query and stream the answer.
 *
 * The backend answers with newline-delimited JSON. An optional `evidence`
 * event carries a JSON array of backend SourceFragment objects in `text`.
 * Legacy `sources` events carry model labels. Text and reasoning deltas are forwarded as they
 * arrive; the returned promise resolves with the complete
 * response once the stream ends, and rejects on connection or LLM errors.
 */
export async function submitMigrationQuery(
  req: QueryRequest,
  callbacks: StreamCallbacks,
  signal?: AbortSignal,
): Promise<QueryResponse> {
  const startTime = Date.now();
  const stepId = req.stepId || 'step-06';

  const res = await fetchBackend('/chat', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      query: req.query,
      step_id: stepId,
    }),
    signal,
  });

  if (!res.body) {
    throw new Error('Backend returned no response body.');
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let answer = '';
  let thinking = '';
  let buffer = '';
  const evidence: SourceEvidence[] = [];

  const handleLine = (line: string) => {
    if (!line.trim()) return;
    const event = parseStreamEvent(line);
    if (event.type === 'content') {
      answer += event.text;
      callbacks.onDelta(event.text);
    } else if (event.type === 'thinking') {
      thinking += event.text;
      callbacks.onThinking(event.text);
    } else if (event.type === 'evidence') {
      for (const entry of readEvidence(event.text)) evidence.push(entry);
    } else if (event.type === 'error') {
      throw new Error(event.text);
    }
  };

  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) {
        buffer += decoder.decode();
        for (const trailingLine of buffer.split('\n')) {
          handleLine(trailingLine);
        }
        break;
      }
      buffer += decoder.decode(value, { stream: true });

      const lines = buffer.split('\n');
      buffer = lines.pop() ?? '';
      for (const line of lines) {
        handleLine(line);
      }
    }
  } finally {
    try {
      reader.releaseLock();
    } catch {
      // Ignore if stream lock is already released
    }
  }

  if (!answer) {
    throw new Error('Backend returned an empty answer.');
  }

  const elapsed = Date.now() - startTime;

  return {
    answer,
    thinking: thinking || undefined,
    evidence,
    stepId,
    executionTimeMs: elapsed,
    suggestedNextQueries: INITIAL_SUGGESTIONS,
  };
}
