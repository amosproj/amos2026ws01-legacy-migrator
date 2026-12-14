export type ComponentMigrationStatus = 
  | 'legacy'
  | 'migrated'
  | 'coupled'
  | 'decommissioned'
  | 'target_in_progress';

export interface SourceSpan {
  repoId: string;
  path: string;
  commitSha: string;
  startLine: number;
  endLine: number;
  startColumn?: number;
  endColumn?: number;
}

export interface SymbolSummary {
  snapshotId: string;
  observationId: string;
  name: string;
  kind: string;
  sourceStatus: 'source_backed' | 'external' | 'unresolved';
  repoId?: string;
  sourceSpan?: SourceSpan;
  githubUrl?: string;
}

export interface SymbolNeighbor {
  symbol: SymbolSummary;
  relationships: { type: string; direction: 'incoming' | 'outgoing'; label: string }[];
}

export interface SourceEvidence {
  position: SourceSpan & { stage?: string };
  githubUrl: string;
  fragment: string;
  symbol?: SymbolSummary;
}

export interface ChatMessage {
  id: string;
  role: 'user' | 'assistant' | 'system';
  content: string;
  thinking?: string;
  isThinkingOpen?: boolean;
  timestamp: string;
  evidence?: SourceEvidence[];
  status?: 'sending' | 'streaming' | 'done' | 'error';
  suggestedNextQueries?: string[];
  executionTimeMs?: number;
}

export interface QueryRequest {
  query: string;
  stepId?: string;
}

export interface QueryResponse {
  answer: string;
  thinking?: string;
  evidence: SourceEvidence[];
  stepId: string;
  executionTimeMs: number;
  suggestedNextQueries?: string[];
}
