import type { SourceEvidence, SourceSpan, SymbolNeighbor, SymbolSummary } from '../types/chat';
import { isRecord } from './http';

function isColumn(value: unknown): value is number | undefined {
  return value === undefined || (typeof value === 'number' && Number.isSafeInteger(value) && value >= 0);
}

function readSourceSpan(value: unknown): SourceSpan | undefined {
  if (!isRecord(value)) return;
  const { repoId, path, commitSha, startLine, endLine, startColumn, endColumn } = value;
  if (
    typeof repoId !== 'string' || !repoId || typeof path !== 'string' || !path ||
    typeof commitSha !== 'string' || !/^(?:[0-9a-f]{40}|[0-9a-f]{64})$/.test(commitSha) ||
    typeof startLine !== 'number' || !Number.isSafeInteger(startLine) || startLine < 1 ||
    typeof endLine !== 'number' || !Number.isSafeInteger(endLine) || endLine < startLine ||
    !isColumn(startColumn) || !isColumn(endColumn) ||
    (startLine === endLine && startColumn !== undefined && endColumn !== undefined && endColumn < startColumn)
  ) return;
  return {
    repoId, path, commitSha, startLine, endLine,
    ...(startColumn === undefined ? {} : { startColumn }),
    ...(endColumn === undefined ? {} : { endColumn }),
  };
}

function pinnedGithubUrl(githubUrl: unknown, position: SourceSpan): string | undefined {
  if (typeof githubUrl !== 'string') return;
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

function readSymbol(value: unknown): SymbolSummary | undefined {
  if (!isRecord(value)) return;
  const { snapshotId, observationId, name, kind, sourceStatus, repoId } = value;
  if (
    typeof snapshotId !== 'string' || !snapshotId || typeof observationId !== 'string' || !observationId ||
    typeof name !== 'string' || typeof kind !== 'string' ||
    (sourceStatus !== 'source_backed' && sourceStatus !== 'external' && sourceStatus !== 'unresolved') ||
    (repoId !== undefined && typeof repoId !== 'string')
  ) return;
  const sourceSpan = readSourceSpan(value.sourceSpan);
  if (value.sourceSpan !== undefined && !sourceSpan) return;
  return {
    snapshotId, observationId, name, kind, sourceStatus,
    ...(repoId === undefined ? {} : { repoId }),
    ...(sourceSpan ? { sourceSpan } : {}),
  };
}

export function evidenceKey({ symbol, githubUrl }: SourceEvidence): string {
  return symbol ? JSON.stringify([symbol.snapshotId, symbol.observationId]) : githubUrl;
}

export function readEvidence(text: string): SourceEvidence[] {
  const fragments: unknown = JSON.parse(text);
  if (!Array.isArray(fragments)) return [];

  const evidence: SourceEvidence[] = [];
  for (const item of fragments) {
    if (!isRecord(item) || !isRecord(item.position) || typeof item.fragment !== 'string') continue;
    const span = readSourceSpan(item.position);
    if (!span) continue;
    const githubUrl = pinnedGithubUrl(item.githubUrl, span);
    if (!githubUrl) continue;

    const { stage } = item.position;
    const position = typeof stage === 'string' ? { ...span, stage } : span;
    const entry: SourceEvidence = { position, githubUrl, fragment: item.fragment };
    const symbol = readSymbol(item.symbol);
    if (symbol) entry.symbol = symbol;
    evidence.push(entry);
  }
  return evidence;
}

function isRelationship(value: unknown): value is SymbolNeighbor['relationships'][number] {
  return isRecord(value) && typeof value.type === 'string' &&
    (value.direction === 'incoming' || value.direction === 'outgoing') &&
    typeof value.label === 'string';
}

export function readNeighbors(payload: unknown) {
  const invalid = 'Backend returned invalid symbol relationships.';
  if (!isRecord(payload) || !Array.isArray(payload.neighbors)) throw new Error(invalid);
  const symbol = readSymbol(payload.symbol);
  if (!symbol) throw new Error(invalid);
  const neighbors = payload.neighbors.map((item: unknown): SymbolNeighbor => {
    if (!isRecord(item) || !Array.isArray(item.relationships) || !item.relationships.every(isRelationship)) {
      throw new Error(invalid);
    }
    const neighbor = readSymbol(item.symbol);
    if (!neighbor) throw new Error(invalid);
    return { symbol: neighbor, relationships: item.relationships };
  });
  const graphBrowserUrl = readHttpUrl(payload.graphBrowserUrl);
  return graphBrowserUrl ? { symbol, neighbors, graphBrowserUrl } : { symbol, neighbors };
}

/** Accept only http(s) links so a configured URL can never inject another scheme. */
function readHttpUrl(value: unknown): string | undefined {
  if (typeof value !== 'string') return undefined;
  try {
    const { protocol } = new URL(value);
    return protocol === 'http:' || protocol === 'https:' ? value : undefined;
  } catch {
    return undefined;
  }
}
