import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  MIGRATION_COMPARISONS,
  getComparisonById,
  isValidComparisonId,
} from '../services/comparisons';
import { buildViewHref, parseRouteLocation } from '../services/viewRouting';
import type { AppView } from '../types/comparison';
import { ComparisonContext, type ComparisonContextValue } from './comparisonContext';

export interface ComparisonProviderProps {
  children: React.ReactNode;
  initialView?: AppView;
  initialComparisonId?: string;
  syncWithUrl?: boolean;
}

interface RouteState {
  view: AppView;
  comparisonId: string;
}

function resolveInitialRouteState(
  syncWithUrl: boolean,
  initialView?: AppView,
  initialComparisonId?: string,
): RouteState {
  if (syncWithUrl && typeof window !== 'undefined') {
    const parsed = parseRouteLocation(window.location);
    return { view: parsed.view, comparisonId: parsed.comparisonId };
  }
  return {
    view: initialView ?? 'chat',
    comparisonId: getComparisonById(initialComparisonId).id,
  };
}

/** Provides synchronized active view and migration comparison state backed by URL routing. */
export const ComparisonProvider: React.FC<ComparisonProviderProps> = ({
  children,
  initialView,
  initialComparisonId,
  syncWithUrl = true,
}) => {
  const [routeState, setRouteState] = useState<RouteState>(() =>
    resolveInitialRouteState(syncWithUrl, initialView, initialComparisonId),
  );
  // Keep a synchronous mirror so sequential selectView/selectComparison calls in one batch never read stale state.
  const routeStateRef = useRef<RouteState>(routeState);

  useEffect(() => {
    if (!syncWithUrl || typeof window === 'undefined') {
      return;
    }

    const initialParsed = parseRouteLocation(window.location);
    if (initialParsed.needsCanonicalReplace) {
      window.history.replaceState(
        null,
        '',
        buildViewHref(initialParsed.view, initialParsed.comparisonId),
      );
    }

    const handlePopState = () => {
      const parsed = parseRouteLocation(window.location);
      const nextState: RouteState = {
        view: parsed.view,
        comparisonId: parsed.comparisonId,
      };
      routeStateRef.current = nextState;
      setRouteState(nextState);

      if (parsed.needsCanonicalReplace) {
        window.history.replaceState(null, '', buildViewHref(parsed.view, parsed.comparisonId));
      }
    };

    window.addEventListener('popstate', handlePopState);
    return () => {
      window.removeEventListener('popstate', handlePopState);
    };
  }, [syncWithUrl]);

  const selectView = useCallback(
    (nextView: AppView) => {
      const current = routeStateRef.current;
      if (nextView === current.view) {
        return;
      }

      const nextState: RouteState = {
        view: nextView,
        comparisonId: current.comparisonId,
      };
      routeStateRef.current = nextState;
      setRouteState(nextState);

      if (syncWithUrl && typeof window !== 'undefined') {
        window.history.pushState(null, '', buildViewHref(nextState.view, nextState.comparisonId));
      }
    },
    [syncWithUrl],
  );

  const selectComparison = useCallback(
    (nextComparisonId: string) => {
      if (!isValidComparisonId(nextComparisonId)) {
        return;
      }
      const current = routeStateRef.current;
      if (nextComparisonId === current.comparisonId) {
        return;
      }

      const nextState: RouteState = {
        view: current.view,
        comparisonId: nextComparisonId,
      };
      routeStateRef.current = nextState;
      setRouteState(nextState);

      if (syncWithUrl && typeof window !== 'undefined') {
        window.history.pushState(null, '', buildViewHref(nextState.view, nextState.comparisonId));
      }
    },
    [syncWithUrl],
  );

  const comparison = useMemo(
    () => getComparisonById(routeState.comparisonId),
    [routeState.comparisonId],
  );

  const value = useMemo<ComparisonContextValue>(
    () => ({
      activeView: routeState.view,
      comparison,
      comparisons: MIGRATION_COMPARISONS,
      selectView,
      selectComparison,
    }),
    [routeState.view, comparison, selectView, selectComparison],
  );

  return <ComparisonContext.Provider value={value}>{children}</ComparisonContext.Provider>;
};
