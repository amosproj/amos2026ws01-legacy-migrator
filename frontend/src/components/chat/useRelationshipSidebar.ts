import { useEffect, useRef, useState } from 'react';
import { getSymbolNeighbors } from '../../services/api';
import { ApiError } from '../../services/http';
import type { SourceEvidence, SymbolSummary } from '../../types/chat';
import type { RelationshipLookup } from './RelationshipSidebar';

interface Selection {
  symbol: SymbolSummary;
  stage?: string;
  lookup: RelationshipLookup;
}

interface SidebarState {
  comparisonId: string;
  selection: Selection | null;
  history: Selection[];
}

export function useRelationshipSidebar(comparisonId: string) {
  const [state, setState] = useState<SidebarState>(() => ({ comparisonId, selection: null, history: [] }));
  const request = useRef<AbortController | null>(null);

  if (state.comparisonId !== comparisonId) {
    setState({ comparisonId, selection: null, history: [] });
  }
  useEffect(() => () => request.current?.abort(), [comparisonId]);

  const { selection, history } = state;
  const close = () => {
    request.current?.abort();
    setState({ comparisonId, selection: null, history: [] });
  };

  const load = async (
    symbol: SymbolSummary,
    stage: string | undefined,
    updateHistory: (state: SidebarState) => Selection[] = (previous) => previous.history,
  ) => {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setState((previous) => ({
      ...previous,
      selection: { symbol, stage, lookup: { status: 'loading' } },
      history: updateHistory(previous),
    }));

    try {
      const result = await getSymbolNeighbors(symbol.snapshotId, symbol.observationId, controller.signal);
      if (controller.signal.aborted) return;
      setState((previous) => ({
        ...previous,
        selection: {
          symbol: result.symbol,
          stage,
          lookup: { status: 'ready', neighbors: result.neighbors, graphBrowserUrl: result.graphBrowserUrl },
        },
      }));
    } catch (error) {
      if (controller.signal.aborted) return;
      const missing = error instanceof ApiError && error.code === 'symbol_not_found';
      const message = (error instanceof ApiError && error.detail) ||
        (missing ? 'Symbol not found.' : 'Could not load relationships.');
      setState((previous) => ({
        ...previous,
        selection: { symbol, stage, lookup: { status: missing ? 'missing' : 'failed', message } },
      }));
    }
  };

  const select = (symbol: SymbolSummary, stage?: string) => {
    const sameNode = selection?.symbol.observationId === symbol.observationId &&
      selection.symbol.snapshotId === symbol.snapshotId && selection.stage === stage;
    if (sameNode && (selection.lookup.status === 'ready' || selection.lookup.status === 'loading')) return;
    void load(symbol, stage, (previous) =>
      previous.selection && !sameNode ? [...previous.history, previous.selection] : previous.history,
    );
  };

  const back = () => {
    const previous = history.at(-1);
    if (!previous) return;
    if (previous.lookup.status !== 'ready') {
      void load(previous.symbol, previous.stage, (current) => current.history.slice(0, -1));
      return;
    }
    request.current?.abort();
    setState((current) => ({
      ...current,
      selection: current.history.at(-1) ?? current.selection,
      history: current.history.slice(0, -1),
    }));
  };

  const explore = ({ symbol, position }: SourceEvidence) => {
    if (!symbol) return;
    const { stage, ...sourceSpan } = position;
    select({ sourceSpan, ...symbol }, stage);
  };

  return {
    selection,
    explore,
    select,
    close,
    back: history.length > 0 ? back : undefined,
    retry: () => { if (selection) void load(selection.symbol, selection.stage); },
  };
}
