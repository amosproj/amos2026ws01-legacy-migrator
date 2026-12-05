# Issue #97 — Frontend Migration Comparison Sync Design

**Date:** 2026-12-01
**Issue:** https://github.com/amosproj/amos2026ws01-legacy-migrator/issues/97
**Target workspace:** `frontend/` (frontend-only)

---

## 1. Intent and Why

SunsetTracker helps a team assess how far a legacy product has moved toward its target architecture and what remains. Today, the frontend's three views are disconnected:

- **Query Terminal (`ChatInterface`)** uses a top-bar **Milestone** dropdown (`step-06`, `step-05`, `step-01`) that selects only a single stage rather than a legacy-vs-target comparison, and its source evidence cards do not tell the reader whether a code snippet belongs to the legacy system or the target system.
- **Git Comparisons (`DiffInterface`)** ignores the top-bar selector completely and runs its own independent repo/branch picker against hardcoded mock repositories.
- **arc42 Architecture Views (`ViewsInterface`)** ignores the top-bar selector completely.
- **Navigation (`Navbar` + `App`)** uses `<button>` elements and React `useState` with no URL synchronization. Middle-clicking a view does nothing, opening a view in a new browser tab is impossible, and hiding inactive tabs with CSS `display: none` resets scroll position in real browsers.

This design synchronizes a single selected **migration comparison** (identifying both its **Legacy System** snapshot and its **Target System** snapshot) across all three views, adds URL-backed navigation so middle-clicking opens any view in a new browser tab with the same comparison preserved, keeps each view's internal state (scroll position, expanded sections, chat progress) alive across view switches, and clearly labels legacy vs. target system results in every view.

---

## 2. Goals, Non-Goals, and Anti-Goals

### Goals
- Synchronize one active `MigrationComparison` across **Query Terminal**, **Git Comparisons**, and **arc42 Architecture Views**, with a central view registry and React Context so adding a future **Graph** tab requires minimal localized wiring.
- Model each comparison with explicit `legacy` and `target` snapshots, where each snapshot can hold one or more repositories/components pinned to real commit SHAs, supporting both same-repository commit/branch comparisons and cross-repository comparisons.
- Clearly distinguish **Legacy System** vs. **Target System** results in all three views using neutral origin labels.
- Preserve each view's internal state across view switches (scroll position, expanded sections/cards, zoom, arc42 sub-tab, and active/completed chat threads) and keep separate in-memory chat threads per comparison so switching comparisons never mixes or discards conversations.
- Support native browser middle-click / modifier-click on view navigation links to open a view in a new browser tab with the active comparison preserved via the URL, plus working browser Back/Forward navigation.

### Non-Goals
- **No backend changes:** `backend/` files, endpoints, and schemas remain untouched.
- **No new npm dependencies:** `frontend/package.json` and `frontend/package-lock.json` remain untouched (avoids triggering SBOM/license regeneration).
- **No new Graph visualization tab in #97:** Issue #97 mentions `chat`, `arc42`, and `graph`, while the current app has `Query Terminal`, `Git Comparisons`, and `arc42 Architecture Views`. #97 synchronizes the three existing views and accepts `/graph` as a URL alias / future extension point.
- **No custom arbitrary repository builder:** Users select from predefined comparisons covering multi-repo stages, cross-repo comparison, and same-repo commit comparison, with an inspectable snapshot breakdown.
- **No dynamic arc42 Mermaid diagram generation:** Keep the existing hardcoded `MOCK_ARC42_VIEWS` diagrams unchanged; arc42 reflects the selected comparison through a synced Legacy vs. Target snapshot header panel.
- **No live cross-browser-tab sync:** Opening a view in a new browser tab carries the comparison over via the URL; after opening, each browser tab stays independent.

### Anti-Goals (Failure Conditions Even If Code "Works")
- **Claiming migration completion from diff/presence alone:** Must never display `"Migrated to Target"` (violates `Documentation/architecture/architecture-contract.md` and fails `ChatInterface.test.tsx`).
- **Silent comparison mismatch or stale results:** Switching comparisons must never show a previous comparison's `DiffExplanation` under a newly selected comparison, or silently mix chat answers from different comparisons into the same thread, or send a bogus single-repo `explainDiff` request for a cross-repo / single-snapshot component.
- **Hijacking other open browser tabs:** Changing the comparison in Tab A must not unexpectedly overwrite what the developer is inspecting in Tab B.
- **Breaking middle-click or reloading on plain left-click:** Plain left-click must stay an in-place SPA switch (preserving state); middle-click and Ctrl/Cmd/Shift/Alt-click must let the browser handle `<a href>` natively.

---

## 3. Constraints

- **SBOM & License CI gate (`.github/workflows/sbom.yml`):** Any change to `frontend/package.json` or `frontend/package-lock.json` triggers SPDX 3.0.1 / BSI TR-03183-2 conformance and third-party license checks. Zero new dependencies avoids this entirely.
- **ESLint React Refresh rule (`frontend/eslint.config.js`):** `react-refresh/only-export-components` is enabled as a warning. Pure types, functions, and hooks should live in `.ts` files (and the `useComparison` hook / context definition should be structured so `npm run lint` passes with zero errors and no new warnings).
- **Backend API compatibility:**
  - `POST /api/chat` (`backend/app/schemas.py`) validates `step_id` against `^step-[a-z0-9-]+$`. Every predefined comparison must have a valid `target.stepId` matching this pattern.
  - Note: when the backend runs with only `step-06-full` demo data loaded, sending `step_id: "step-05"` (for `step-01 → step-05`) will return a backend error (`"No source export is loaded for step-05."`). This is expected and honest per `architecture-contract.md` (no silent fallback to `step-06`).
  - `POST /api/diff/explain` expects `{ repository, provider, base, head }` for a single repository.
  - Keep `listRepositories()` in `frontend/src/services/diffApi.ts` intact so `frontend/src/services/diffApi.test.ts` keeps passing unchanged.
- **Source evidence SHA validation (`frontend/src/services/api.ts`):** `readEvidence` validates `commitSha` against `/^(?:[0-9a-f]{40}|[0-9a-f]{64})$/`. All catalog `commitSha` values must be real 40-char lowercase hex SHAs from `legacy-example-stages`.
- **SPA serving (`frontend/nginx.conf` & `frontend/vite.config.ts`):** `nginx.conf` already includes `try_files $uri $uri/ /index.html;` and Vite serves `index.html` for unknown paths in dev/preview, so clean paths (`/chat`, `/diff`, `/arc42`) work without hash routing.
- **Frontend CI checks (`.github/workflows/frontend-tests.yml`):** `npm run lint`, `npm run typecheck`, `npm test`, and `npm run build` must all pass on Node 20 and 22.

---

## 4. Approaches Considered

| Approach | Summary | Tradeoffs |
|---|---|---|
| **Approach 1: `useComparisonRoute` hook + explicit props from `App.tsx`** | Custom hook handles URL/History state in `App.tsx`; `App.tsx` passes `comparison` and `isActive` explicitly down as props to `Navbar`, `ChatInterface` (`→ ChatMessageList → ChatMessage`), `DiffInterface`, and `ViewsInterface`. | Most transparent data flow and simplest component unit tests (no provider wrapper), but requires prop forwarding through intermediate chat components and wiring props through `App.tsx` for every new consumer. |
| **Approach 2: React `ComparisonContext` (`ComparisonProvider` + `useComparison()` hook) *(Selected)*** | Pure TypeScript modules own comparison data and URL routing; `ComparisonProvider` wraps the app, syncs URL/History state, and exposes `{ activeView, comparison, comparisons, selectView, selectComparison }` via `useComparison()`. | Avoids prop passing through intermediate components, keeps `App.tsx` slim, and lets any future view (such as a `Graph` tab) consume the active comparison directly via `useComparison()`. Component unit tests wrap components in a small `<ComparisonProvider>` test wrapper (or pass initial state via provider props). |
| **Dropped: `react-router-dom` / external state library (Zustand)** | Install third-party router/store packages. | Ruled out: violates the zero-new-dependencies / no-SBOM-churn constraint, overkill for 3 flat routes and 2 state values, and React Router `<Routes>` unmounts inactive views by default (working against state preservation). |

**Selected:** **Approach 2 (`ComparisonContext` + `useComparison()` hook)**, chosen to avoid prop passing across intermediate components and give future views (including a Graph tab) a clean single hook.

---

## 5. Decided Architecture and Behavior

### 5.1 Central View Registry & URL Routing (`frontend/src/services/viewRouting.ts`)

- **Canonical view IDs (`AppView`):** `'chat' | 'diff' | 'arc42'` (extensible union backed by a single `APP_VIEWS` registry defining `{ id, path, label }` so adding `'graph'` later is adding one registry entry and one mounted view panel).
- **Canonical paths & aliases:**
  - `/chat` → `'chat'`
  - `/diff` → `'diff'`
  - `/arc42` → `'arc42'`
  - Aliases normalized via `history.replaceState`: `/` → `'chat'`, `/graph` → `'diff'`, `/views` → `'arc42'`.
  - Any unrecognized pathname falls back to `'chat'` with `needsCanonicalReplace: true`.
- **Query parameter:** `?comparison=<comparisonId>`.
  - Valid comparison IDs are preserved.
  - Missing or invalid `?comparison=` falls back to `DEFAULT_COMPARISON_ID` (`'step-05-to-step-06'`) with `needsCanonicalReplace: true`.
- **Link building (`buildViewHref(view, comparisonId)`):** Produces `/<view>?comparison=<validatedComparisonId>`.
- **Click guard (`isPlainLeftClick(event)`):** Returns `true` only when `event.button === 0 && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey && !event.defaultPrevented`.
  - Plain left-click calls `event.preventDefault()` and invokes `selectView(view)` (updates React state + `history.pushState` without page reload).
  - Middle-click (`button === 1`) and modifier-clicks do **not** call `preventDefault()`, letting the browser natively open the `<a href>` in a new tab with the exact view and `?comparison=<id>`.
- **History sync (`popstate`):** Listening to `window` `'popstate'` updates `activeView` and `comparisonId` from `window.location` so browser Back/Forward buttons stay synchronized.
- **No cross-tab sync:** Do not use `BroadcastChannel` or `localStorage` to synchronize comparisons across browser tabs. Each browser tab is initialized solely from its own URL (`window.location`).

### 5.2 Comparison Domain Model & Predefined Catalog (`frontend/src/types/comparison.ts`, `frontend/src/services/comparisons.ts`)

**Types:**
- `SnapshotOrigin = 'legacy' | 'target'`
- `SnapshotMember`: `{ component: string; repoId: string; fullName: string; provider: RepositoryProvider; commitSha: string; ref?: string }`
- `SystemSnapshot`: `{ id: string; label: string; stepId: string; members: SnapshotMember[] }`
- `MigrationComparison`: `{ id: string; title: string; summary: string; legacy: SystemSnapshot; target: SystemSnapshot }`
- `ComponentComparisonPair`: `{ key: string; component: string; presence: 'both' | 'legacy_only' | 'target_only'; sameRepository: boolean; legacy?: SnapshotMember; target?: SnapshotMember }`
- `EvidenceOriginMatch`: `{ origin: SnapshotOrigin | 'external'; component?: string; snapshotLabel?: string }`

**Predefined Catalog (`MIGRATION_COMPARISONS`) — using real commit SHAs from `legacy-example-stages` (`legacy-modernization-example` org):**

1. **`step-05-to-step-06`** *(default)* — Multi-repo stage transition (`step-05` → `step-06`):
   - **Legacy (`step-05`, Open Liberty Monolith Baseline, `stepId: 'step-05'`):**
     - `monolith` · `legacy-example-monolith` @ `fc150cc6abc1b080dfbc557514cd04299b9d031f` (`ref: 'step-05'`)
     - `frontend-dojo` · `legacy-example-frontend-dojo` @ `efe22530350e9b533749751c9089734473cd8f1f` (`ref: 'step-05'`)
     - `proxy` · `legacy-example-proxy` @ `2345af937539c3ffc16d8761654421ef1de18e54` (`ref: 'step-05'`)
     - `db2` · `legacy-example-db2` @ `4f4f3d276f5385c9729d377a8f18d703d86a96d9` (`ref: 'step-05'`)
   - **Target (`step-06`, Catalog Service Extracted, `stepId: 'step-06'`):**
     - `catalog-service` · `legacy-example-catalog-service` @ `474422cf156eb9bcce4267578b089a15edcc3733` (`ref: 'step-06'`)
     - `monolith` · `legacy-example-monolith` @ `73ab85cde6ed245fb199373fe4c3d726f3e1eb4b` (`ref: 'step-06'`)
     - `frontend-dojo` · `legacy-example-frontend-dojo` @ `3b8b20d65cc8aa67a14c24bff0fcfca07bca51cb` (`ref: 'step-06'`)
     - `proxy` · `legacy-example-proxy` @ `c52d9434aa7cbafbe39e1a19eb9a13a9dc3988ca` (`ref: 'step-06'`)
     - `db2` · `legacy-example-db2` @ `129ed26b68bb5f647f5460309cf0fd74641c4a0c` (`ref: 'step-06'`)
2. **`step-01-to-step-05`** — Multi-repo stage transition (`step-01` → `step-05`):
   - **Legacy (`step-01`, WebSphere Traditional Monolith, `stepId: 'step-01'`):**
     - `monolith` · `legacy-example-monolith` @ `9438b7e13795ebdddff69104f47b25a784cb759d` (`ref: 'step-01'`)
   - **Target (`step-05`, Open Liberty Monolith Baseline, `stepId: 'step-05'`):** the 4 `step-05` members above.
3. **`catalog-monolith-to-service`** — Cross-repository comparison (different repositories):
   - **Legacy (`monolith@step-05`, `stepId: 'step-05'`):**
     - `catalog` · `legacy-example-monolith` @ `fc150cc6abc1b080dfbc557514cd04299b9d031f` (`ref: 'step-05'`)
   - **Target (`catalog-service@step-06`, `stepId: 'step-06'`):**
     - `catalog` · `legacy-example-catalog-service` @ `474422cf156eb9bcce4267578b089a15edcc3733` (`ref: 'step-06'`)
4. **`monolith-step-05-to-step-06`** — Same-repository commit/tag comparison (two commits in one repository):
   - **Legacy (`monolith@step-05`, `stepId: 'step-05'`):**
     - `monolith` · `legacy-example-monolith` @ `fc150cc6abc1b080dfbc557514cd04299b9d031f` (`ref: 'step-05'`)
   - **Target (`monolith@step-06`, `stepId: 'step-06'`):**
     - `monolith` · `legacy-example-monolith` @ `73ab85cde6ed245fb199373fe4c3d726f3e1eb4b` (`ref: 'step-06'`)

**Pure helper rules:**
- `pairComparisonMembers(comparison)` pairs members by `component` name in stable order (`legacy` members first, then `target_only` members), setting `presence` (`'both' | 'legacy_only' | 'target_only'`) and `sameRepository` (`presence === 'both' && legacy.repoId === target.repoId`).
- `resolveEvidenceOrigin(evidence, comparison)`:
  1. First match exact `(repoId, commitSha)` against `target.members` and `legacy.members`. (If the same `(repoId, commitSha)` ever appeared in both snapshots, do not guess — return `{ origin: 'external' }`.)
  2. If no SHA matches, fall back to `repoId` **only** when that `repoId` appears exclusively in `legacy.members` or exclusively in `target.members`.
  3. Otherwise return `{ origin: 'external' }` (rendered as **`Outside selected snapshots`**).

### 5.3 `ComparisonContext` (`frontend/src/context/`)

- Split cleanly so ESLint `react-refresh/only-export-components` stays warning-free: e.g. `comparisonContext.ts` (context object + `useComparison()` hook + types) and `ComparisonProvider.tsx` (React component).
- `ComparisonProvider` props: `{ children: React.ReactNode; initialView?: AppView; initialComparisonId?: string; syncWithUrl?: boolean }` (defaulting `syncWithUrl = true`; optional `initialView` / `initialComparisonId` / `syncWithUrl={false}` makes isolated component unit tests trivial and clean without mutating `window.location` unless testing URL behavior).
- Exposed context value:
  - `activeView: AppView`
  - `comparison: MigrationComparison`
  - `comparisons: readonly MigrationComparison[]`
  - `selectView: (view: AppView) => void`
  - `selectComparison: (comparisonId: string) => void`
- On mount (when `syncWithUrl` is true): parses `window.location`, runs `history.replaceState` if `needsCanonicalReplace`, and subscribes to `popstate`.
- When `selectView` or `selectComparison` changes state (and `syncWithUrl` is true): pushes the new canonical URL via `history.pushState(null, '', buildViewHref(nextView, nextComparisonId))`.

### 5.4 `Navbar` (`frontend/src/components/Navbar.tsx`)

- Reads `activeView`, `comparison`, `comparisons`, `selectView`, `selectComparison` from `useComparison()`.
- Renders each view from `APP_VIEWS` as `<a href={buildViewHref(view.id, comparison.id)} aria-current={activeView === view.id ? 'page' : undefined} onClick={...}>` using `isPlainLeftClick(e)` to intercept only unmodified primary left-clicks.
- Replaces the `Milestone:` dropdown with `<select aria-label="Migration comparison">` listing all `comparisons`.
- Adds a collapsible **`Snapshots`** toggle button (`aria-expanded`) that reveals a two-column summary directly under the header row:
  - **Legacy System** (`comparison.legacy.label`) listing each member's `component`, `repoId`, `ref`, and short SHA (`commitSha.slice(0, 8)`).
  - **Target System** (`comparison.target.label`) listing the same fields.

### 5.5 `Query Terminal` (`ChatInterface`, `ChatMessageList`, `ChatMessage`, `SourceEvidenceCard`)

- Reads `comparison` and `activeView` from `useComparison()` (deriving `isActive = activeView === 'chat'`).
- **Session header:** Displays both `Legacy System` (`comparison.legacy.label`) and `Target System` (`comparison.target.label`) badges clearly alongside `Reset Session`.
- **Per-comparison in-memory chat threads:**
  - Maintains a `Record<string, ChatThreadState>` keyed by `comparison.id` where each thread holds `{ messages, input, isLoading, error }`, plus a `Record<string, AbortController | null>` ref for active streams.
  - Lazily initializes a thread with a welcome message referencing that comparison when first visited.
  - When a query is submitted under `threadComparisonId = comparison.id`, all streaming `onThinking`, `onDelta`, completion, abort, and error updates write to `threads[threadComparisonId]`. Switching comparisons while a response streams does **not** abort or misroute the stream; switching back shows the live or completed answer in its original thread.
  - `submitMigrationQuery` receives `stepId: comparison.target.stepId`.
  - `Reset Session` aborts any in-flight stream for the **currently active** comparison and resets only that comparison's thread.
- **Legacy vs. Target evidence attribution:**
  - `ChatMessage` resolves each `SourceEvidence` item using `resolveEvidenceOrigin(ev, comparison)` (for the active thread's comparison) and passes `originMatch` to `SourceEvidenceCard`.
  - `SourceEvidenceCard` displays a clear origin badge:
    - `origin === 'legacy'` → **`Legacy System`** (+ component name if present)
    - `origin === 'target'` → **`Target System`** (+ component name if present)
    - `origin === 'external'` → **`Outside selected snapshots`**
  - Never displays `"Migrated to Target"`.
- **Scroll preservation:** Uses `usePreservedScroll(isActive)` on the messages scroll container (also tracking scroll position per comparison ID so switching views or switching comparisons restores the exact scroll position).

### 5.6 `Git Comparisons` (`DiffInterface`)

- Reads `comparison` and `activeView` from `useComparison()` (`isActive = activeView === 'diff'`).
- Replaces the old standalone `/api/repositories` + base/head form with a comparison-driven interface:
  - Displays side-by-side **Legacy System** and **Target System** snapshot summary cards listing each snapshot's label, repositories, components, refs, and short SHAs.
  - Renders a **Component** `<select>` over `pairComparisonMembers(comparison)`, remembering the selected component key per comparison ID (defaulting to the first pair). Each option / card clearly indicates pair status:
    - `Legacy & Target · Same Repo`
    - `Legacy & Target · Different Repos`
    - `Target System Only`
    - `Legacy System Only`
  - **Same-repo pairs (`presence === 'both' && sameRepository`):** Enables the **`Explain changes`** button, which calls `explainDiff({ repository: pair.legacy.fullName, provider: pair.legacy.provider, base: pair.legacy.commitSha, head: pair.target.commitSha })`.
    - Caches `DiffExplanation` results in memory keyed by `${comparison.id}:${pair.key}` so switching comparisons or components never displays a stale explanation under the wrong header, and returning to a previously explained pair keeps its explanation and expanded `<details>` intact.
    - Each returned `DiffFile` is clearly badged by system origin: `added` → **`Target System Only`**, `deleted` → **`Legacy System Only`**, `modified` → **`Legacy → Target`**.
  - **Cross-repo / `legacy_only` / `target_only` pairs:** Does **not** call `explainDiff` with fabricated single-repo parameters. Instead, renders an explicit snapshot-membership summary card identifying the exact Legacy System and/or Target System repository, ref, and short SHA, and stating why a single-repository Git diff does not apply.
- **Scroll preservation:** Preserves scroll position on view switches via `usePreservedScroll(isActive)` (if the diff view scrolls its own container or window — see builder note in §6).

### 5.7 `arc42 Architecture Views` (`ViewsInterface`)

- Reads `comparison` and `activeView` from `useComparison()` (`isActive = activeView === 'arc42'`).
- Keeps `MOCK_ARC42_VIEWS` Mermaid diagrams and existing sub-tab switcher (`Context 3.0`, `Building Block 5.0`, `Deployment 7.0`) and zoom controls unchanged.
- Adds a synced **Legacy System vs. Target System** snapshot header panel above the diagram canvas showing:
  - Active comparison title & summary
  - **Legacy System** snapshot label + member chips (`component`, `repoId`, short SHA)
  - **Target System** snapshot label + member chips (`component`, `repoId`, short SHA)
- Uses `usePreservedScroll(isActive)` on the diagram canvas container (`containerRef`) so scroll/pan position survives switching tabs alongside zoom and selected arc42 sub-tab.

### 5.8 View Mounting & Scroll Preservation (`App.tsx`, `frontend/src/hooks/usePreservedScroll.ts`)

- `App.tsx` wraps the layout in `<ComparisonProvider>` and keeps all three view wrappers mounted (toggling CSS `hidden` based on `activeView`), matching the existing PR #83 pattern so React component state (expanded `<details>`, expanded evidence cards, zoom, sub-tabs, active chat streams) never unmounts on tab switches.
- `usePreservedScroll(isActive, scopeKey?)`:
  - Listens to `scroll` events on the ref container while `isActive` is `true` and stores `{ scrollTop, scrollLeft }` in a ref map keyed by `scopeKey ?? 'default'`.
  - Whenever `isActive` transitions back to `true` (or `scopeKey` changes while active), restores `element.scrollTop` and `element.scrollLeft` inside `useLayoutEffect` / `useEffect`.
  - Also preserve window-level scroll position per view in `App.tsx` (in case views like `DiffInterface` scroll the document rather than an internal fixed-height box).

---

## 6. What's Left to the Builder

- Exact Tailwind utility classes, color accents for Legacy vs. Target badges (staying consistent with the existing Vercel-minimalist `#fafafa` / `#ffffff` / `#ebebeb` / `#171717` visual tokens), and responsive wrapping in `Navbar` on narrower screens.
- Exact internal helper decomposition inside `DiffInterface` and `ChatInterface` (e.g., whether to extract a shared `<SnapshotBadgeList />` component reused by `Navbar`, `DiffInterface`, and `ViewsInterface`).
- Updating `App.test.tsx`, `ChatInterface.test.tsx`, and `DiffInterface.test.tsx` to wrap rendered trees in `<ComparisonProvider>` and adding focused unit tests for `comparisons.ts`, `viewRouting.ts`, `ComparisonProvider`, `Navbar`, `ViewsInterface`, and `usePreservedScroll`.
- Handling any stale fields in existing tests (e.g., `App.test.tsx`'s outdated `mcpAvailable`/`graphAvailable` mock fields).

---

## 7. Verification Strategy

- Automated CI gates:
  - `npm --prefix frontend run lint`
  - `npm --prefix frontend run typecheck`
  - `npm --prefix frontend run test`
  - `npm --prefix frontend run build`
- Manual browser verification checklist (things `jsdom` cannot fully prove):
  - Middle-clicking and Ctrl/Cmd-clicking each Navbar tab opens `/chat`, `/diff`, `/arc42` in a new browser tab with the same `?comparison=<id>`.
  - Changing comparison in Tab A leaves Tab B untouched.
  - Browser Back/Forward navigates between views and comparisons cleanly.
  - Scrolling down inside Chat, Diff, and arc42, switching views, and switching back restores exact scroll positions.
  - Refreshing the browser at `/arc42?comparison=catalog-monolith-to-service` lands directly on `arc42` with that comparison active.
