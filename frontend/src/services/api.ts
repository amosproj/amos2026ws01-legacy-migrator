import type { QueryRequest, QueryResponse, SourceEvidence } from '../types/chat';
import { evidenceKey, readEvidence, readNeighbors } from './chatEvidence';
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

export function getSymbolNeighbors(snapshotId: string, observationId: string, signal: AbortSignal) {
  const path = `graph/snapshots/${encodeURIComponent(snapshotId)}/observations/${encodeURIComponent(observationId)}/neighbors`;
  return fetchJson(path, readNeighbors, { signal });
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
  const evidence = new Map<string, SourceEvidence>();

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
      for (const entry of readEvidence(event.text)) evidence.set(evidenceKey(entry), entry);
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
    evidence: [...evidence.values()],
    stepId,
    executionTimeMs: elapsed,
    suggestedNextQueries: INITIAL_SUGGESTIONS,
  };
}
