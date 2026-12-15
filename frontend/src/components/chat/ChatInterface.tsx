import React, { useEffect, useRef, useState } from 'react';
import { Send, Trash2, AlertCircle, Square } from 'lucide-react';
import { useComparison } from '../../context/comparisonContext';
import { usePreservedScroll } from '../../hooks/usePreservedScroll';
import { getSymbolNeighbors, submitMigrationQuery } from '../../services/api';
import { getComparisonById } from '../../services/comparisons';
import { ApiError } from '../../services/http';
import { INITIAL_SUGGESTIONS } from '../../services/mockData';
import type { ChatMessage as ChatMessageType, SourceEvidence, SymbolSummary } from '../../types/chat';
import type { MigrationComparison } from '../../types/comparison';
import { ChatMessageList } from './ChatMessageList';
import { ChatLoadingState } from './ChatLoadingState';
import { RelationshipSidebar, type RelationshipLookup } from './RelationshipSidebar';
import { SuggestedQueries } from './SuggestedQueries';
import { IngestionControls } from './IngestionControls';

interface ChatThreadState {
  messages: ChatMessageType[];
  input: string;
  isLoading: boolean;
  error: string | null;
}

interface RelationshipSelection {
  symbol: SymbolSummary;
  snapshotId: string;
  stage?: string;
  lookup: RelationshipLookup;
}

function createInitialThread(comparison: MigrationComparison, isReset = false): ChatThreadState {
  const content = isReset
    ? `Session reset for **${comparison.title}** (\`${comparison.target.stepId}\`). What migration question would you like to investigate?`
    : `Welcome to **SunsetTracker** · ${comparison.title}.
Ask about the legacy system (${comparison.legacy.label}) and target system (${comparison.target.label}). When source evidence is available, its GitHub links and system origin appear below the answer.`;

  return {
    messages: [
      {
        id: isReset ? `welcome-${comparison.id}-${Date.now()}` : `welcome-${comparison.id}`,
        role: 'assistant',
        content,
        timestamp: isReset
          ? new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
          : 'Just now',
        suggestedNextQueries: INITIAL_SUGGESTIONS,
      },
    ],
    input: '',
    isLoading: false,
    error: null,
  };
}

export const ChatInterface: React.FC = () => {
  const { activeView, comparison } = useComparison();
  const isActive = activeView === 'chat';

  const [threads, setThreads] = useState<Record<string, ChatThreadState>>(() => ({
    [comparison.id]: createInitialThread(comparison),
  }));
  const [selection, setSelection] = useState<RelationshipSelection | null>(null);
  const [history, setHistory] = useState<RelationshipSelection[]>([]);

  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const abortControllersRef = useRef<Record<string, AbortController | null>>({});
  const relationshipRequest = useRef<AbortController | null>(null);
  const messageSeqRef = useRef<number>(0);
  const activeComparisonIdRef = useRef<string>(comparison.id);
  const isActiveRef = useRef<boolean>(isActive);

  useEffect(() => {
    activeComparisonIdRef.current = comparison.id;
    isActiveRef.current = isActive;
  }, [comparison.id, isActive]);

  useEffect(() => {
    const controllers = abortControllersRef.current;
    return () => {
      Object.values(controllers).forEach((controller) => controller?.abort());
      relationshipRequest.current?.abort();
    };
  }, []);

  const messagesScrollRef = usePreservedScroll<HTMLDivElement>(isActive, comparison.id);
  const currentThread = threads[comparison.id] ?? createInitialThread(comparison);

  const updateThread = (
    targetComparisonId: string,
    updater: (thread: ChatThreadState) => ChatThreadState,
  ) => {
    setThreads((prev) => {
      const existing =
        prev[targetComparisonId] ?? createInitialThread(getComparisonById(targetComparisonId));
      return {
        ...prev,
        [targetComparisonId]: updater(existing),
      };
    });
  };

  const updateThreadMessage = (
    targetComparisonId: string,
    messageId: string,
    updater: (message: ChatMessageType) => ChatMessageType,
  ) => {
    updateThread(targetComparisonId, (thread) => ({
      ...thread,
      messages: thread.messages.map((m) => (m.id === messageId ? updater(m) : m)),
    }));
  };

  const handleStop = () => {
    abortControllersRef.current[comparison.id]?.abort();
  };

  const toggleThinking = (id: string) => {
    updateThreadMessage(comparison.id, id, (m) => ({
      ...m,
      isThinkingOpen: !m.isThinkingOpen,
    }));
  };

  const handleSend = async (queryText?: string) => {
    const targetComparison = comparison;
    const targetComparisonId = targetComparison.id;
    const targetThread = threads[targetComparisonId] ?? createInitialThread(targetComparison);
    const textToSend = (queryText ?? targetThread.input).trim();
    if (!textToSend || targetThread.isLoading) return;

    const seq = ++messageSeqRef.current;
    const nowLabel = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });

    const userMessage: ChatMessageType = {
      id: `usr-${targetComparisonId}-${Date.now()}-${seq}`,
      role: 'user',
      content: textToSend,
      timestamp: nowLabel,
    };

    const assistantId = `asst-${targetComparisonId}-${Date.now()}-${seq}`;
    const streamingMessage: ChatMessageType = {
      id: assistantId,
      role: 'assistant',
      content: '',
      thinking: '',
      isThinkingOpen: false,
      timestamp: nowLabel,
      status: 'streaming',
    };

    updateThread(targetComparisonId, (thread) => ({
      ...thread,
      input: '',
      error: null,
      isLoading: true,
      messages: [...thread.messages, userMessage, streamingMessage],
    }));

    const controller = new AbortController();
    abortControllersRef.current[targetComparisonId] = controller;

    try {
      const response = await submitMigrationQuery(
        { query: textToSend, stepId: targetComparison.target.stepId },
        {
          onDelta: (text) => {
            if (abortControllersRef.current[targetComparisonId] !== controller) return;
            updateThreadMessage(targetComparisonId, assistantId, (m) => ({
              ...m,
              content: m.content + text,
              isThinkingOpen: false,
            }));
          },
          onThinking: (text) => {
            if (abortControllersRef.current[targetComparisonId] !== controller) return;
            updateThreadMessage(targetComparisonId, assistantId, (m) => ({
              ...m,
              thinking: (m.thinking ?? '') + text,
              isThinkingOpen: true,
            }));
          },
        },
        controller.signal,
      );

      if (abortControllersRef.current[targetComparisonId] !== controller) return;
      updateThreadMessage(targetComparisonId, assistantId, (m) => ({
        ...m,
        content: response.answer,
        thinking: response.thinking,
        isThinkingOpen: false,
        evidence: response.evidence,
        executionTimeMs: response.executionTimeMs,
        suggestedNextQueries: response.suggestedNextQueries,
        status: 'done',
      }));
    } catch (err: unknown) {
      if (abortControllersRef.current[targetComparisonId] !== controller) return;
      if (err instanceof DOMException && err.name === 'AbortError') {
        // User cancelled: keep the partial answer, mark as done.
        updateThreadMessage(targetComparisonId, assistantId, (m) => ({
          ...m,
          status: 'done',
        }));
      } else {
        const msg = err instanceof Error ? err.message : 'Query execution failed';
        updateThread(targetComparisonId, (thread) => ({
          ...thread,
          error: msg,
          messages: thread.messages.filter((m) => m.id !== assistantId),
        }));
      }
    } finally {
      if (abortControllersRef.current[targetComparisonId] === controller) {
        abortControllersRef.current[targetComparisonId] = null;
        updateThread(targetComparisonId, (thread) => ({
          ...thread,
          isLoading: false,
        }));
        if (isActiveRef.current && activeComparisonIdRef.current === targetComparisonId) {
          textareaRef.current?.focus();
        }
      }
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      handleSend();
    }
  };

  const clearChat = () => {
    closeRelationships();
    const targetComparisonId = comparison.id;
    abortControllersRef.current[targetComparisonId]?.abort();
    abortControllersRef.current[targetComparisonId] = null;
    setThreads((prev) => ({
      ...prev,
      [targetComparisonId]: createInitialThread(comparison, true),
    }));
  };

  const closeRelationships = () => {
    relationshipRequest.current?.abort();
    setSelection(null);
    setHistory([]);
  };

  const selectSymbol = async (symbol: SymbolSummary, snapshotId: string, stage?: string) => {
    relationshipRequest.current?.abort();
    const request = new AbortController();
    relationshipRequest.current = request;
    setSelection({ symbol, snapshotId, stage, lookup: { status: 'loading' } });

    try {
      const result = await getSymbolNeighbors(snapshotId, symbol.observationId, request.signal);
      if (request.signal.aborted) return;
      setSelection({
        symbol: { ...symbol, ...result.symbol },
        snapshotId,
        stage,
        lookup: { status: 'ready', neighbors: result.neighbors },
      });
    } catch (error) {
      if (request.signal.aborted) return;
      const missing = error instanceof ApiError && error.code === 'symbol_not_found';
      const message = (error instanceof ApiError && error.detail) ||
        (missing ? 'Symbol not found.' : 'Could not load relationships.');
      setSelection({ symbol, snapshotId, stage, lookup: { status: missing ? 'missing' : 'failed', message } });
    }
  };

  const navigateToSymbol = (symbol: SymbolSummary, snapshotId: string, stage?: string) => {
    if (selection && (
      selection.symbol.observationId !== symbol.observationId ||
      selection.snapshotId !== snapshotId ||
      selection.stage !== stage
    )) {
      setHistory((previous) => [...previous, selection]);
    }
    selectSymbol(symbol, snapshotId, stage);
  };

  const goBack = () => {
    const previous = history.at(-1);
    if (!previous) return;
    setHistory(history.slice(0, -1));
    relationshipRequest.current?.abort();
    if (previous.lookup.status === 'loading') {
      selectSymbol(previous.symbol, previous.snapshotId, previous.stage);
    } else {
      setSelection(previous);
    }
  };

  const exploreEvidence = ({ symbol, position }: SourceEvidence) => {
    if (!symbol) return;
    const { stage, ...sourceSpan } = position;
    navigateToSymbol({ sourceSpan, ...symbol }, symbol.snapshotId, stage);
  };

  const hasUserMessage = currentThread.messages.some((message) => message.role === 'user');
  const latestSuggestions =
    currentThread.messages[currentThread.messages.length - 1]?.suggestedNextQueries ||
    INITIAL_SUGGESTIONS;

  return (
    <div className="flex flex-col h-[calc(100vh-7rem)] max-w-5xl mx-auto w-full bg-[#ffffff] border border-[#ebebeb] rounded-[6px] shadow-[0_1px_3px_rgba(0,0,0,0.03)] overflow-hidden">
      {/* Session Breadcrumb Header */}
      <div
        data-testid="chat-session-header"
        className="flex flex-wrap items-center justify-between gap-2 px-5 py-2 border-b border-[#ebebeb] bg-[#fafafa]"
      >
        <div className="flex flex-wrap items-center gap-2 text-xs font-mono text-[#737373] min-w-0">
          <span className="text-[#171717] font-semibold">sunset-tracker</span>
          <span>/</span>
          <span>query-session</span>
          <span>/</span>
          <span className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full border bg-[#f5f5f5] text-[#525252] border-[#e5e5e5] text-[11px]">
            <span className="w-1.5 h-1.5 rounded-full bg-[#737373]" />
            <span className="font-semibold text-[#171717]">Legacy System:</span>
            <span>{comparison.legacy.label}</span>
          </span>
          <span className="text-[#a3a3a3]">→</span>
          <span className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full border bg-[#eff6ff] text-[#1e40af] border-[#bfdbfe] text-[11px]">
            <span className="w-1.5 h-1.5 rounded-full bg-[#2563eb]" />
            <span className="font-semibold">Target System:</span>
            <span>{comparison.target.label}</span>
          </span>
        </div>

        <button
          type="button"
          onClick={clearChat}
          title="Reset session history"
          className="flex items-center gap-1.5 text-xs font-mono text-[#737373] hover:text-[#171717] px-2 py-1 rounded-[4px] hover:bg-[#ebebeb] transition-colors shrink-0"
        >
          <Trash2 className="w-3.5 h-3.5" />
          <span>Reset Session</span>
        </button>
      </div>
      <IngestionControls initialStepId={comparison.target.stepId} />

      <div className="flex min-h-0 flex-1 flex-col sm:flex-row">
        <div
          ref={messagesScrollRef}
          data-testid="chat-messages-scroll"
          className="min-w-0 flex-1 overflow-y-auto px-6 py-4 space-y-2 bg-[#fafafa]"
        >
          <ChatMessageList messages={currentThread.messages} onToggleThinking={toggleThinking} onExplore={exploreEvidence} />

          {currentThread.isLoading && <ChatLoadingState />}

          {currentThread.error && (
            <div className="flex items-center gap-2.5 p-3 bg-[#fef2f2] border border-[#fecaca] rounded-[6px] text-xs font-mono text-[#991b1b] my-2">
              <AlertCircle className="w-4 h-4 shrink-0 text-[#dc2626]" />
              <span>{currentThread.error}</span>
            </div>
          )}
        </div>
        {selection && (
          <RelationshipSidebar
            symbol={selection.symbol}
            stage={selection.stage}
            lookup={selection.lookup}
            onSelect={(symbol) => navigateToSymbol(symbol, selection.snapshotId, selection.stage)}
            onRetry={() => selectSymbol(selection.symbol, selection.snapshotId, selection.stage)}
            onBack={history.length > 0 ? goBack : undefined}
            onClose={closeRelationships}
          />
        )}
      </div>

      {/* Docked Query Input Area */}
      <div className="p-4 border-t border-[#ebebeb] bg-[#ffffff] space-y-3">
        {!hasUserMessage && (
          <SuggestedQueries
            queries={latestSuggestions}
            onSelect={(q) => handleSend(q)}
            disabled={currentThread.isLoading}
          />
        )}

        <div className="border border-[#ebebeb] focus-within:border-[#171717] focus-within:ring-1 focus-within:ring-[#171717] rounded-[6px] p-2 bg-[#ffffff] transition-all shadow-[0_1px_2px_rgba(0,0,0,0.02)]">
          <textarea
            ref={textareaRef}
            rows={2}
            value={currentThread.input}
            onChange={(e) => {
              const nextInput = e.target.value;
              const targetComparisonId = comparison.id;
              updateThread(targetComparisonId, (thread) => ({
                ...thread,
                input: nextInput,
              }));
            }}
            onKeyDown={handleKeyDown}
            placeholder="Ask about legacy decommissioning, target service implementation, or database table coupling..."
            className="w-full bg-transparent px-2 py-1 text-sm text-[#171717] placeholder:text-[#a3a3a3] outline-none resize-none min-h-[44px] max-h-32 font-sans"
          />

          <div className="flex items-center justify-between pt-1 border-t border-[#f5f5f5] px-1">
            <div className="flex items-center gap-2 text-[11px] font-mono text-[#8f8f8f]">
              <span><kbd className="bg-[#f5f5f5] border border-[#ebebeb] px-1 py-0.5 rounded-[3px] text-[#4d4d4d]">Enter</kbd> to query</span>
              <span>·</span>
              <span><kbd className="bg-[#f5f5f5] border border-[#ebebeb] px-1 py-0.5 rounded-[3px] text-[#4d4d4d]">Shift+Enter</kbd> new line</span>
            </div>

            <button
              type="button"
              onClick={() => (currentThread.isLoading ? handleStop() : handleSend())}
              disabled={!currentThread.isLoading && !currentThread.input.trim()}
              className={`h-8 px-4 font-medium text-xs font-sans rounded-[6px] flex items-center justify-center gap-1.5 transition-all disabled:opacity-30 disabled:cursor-not-allowed shrink-0 ${
                currentThread.isLoading
                  ? 'bg-[#dc2626] hover:bg-[#b91c1c] text-[#ffffff]'
                  : 'bg-[#171717] hover:bg-[#333333] text-[#ffffff]'
              }`}
            >
              {currentThread.isLoading ? (
                <>
                  <Square className="w-3 h-3 text-[#ffffff]" />
                  <span>Stop</span>
                </>
              ) : (
                <>
                  <Send className="w-3 h-3 text-[#ffffff]" />
                  <span>Query Graph</span>
                </>
              )}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};
