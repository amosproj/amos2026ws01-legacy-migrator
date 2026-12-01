import { createContext, useContext } from 'react';
import type { AppView, MigrationComparison } from '../types/comparison';

export interface ComparisonContextValue {
  activeView: AppView;
  comparison: MigrationComparison;
  comparisons: readonly MigrationComparison[];
  selectView: (view: AppView) => void;
  selectComparison: (comparisonId: string) => void;
}

export const ComparisonContext = createContext<ComparisonContextValue | null>(null);

/** Returns the active comparison and view navigation state from `ComparisonProvider`. */
export function useComparison(): ComparisonContextValue {
  const context = useContext(ComparisonContext);
  if (!context) {
    throw new Error('useComparison must be used within a ComparisonProvider');
  }
  return context;
}
