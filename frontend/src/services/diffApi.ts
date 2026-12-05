import {
  DiffExplanation,
  DiffFile,
  DiffRequest,
  Repository,
  RepositoryProvider,
} from '../types/diff';
import { fetchJson } from './http';

const INVALID_REPOSITORY_LIST_MESSAGE = 'The repository service returned an invalid list.';
const INVALID_EXPLANATION_MESSAGE = 'The comparison service returned an invalid explanation.';

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function isNonEmptyString(value: unknown): value is string {
  return typeof value === 'string' && value.trim().length > 0;
}

function isProvider(value: unknown): value is RepositoryProvider {
  return value === 'github' || value === 'gitlab' || value === 'bitbucket';
}

function isNonNegativeInteger(value: unknown): value is number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0;
}

function parseRepository(raw: unknown): Repository {
  if (!isRecord(raw)) {
    throw new Error(INVALID_REPOSITORY_LIST_MESSAGE);
  }

  let id: string;
  if (typeof raw.id === 'number' && Number.isFinite(raw.id)) {
    id = String(raw.id);
  } else if (isNonEmptyString(raw.id)) {
    id = raw.id.trim();
  } else {
    throw new Error(INVALID_REPOSITORY_LIST_MESSAGE);
  }

  if (!isProvider(raw.provider) || !isNonEmptyString(raw.fullName) || !isNonEmptyString(raw.defaultBranch)) {
    throw new Error(INVALID_REPOSITORY_LIST_MESSAGE);
  }

  let branches: string[];
  if (raw.branches === undefined || raw.branches === null) {
    branches = [raw.defaultBranch];
  } else if (Array.isArray(raw.branches) && raw.branches.every(isNonEmptyString)) {
    branches = raw.branches.length > 0 ? raw.branches : [raw.defaultBranch];
  } else {
    throw new Error(INVALID_REPOSITORY_LIST_MESSAGE);
  }

  if (raw.description !== undefined && raw.description !== null && typeof raw.description !== 'string') {
    throw new Error(INVALID_REPOSITORY_LIST_MESSAGE);
  }
  if (raw.url !== undefined && raw.url !== null && typeof raw.url !== 'string') {
    throw new Error(INVALID_REPOSITORY_LIST_MESSAGE);
  }

  return {
    id,
    provider: raw.provider,
    fullName: raw.fullName,
    defaultBranch: raw.defaultBranch,
    branches,
    ...(typeof raw.description === 'string' ? { description: raw.description } : {}),
    ...(typeof raw.url === 'string' ? { url: raw.url } : {}),
  };
}

function parseDiffFile(raw: unknown): DiffFile {
  if (!isRecord(raw)) {
    throw new Error(INVALID_EXPLANATION_MESSAGE);
  }

  if (
    !isNonEmptyString(raw.path) ||
    (raw.status !== 'modified' && raw.status !== 'added' && raw.status !== 'deleted') ||
    !isNonNegativeInteger(raw.additions) ||
    !isNonNegativeInteger(raw.deletions) ||
    typeof raw.explanation !== 'string' ||
    typeof raw.patch !== 'string'
  ) {
    throw new Error(INVALID_EXPLANATION_MESSAGE);
  }

  return {
    path: raw.path,
    status: raw.status,
    additions: raw.additions,
    deletions: raw.deletions,
    explanation: raw.explanation,
    patch: raw.patch,
  };
}

function parseDiffExplanation(raw: unknown): DiffExplanation {
  if (!isRecord(raw)) {
    throw new Error(INVALID_EXPLANATION_MESSAGE);
  }

  if (
    typeof raw.summary !== 'string' ||
    (raw.risk !== 'low' && raw.risk !== 'medium' && raw.risk !== 'high') ||
    !Array.isArray(raw.files) ||
    !Array.isArray(raw.warnings) ||
    !raw.warnings.every((warning): warning is string => typeof warning === 'string')
  ) {
    throw new Error(INVALID_EXPLANATION_MESSAGE);
  }

  return {
    summary: raw.summary,
    risk: raw.risk,
    files: raw.files.map(parseDiffFile),
    warnings: raw.warnings,
  };
}

export async function listRepositories(signal?: AbortSignal): Promise<Repository[]> {
  const payload = await fetchJson('/repositories', { signal });
  if (!Array.isArray(payload)) {
    throw new Error(INVALID_REPOSITORY_LIST_MESSAGE);
  }
  return payload.map(parseRepository);
}

export async function explainDiff(request: DiffRequest, signal?: AbortSignal): Promise<DiffExplanation> {
  const payload = await fetchJson('/diff/explain', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(request),
    signal,
  });
  return parseDiffExplanation(payload);
}
