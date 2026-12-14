import type { AppView, AppViewDefinition } from '../types/comparison';
import { DEFAULT_COMPARISON_ID, isValidComparisonId } from './comparisons';

export const APP_VIEWS: readonly AppViewDefinition[] = [
  { id: 'chat', path: '/chat', label: 'Query Terminal' },
  { id: 'diff', path: '/diff', label: 'Stage Comparison' },
  { id: 'arc42', path: '/arc42', label: 'arc42 Architecture Views' },
];

export interface ParsedRouteState {
  view: AppView;
  comparisonId: string;
  needsCanonicalReplace: boolean;
}

const VIEW_PATH_BY_ID = new Map<AppView, string>(
  APP_VIEWS.map((definition) => [definition.id, definition.path]),
);

const CANONICAL_PATH_TO_VIEW = new Map<string, AppView>(
  APP_VIEWS.map((definition) => [definition.path, definition.id]),
);

const ALIAS_PATH_TO_VIEW = new Map<string, AppView>([
  ['/', 'chat'],
  ['/graph', 'diff'],
  ['/views', 'arc42'],
]);

/** Builds a canonical view href with a validated `comparison` query parameter. */
export function buildViewHref(view: AppView, comparisonId: string): string {
  const path = VIEW_PATH_BY_ID.get(view) ?? '/chat';
  const validComparisonId = isValidComparisonId(comparisonId)
    ? comparisonId
    : DEFAULT_COMPARISON_ID;
  return `${path}?comparison=${encodeURIComponent(validComparisonId)}`;
}

/**
 * Parses `pathname` and `search` into canonical `(view, comparisonId)` state,
 * flagging `needsCanonicalReplace` when the URL requires normalization via `history.replaceState`.
 */
export function parseRouteLocation(
  location: Pick<Location, 'pathname' | 'search'>,
): ParsedRouteState {
  const rawPathname = location.pathname || '/';
  const normalizedPathname =
    rawPathname.length > 1 && rawPathname.endsWith('/')
      ? rawPathname.replace(/\/+$/, '') || '/'
      : rawPathname;
  const hadTrailingSlash = normalizedPathname !== rawPathname;

  const canonicalView = CANONICAL_PATH_TO_VIEW.get(normalizedPathname);
  const aliasView = ALIAS_PATH_TO_VIEW.get(normalizedPathname);
  const view: AppView = canonicalView ?? aliasView ?? 'chat';
  const isNonCanonicalPath = canonicalView === undefined;

  const params = new URLSearchParams(location.search);
  const rawComparison = params.get('comparison');
  const hasValidComparison = isValidComparisonId(rawComparison);
  const comparisonId = hasValidComparison ? rawComparison : DEFAULT_COMPARISON_ID;

  return {
    view,
    comparisonId,
    needsCanonicalReplace: hadTrailingSlash || isNonCanonicalPath || !hasValidComparison,
  };
}

/** Returns `true` only for unmodified primary left-clicks that should trigger SPA navigation. */
export function isPlainLeftClick(event: {
  button: number;
  metaKey: boolean;
  ctrlKey: boolean;
  shiftKey: boolean;
  altKey: boolean;
  defaultPrevented?: boolean;
}): boolean {
  return (
    event.button === 0 &&
    !event.metaKey &&
    !event.ctrlKey &&
    !event.shiftKey &&
    !event.altKey &&
    !event.defaultPrevented
  );
}
