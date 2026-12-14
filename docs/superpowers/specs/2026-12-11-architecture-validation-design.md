# Design Specification: Validate Expected System Architecture (#130)

Date: 2026-12-11
Issue: `amosproj/amos2026ws01-legacy-migrator#130`
Status: Approved (2026-12-11; UI input channel open for customer review)

## 1. Intent and Purpose

Architects and project managers hold an expected view of a legacy system at each migration stage.
Today, SunsetTracker answers narrow code queries and plans to generate architecture views from the knowledge graph.
Issue `#130` adds the reverse workflow: an architect supplies expected architectural statements for a stage, and the tool checks each statement against the knowledge graph.

Each statement receives one of three verdicts:

- `Confirmed`: available graph evidence supports the statement.
- `Contradicted`: available graph evidence contradicts the statement.
- `Unclear`: available evidence is absent or insufficient for a reliable verdict.

Each verdict must include a short justification and exact references to verified evidence (graph-backed source spans, commits, deployment files, or commit-pinned coverage receipts).
When evidence is absent or weak, the tool must return `Unclear` and never guess.

## 2. Work Size and Phased Scope

This work is a **full project** because it covers research, a graph data contract, a two-step LLM evaluation engine, input adapters, automated tests, and future UI integration.

The user set a clear phase order for Sprint 9 **[User decision]**:

- **Phase 1 (In Scope for First Plan — Required in Sprint 9):** Produce the team research document (`Documentation/architecture-validation-research.md`) and a draft set of `step-06` example statements based on migration questions `Q1`, `Q4`, and `Q5`. Answer Rafael's comment on `#130` by listing every graph fact and coverage field that validation needs and every gap against `Documentation/stage-comparison-integration-plan.md`, `#159`, and `#181`–`#184`. Record the open UI and input-channel decision (Chat page vs. file upload on a dedicated page vs. both) for next week's customer meeting. The first implementation plan covers **Phase 1 only** and ends with an explicit user decision gate on whether to start Phase 2 in Sprint 9.
- **Phase 2 (Optional in Sprint 9 — Unblocked Partial Implementation):** If the user approves Phase 2 after Phase 1, build the UI-independent backend validator core: typed statement input models, two-step validator engine, `code_symbols` query adapter over current snapshots, deterministic `Unclear` coverage gates for absent runtime domains, a CLI runner for tests, and automated unit and integration tests. This phase stays independent of the customer UI decision.
- **Phase 3 (Postponed Until Dependency Tickets Merge and Customer Decides UI):** After `#159` (PR `#196`, snapshot context) and `#181`–`#184` (deployment, proxy/HTTP, database, Kafka extractors) merge into `develop`, add the five runtime query adapters, wire the customer-selected input surface (Chat page, dedicated `Validate` tab, or both) through the backend API, and enable full `step-05` to `step-06` integration tests.

## 3. Goals, Non-Goals, and Anti-Goals

### Goals

- Answer the core research question: how to provide verified, compact, multi-domain graph facts and coverage records to the LLM so it validates architecture accurately for `step-05` and `step-06`.
- Keep the backend validation engine completely independent of the input channel (Chat message, YAML or text file, or CLI).
- Evaluate free-text architectural statements with an LLM through the current `LlmProvider` interface (`backend/app/llm.py`) against safe, deterministic Neo4j graph queries.
- Attach verified, commit-pinned evidence to every `Confirmed` and `Contradicted` verdict (`SpanEvidence` items or commit-pinned `CoverageReceipt` items for zero-match absence claims).
- Prepare curated `step-06` example expectations in this repository (never in the reference system repository), based on `Q1`, `Q4`, and `Q5`, with at least one deliberately false statement that produces `Contradicted`.
- Document the open customer decision (Chat page vs. text/YAML file on a dedicated page vs. both) with clear trade-offs.
- Cover `Confirmed`, `Contradicted`, `Unclear`, evidence alignment, and reference-data integration with automated tests.

### Non-Goals

- Mermaid diagram validation (explicitly deferred to Step 2 in issue `#130`).
- Automatic fixes to code or configuration when the tool finds a deviation.
- Changes to the external reference system repository (`legacy-example-stages`).
- Re-implementation of the extractors owned by `#181` (deployment), `#182` (proxy/HTTP), `#183` (database), and `#184` (Kafka).
- Final selection of the frontend input UI before next week's customer meeting.

### Anti-Goals (Failure Modes to Prevent)

- **Prompt-only validation without retrieval or safety gates:** A different system prompt in `query_service.py` alone cannot fetch runtime graph facts and cannot stop local Ollama models from guesses when data is absent.
- **LLM guesses when data is absent:** The validator must never return `Confirmed` or `Contradicted` when a required graph domain has not completed extraction for the target component and stage.
- **Invented citations:** The validator must never return a file path, commit SHA, line range, or coverage receipt that does not come from a real graph record.
- **Model-written database queries:** The LLM must never generate Cypher or SQL queries (`Documentation/architecture/architecture-contract.md` forbids arbitrary model-generated queries).
- **Inactive-file pollution:** The validator must never scan arbitrary raw repository files, because inactive configs in `step-05` and `step-06` (such as `nginx-catalog.conf` or the frozen backend copy inside `frontend-dojo`) produce false verdicts (`Documentation/stage-comparison-research.md`).
- **Coverage-gate bypass through raw source code:** Step 3 must never receive unextracted raw code files that could leak unverified Kafka, database, or route claims before `#181`–`#184` run.

## 4. Constraints and Current Codebase State

- **Current graph data:** `Neo4jPersistenceWriter` (`backend/code-ingestion-pipeline/src/migration_assistant/adapters/outbound/neo4j.py`) currently stores only code symbols (`SymbolObservation`, `ExternalSymbolObservation`, `UnresolvedSymbolObservation`) and code relationships (`CALLS`, `IMPORTS`, `REFERENCES`). It stores metadata and line spans, not file bodies or annotation arguments like `@Path(...)`.
- **Current chat retrieval limits:** `backend/app/graph_fragments.py` loads only `legacy-example-catalog-service` symbols and selects classes by simple keyword match. A system-prompt change in `backend/app/query_service.py` does not expand what `graph_fragments.py` retrieves.
- **Active related issues:**
  - `#159` (Sprint 9, PR `#196`, ready for review): adds `Project`, `Stage`, `Snapshot`, `Component`, `ComponentState`, `File`, `Evidence`, `ExtractionRun`, `ExtractionCoverage`, and `Neo4jGraphStore`.
  - `#158` (containerized ingestion) and `#161` (draft PR `#194`, stage comparison): run inside Docker containers and read from Neo4j without local host paths to `sources.jsonl`.
  - `#162`: links source evidence cards directly to Neo4j graph nodes.
  - `#180`: generates migration-aware arc42 views from the same milestone selection and notes that `#130` stays separate.
  - `#35` (`Documentation/issue-35-insufficient-data/plan.md`): establishes explicit `LoadedScope` and insufficient-data reporting when evidence is absent.
  - `#181`–`#184`: unassigned implementation tickets for deployment, proxy/HTTP, database, and Kafka extractors.
- **LLM interface:** `backend/app/llm.py` provides `LlmProvider.complete(messages)` and `stream_reply(messages)` for local Ollama (OpenAI-compatible) and `MockLlmProvider` for offline tests. Tool-call loops do not exist in `LlmProvider`.
- **Source preview interface:** `backend/app/source_fragments.py` resolves commit-pinned `SourceFragment` previews and GitHub URLs from `sources.jsonl` when a source export exists.
- **Dependencies and license:** `pyyaml==6.0.3` and `pydantic>=2` already exist in `backend/pyproject.toml`. Avoid new third-party dependencies to keep the MIT license and SPDX SBOM clean.
- **Route naming difference:** Issue `#130` uses `/catalog` as a shorthand example, while the real `step-06` proxy routes are `/CustomerOrderServicesWeb/jaxrs/Category` and `/CustomerOrderServicesWeb/jaxrs/Product` (`Documentation/stage-comparison-research.md`).

## 5. Approaches Considered

We excluded two invalid approaches first:

- **Raw LLM-generated Cypher:** Violates `Documentation/architecture/architecture-contract.md` (`FactStore` forbids arbitrary model-generated Cypher) and fails reliably on small local Ollama models.
- **Full-repository raw file scan:** Ignores the knowledge graph required by issue `#130`, hits the inactive-file traps in `step-05` and `step-06`, and exceeds local Ollama context limits.

We then compared three valid approaches for the core validation engine:

| Approach | How It Works | Strengths | Trade-Offs |
|---|---|---|---|
| **1. One-pass stage summary and LLM judge** | Python runs fixed Neo4j queries once per stage to build a compact high-level summary (components, deployments, routes, topics, databases) with `evidenceId` tags. One `LlmProvider.complete()` call evaluates each statement against that summary. Python checks citations. | Fast on local Ollama (1 LLM call per statement). Simple to build and debug. | Full code-symbol lists do not fit in one prompt, so statements about specific Java classes or methods work poorly. |
| **2. Two-step scoped query and LLM judge (Chosen)** | Step 1 uses `LlmProvider.complete()` to select required query domains (`deployments`, `proxy_routes`, `http_clients`, `databases`, `kafka`, `code_symbols`) and target names. Step 2 runs only those safe Python queries against Neo4j and checks domain coverage; absent domains immediately yield `Unclear`. Step 3 uses `LlmProvider.complete()` to judge only the retrieved graph facts and cite `evidenceIds`, which Python verifies. | Keeps prompts small for local Ollama. Supports both runtime and code-level statements. Guarantees deterministic `Unclear` when an extractor is absent. Maps directly to `#159` and `#181`–`#184`. Works with any UI or file input. | Uses 2 LLM calls per statement (slower on local Ollama). Step 1 can select a suboptimal domain on very vague statements. |
| **3. Multi-step agent loop with graph tools** | Give the LLM read-only graph tools and let it call tools in a loop until it emits a verdict. | Flexible for deep multi-step queries across many components. | `llm.py` has no tool-call protocol yet. Local Ollama models often loop or stall on tool calls. Harder to test deterministically. |

### Selected Approach

The user chose **Approach 2 (Two-step scoped query and LLM judge)** **[User decision]**.
It answers the core research problem (how to give the LLM accurate, scoped architecture facts without context overflow or guesses), stays independent of the UI, aligns cleanly with `Documentation/stage-comparison-integration-plan.md`, and allows Phase 2 to run real tests on `code_symbols` and `MockLlmProvider`.

## 6. Design Details

Every design rule below notes its source:

- **[User decision]**: explicitly chosen or approved by the user.
- **[Assistant call]**: technical detail settled during builder review for user check.
- **[Open for customer review]**: product choice postponed until next week's customer meeting.

### 6.1 Core Engine Contract (UI-Independent)

- **[User decision]** Architects write each architectural expectation as a free-text statement evaluated by an LLM.
- **[User decision]** Keep the backend validation engine independent of how the user submits statements (Chat page, file upload, or CLI).
- The core engine accepts one typed `ValidationRequest`:
  - `evaluatedStage`: required target migration stage (for example, `step-06`).
  - `evaluatedBaselineStage`: optional earlier stage for transition claims (for example, `step-05`). When a caller overrides `evaluatedStage`, the validator ignores any file `baselineStage` that is equal to or newer than `evaluatedStage` and rejects requests where `evaluatedBaselineStage == evaluatedStage`.
  - `fileStage` and `fileBaselineStage`: optional defaults from an expectation file, recorded in `ValidationReport` so callers always see both file defaults and evaluated stages **[User decision]** (Choice 3B; aligned with `#159`, `#158`, `#161`, `#180`).
  - `statements`: list of `ExpectationStatement(id, statement, questionRef?)` items.
- Thin input adapters convert any chosen input surface into `ValidationRequest`:
  - **File adapter (YAML or plain text):** Parses a versioned file from the repository and removes any test-only metadata (such as `expectedVerdictForTest`) before any LLM prompt.
  - **Chat adapter (if selected by customer):** Parses one or more statements from a chat message in validation mode and passes the active stage from `ComparisonProvider`.

### 6.2 Two-Step Evaluation Pipeline (Approach 2)

For each `ExpectationStatement` in `ValidationRequest`:

1. **Step 1 — Scope Plan (LLM call 1):**
   - Input to `LlmProvider.complete()`: the statement text, `evaluatedStage` (and optional `evaluatedBaselineStage`), and the fixed list of **six** query domains **[Assistant call]**:
     - `deployments` (`#181`: containers, images, start scripts, Dockerfiles, ports, networks)
     - `proxy_routes` (`#182`: active nginx routes, upstreams, handled endpoints, shadowed unreachable handlers)
     - `http_clients` (`#182`: observed outbound service-to-service HTTP callers, gated independently from nginx routes)
     - `databases` (`#183`: datastores, tables, read/write/mapping-only/unused access links, duplicate-table metadata)
     - `kafka` (`#184`: topics, broker containers, producers, consumers, cross-component vs self-consumption)
     - `code_symbols` (current pipeline: components, files, classes, methods, functions, fields, and `CALLS`/`IMPORTS`/`REFERENCES` links; does not include raw file contents or `@Path(...)` values)
   - Output (validated by Pydantic JSON schema):
     - `domains`: 0 to 3 domains from the six-domain enum above. Return an empty list (`[]`) with `outOfScopeReason` when the statement falls outside all six graph domains (for example, security approvals or commit-review metadata).
     - `outOfScopeReason`: optional short reason required when `domains` is empty.
     - `components`: optional list of component hints (such as `catalog-service`, `monolith`). Empty means stage-wide.
     - `keywords`: optional path, table, topic, or symbol hints (such as `ProductResource`, `product-price-updated`).
     - `needsBaseline`: boolean (`true` when the statement compares against `evaluatedBaselineStage`, such as "no longer").
   - If the LLM returns invalid JSON or an unknown domain, retry once with a strict JSON reminder; if it still fails, return `Unclear` with reason `planner_output_invalid`.

2. **Step 2 — Deterministic Scoped Retrieval and Coverage Gate (Python):**
   - If `domains` is empty, stop immediately before querying Neo4j and return `Unclear` with reason `unsupported_domain` (including `outOfScopeReason` in the justification).
   - If `needsBaseline` is `true` and `evaluatedBaselineStage` is absent or not loaded (including after a stage override clears a file `baselineStage` equal to or newer than `evaluatedStage`), stop immediately and return `Unclear` with reason `baseline_stage_unavailable`.
   - Resolve the target stage snapshot (and baseline snapshot when `needsBaseline` is `true`).
   - **Coverage-gate granularity [Assistant call]:** Check `DomainCoverageStatus` (`"complete"`, `"partial"`, `"unknown"`, aligned with PR `#196`'s `CoverageStatus` vocabulary) per `(stage, component, domain)`.
     - Status `"complete"` means the domain extractor ran on all files of its own file types for that component and recorded unsupported constructs as explicit `UnresolvedSymbolObservation` or `unresolved` graph facts (`code_symbols` ignores non-code files owned by `#181`–`#184` so `catalog-step-06-handoff` evaluates cleanly).
     - Status `"partial"` (extractor failed mid-run or skipped files of its own type) or `"unknown"` (domain extractor did not run) stops before Step 3 and immediately returns `Unclear` with a clear justification that names the absent component and domain.
     - **Loaded vs. absent components:** Compare loaded Neo4j components against the stage's `stage.json` manifest. If a stage-declared component is absent from Neo4j (`component_not_loaded`, such as `monolith` in the single-component `catalog-step-06-handoff` fixture), stop and return `Unclear`. If a completely ingested stage omits a named component from `stage.json` (`component_absent_from_stage`, such as `catalog-service` at `step-05`), pass that verified stage-manifest absence fact (`SpanEvidence` on `stage.json` once Gap 2 lands, or a stage-manifest `CoverageReceipt`) to Step 3 (existence claims become `Contradicted`; cross-component relation claims become `Unclear`).
   - **Graph-facts-only retrieval [User decision]:** Query only structured graph records from Neo4j (or run-folder handoff records in Phase 2) for the selected domains (Choice 1A; aligned with `#159`, `#158`, `#161`, `#162`). Do **not** pass raw `SourceFragment` file contents into Step 3's prompt.
   - Build a compact `EvidenceBundle` where each item receives a short local tag (`E1`, `E2`, ...) mapped in Python to a typed `EvidenceItem`:
     - **`SpanEvidence` (`kind: "source_span"`):** Verified graph fact backed by a `SourceSpan` (`repoId`, `commitSha`, `path`, `startLine`, `endLine`, `locator`, optional `graphNodeId` for `#162`).
     - **`CoverageReceipt` (`kind: "coverage_receipt"`) [User decision]:** Commit-pinned provenance record (`snapshotId`, `stage`, `domain`, `components[]` with each `repoId` and `commitSha`, `extractor`, `coverageStatus`, `scannedFileCount`, `matchCount`) emitted when a domain ran completely and returned zero edges (Choice 2A; aligned with `#159` and `#35`).
   - Whenever positive inventory facts exist (routes, datastores, containers, topics, component symbols), include them as `SpanEvidence`. Emit a `CoverageReceipt` alongside empty edge queries (such as `http_clients` with 0 outbound calls) so pure absence claims have verifiable commit-pinned provenance.

3. **Step 3 — LLM Verdict and Deterministic Verification Gate (LLM call 2 + Python):**
   - Input to `LlmProvider.complete()`: the statement, `evaluatedStage` (and optional `evaluatedBaselineStage`), and the structured `EvidenceBundle` formatted strictly as untrusted data (no raw file text).
   - System rules in the prompt (dedicated validation system prompt):
     - Base the verdict strictly on the provided structured graph facts and coverage receipts.
     - Return JSON: `{"verdict": "Confirmed" | "Contradicted" | "Unclear", "justification": "...", "evidenceIds": ["E1", ...]}`.
     - Choose `Unclear` whenever the provided facts do not clearly prove or disprove the statement.
     - Cite only `evidenceIds` present in the bundle.
   - **Verification gate in Python (mandatory):**
     - Validate JSON with Pydantic; invalid output yields `Unclear` (`judge_output_invalid`).
     - Filter `evidenceIds` to only IDs that actually exist in the `EvidenceBundle`.
     - If `verdict` is `Confirmed` or `Contradicted` and zero valid `evidenceIds` remain, override `verdict` to `Unclear` (`missing_valid_evidence`) and note the override in the justification.
     - Replace `evidenceIds` with the full, verified `EvidenceItem` records (`SpanEvidence` and/or `CoverageReceipt`).
     - **Optional display enrichment (post-verdict only) [User decision]:** After Step 3 finishes and Python locks the verdict, if a `FragmentFetcher` (`source_fragments.py`) is configured, attach optional code previews and GitHub URLs to `SpanEvidence` items for display. Absent `sources.jsonl` never blocks validation.

### 6.3 Required Graph Data and Gap Analysis (Research Core)

This table answers Rafael's comment on issue `#130` and will be expanded with exact file-and-line citations in `Documentation/architecture-validation-research.md`:

| Query Domain | Facts Needed for `#130` (`Q1`, `Q4`, `Q5`) | Planned Owner | Identified Gaps Beyond Current Plan |
|---|---|---|---|
| **Stage and coverage context** | `Stage` -> `Snapshot` -> `Component` / `ComponentState` (`commitSha`), plus per-`(component, domain)` `DomainCoverageStatus` | `#159` (PR `#196`) | **Gap 1 (Per-domain coverage status):** PR `#196`'s `CoverageStatus` (`"complete"`, `"partial"`, `"unknown"`) marks a snapshot `"partial"` whenever any `UnresolvedSymbolObservation` exists or any non-code file yields zero symbols (including `catalog-step-06-handoff`). Validation needs per-`(component, domain)` `DomainCoverageStatus` with `scannedFileCount`, where `code_symbols` ignores non-code files owned by `#181`–`#184` and stays `"complete"` when `UnresolvedSymbolObservation` rows exist. |
| **`deployments`** | Active `StartScript` -> `Container` -> `Image` -> `Component` (`RUNS_IN`, `ACTIVE_IN_STAGE`), compose file and Dockerfile spans | `#181` | **Gap 2 (Ingestion prerequisites):** Umbrella files (`scripts-docker/`, `stage.json`, `STEPS.md`) and `Dockerfile*` globs are not ingested yet (`local_git.py` and `reference-source.yaml`). `#181` requires them. |
| **`proxy_routes`** | Active `Route` -> `ROUTES_TO` -> `Container` -> `Component`, `Endpoint` -> `HANDLED_BY` -> `SymbolObservation`, longest-prefix resolution | `#182` | **Gap 3 (Explicit shadowed/unreachable status):** Monolith `CategoryResource` and `ProductResource` remain in `step-06` code. `#182` must persist `reachability: "active" | "shadowed"` (or an explicit `SHADOWED_BY` edge) so validation can confirm *"no longer served by the monolith"* with both proxy config and monolith spans. |
| **`http_clients`** | Observed outbound HTTP callers (`CALLS_HTTP`) resolved to target components/routes, plus explicit coverage status | `#182` | **Gap 4 (Independent coverage gate):** Outbound HTTP extraction must report its own `(component, http_clients)` coverage status separately from nginx `proxy_routes`, so incomplete JS caller extraction does not block nginx route checks (`Q4`) and complete zero-hit scans can confirm *"no direct HTTP calls"* (`Q5`). |
| **`databases`** | `Component` / entity `SymbolObservation` -> `READS_WRITES` -> `Table` -> `Datastore` (`kind`, container host, database name) | `#183` | **Gap 5 (Shared table vs duplicated table):** In `step-06`, `catalog-service` uses Postgres (`product`) and `monolith` uses Db2 (`PRODUCT`). They do not share a physical table, yet they duplicate catalog data and `monolith` still reads Db2 `PRODUCT`. `#183` must key `Table` by `(datastore, table_name)` and separate `read`, `write`, `mapping_only`, and `unused`. |
| **`kafka`** | `Topic`, broker `Container`, `PUBLISHES` and `CONSUMES` edges to `SymbolObservation` | `#184` | **Gap 6 (Cross-component vs self-consumption):** Catalog consumes its own `product-price-updated` topic (`ProductPriceChanged.java`). Queries must expose producer and consumer component IDs so validation separates cross-service coupling from self-subscription. |
| **`code_symbols`** | `SymbolObservation` (`kind`, `name`, `qualifiedName`, `repoId`, `sourceSpan`) and code edges (`CALLS`, `IMPORTS`, `REFERENCES`) | Implemented today (`neo4j.py`) | **Gap 7 (No commit-history graph yet):** Issue `#130` mentions commit evidence. Current ingestion stores pinned `commitSha` per component, not `Commit -[:CHANGED]-> File` nodes. Statements that require Git commit history must return `Unclear` until commit-history ingestion exists. |
| **Transition claims (`step-05` -> `step-06`)** | Explicit query across `evaluatedBaselineStage` and `evaluatedStage` | `#159` (`Stage`) + `#161` (comparison) | **Gap 8 (Dual-stage retrieval):** Statements with temporal words (*"no longer"*, *"moved from"*) need facts from both `step-05` and `step-06` to prove a change rather than only one stage snapshot. |

### 6.4 Open Product Decisions for Customer Review (Next Week)

**[Open for customer review]** The team postponed these UI and input-channel choices until next week's customer meeting.
Because Section 6.1 decouples the core backend engine from the input channel, Phase 1 research and Phase 2 core engine tests do not depend on this choice.

1. **Primary user interface (Chat page vs. file on a dedicated page vs. both):**
   - **Option A — Chat page mode:** The architect pastes or writes expectations in the current `Chat` tab (`frontend/src/components/chat/ChatInterface.tsx`), which calls the validation engine and displays structured verdicts with source evidence cards. Benefit: no extra tab in `Navbar.tsx` and fast for quick checks. Trade-off: harder to repeat and version in Git.
   - **Option B — Expectation file on a dedicated `Validate` tab (plus CLI):** Add a 4th view (`{ id: 'validate', path: '/validate', label: 'Architecture Validation' }`) to `APP_VIEWS` in `frontend/src/services/viewRouting.ts` and `Navbar.tsx`, prefilled from `ComparisonProvider`'s `target` (`evaluatedStage`) and `legacy` (`evaluatedBaselineStage`) snapshots **[Assistant call]**. Benefit: matches `#130`'s current acceptance criteria (repository-stored file, repeatable across stages, clean verdict table). Trade-off: adds one new frontend page.
   - **Option C — Hybrid (both on top of one backend API):** Keep a repository file and CLI for repeatable tests and CI, and allow interactive validation from the `Chat` tab (or a dedicated `Validate` tab) over the same `POST /api/validate-architecture` endpoint.
2. **Expectation file format (when files are used):**
   - **Structured YAML (`.yaml`):** Validated by Pydantic (with `pyyaml==6.0.3` already in `backend/pyproject.toml`), easy for both humans and AI agents to read and write. Proposed example path: `backend/expectations/step-06.yaml`.
   - **Plain-text bullet list (`.txt` or `.md`):** Minimal syntax like `#130`'s example snippet, parsed line by line into `ExpectationStatement` items.

Curated example statements for `step-06` (stored in `backend/expectations/step-06.yaml`, valid in YAML, plain text, or Chat):

```yaml
schemaVersion: "1.0.0"
stage: "step-06" # default target stage; caller can override
baselineStage: "step-05" # optional default baseline stage for transition claims
description: "Curated architectural expectations for Catalog extraction from step-05 to step-06."
expectations:
  - id: "EXP-01"
    statement: "The catalog-service runs as a separate deployment."
    questionRef: "Q1"
    domains: ["deployments"]
    expectedVerdictForTest: "Confirmed"
  - id: "EXP-02"
    statement: "The /CustomerOrderServicesWeb/jaxrs/Product endpoint is no longer served by the monolith."
    questionRef: "Q4"
    domains: ["proxy_routes"]
    expectedVerdictForTest: "Confirmed"
  - id: "EXP-03"
    statement: "The catalog-service and the monolith do not share a physical database table."
    questionRef: "Q5"
    domains: ["databases"]
    expectedVerdictForTest: "Confirmed"
  - id: "EXP-04"
    statement: "The catalog-service publishes price updates to the monolith on Kafka topic product-price-updated."
    questionRef: "Q5"
    domains: ["kafka"]
    expectedVerdictForTest: "Confirmed"
  - id: "EXP-05"
    statement: "The monolith makes no direct HTTP calls to catalog-service."
    questionRef: "Q5"
    domains: ["http_clients"]
    expectedVerdictForTest: "Confirmed"
  - id: "EXP-06"
    statement: "The monolith serves all /CustomerOrderServicesWeb/jaxrs/Category requests."
    questionRef: "Q4"
    domains: ["proxy_routes"]
    expectedVerdictForTest: "Contradicted" # test-only metadata, never sent to the LLM
  - id: "EXP-07"
    statement: "The latest commit on catalog-service received approval from the security team."
    questionRef: "out-of-scope"
    domains: []
    expectedVerdictForTest: "Unclear"
```

### 6.5 Test Strategy

All automated tests run offline with `MockLlmProvider` (or a scripted fake `LlmProvider` injected into the validator) so CI stays fast and deterministic:

1. **Input adapter and schema tests:** Valid statements, absent required fields, duplicate IDs, stripped test-only metadata, and stage override reporting (`fileStage` vs `evaluatedStage`).
2. **All three verdict paths:** Unit tests for `Confirmed` (both `SpanEvidence` and `CoverageReceipt`), `Contradicted`, and `Unclear`.
3. **Safety gate tests:**
   - Absent or `"partial"` `(component, domain)` coverage returns `Unclear` before Step 3 runs.
   - Stage-wide query on a single-component fixture returns `Unclear` for unloaded components (`monolith`).
   - Invented `evidenceId` from the LLM forces verdict downgrade to `Unclear`.
   - Invalid LLM JSON retries once and falls back to `Unclear`.
   - Raw source code is never sent in Step 3's prompt.
4. **Evidence-alignment tests:** Verify that each returned `SpanEvidence` matches the repository, file, commit SHA, and line span of the evaluated statement, and each `CoverageReceipt` matches the queried snapshot and commits.
5. **Integration tests:**
   - **Phase 2:** Run against the committed `backend/tests/fixtures/catalog-step-06-handoff/` fixture (`code_symbols` domain for `legacy-example-catalog-service`) to verify symbol-existence statements (`Confirmed` and deliberately false `Contradicted`), unloaded-component statements (`Unclear`), and runtime statements (`Unclear` because `#181`–`#184` are absent).
   - **Phase 3:** Run against full ingested `step-05` and `step-06` Neo4j data with `#159` and `#181`–`#184` active to verify the curated `step-06` statements (with at least one deliberately false `Contradicted` statement and a zero-match `http_clients` absence check).

## 7. What Is Left to the Builder

The implementation plan and builder can decide these internal details without another user question:

- Exact module and file names inside `backend/app/` (for example, a package `backend/app/architecture_validation/` or single module files).
- Exact prompt text, retry message text, and token truncation limits for Step 1 and Step 3 prompts.
- Exact Markdown and JSON report format for CLI output.
- Exact UI layout, component structure, and Tailwind classes in Phase 3 once the customer selects Chat page, dedicated `Validate` tab, or both.
- Internal query helper layout and how the `StageFactStore` port reads from local run directories or Neo4j (aligned with the adapter pattern in PR `#194`'s `comparison_source.py`).
