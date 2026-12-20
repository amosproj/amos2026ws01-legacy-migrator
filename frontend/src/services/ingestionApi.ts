import { fetchJson, isRecord } from './http';

export type IngestionJobStatus = 'idle' | 'running' | 'success' | 'failed';

export interface IngestionStatus {
  status: IngestionJobStatus;
  stepId: string | null;
  snapshotId: string | null;
  entityCount: number | null;
  relationshipCount: number | null;
  error: string | null;
}

function isIngestionJobStatus(value: unknown): value is IngestionJobStatus {
  return value === 'idle' || value === 'running' || value === 'success' || value === 'failed';
}

function parseStages(payload: unknown): string[] {
  if (
    !isRecord(payload) ||
    !Array.isArray(payload.stages) ||
    !payload.stages.every((stage) => typeof stage === 'string' && /^step-[a-z0-9-]+$/.test(stage))
  ) {
    throw new Error('Backend returned an invalid ingestion stage list.');
  }
  return payload.stages;
}

function optionalString(value: unknown): string | null {
  if (value === null || typeof value === 'string') return value;
  throw new Error('Backend returned an invalid ingestion status.');
}

function optionalCount(value: unknown): number | null {
  if (value === null) return null;
  if (typeof value === 'number' && Number.isSafeInteger(value) && value >= 0) return value;
  throw new Error('Backend returned an invalid ingestion status.');
}

function parseStatus(payload: unknown): IngestionStatus {
  if (!isRecord(payload) || !isIngestionJobStatus(payload.status)) {
    throw new Error('Backend returned an invalid ingestion status.');
  }

  return {
    status: payload.status,
    stepId: optionalString(payload.stepId),
    snapshotId: optionalString(payload.snapshotId),
    entityCount: optionalCount(payload.entityCount),
    relationshipCount: optionalCount(payload.relationshipCount),
    error: optionalString(payload.error),
  };
}

export function getIngestionStages(): Promise<string[]> {
  return fetchJson('/ingestion/stages', parseStages);
}

export function getIngestionStatus(): Promise<IngestionStatus> {
  return fetchJson('/ingestion', parseStatus);
}

export function startIngestion(stepId: string): Promise<IngestionStatus> {
  return fetchJson('/ingestion', parseStatus, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ stepId }),
  });
}
