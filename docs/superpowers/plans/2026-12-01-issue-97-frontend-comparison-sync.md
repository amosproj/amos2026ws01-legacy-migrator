# Issue #97 — Frontend Migration Comparison Sync Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Synchronize a selected legacy-vs-target migration comparison across Query Terminal (`chat`), Git Comparisons (`diff`), and arc42 Architecture Views (`arc42`), add URL-backed navigation with native middle-click new-tab support, preserve each view's state across view switches, and clearly attribute Legacy System vs. Target System results in every view.

**Architecture:** Pure TypeScript modules define the `MigrationComparison` catalog (backed by real 40-char SHAs from `legacy-example-stages`), snapshot pairing/evidence-origin logic, and History API URL routing. A `ComparisonProvider` + `useComparison()` React Context wraps the app (keeping `App.tsx` thin and making a future `Graph` tab trivial to plug in), `Navbar` renders semantic `<a href="/<view>?comparison=<id>">` links and a shared comparison picker with a collapsible snapshot inspector, and all three views remain mounted with explicit scroll preservation while reading the active comparison from `useComparison()`.

**Tech Stack:** React 19, TypeScript 5.9, Vite 8, Tailwind CSS 4, Mermaid 12, Lucide React, Vitest 5 + jsdom, native Browser URL / History APIs (zero new npm dependencies).

**Spec:** `docs/superpowers/specs/2026-12-01-issue-97-frontend-comparison-sync-design.md`

## Global Constraints

- Frontend-only: do not modify `backend/` files or `frontend/package.json` / `frontend/package-lock.json` (zero new npm dependencies; avoids triggering `.github/workflows/sbom.yml`).
- Keep `listRepositories()` in `frontend/src/services/diffApi.ts` intact so `frontend/src/services/diffApi.test.ts` keeps passing unchanged.
- Never display `"Migrated to Target"` (forbidden by `Documentation/architecture/architecture-contract.md` and pinned by `ChatInterface.test.tsx`). Use neutral origin labels: `Legacy System`, `Target System`, `Outside selected snapshots`, `Legacy System Only`, `Target System Only`, and `Legacy → Target`.
- `POST /api/chat` validates `step_id` against `^step-[a-z0-9-]+$`; every predefined comparison's `target.stepId` must match this pattern.
- `SourceEvidence` commit validation in `frontend/src/services/api.ts` checks `/^(?:[0-9a-f]{40}|[0-9a-f]{64})$/`; every catalog `commitSha` must be an exact real 40-char lowercase hex SHA from `legacy-example-stages` (verified in the spec §5.2).
- Keep `MOCK_ARC42_VIEWS` Mermaid diagrams unchanged; arc42 reflects the comparison via a synced Legacy vs. Target snapshot header panel.
- No cross-browser-tab sync (`BroadcastChannel` / `localStorage`): each browser tab initializes solely from `window.location` and remains independent after opening.
- ESLint enforces `react-refresh/only-export-components`; keep pure types, helpers, hooks, and context definitions in `.ts` files, and React components in `.tsx` files.
- Every task must leave `npm --prefix frontend run lint`, `npm --prefix frontend run typecheck`, and `npm --prefix frontend run test` passing with zero errors and zero new lint warnings.

## Review Focus

1. **Middle-click and modifier-clicks on Navbar view links (`button === 1`, `ctrlKey`, `metaKey`, `shiftKey`, `altKey`):** Plain left-click must prevent default and switch views in-place; middle-click and modifier-clicks must NOT call `preventDefault()` or change the current tab's active view so the browser opens `<a href="/<view>?comparison=<id>">` in a new tab *(pinned in Task 3: `Navbar.test.tsx`)*.
2. **Malformed paths, trailing slashes, legacy aliases (`/`, `/graph`, `/views`), and unknown `?comparison=` on load or `popstate`:** Must never throw or keep an invalid comparison ID; falls back cleanly to `view: 'chat'` and `comparisonId: 'step-05-to-step-06'` with `needsCanonicalReplace: true` *(pinned in Task 1: `viewRouting.test.ts` and Task 2: `ComparisonProvider.test.tsx`)*.
3. **Switching comparisons mid-stream in Chat (and `Reset Session` while another comparison streams):** In-flight chunks/completion/errors must land in the originating comparison's thread rather than bleeding into the newly selected comparison, and resetting comparison B must not clear or abort comparison A's thread *(pinned in Task 4: `ChatInterface.test.tsx`)*.
4. **Stale diff results across switches and non-same-repo pairs (`target_only`, `legacy_only`, cross-repo):** Switching comparisons or selecting a `target_only` (`catalog-service`) or cross-repo (`catalog-monolith-to-service`) pair must never display an older pair's `DiffExplanation` or call `explainDiff` with fabricated single-repo inputs *(pinned in Task 5: `DiffInterface.test.tsx`)*.
5. **Ambiguous/unmatched evidence attribution in Chat and scroll reset on hidden tabs:** Evidence from an unknown commit on a shared repo (or neither snapshot) must resolve to `'external'` (`Outside selected snapshots`) without guessing, and returning to a hidden tab must restore saved `scrollTop`/`scrollLeft` *(pinned in Task 1: `comparisons.test.ts`, Task 2: `usePreservedScroll.test.tsx`, Task 4: `ChatInterface.test.tsx`, Task 6: `ViewsInterface.test.tsx`)*.

## File Structure

- Create `frontend/src/types/comparison.ts` — Shared comparison and view-registry types.
- Create `frontend/src/services/comparisons.ts` — Predefined 4-comparison catalog with real SHAs + lookup, pairing, and evidence-origin helpers.
- Create `frontend/src/services/comparisons.test.ts` — Unit tests for catalog invariants, pairing, and evidence origin attribution.
- Create `frontend/src/services/viewRouting.ts` — `APP_VIEWS` registry, URL builder/parser, alias normalization, and plain-left-click guard.
- Create `frontend/src/services/viewRouting.test.ts` — Unit tests for URL building, parsing, aliases, malformed inputs, and click modifiers.
- Create `frontend/src/context/comparisonContext.ts` — `ComparisonContextValue`, `ComparisonContext`, and `useComparison()` hook.
- Create `frontend/src/context/ComparisonProvider.tsx` — Context provider synchronizing `activeView` and `comparison` with `window.location` / History API / `popstate`.
- Create `frontend/src/context/ComparisonProvider.test.tsx` — Unit tests for URL boot, canonical `replaceState`, `pushState`, `popstate`, and independent tab behavior.
- Create `frontend/src/hooks/usePreservedScroll.ts` — Hook saving/restoring `scrollTop`/`scrollLeft` across tab hide/show and scope switches.
- Create `frontend/src/hooks/usePreservedScroll.test.tsx` — Unit tests for scroll save/restore on `isActive` and `scopeKey` transitions.
- Create `frontend/src/components/common/SnapshotSummary.tsx` — Reusable Legacy System vs. Target System member breakdown card/panel.
- Modify `frontend/src/components/Navbar.tsx` — `<a href>` view tabs from `APP_VIEWS`, shared `Migration comparison` `<select>`, and collapsible `Snapshots` inspector.
- Create `frontend/src/components/Navbar.test.tsx` — Unit tests for link `href`s, click modifiers, comparison switching, and snapshot inspector.
- Modify `frontend/src/App.tsx` — Wrap app in `<ComparisonProvider>`, preserve window scroll per view, keep all three view panels mounted.
- Modify `frontend/src/test/setup.ts` — Stub `window.scrollTo` alongside `scrollIntoView` so jsdom tests do not emit `Not implemented: window.scrollTo` warnings.
- Modify `frontend/src/App.test.tsx` — Update tab queries to `<a>`, clean stale mock fields, add URL-boot, Back/Forward, and cross-view sync integration tests.
- Modify `frontend/src/components/chat/SourceEvidenceCard.tsx` — Render `Legacy System`, `Target System`, or `Outside selected snapshots` origin badge.
- Modify `frontend/src/components/chat/ChatMessage.tsx` — Read active `comparison` via `useComparison()`, resolve evidence origin, pass `originMatch` to `SourceEvidenceCard`.
- Modify `frontend/src/components/chat/ChatInterface.tsx` — Read `comparison`/`activeView` via `useComparison()`, maintain per-comparison chat threads & abort controllers, show Legacy/Target session header, preserve scroll.
- Modify `frontend/src/components/chat/ChatInterface.test.tsx` — Wrap renders in `<ComparisonProvider>`, test origin badges, per-comparison thread isolation, mid-stream comparison switching, and scroll restoration.
- Modify `frontend/src/components/diff/DiffInterface.tsx` — Drive from `useComparison()`, render Legacy/Target `SnapshotSummary` + component-pair picker, call `explainDiff` only for same-repo pairs with pinned SHAs, cache results per `${comparison.id}:${pair.key}`, badge file origins.
- Modify `frontend/src/components/diff/DiffInterface.test.tsx` — Wrap renders in `<ComparisonProvider>`, test same-repo diff calls, cross-repo/`target_only` guards, caching, and Legacy/Target file badges.
- Modify `frontend/src/components/views/ViewsInterface.tsx` — Drive from `useComparison()`, add synced Legacy/Target `SnapshotSummary` header panel above unchanged `MOCK_ARC42_VIEWS` canvas, preserve canvas scroll.
- Create `frontend/src/components/views/ViewsInterface.test.tsx` — Test synced Legacy/Target header panel updates, sub-tab/zoom preservation, and canvas scroll restoration.

---

### Task 1: Comparison Domain Types, Real-SHA Predefined Catalog, and View URL Routing

**Files:**
- Create: `frontend/src/types/comparison.ts`
- Create: `frontend/src/services/comparisons.ts`
- Create: `frontend/src/services/viewRouting.ts`
- Test: `frontend/src/services/comparisons.test.ts`
- Test: `frontend/src/services/viewRouting.test.ts`

**Interfaces:**
- Consumes: `RepositoryProvider` from `frontend/src/types/diff.ts`; `SourceEvidence` from `frontend/src/types/chat.ts`
- Produces:
  - In `frontend/src/types/comparison.ts`:
    - `export type AppView = 'chat' | 'diff' | 'arc42'`
    - `export interface AppViewDefinition { id: AppView; path: string; label: string }`
    - `export type SnapshotOrigin = 'legacy' | 'target'`
    - `export interface SnapshotMember { component: string; repoId: string; fullName: string; provider: RepositoryProvider; commitSha: string; ref?: string }`
    - `export interface SystemSnapshot { id: string; label: string; stepId: string; members: SnapshotMember[] }`
    - `export interface MigrationComparison { id: string; title: string; summary: string; legacy: SystemSnapshot; target: SystemSnapshot }`
    - `export interface ComponentComparisonPair { key: string; component: string; presence: 'both' | 'legacy_only' | 'target_only'; sameRepository: boolean; legacy?: SnapshotMember; target?: SnapshotMember }`
    - `export interface EvidenceOriginMatch { origin: SnapshotOrigin | 'external'; component?: string; snapshotLabel?: string }`
  - In `frontend/src/services/comparisons.ts`:
    - `export const DEFAULT_COMPARISON_ID = 'step-05-to-step-06'`
    - `export const MIGRATION_COMPARISONS: readonly MigrationComparison[]` (IDs: `'step-05-to-step-06'`, `'step-01-to-step-05'`, `'catalog-monolith-to-service'`, `'monolith-step-05-to-step-06'`)
    - `export function isValidComparisonId(id: string | null | undefined): id is string`
    - `export function getComparisonById(id: string | null | undefined): MigrationComparison`
    - `export function pairComparisonMembers(comparison: MigrationComparison): ComponentComparisonPair[]`
    - `export function resolveEvidenceOrigin(evidence: Pick<SourceEvidence, 'position'>, comparison: MigrationComparison): EvidenceOriginMatch`
  - In `frontend/src/services/viewRouting.ts`:
    - `export const APP_VIEWS: readonly AppViewDefinition[]` (`chat` → `/chat` `'Query Terminal'`, `diff` → `/diff` `'Git Comparisons'`, `arc42` → `/arc42` `'arc42 Architecture Views'`)
    - `export interface ParsedRouteState { view: AppView; comparisonId: string; needsCanonicalReplace: boolean }`
    - `export function buildViewHref(view: AppView, comparisonId: string): string`
    - `export function parseRouteLocation(location: Pick<Location, 'pathname' | 'search'>): ParsedRouteState`
    - `export function isPlainLeftClick(event: { button: number; metaKey: boolean; ctrlKey: boolean; shiftKey: boolean; altKey: boolean; defaultPrevented?: boolean }): boolean`

- [ ] **Step 1: Write failing unit tests in `frontend/src/services/comparisons.test.ts` and `frontend/src/services/viewRouting.test.ts`**

In `frontend/src/services/comparisons.test.ts`, assert:
```ts
import { describe, expect, it } from 'vitest';
import {
  DEFAULT_COMPARISON_ID,
  MIGRATION_COMPARISONS,
  getComparisonById,
  isValidComparisonId,
  pairComparisonMembers,
  resolveEvidenceOrigin,
} from './comparisons';

describe('comparisons service', () => {
  it('defines 4 comparisons with real 40-char lowercase SHAs and valid target stepIds', () => {
    expect(MIGRATION_COMPARISONS.map((c) => c.id)).toEqual([
      'step-05-to-step-06',
      'step-01-to-step-05',
      'catalog-monolith-to-service',
      'monolith-step-05-to-step-06',
    ]);
    for (const comparison of MIGRATION_COMPARISONS) {
      expect(comparison.legacy.members.length).toBeGreaterThan(0);
      expect(comparison.target.members.length).toBeGreaterThan(0);
      expect(comparison.target.stepId).toMatch(/^step-[a-z0-9-]+$/);
      for (const member of [...comparison.legacy.members, ...comparison.target.members]) {
        expect(member.commitSha).toMatch(/^[0-9a-f]{40}$/);
      }
    }
  });

  it('covers multi-repo stages, cross-repo components, and same-repo commits using real SHAs', () => {
    const stage56 = getComparisonById('step-05-to-step-06');
    expect(stage56.legacy.members).toHaveLength(4);
    expect(stage56.target.members).toHaveLength(5);
    expect(stage56.legacy.members.find((m) => m.component === 'monolith')?.commitSha).toBe(
      'fc150cc6abc1b080dfbc557514cd04299b9d031f',
    );
    expect(stage56.target.members.find((m) => m.component === 'catalog-service')?.commitSha).toBe(
      '474422cf156eb9bcce4267578b089a15edcc3733',
    );

    const pairs56 = pairComparisonMembers(stage56);
    expect(pairs56.find((p) => p.component === 'monolith')).toMatchObject({
      presence: 'both',
      sameRepository: true,
    });
    expect(pairs56.find((p) => p.component === 'catalog-service')).toMatchObject({
      presence: 'target_only',
      sameRepository: false,
    });

    expect(pairComparisonMembers(getComparisonById('catalog-monolith-to-service'))).toEqual([
      expect.objectContaining({ component: 'catalog', presence: 'both', sameRepository: false }),
    ]);
    expect(pairComparisonMembers(getComparisonById('monolith-step-05-to-step-06'))).toEqual([
      expect.objectContaining({ component: 'monolith', presence: 'both', sameRepository: true }),
    ]);
  });

  it('validates ids and falls back to DEFAULT_COMPARISON_ID on unknown input', () => {
    expect(isValidComparisonId('step-05-to-step-06')).toBe(true);
    expect(isValidComparisonId('nope')).toBe(false);
    expect(getComparisonById('nope').id).toBe(DEFAULT_COMPARISON_ID);
  });

  it('resolves evidence origin by exact (repoId, commitSha), exclusive repo fallback, and external on ambiguity (Review Focus #5)', () => {
    const comparison = getComparisonById('step-05-to-step-06');
    expect(
      resolveEvidenceOrigin(
        {
          position: {
            repoId: 'legacy-example-catalog-service',
            path: 'src/main/java/com/ibm/catalog/CategoryResource.java',
            commitSha: '474422cf156eb9bcce4267578b089a15edcc3733',
            startLine: 17,
            endLine: 17,
          },
        },
        comparison,
      ),
    ).toEqual({
      origin: 'target',
      component: 'catalog-service',
      snapshotLabel: comparison.target.label,
    });

    expect(
      resolveEvidenceOrigin(
        {
          position: {
            repoId: 'legacy-example-monolith',
            path: 'src/main/java/org/pwte/example/resources/CategoryResource.java',
            commitSha: 'fc150cc6abc1b080dfbc557514cd04299b9d031f',
            startLine: 10,
            endLine: 20,
          },
        },
        comparison,
      ),
    ).toEqual({
      origin: 'legacy',
      component: 'monolith',
      snapshotLabel: comparison.legacy.label,
    });

    // Exclusive repo fallback when SHA differs
    expect(
      resolveEvidenceOrigin(
        {
          position: {
            repoId: 'legacy-example-catalog-service',
            path: 'src/Other.java',
            commitSha: 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',
            startLine: 1,
            endLine: 1,
          },
        },
        comparison,
      ),
    ).toEqual({
      origin: 'target',
      component: 'catalog-service',
      snapshotLabel: comparison.target.label,
    });

    // Ambiguous unpinned commit on a repo present in both snapshots -> external
    expect(
      resolveEvidenceOrigin(
        {
          position: {
            repoId: 'legacy-example-monolith',
            path: 'Unpinned.java',
            commitSha: 'ffffffffffffffffffffffffffffffffffffffff',
            startLine: 1,
            endLine: 1,
          },
        },
        comparison,
      ),
    ).toEqual({ origin: 'external' });
  });
});
```

In `frontend/src/services/viewRouting.test.ts`, assert:
```ts
import { describe, expect, it } from 'vitest';
import { DEFAULT_COMPARISON_ID } from './comparisons';
import { APP_VIEWS, buildViewHref, isPlainLeftClick, parseRouteLocation } from './viewRouting';

describe('viewRouting service', () => {
  it('registers chat, diff, and arc42 views and builds validated hrefs', () => {
    expect(APP_VIEWS.map((v) => v.id)).toEqual(['chat', 'diff', 'arc42']);
    expect(buildViewHref('arc42', 'catalog-monolith-to-service')).toBe(
      '/arc42?comparison=catalog-monolith-to-service',
    );
    expect(buildViewHref('diff', 'invalid')).toBe(`/diff?comparison=${DEFAULT_COMPARISON_ID}`);
  });

  it('parses canonical routes, trailing slashes, aliases (/graph, /views, /), and malformed inputs (Review Focus #2)', () => {
    expect(
      parseRouteLocation({ pathname: '/arc42', search: '?comparison=step-01-to-step-05' }),
    ).toEqual({
      view: 'arc42',
      comparisonId: 'step-01-to-step-05',
      needsCanonicalReplace: false,
    });
    expect(
      parseRouteLocation({ pathname: '/diff/', search: '?comparison=monolith-step-05-to-step-06' }),
    ).toEqual({
      view: 'diff',
      comparisonId: 'monolith-step-05-to-step-06',
      needsCanonicalReplace: true,
    });
    expect(
      parseRouteLocation({ pathname: '/graph', search: '?comparison=step-01-to-step-05' }),
    ).toEqual({
      view: 'diff',
      comparisonId: 'step-01-to-step-05',
      needsCanonicalReplace: true,
    });
    expect(parseRouteLocation({ pathname: '/views', search: '' })).toEqual({
      view: 'arc42',
      comparisonId: DEFAULT_COMPARISON_ID,
      needsCanonicalReplace: true,
    });
    expect(
      parseRouteLocation({ pathname: '/unknown/path', search: '?comparison=does-not-exist' }),
    ).toEqual({
      view: 'chat',
      comparisonId: DEFAULT_COMPARISON_ID,
      needsCanonicalReplace: true,
    });
  });

  it('returns true only for unmodified primary left-clicks', () => {
    const base = { button: 0, metaKey: false, ctrlKey: false, shiftKey: false, altKey: false };
    expect(isPlainLeftClick(base)).toBe(true);
    expect(isPlainLeftClick({ ...base, button: 1 })).toBe(false);
    expect(isPlainLeftClick({ ...base, metaKey: true })).toBe(false);
    expect(isPlainLeftClick({ ...base, ctrlKey: true })).toBe(false);
    expect(isPlainLeftClick({ ...base, shiftKey: true })).toBe(false);
    expect(isPlainLeftClick({ ...base, altKey: true })).toBe(false);
    expect(isPlainLeftClick({ ...base, defaultPrevented: true })).toBe(false);
  });
});
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `npm --prefix frontend run test -- src/services/comparisons.test.ts src/services/viewRouting.test.ts`
Expected: FAIL with module resolution errors for `./comparisons` and `./viewRouting`.

- [ ] **Step 3: Implement `frontend/src/types/comparison.ts`, `frontend/src/services/comparisons.ts`, and `frontend/src/services/viewRouting.ts`**

- Implement the exact exported types in `frontend/src/types/comparison.ts`.
- In `frontend/src/services/comparisons.ts`, populate all 4 `MIGRATION_COMPARISONS` entries with the exact real SHAs from Spec §5.2 (`legacy-modernization-example/legacy-example-*`, `provider: 'github'`), and implement `isValidComparisonId`, `getComparisonById`, `pairComparisonMembers` (legacy order first, then target-only members; `key` = `component`), and `resolveEvidenceOrigin` (check exact `(repoId, commitSha)` in both snapshots — returning `'external'` if matched in both — then exclusive `repoId` fallback, else `'external'`).
- In `frontend/src/services/viewRouting.ts`, export `APP_VIEWS`, `buildViewHref`, `parseRouteLocation` (strip trailing slash unless `'/'`; flag `needsCanonicalReplace` when trailing slash was stripped, pathname was an alias or unknown, or `comparison` param was missing/invalid), and `isPlainLeftClick`.

- [ ] **Step 4: Run tests, typecheck, and lint**

Run: `npm --prefix frontend run test -- src/services/comparisons.test.ts src/services/viewRouting.test.ts && npm --prefix frontend run typecheck && npm --prefix frontend run lint`
Expected: PASS (7 tests passing across both files, zero TS/ESLint issues).

- [ ] **Step 5: Commit**

```bash
git add frontend/src/types/comparison.ts frontend/src/services/comparisons.ts frontend/src/services/comparisons.test.ts frontend/src/services/viewRouting.ts frontend/src/services/viewRouting.test.ts
git commit -m "feat(frontend): add comparison domain catalog and URL routing (#97)"
```

---

### Task 2: `ComparisonContext`, `ComparisonProvider`, `usePreservedScroll`, and `SnapshotSummary`

**Files:**
- Create: `frontend/src/context/comparisonContext.ts`
- Create: `frontend/src/context/ComparisonProvider.tsx`
- Create: `frontend/src/hooks/usePreservedScroll.ts`
- Create: `frontend/src/components/common/SnapshotSummary.tsx`
- Test: `frontend/src/context/ComparisonProvider.test.tsx`
- Test: `frontend/src/hooks/usePreservedScroll.test.tsx`

**Interfaces:**
- Consumes: `AppView`, `MigrationComparison` from `frontend/src/types/comparison.ts`; `DEFAULT_COMPARISON_ID`, `MIGRATION_COMPARISONS`, `getComparisonById`, `isValidComparisonId` from `frontend/src/services/comparisons.ts`; `buildViewHref`, `parseRouteLocation` from `frontend/src/services/viewRouting.ts`
- Produces:
  - In `frontend/src/context/comparisonContext.ts`:
    - `export interface ComparisonContextValue { activeView: AppView; comparison: MigrationComparison; comparisons: readonly MigrationComparison[]; selectView: (view: AppView) => void; selectComparison: (comparisonId: string) => void }`
    - `export const ComparisonContext: React.Context<ComparisonContextValue | null>`
    - `export function useComparison(): ComparisonContextValue` (throws clear error if used outside `<ComparisonProvider>`)
  - In `frontend/src/context/ComparisonProvider.tsx`:
    - `export interface ComparisonProviderProps { children: React.ReactNode; initialView?: AppView; initialComparisonId?: string; syncWithUrl?: boolean }`
    - `export const ComparisonProvider: React.FC<ComparisonProviderProps>`
  - In `frontend/src/hooks/usePreservedScroll.ts`:
    - `export function usePreservedScroll<T extends HTMLElement>(isActive: boolean, scopeKey?: string): React.RefObject<T | null>`
  - In `frontend/src/components/common/SnapshotSummary.tsx`:
    - `export interface SnapshotSummaryProps { comparison: MigrationComparison; compact?: boolean }`
    - `export const SnapshotSummary: React.FC<SnapshotSummaryProps>` (renders two clearly labeled columns: `Legacy System` with `comparison.legacy.label` + members, and `Target System` with `comparison.target.label` + members showing `component`, `repoId`, `ref`, and `commitSha.slice(0, 8)`)

- [ ] **Step 1: Write failing tests in `frontend/src/context/ComparisonProvider.test.tsx` and `frontend/src/hooks/usePreservedScroll.test.tsx`**

In `frontend/src/context/ComparisonProvider.test.tsx`:
```tsx
import { act } from 'react';
import { createRoot } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { ComparisonProvider } from './ComparisonProvider';
import { useComparison } from './comparisonContext';
import { DEFAULT_COMPARISON_ID } from '../services/comparisons';

function Probe() {
  const { activeView, comparison, selectView, selectComparison } = useComparison();
  return (
    <div>
      <span data-testid="view">{activeView}</span>
      <span data-testid="comparison">{comparison.id}</span>
      <button type="button" onClick={() => selectView('arc42')}>go-arc42</button>
      <button type="button" onClick={() => selectComparison('step-01-to-step-05')}>pick-15</button>
      <button type="button" onClick={() => selectComparison('invalid-id')}>pick-bad</button>
    </div>
  );
}

describe('ComparisonProvider', () => {
  beforeEach(() => {
    window.history.replaceState(null, '', '/');
  });

  afterEach(() => {
    window.history.replaceState(null, '', '/');
  });

  it('initializes from URL, normalizes alias/malformed routes via replaceState, and updates URL on pushState/popstate (Review Focus #2)', () => {
    window.history.replaceState(null, '', '/graph?comparison=bad-id');
    const container = document.createElement('div');
    document.body.appendChild(container);
    const root = createRoot(container);

    act(() => {
      root.render(<ComparisonProvider><Probe /></ComparisonProvider>);
    });

    expect(container.querySelector('[data-testid="view"]')?.textContent).toBe('diff');
    expect(container.querySelector('[data-testid="comparison"]')?.textContent).toBe(DEFAULT_COMPARISON_ID);
    expect(window.location.pathname + window.location.search).toBe(`/diff?comparison=${DEFAULT_COMPARISON_ID}`);

    const buttons = Array.from(container.querySelectorAll('button'));
    act(() => buttons[0].click()); // go-arc42
    expect(window.location.pathname + window.location.search).toBe(`/arc42?comparison=${DEFAULT_COMPARISON_ID}`);

    act(() => buttons[1].click()); // pick-15
    expect(window.location.pathname + window.location.search).toBe('/arc42?comparison=step-01-to-step-05');

    // Invalid comparison selection is ignored
    act(() => buttons[2].click());
    expect(container.querySelector('[data-testid="comparison"]')?.textContent).toBe('step-01-to-step-05');

    // popstate updates state from browser location
    window.history.replaceState(null, '', '/chat?comparison=catalog-monolith-to-service');
    act(() => {
      window.dispatchEvent(new PopStateEvent('popstate'));
    });
    expect(container.querySelector('[data-testid="view"]')?.textContent).toBe('chat');
    expect(container.querySelector('[data-testid="comparison"]')?.textContent).toBe('catalog-monolith-to-service');

    act(() => root.unmount());
  });

  it('supports isolated test mode with syncWithUrl=false without mutating window.location', () => {
    window.history.replaceState(null, '', '/chat?comparison=step-05-to-step-06');
    const container = document.createElement('div');
    document.body.appendChild(container);
    const root = createRoot(container);

    act(() => {
      root.render(
        <ComparisonProvider initialView="diff" initialComparisonId="step-01-to-step-05" syncWithUrl={false}>
          <Probe />
        </ComparisonProvider>,
      );
    });

    expect(container.querySelector('[data-testid="view"]')?.textContent).toBe('diff');
    expect(container.querySelector('[data-testid="comparison"]')?.textContent).toBe('step-01-to-step-05');
    expect(window.location.pathname).toBe('/chat');
    act(() => root.unmount());
  });
});
```

In `frontend/src/hooks/usePreservedScroll.test.tsx`:
```tsx
import { act } from 'react';
import { createRoot } from 'react-dom/client';
import { describe, expect, it } from 'vitest';
import { usePreservedScroll } from './usePreservedScroll';

function ScrollBox({ isActive, scopeKey }: { isActive: boolean; scopeKey?: string }) {
  const ref = usePreservedScroll<HTMLDivElement>(isActive, scopeKey);
  return <div ref={ref} data-testid="box" />;
}

describe('usePreservedScroll', () => {
  it('saves scroll position while active and restores it when reactivated or switching scopeKeys (Review Focus #5)', () => {
    const container = document.createElement('div');
    document.body.appendChild(container);
    const root = createRoot(container);

    act(() => root.render(<ScrollBox isActive={true} scopeKey="comp-a" />));
    const box = container.querySelector('[data-testid="box"]') as HTMLDivElement;

    box.scrollTop = 240;
    box.scrollLeft = 45;
    act(() => box.dispatchEvent(new Event('scroll')));

    // Simulate display: none resetting scrollTop/scrollLeft to 0 while inactive
    act(() => root.render(<ScrollBox isActive={false} scopeKey="comp-a" />));
    box.scrollTop = 0;
    box.scrollLeft = 0;

    act(() => root.render(<ScrollBox isActive={true} scopeKey="comp-a" />));
    expect(box.scrollTop).toBe(240);
    expect(box.scrollLeft).toBe(45);

    // Switching scopeKey loads that scope's saved scroll (default 0) and switching back restores comp-a
    act(() => root.render(<ScrollBox isActive={true} scopeKey="comp-b" />));
    expect(box.scrollTop).toBe(0);
    box.scrollTop = 90;
    act(() => box.dispatchEvent(new Event('scroll')));

    act(() => root.render(<ScrollBox isActive={true} scopeKey="comp-a" />));
    expect(box.scrollTop).toBe(240);

    act(() => root.unmount());
  });
});
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `npm --prefix frontend run test -- src/context/ComparisonProvider.test.tsx src/hooks/usePreservedScroll.test.tsx`
Expected: FAIL with missing module errors.

- [ ] **Step 3: Implement `comparisonContext.ts`, `ComparisonProvider.tsx`, `usePreservedScroll.ts`, and `SnapshotSummary.tsx`**

- In `frontend/src/context/comparisonContext.ts`, create `ComparisonContext` and `useComparison()`.
- In `frontend/src/context/ComparisonProvider.tsx`, initialize `{ view, comparisonId }` synchronously from `parseRouteLocation(window.location)` when `syncWithUrl` is true (default `true`), otherwise from `initialView ?? 'chat'` and `getComparisonById(initialComparisonId).id`. On mount when `syncWithUrl`, call `history.replaceState` if `needsCanonicalReplace` and attach the `popstate` listener. `selectView` and `selectComparison` ignore no-op or invalid IDs, update state, and push the canonical href with `history.pushState` when `syncWithUrl` is true.
- In `frontend/src/hooks/usePreservedScroll.ts`, keep a `Map<string, { scrollTop: number; scrollLeft: number }>` in a ref; attach a `scroll` listener while `isActive` is true to save `{ scrollTop, scrollLeft }` for `scopeKey ?? 'default'`, and restore saved offsets in `useLayoutEffect` whenever `isActive` becomes `true` or `scopeKey` changes while active.
- In `frontend/src/components/common/SnapshotSummary.tsx`, render the two-column `Legacy System` vs. `Target System` card listing each snapshot's `label` and member entries (`component`, `repoId`, optional `ref`, `commitSha.slice(0, 8)`).

- [ ] **Step 4: Run tests, typecheck, and lint**

Run: `npm --prefix frontend run test -- src/context/ComparisonProvider.test.tsx src/hooks/usePreservedScroll.test.tsx && npm --prefix frontend run typecheck && npm --prefix frontend run lint`
Expected: PASS (3 tests passing, zero TS/ESLint warnings or errors).

- [ ] **Step 5: Commit**

```bash
git add frontend/src/context/comparisonContext.ts frontend/src/context/ComparisonProvider.tsx frontend/src/context/ComparisonProvider.test.tsx frontend/src/hooks/usePreservedScroll.ts frontend/src/hooks/usePreservedScroll.test.tsx frontend/src/components/common/SnapshotSummary.tsx
git commit -m "feat(frontend): add ComparisonProvider, usePreservedScroll, and SnapshotSummary (#97)"
```

---

### Task 3: Semantic `<a href>` Navbar, Snapshot Inspector, and `App.tsx` Provider Shell

**Files:**
- Modify: `frontend/src/components/Navbar.tsx:1-122`
- Create: `frontend/src/components/Navbar.test.tsx`
- Modify: `frontend/src/App.tsx:1-80`
- Modify: `frontend/src/test/setup.ts:1-8`
- Modify: `frontend/src/App.test.tsx:1-92`

**Interfaces:**
- Consumes: `useComparison` from `frontend/src/context/comparisonContext.ts`; `ComparisonProvider` from `frontend/src/context/ComparisonProvider.tsx`; `APP_VIEWS`, `buildViewHref`, `isPlainLeftClick` from `frontend/src/services/viewRouting.ts`; `SnapshotSummary` from `frontend/src/components/common/SnapshotSummary.tsx`
- Produces:
  - `NavbarProps`: `{ health: HealthStatus; onRefreshHealth: () => void }` (reads active view and comparisons from `useComparison()`)
  - `<a href="/<view>?comparison=<id>">` links in `Navbar` + `<select aria-label="Migration comparison">` + collapsible `Snapshots` toggle button (`aria-expanded`)
  - `App` wrapped in `<ComparisonProvider>` keeping all 3 view containers mounted and saving/restoring `window.scrollY` per view on tab switches (temporarily passing `selectedStep={comparison.target.stepId}` to `ChatInterface` until Task 4)

- [ ] **Step 1: Write failing tests in `frontend/src/components/Navbar.test.tsx` and update `frontend/src/App.test.tsx`**

In `frontend/src/components/Navbar.test.tsx`:
```tsx
import { act } from 'react';
import { createRoot } from 'react-dom/client';
import { describe, expect, it } from 'vitest';
import { ComparisonProvider } from '../context/ComparisonProvider';
import { useComparison } from '../context/comparisonContext';
import { Navbar } from './Navbar';

function ViewProbe() {
  const { activeView, comparison } = useComparison();
  return <output data-testid="state">{`${activeView}:${comparison.id}`}</output>;
}

describe('Navbar', () => {
  it('renders <a href> tabs with ?comparison and only intercepts plain left-clicks (Review Focus #1)', () => {
    const container = document.createElement('div');
    document.body.appendChild(container);
    const root = createRoot(container);

    act(() => {
      root.render(
        <ComparisonProvider initialView="chat" initialComparisonId="monolith-step-05-to-step-06" syncWithUrl={false}>
          <Navbar health={{ backendAvailable: false, model: 'none', message: 'Offline' }} onRefreshHealth={() => {}} />
          <ViewProbe />
        </ComparisonProvider>,
      );
    });

    const arc42Link = Array.from(container.querySelectorAll('a')).find((a) =>
      a.textContent?.includes('arc42 Architecture Views'),
    )!;
    expect(arc42Link.getAttribute('href')).toBe('/arc42?comparison=monolith-step-05-to-step-06');

    for (const init of [
      { button: 1 },
      { button: 0, ctrlKey: true },
      { button: 0, metaKey: true },
      { button: 0, shiftKey: true },
      { button: 0, altKey: true },
    ]) {
      const event = new MouseEvent('click', { bubbles: true, cancelable: true, ...init });
      act(() => {
        arc42Link.dispatchEvent(event);
      });
      expect(event.defaultPrevented).toBe(false);
      expect(container.querySelector('[data-testid="state"]')?.textContent).toBe('chat:monolith-step-05-to-step-06');
    }

    const leftClick = new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 });
    act(() => {
      arc42Link.dispatchEvent(leftClick);
    });
    expect(leftClick.defaultPrevented).toBe(true);
    expect(container.querySelector('[data-testid="state"]')?.textContent).toBe('arc42:monolith-step-05-to-step-06');

    act(() => root.unmount());
  });

  it('updates comparison from selector and toggles Legacy/Target snapshot inspector', () => {
    const container = document.createElement('div');
    document.body.appendChild(container);
    const root = createRoot(container);

    act(() => {
      root.render(
        <ComparisonProvider initialView="chat" initialComparisonId="step-05-to-step-06" syncWithUrl={false}>
          <Navbar health={{ backendAvailable: false, model: 'none', message: 'Offline' }} onRefreshHealth={() => {}} />
          <ViewProbe />
        </ComparisonProvider>,
      );
    });

    const select = container.querySelector('select[aria-label="Migration comparison"]') as HTMLSelectElement;
    act(() => {
      const setter = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value')?.set;
      setter?.call(select, 'step-01-to-step-05');
      select.dispatchEvent(new Event('change', { bubbles: true }));
    });
    expect(container.querySelector('[data-testid="state"]')?.textContent).toBe('chat:step-01-to-step-05');

    const toggle = Array.from(container.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('Snapshots'),
    )!;
    act(() => toggle.click());
    expect(container.textContent).toContain('Legacy System');
    expect(container.textContent).toContain('Target System');
    expect(container.textContent).toContain('9438b7e1');
    expect(container.textContent).toContain('fc150cc6');

    act(() => root.unmount());
  });
});
```

In `frontend/src/App.test.tsx`:
- Reset `window.history.replaceState(null, '', '/')` in `beforeEach` and `afterEach`.
- Fix stale `checkBackendHealth` mock to return `{ backendAvailable: false, model: 'none', message: 'Test mock mode' }`.
- Update tab click queries from `querySelectorAll('button')` to `querySelectorAll('a')`.
- Add a test booting from `window.history.replaceState(null, '', '/arc42?comparison=catalog-monolith-to-service')`, asserting `arc42` is active with `catalog-monolith-to-service` selected in `select[aria-label="Migration comparison"]` and preserved on all three view links' `href` attributes.

- [ ] **Step 2: Run tests to verify they fail**

Run: `npm --prefix frontend run test -- src/components/Navbar.test.tsx src/App.test.tsx`
Expected: FAIL because `Navbar` still renders `<button>` tabs and expects old props.

- [ ] **Step 3: Implement `Navbar.tsx` and wire `<ComparisonProvider>` in `App.tsx`**

- Update `frontend/src/components/Navbar.tsx` to read `{ activeView, comparison, comparisons, selectView, selectComparison }` from `useComparison()`, map icons per `AppView` (`Terminal`, `GitCompare`, `Layers`), render `<a href={buildViewHref(view.id, comparison.id)} aria-current={activeView === view.id ? 'page' : undefined}>` using `isPlainLeftClick(e)` before `e.preventDefault(); selectView(view.id)`, replace `Milestone:` with `<select aria-label="Migration comparison">`, and add a `Snapshots` toggle button rendering `<SnapshotSummary comparison={comparison} compact />` below the main navbar row when expanded.
- Update `frontend/src/App.tsx` to wrap `AppShell` in `<ComparisonProvider>`, read `{ activeView, comparison }` via `useComparison()` inside `AppShell`, keep all three view panels mounted (toggling `hidden` by `activeView === 'chat' | 'diff' | 'arc42'`), save/restore `window.scrollY` per view when `activeView` changes, and pass `selectedStep={comparison.target.stepId}` temporarily to `ChatInterface`.
- In `frontend/src/test/setup.ts`, stub `window.scrollTo = () => {};` next to `Element.prototype.scrollIntoView = () => {};` so jsdom stays quiet when `App` restores window scroll.

- [ ] **Step 4: Run full frontend tests, typecheck, and lint**

Run: `npm --prefix frontend run test && npm --prefix frontend run typecheck && npm --prefix frontend run lint`
Expected: PASS across all test suites, zero TS/ESLint warnings or errors.

- [ ] **Step 5: Commit**

```bash
git add frontend/src/components/Navbar.tsx frontend/src/components/Navbar.test.tsx frontend/src/App.tsx frontend/src/App.test.tsx frontend/src/test/setup.ts
git commit -m "feat(frontend): add middle-click view links, comparison selector, and URL shell (#97)"
```

---

### Task 4: Query Terminal Per-Comparison Threads, Legacy/Target Evidence Attribution, and Scroll Preservation

**Files:**
- Modify: `frontend/src/components/chat/SourceEvidenceCard.tsx:1-86`
- Modify: `frontend/src/components/chat/ChatMessage.tsx:1-177`
- Modify: `frontend/src/components/chat/ChatInterface.tsx:1-252`
- Modify: `frontend/src/App.tsx` (remove temporary `selectedStep` prop from `<ChatInterface />`)
- Modify: `frontend/src/components/chat/ChatInterface.test.tsx:1-105`

**Interfaces:**
- Consumes: `useComparison` from `frontend/src/context/comparisonContext.ts`; `resolveEvidenceOrigin` from `frontend/src/services/comparisons.ts`; `EvidenceOriginMatch` from `frontend/src/types/comparison.ts`; `usePreservedScroll` from `frontend/src/hooks/usePreservedScroll.ts`
- Produces:
  - `SourceEvidenceCardProps`: `{ evidence: SourceEvidence; originMatch?: EvidenceOriginMatch }`
  - `ChatInterface`: zero required props (`React.FC`), reading `{ activeView, comparison }` from `useComparison()`

- [ ] **Step 1: Write failing tests in `frontend/src/components/chat/ChatInterface.test.tsx`**

Update `renderChat` to wrap `<ChatInterface />` in `<ComparisonProvider initialView="chat" initialComparisonId={comparisonId} syncWithUrl={false}>` (with a helper button or controller to switch comparison/view inside tests), and add tests covering:
1. Session header displays both `Legacy System` (`comparison.legacy.label`) and `Target System` (`comparison.target.label`), and `submitMigrationQuery` receives `stepId: comparison.target.stepId` (`'step-06'` for `step-05-to-step-06`, `'step-05'` for `step-01-to-step-05`).
2. `SourceEvidenceCard` renders `Target System` (`catalog-service`) for `legacy-example-catalog-service@474422cf...`, `Legacy System` (`monolith`) for `legacy-example-monolith@fc150cc6...`, and `Outside selected snapshots` for an unpinned commit on `legacy-example-monolith` — while still asserting `expect(container.textContent).not.toContain('Migrated to Target')` **(Review Focus #5)**.
3. **Mid-stream comparison switching & per-comparison thread isolation (Review Focus #3):**
   - Start a pending query under `step-05-to-step-06` (streaming promise held unresolved).
   - Switch comparison to `step-01-to-step-05` — verify the UI shows a fresh thread for `step-01-to-step-05` (does NOT contain the `step-05-to-step-06` prompt or loading state).
   - Click `Reset Session` in `step-01-to-step-05`.
   - Resolve the `step-05-to-step-06` promise (`answer: 'Catalog reply'`).
   - Verify `step-01-to-step-05` still does NOT show `'Catalog reply'`.
   - Switch back to `step-05-to-step-06` — verify both the original prompt and `'Catalog reply'` are preserved!
4. **Scroll preservation (Review Focus #5):** Scroll the messages container (`data-testid="chat-messages-scroll"`), switch `activeView` away to `'diff'` and back to `'chat'`, and assert `scrollTop` is restored.

- [ ] **Step 2: Run tests to verify they fail**

Run: `npm --prefix frontend run test -- src/components/chat/ChatInterface.test.tsx`
Expected: FAIL because `ChatInterface` still requires `selectedStep`, shares a single message array, and `SourceEvidenceCard` lacks origin badges.

- [ ] **Step 3: Implement `SourceEvidenceCard.tsx`, `ChatMessage.tsx`, `ChatInterface.tsx`, and remove `selectedStep` prop in `App.tsx`**

- In `SourceEvidenceCard.tsx`, accept optional `originMatch?: EvidenceOriginMatch` and render a clear pill badge in the header/metadata bar:
  - `'legacy'` → `Legacy System` (plus `· ${originMatch.component}` when set)
  - `'target'` → `Target System` (plus `· ${originMatch.component}` when set)
  - `'external'` → `Outside selected snapshots`
- In `ChatMessage.tsx`, read `{ comparison }` from `useComparison()`, compute `resolveEvidenceOrigin(ev, comparison)` for each evidence item, and pass `originMatch` to `SourceEvidenceCard`.
- In `ChatInterface.tsx`:
  - Read `{ activeView, comparison }` from `useComparison()`; `isActive = activeView === 'chat'`.
  - Store `threads: Record<string, ChatThreadState>` (each `{ messages, input, isLoading, error }`) and `abortControllersRef = useRef<Record<string, AbortController | null>>({})`, lazily initializing any unvisited comparison with a welcome message naming `comparison.title`.
  - Capture `const targetComparisonId = comparison.id;` at the start of `handleSend`; update only `prev[targetComparisonId]` inside `onThinking`, `onDelta`, completion, `AbortError`, non-abort error, and `finally`.
  - Send `{ query: textToSend, stepId: comparison.target.stepId }` to `submitMigrationQuery`.
  - Scope `handleStop` and `clearChat` (`Reset Session`) to `comparison.id` only (`clearChat` aborts `abortControllersRef.current[comparison.id]` if running and resets only that thread).
  - Show `Legacy System` (`comparison.legacy.label`) and `Target System` (`comparison.target.label`) badges in the session header.
  - Attach `usePreservedScroll<HTMLDivElement>(isActive, comparison.id)` to the messages scroll container (`data-testid="chat-messages-scroll"`).
- In `App.tsx`, update `<ChatInterface selectedStep={...} />` to `<ChatInterface />`.

- [ ] **Step 4: Run full frontend tests, typecheck, and lint**

Run: `npm --prefix frontend run test && npm --prefix frontend run typecheck && npm --prefix frontend run lint`
Expected: PASS across all test suites, zero TS/ESLint issues.

- [ ] **Step 5: Commit**

```bash
git add frontend/src/components/chat/SourceEvidenceCard.tsx frontend/src/components/chat/ChatMessage.tsx frontend/src/components/chat/ChatInterface.tsx frontend/src/components/chat/ChatInterface.test.tsx frontend/src/App.tsx
git commit -m "feat(frontend): add per-comparison chat threads and Legacy/Target evidence attribution (#97)"
```

---

### Task 5: Comparison-Driven `Git Comparisons` (`DiffInterface`) with Pair Handling, Caching, and Origin Badges

**Files:**
- Modify: `frontend/src/components/diff/DiffInterface.tsx:1-122`
- Modify: `frontend/src/components/diff/DiffInterface.test.tsx:1-95`

**Interfaces:**
- Consumes: `useComparison` from `frontend/src/context/comparisonContext.ts`; `pairComparisonMembers` from `frontend/src/services/comparisons.ts`; `explainDiff` from `frontend/src/services/diffApi.ts`; `SnapshotSummary` from `frontend/src/components/common/SnapshotSummary.tsx`
- Produces:
  - `DiffInterface`: zero required props (`React.FC`), driven by `useComparison()`

- [ ] **Step 1: Write failing tests in `frontend/src/components/diff/DiffInterface.test.tsx`**

Replace the old standalone `/api/repositories` tests with `ComparisonProvider`-wrapped tests covering:
1. **Same-repo pair diff call & Legacy/Target file origin badges:** Under `step-05-to-step-06` (or `monolith-step-05-to-step-06`), shows `Legacy System` and `Target System` snapshot summary cards, selects `monolith` (`Legacy & Target · Same Repo`), submits `Explain changes`, asserts `explainDiff` was called with `{ repository: 'legacy-modernization-example/legacy-example-monolith', provider: 'github', base: 'fc150cc6abc1b080dfbc557514cd04299b9d031f', head: '73ab85cde6ed245fb199373fe4c3d726f3e1eb4b' }`, and verifies returned files render badges `Legacy → Target` (`modified`), `Target System Only` (`added`), and `Legacy System Only` (`deleted`).
2. **Non-same-repo guards (`target_only` and cross-repo) (Review Focus #4):**
   - Selecting `catalog-service` under `step-05-to-step-06` displays `Target System Only` with `legacy-example-catalog-service` and `474422cf` and does NOT render/submit a single-repo `explainDiff` request (`expect(explainDiff).not.toHaveBeenCalled()`).
   - Under `catalog-monolith-to-service`, displays `Legacy & Target · Different Repos` with both repositories and commits and does NOT call `explainDiff`.
3. **Per-`(comparison, component)` caching & no stale explanations (Review Focus #4):** After explaining `monolith` under `step-05-to-step-06`, switching to `step-01-to-step-05` hides the `step-05-to-step-06` explanation instead of displaying stale output; switching back to `step-05-to-step-06` restores the cached explanation without re-fetching.
4. **Backend error display:** Rejecting `explainDiff` shows the error alert scoped to the active pair without crashing.

- [ ] **Step 2: Run tests to verify they fail**

Run: `npm --prefix frontend run test -- src/components/diff/DiffInterface.test.tsx`
Expected: FAIL because `DiffInterface` still loads mock repositories from `listRepositories()`.

- [ ] **Step 3: Implement comparison-driven `DiffInterface.tsx`**

- Read `{ comparison }` from `useComparison()` and derive `pairs = pairComparisonMembers(comparison)`.
- Render `<SnapshotSummary comparison={comparison} />` at the top so Legacy System vs. Target System snapshots are immediately visible.
- Track `selectedPairKeys: Record<string, string>` (defaulting to `pairs[0]?.key ?? ''`), `explanationsByKey: Record<string, DiffExplanation>`, `errorsByKey: Record<string, string | null>`, and `loadingKeys: Record<string, boolean>` keyed by `${comparison.id}:${pair.key}`.
- Render a `<select aria-label="Component comparison">` listing each pair with its status label (`Legacy & Target · Same Repo`, `Legacy & Target · Different Repos`, `Target System Only`, `Legacy System Only`).
- If `activePair.presence === 'both' && activePair.sameRepository && activePair.legacy && activePair.target`:
  - Show Legacy (`ref` + short SHA) → Target (`ref` + short SHA) metadata and the `Explain changes` submit button calling `explainDiff({ repository: activePair.legacy.fullName, provider: activePair.legacy.provider, base: activePair.legacy.commitSha, head: activePair.target.commitSha })`, writing the result/error into `${comparison.id}:${activePair.key}` so mid-flight comparison switches never bleed state.
  - In `DiffResult`, render an origin badge per `DiffFile`: `added` → `Target System Only`, `deleted` → `Legacy System Only`, `modified` → `Legacy → Target`.
- Otherwise, render an explicit snapshot-membership summary card naming the Legacy System and/or Target System repository, ref, and short commit SHA, and explaining that single-repository Git diff only applies when both snapshots point to commits in the same repository.

- [ ] **Step 4: Run full frontend tests, typecheck, and lint**

Run: `npm --prefix frontend run test && npm --prefix frontend run typecheck && npm --prefix frontend run lint`
Expected: PASS across all test suites (including untouched `src/services/diffApi.test.ts`), zero TS/ESLint issues.

- [ ] **Step 5: Commit**

```bash
git add frontend/src/components/diff/DiffInterface.tsx frontend/src/components/diff/DiffInterface.test.tsx
git commit -m "feat(frontend): drive Git Comparisons from shared comparison with caching and origin badges (#97)"
```

---

### Task 6: Synced `arc42 Architecture Views` Snapshot Header, Scroll Preservation, and End-to-End Integration Verification

**Files:**
- Modify: `frontend/src/components/views/ViewsInterface.tsx:1-186`
- Create: `frontend/src/components/views/ViewsInterface.test.tsx`
- Modify: `frontend/src/App.test.tsx`

**Interfaces:**
- Consumes: `useComparison` from `frontend/src/context/comparisonContext.ts`; `SnapshotSummary` from `frontend/src/components/common/SnapshotSummary.tsx`; `usePreservedScroll` from `frontend/src/hooks/usePreservedScroll.ts`; `MOCK_ARC42_VIEWS` from `frontend/src/services/mockData.ts` (unchanged)
- Produces:
  - `ViewsInterface`: zero required props (`React.FC`), reading `{ activeView, comparison }` from `useComparison()`, rendering synced Legacy/Target `SnapshotSummary` header above the existing Mermaid canvas with preserved scroll

- [ ] **Step 1: Write failing tests in `frontend/src/components/views/ViewsInterface.test.tsx` and expand `frontend/src/App.test.tsx`**

In `frontend/src/components/views/ViewsInterface.test.tsx`:
- Mock `mermaid` (`default: { initialize: vi.fn(), render: vi.fn().mockResolvedValue({ svg: '<svg data-testid="mock-svg"></svg>' }) }`).
- Assert `ViewsInterface` renders the synced comparison title, `Legacy System`, `Target System`, and member repos/short SHAs, updates them when `selectComparison('catalog-monolith-to-service')` is triggered, preserves selected arc42 sub-tab (`deployment`) and zoom state while switching comparisons, and preserves canvas scroll (`data-testid="arc42-diagram-scroll"`) when `activeView` toggles `'arc42' -> 'chat' -> 'arc42'` **(Review Focus #5)**.

In `frontend/src/App.test.tsx`:
- Add an end-to-end integration test verifying:
  1. Selecting `catalog-monolith-to-service` in the Navbar while on `Query Terminal` updates `Git Comparisons` (`Legacy & Target · Different Repos`) and `arc42 Architecture Views` (`legacy-example-monolith` vs. `legacy-example-catalog-service`) to the exact same comparison, and keeps all three Navbar `<a href>` links carrying `?comparison=catalog-monolith-to-service`.
  2. Switching views preserves view-local state (e.g., selecting `Deployment (7.0)` in `arc42`, switching to `Query Terminal`, and returning to `arc42` keeps `Deployment (7.0)` selected).
  3. Browser Back (`popstate`) restores the previous view/comparison cleanly.

- [ ] **Step 2: Run tests to verify they fail**

Run: `npm --prefix frontend run test -- src/components/views/ViewsInterface.test.tsx src/App.test.tsx`
Expected: FAIL because `ViewsInterface` does not read `useComparison()` or display the Legacy/Target snapshot panel yet.

- [ ] **Step 3: Implement `ViewsInterface.tsx` updates**

- Read `{ activeView, comparison }` from `useComparison()`; `isActive = activeView === 'arc42'`.
- Replace `containerRef = useRef<HTMLDivElement>(null)` with `containerRef = usePreservedScroll<HTMLDivElement>(isActive)` on the diagram canvas scroll div (`data-testid="arc42-diagram-scroll"`).
- Add a synced Legacy vs. Target header section directly above the subheader/diagram canvas displaying `comparison.title`, `comparison.summary`, and `<SnapshotSummary comparison={comparison} compact />`.
- Leave `MOCK_ARC42_VIEWS`, the 3 arc42 sub-tabs (`Context 3.0`, `Building Block 5.0`, `Deployment 7.0`), and the zoom controls untouched.

- [ ] **Step 4: Run full verification suite (lint, typecheck, test, build)**

Run:
```bash
npm --prefix frontend run lint && npm --prefix frontend run typecheck && npm --prefix frontend run test && npm --prefix frontend run build
```
Expected: All 4 commands exit `0` — zero ESLint errors/warnings, zero TypeScript errors, all Vitest files passing, production Vite bundle succeeds. Also verify `git diff --stat` touches only `frontend/` (and `docs/superpowers/` if committed separately) with zero changes to `backend/`, `frontend/package.json`, or `frontend/package-lock.json`.

- [ ] **Step 5: Commit**

```bash
git add frontend/src/components/views/ViewsInterface.tsx frontend/src/components/views/ViewsInterface.test.tsx frontend/src/App.test.tsx
git commit -m "feat(frontend): sync arc42 view header with active comparison and add e2e sync tests (#97)"
```
