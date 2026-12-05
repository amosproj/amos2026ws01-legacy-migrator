import { QueryRequest, QueryResponse, SourceEvidence } from '../types/chat';
import { apiUrl, fetchBackend } from './http';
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
      if (typeof data === 'object' && data !== null && !Array.isArray(data)) {
        const record = data as Record<string, unknown>;
        const service = typeof record.service === 'string' ? record.service : 'sunsettracker';
        const version = typeof record.version === 'string' ? record.version : '0.2.0';
        const model = typeof record.model === 'string' ? record.model : 'unknown';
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

function readEvidence(text: string): SourceEvidence[] {
  const fragments: SourceEvidence[] = JSON.parse(text);
  if (!Array.isArray(fragments)) return [];

  const byUrl = new Map<string, SourceEvidence>();
  for (const item of fragments) {
    const position = item?.position;
    if (
      !position || typeof item.githubUrl !== 'string' || typeof item.fragment !== 'string' ||
      typeof position.repoId !== 'string' || !position.repoId ||
      typeof position.path !== 'string' || !position.path ||
      typeof position.commitSha !== 'string' || !/^(?:[0-9a-f]{40}|[0-9a-f]{64})$/.test(position.commitSha) ||
      !Number.isSafeInteger(position.startLine) || position.startLine < 1 ||
      !Number.isSafeInteger(position.endLine) || position.endLine < position.startLine
    ) continue;

    try {
      const url = new URL(item.githubUrl);
      const [, owner, ...file] = decodeURIComponent(url.pathname).split('/');
      const expectedFile = `${position.repoId}/blob/${position.commitSha}/${position.path}`;
      const start = `#L${position.startLine}`;
      const range = `${start}-L${position.endLine}`;
      if (
        url.origin !== 'https://github.com' || url.username || url.password || !owner ||
        file.join('/') !== expectedFile ||
        (url.hash !== range && !(position.startLine === position.endLine && url.hash === start))
      ) continue;
      byUrl.set(url.href, { ...item, githubUrl: url.href });
    } catch {
      // A malformed source link is not evidence the reader can open.
    }
  }
  return [...byUrl.values()];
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
  let evidence: SourceEvidence[] = [];

  const handleLine = (line: string) => {
    if (!line.trim()) return;
    const event = JSON.parse(line) as { type: string; text: string };
    if (event.type === 'content') {
      answer += event.text;
      callbacks.onDelta(event.text);
    } else if (event.type === 'thinking') {
      thinking += event.text;
      callbacks.onThinking(event.text);
    } else if (event.type === 'evidence') {
      evidence = readEvidence(event.text);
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
