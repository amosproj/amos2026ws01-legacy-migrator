# Research: Architecture Validation Against Actual Implementation (#130)

*Research result for ticket `#130` · 11 Dec 2026*

This document defines how SunsetTracker validates expected architectural statements against the knowledge graph for migration stages `step-05` and `step-06`.
It builds directly on [stage-comparison-research.md](stage-comparison-research.md) and [stage-comparison-integration-plan.md](stage-comparison-integration-plan.md) from ticket `#131`, and answers the research questions raised in `#130`.

**Evidence notation** (same format as [stage-comparison-research.md](stage-comparison-research.md)):

- `step-06:<path>:<line>` refers to a file in the umbrella repository `legacy-example-stages` at a stage tag.
- `<component>@<sha>:<path>:<line>` refers to a pinned component commit from `stage.json`.
- `migrator:<path>:<line>` refers to a file in this repository.

## 1. Goal, Scope, and Context

Ticket `#130` reverses architecture view generation.
Instead of a generated diagram, an architect supplies checkable architectural statements for a migration stage (for example, `step-06`).
The tool evaluates each statement against the knowledge graph and returns one of three verdicts:

- `Confirmed`: verified graph evidence supports the statement.
- `Contradicted`: verified graph evidence contradicts the statement.
- `Unclear`: available evidence is absent or insufficient for a reliable verdict.

Every `Confirmed` and `Contradicted` verdict must include a short justification and exact source references.
When evidence is absent or weak, the tool must return `Unclear` and never guess.

Rafael's review comment on `#130` asks what graph information architecture validation requires and recommends reuse of `#131`'s research.
Sections 2 through 5 answer that question directly:

- Section 2 explains how to supply verified, compact architecture facts to the LLM without guesses or context overflow.
- Section 3 maps all required facts onto `#159` and `#181`–`#184` and records eight concrete gaps.
- Section 4 specifies the evidence contract (`SpanEvidence` and `CoverageReceipt`) and deterministic Python safety gates.
- Section 5 walks through the seven curated `step-06` statements in [step-06.yaml](../backend/expectations/step-06.yaml).

**Out of scope for `#130`:**

- Mermaid architecture diagram validation (Step 2 follow-up story).
- Automatic fixes to code or configuration.
- Modifications to the external reference system repository (`legacy-example-stages`).
- Duplication of the runtime extractors owned by `#181` (deployment), `#182` (proxy/HTTP), `#183` (database), and `#184` (Kafka).

## 2. How to Supply Architecture Facts to the LLM

The hardest technical challenge in `#130` is how to give a local LLM (Ollama) enough verified architecture facts to evaluate free-text statements reliably.

### 2.1 Why Naive Paths Fail in This Codebase

We excluded three unsafe or insufficient paths before design selection:

1. **Raw LLM-generated Cypher queries:** [architecture-contract.md](architecture/architecture-contract.md) (`FactStore`, line 285) forbids arbitrary model-generated Cypher or SQL. Local Ollama models also produce fragile Cypher syntax.
2. **Full-repository raw file scans:** Issue `#130` requires evaluation against the knowledge graph. Also, `step-05` and `step-06` contain inactive deployment and proxy files (such as `nginx-catalog.conf`, `nginx-all-quarkus.conf`, and the frozen Java EE backend copy inside `frontend-dojo`) that produce false verdicts ([stage-comparison-research.md](stage-comparison-research.md) §2 and §3c).
3. **A different system prompt alone in `query_service.py`:** Today, `migrator:backend/app/graph_fragments.py:21-98` loads only `legacy-example-catalog-service` symbols and selects classes by simple keyword match (`ROUTE_TERMS`). A prompt edit in `migrator:backend/app/query_service.py:15-76` cannot fetch deployments, nginx routes, databases, or Kafka topics. In addition, `#35` ([plan.md](issue-35-insufficient-data/plan.md) §1 and §4.2) shows that local Ollama models still invent answers or citations when Python does not enforce deterministic coverage and citation gates.

### 2.2 Evaluated Approaches

All three viable approaches reuse `LlmProvider.complete()` in `migrator:backend/app/llm.py:47-193` (local Ollama or `MockLlmProvider` for offline tests) and verify every citation in Python:

| Approach | Summary | Benefit | Trade-Off |
|---|---|---|---|
| **1. One-pass stage summary and LLM judge** | Python builds one compact summary of stage components, deployments, routes, topics, and databases, and one LLM call evaluates each statement. | Fast (1 LLM call per statement); simple to debug. | Full code-symbol lists do not fit in one prompt, so class-level statements work poorly. |
| **2. Two-step scoped query and LLM judge (Selected)** | Step 1 selects 0–3 domains from a fixed 6-domain enum (`deployments`, `proxy_routes`, `http_clients`, `databases`, `kafka`, `code_symbols`) plus component and keyword hints (returning `domains: []` and `outOfScopeReason` when a statement falls outside all six domains). Step 2 runs safe parameterized Neo4j queries and checks coverage; unsupported domains, missing baselines, or absent domains immediately yield `Unclear`. Step 3 sends only the retrieved graph facts to the LLM judge, and Python verifies every cited `evidenceId`. | Small prompts for local Ollama; supports both runtime and code-level statements; deterministic `Unclear` when extractors are absent or statements are out of scope; maps directly to `#159` and `#181`–`#184`; stays completely independent of the UI. | Uses 2 LLM calls per statement; Step 1 can select a suboptimal domain on vague text. |
| **3. Multi-step agent loop with graph tools** | Give the LLM read-only graph tools and run an iterative tool-call loop. | Flexible for complex multi-step traversals. | `migrator:backend/app/llm.py:47-62` has no tool-call protocol yet; local Ollama models often loop or fail on tool calls; tests become fragile. |

### 2.3 Selected Pipeline Architecture (Approach 2)

The core backend engine accepts one UI-independent `ValidationRequest` (`evaluatedStage`, optional `evaluatedBaselineStage`, optional `fileStage`, optional `fileBaselineStage`, and `statements[]`) and evaluates each statement through this flow:

```mermaid
flowchart TD
    IN["Input Surface (File, Chat, or CLI)"] --> REQ["ValidationRequest (evaluatedStage, evaluatedBaselineStage?, statements[])"]
    REQ --> S1["Step 1: LLM Scope Plan (LlmProvider.complete)"]
    S1 --> PCHK{"Valid JSON and 6-domain enum?"}
    PCHK -- "No (after 1 retry)" --> U1["Verdict: Unclear (planner_output_invalid)"]
    PCHK -- "Yes" --> SCHK{"In-scope domains and baseline available?"}
    SCHK -- "No (domains=[] or missing baseline)" --> U1B["Verdict: Unclear (unsupported_domain / baseline_stage_unavailable)"]
    SCHK -- "Yes" --> S2["Step 2: Deterministic Coverage Gate per (stage, component, domain)"]
    S2 --> CCHK{"Required domains complete and stage-declared components loaded?"}
    CCHK -- "No (partial, unknown, or component_not_loaded)" --> U2["Verdict: Unclear (names absent component and domain)"]
    CCHK -- "Yes (or component_absent_from_stage)" --> QRY["Run safe parameterized Neo4j queries (graph facts only)"]
    QRY --> BND["Build EvidenceBundle (E1..En -> SpanEvidence or CoverageReceipt)"]
    BND --> S3["Step 3: LLM Judge (LlmProvider.complete, structured JSON)"]
    S3 --> JCHK{"Valid JSON?"}
    JCHK -- "No (after 1 retry)" --> U3A["Verdict: Unclear (judge_output_invalid)"]
    JCHK -- "Yes" --> VCHK{"Confirmed/Contradicted has valid evidenceIds (or verdict is Unclear)?"}
    VCHK -- "No" --> U3B["Override Verdict to Unclear (missing_valid_evidence)"]
    VCHK -- "Yes" --> ENR["Optional post-verdict preview via source_fragments.py"]
    ENR --> OUT["ValidationReport (Confirmed, Contradicted, or Unclear + verified evidence)"]
```

## 3. Required Graph Data and Gap Analysis (`#159`, `#181`–`#184`)

Today, `migrator:backend/code-ingestion-pipeline/src/migration_assistant/adapters/outbound/neo4j.py:21-228` persists only `:Observation` nodes (`SymbolObservation`, `ExternalSymbolObservation`, `UnresolvedSymbolObservation`) and code relationships (`CALLS`, `IMPORTS`, `REFERENCES`).
The runtime extractors from [stage-comparison-integration-plan.md](stage-comparison-integration-plan.md) live in open tickets `#159` (PR `#196`) and `#181`–`#184`.

The table below maps every architectural validation domain for `Q1`, `Q4`, and `Q5` to its planned owner and lists **eight concrete gaps** that `#159` and `#181`–`#184` must close:

| Query Domain | Facts Needed for `#130` (`Q1`, `Q4`, `Q5`) | Planned Owner | Gap Beyond Current Implementation and Plan |
|---|---|---|---|
| **Stage and coverage context** | `Stage` -> `Snapshot` -> `Component` / `ComponentState` (`commitSha`), plus per-`(component, domain)` `DomainCoverageStatus` | `#159` (PR `#196`) | **Gap 1:** PR `#196` uses `CoverageStatus` (`"complete"`, `"partial"`, `"unknown"`), and `build_graph_context()` sets snapshot- and component-level `coverage_status = "partial"` whenever any `UnresolvedSymbolObservation` exists or any non-code file yields zero symbols (for example, `backend/tests/fixtures/catalog-step-06-handoff/` contains `Dockerfile`, `application.properties`, `import.sql`, and 22 `UnresolvedSymbolObservation` rows). If validation reads PR `#196`'s snapshot- or component-level `"partial"` directly, every `code_symbols` check returns `Unclear`. Validation therefore needs per-`(component, domain)` `DomainCoverageStatus` (`"complete"`, `"partial"`, `"unknown"`) with `scannedFileCount`, where `code_symbols` counts only code files handled by Graphify and stays `"complete"` when `UnresolvedSymbolObservation` rows exist. |
| **`deployments`** | Active `StartScript` -> `Container` -> `Image` -> `Component` (`RUNS_IN`, `ACTIVE_IN_STAGE`), compose files, Dockerfiles, ports, networks | `#181` | **Gap 2:** `migrator:backend/code-ingestion-pipeline/src/migration_assistant/adapters/outbound/git/local_git.py:78-174` ingests only `stage.json` `komponenten`, not umbrella files (`scripts-docker/`, `stage.json`, `STEPS.md`). Also, `migrator:backend/code-ingestion-pipeline/config/reference-source.yaml:23-35` matches only exact `Dockerfile` and omits `Dockerfile-catalog-native` and `Dockerfile.multistage`. `#181` requires both prerequisites. |
| **`proxy_routes`** | Active `Route` -> `ROUTES_TO` -> `Container` -> `Component`, `Endpoint` -> `HANDLED_BY` -> `SymbolObservation`, longest-prefix match | `#182` | **Gap 3:** In `step-06`, monolith `CategoryResource` (`monolith@73ab85c:src/main/java/org/pwte/example/resources/CategoryResource.java:22`) and `ProductResource` remain in code as unreachable dead code behind `nginx-catalog-native.conf`. `#182` must persist explicit `reachability: "active" \| "shadowed"` (or a `SHADOWED_BY` edge) so validation can confirm *"no longer served by the monolith"* with both proxy and monolith evidence. |
| **`http_clients`** | Observed outbound HTTP callers (`CALLS_HTTP`) resolved to target components or routes, with independent coverage status | `#182` | **Gap 4:** `#182` covers both nginx proxy routes and outbound HTTP callers. Outbound HTTP extraction must record its own `(component, http_clients)` coverage status separately from `proxy_routes`. Otherwise, incomplete Dojo JavaScript caller extraction blocks nginx route checks (`Q4`), or unrun HTTP checks falsely confirm *"no direct HTTP calls"* (`Q5`). |
| **`databases`** | `Component` / entity `SymbolObservation` -> `READS_WRITES` -> `Table` -> `Datastore` (`kind`, container host, database name) | `#183` | **Gap 5:** In `step-06`, `catalog-service` writes Postgres (`product`, `category`, `productcategory`) while `monolith` still reads Db2 `PRODUCT` (`monolith@73ab85c:src/main/java/org/pwte/example/service/CustomerOrderServicesImpl.java:77,185`). They do **not** share a physical table, yet they duplicate catalog tables across two datastores. `#183` must key `Table` by `(datastore, table_name)` and separate `read`, `write`, `mapping_only`, and `unused` access modes. |
| **`kafka`** | `Topic`, broker `Container`, `PUBLISHES` and `CONSUMES` edges to `SymbolObservation` | `#184` | **Gap 6:** `catalog-service` subscribes to its own `product-price-updated` topic (`catalog-service@474422c:src/main/java/com/ibm/catalog/ProductPriceChanged.java:9`). Queries must expose producer and consumer component IDs so validation distinguishes cross-component coupling (`catalog-service` -> `monolith`) from self-consumption. |
| **`code_symbols`** | `SymbolObservation` (`kind`, `name`, `qualifiedName`, `repoId`, `sourceSpan`) and code edges (`CALLS`, `IMPORTS`, `REFERENCES`) | Current pipeline (`neo4j.py`) | **Gap 7:** Issue `#130` mentions commit evidence. Current ingestion stores pinned `commitSha` values per component, not `Commit -[:CHANGED]-> File` nodes or review metadata. Statements that depend on Git commit history or external approvals must return `Unclear` until commit-history ingestion exists. |
| **Transition claims (`step-05` -> `step-06`)** | Dual-stage lookup across `evaluatedBaselineStage` and `evaluatedStage` | `#159` + `#161` | **Gap 8:** Temporal statements (such as *"is no longer served by the monolith"*) require facts from both `step-05` and `step-06`. Step 2 must query both snapshots explicitly when `needsBaseline` is `true`, and return `Unclear` (`baseline_stage_unavailable`) if `step-05` is not loaded. |

## 4. Evidence Contract, Coverage Gate, and Verdict Rules

Three explicit design decisions align `#130` with active Sprint 9 issues:

### 4.1 Graph Facts Only in Step 3 (Decision 1A)

- **Alignment:** `#159` (PR `#196`), `#158`, `#161` (PR `#194`), and `#162`.
- **Rule:** Step 2 queries only structured graph facts from Neo4j and never passes raw source file bodies into Step 3's LLM prompt.
- **Reason:** `#159` stores metadata and spans in Neo4j rather than file text, and `#158` / `#161` run inside Docker without local host paths to `sources.jsonl`. Graph-facts-only input also prevents raw Java class text (such as `ProductResource.java`) from a bypass of the `kafka` or `databases` coverage gates before `#183` and `#184` run.
- **Display previews:** After Step 3 finishes and Python locks the verdict, `migrator:backend/app/source_fragments.py:73-79` can attach optional code previews and GitHub URLs to `SpanEvidence` items when a source store exists.

### 4.2 Typed Evidence: `SpanEvidence` and `CoverageReceipt` (Decision 2A)

- **Alignment:** `#159` (PR `#196`), `#35` ([plan.md](issue-35-insufficient-data/plan.md) §4.1), and `#181`–`#184`.
- **Rule:** Every `evidenceId` (`E1`, `E2`, ...) in Step 2's `EvidenceBundle` maps to one of two verified Python models:
  - **`SpanEvidence` (`kind: "source_span"`):** Carries `repoId`, `commitSha`, `path`, `startLine`, `endLine`, canonical locator (`git:<repo>@<sha>:<path>#L<a>-L<b>`), and optional `graphNodeId` (for `#162`'s `View in Graph` button).
  - **`CoverageReceipt` (`kind: "coverage_receipt"`):** Carries `snapshotId`, `stage`, `domain`, `components[]` (each `repoId` and `commitSha`), `extractor`, `coverageStatus`, `scannedFileCount`, and `matchCount`.
- **Reason:** Pure absence claims (such as `EXP-05`: *"The monolith makes no direct HTTP calls to catalog-service"*) produce zero edges when extraction succeeds. A commit-pinned `CoverageReceipt` built from `#159`'s `:ExtractionRun`, `:Snapshot`, and `:ComponentState` coverage properties (modeled by `ExtractionCoverage`) gives verifiable provenance for `Confirmed`, whereas an incomplete or absent extractor still forces `Unclear`.

### 4.3 Stage Override Reporting (Decision 3B)

- **Alignment:** `#159` (PR `#196`), `#158`, `#161` (PR `#194`), `#180`, and `#97`.
- **Rule:** Any `stage` (or `baselineStage`) inside an expectation file acts as an overridable default. `ValidationReport` always records `fileStage` and `fileBaselineStage` (when a file supplied them) alongside `evaluatedStage` and `evaluatedBaselineStage` (actually checked). When a caller overrides `evaluatedStage`, the validator ignores any file `baselineStage` that is equal to or newer than `evaluatedStage` and rejects requests where `evaluatedBaselineStage == evaluatedStage`.
- **Reason:** An architect can switch the shared stage selector (`#97`) between `step-05` and `step-06` to run one target expectation set against both stages and observe deviations change from `Contradicted` to `Confirmed`.

### 4.4 Deterministic Safety Gates in Python

1. **Out-of-scope and baseline pre-checks:**
   - **Unsupported domains:** If Step 1 returns `domains: []` (with `outOfScopeReason`), Step 2 stops immediately before querying Neo4j and returns `Unclear` (`unsupported_domain`).
   - **Baseline availability:** If `needsBaseline` is `true` and `evaluatedBaselineStage` is absent or not loaded (including after a stage override clears an invalid file `baselineStage`), Step 2 stops immediately and returns `Unclear` (`baseline_stage_unavailable`).
2. **Coverage-gate granularity and absent components:** Step 2 checks `DomainCoverageStatus` (`"complete"`, `"partial"`, `"unknown"`) per `(stage, component, domain)`.
   - **Domain status rules:** Status `"complete"` means the domain extractor ran on all files of its own file types for that component and recorded unsupported constructs as explicit `UnresolvedSymbolObservation` or `unresolved` facts (`code_symbols` ignores non-code files owned by `#181`–`#184`). Status `"partial"` (extractor failed mid-run or skipped files of its own type) or `"unknown"` (domain extractor did not run) stops immediately before Step 3 and returns `Unclear`.
   - **Stage-declared vs. absent components:** When Step 1 names a component (or leaves `components` empty for a stage-wide check), Step 2 compares loaded Neo4j components against the stage's `stage.json` manifest:
     - `component_not_loaded`: the component belongs to that stage's `stage.json` (for example, `monolith` in `step-06`), yet the snapshot lacks it (as in the single-component `catalog-step-06-handoff` fixture). Step 2 stops immediately and returns `Unclear`.
     - `component_absent_from_stage`: the stage snapshot loaded every component in `stage.json`, and `stage.json` omits the named component (for example, `catalog-service` does not exist at `step-05`). Step 2 passes that verified `Stage` / `stage.json` absence fact as a verified `EvidenceItem` (`SpanEvidence` on `stage.json` once Gap 2 lands, or a stage-manifest `CoverageReceipt`) to Step 3: positive existence claims (`EXP-01`, `EXP-04`) become `Contradicted`, while cross-component relation claims (`EXP-03`, `EXP-05`) become `Unclear` because one side of the relation does not exist in that stage.
3. **Citation verification gate:** Pydantic validates Step 3's JSON output. Python discards any `evidenceId` absent from the `EvidenceBundle`. If `verdict` is `Confirmed` or `Contradicted` and zero valid `evidenceIds` remain, Python overrides `verdict` to `Unclear` (`missing_valid_evidence`).
4. **Invalid LLM JSON:** Step 1 and Step 3 retry once with a strict JSON reminder; a second failure returns `Unclear` (`planner_output_invalid` or `judge_output_invalid`).

## 5. Concrete Walkthrough: `step-05` to `step-06` Examples

The curated expectation file [step-06.yaml](../backend/expectations/step-06.yaml) defines seven statements (`EXP-01` through `EXP-07`) grounded in [acceptance-test-baseline.md](acceptance-test-baseline.md), [migration-verification.md](migration-verification.md), and [stage-comparison-research.md](stage-comparison-research.md).

**Route naming note:** Issue `#130` mentions `/catalog` as a shorthand example.
In `legacy-example-stages`, the real `step-06` Catalog routes are `/CustomerOrderServicesWeb/jaxrs/Category` and `/CustomerOrderServicesWeb/jaxrs/Product` (`proxy@c52d943:nginx-catalog-native.conf:42-43,51-52`).
All curated statements in [step-06.yaml](../backend/expectations/step-06.yaml) use those real paths.

| ID | Question | Domain(s) | `step-06` Verdict | `step-05` Verdict (Override) | Verified Evidence Sources (`step-06` / `step-05`) |
|---|---|---|---|---|---|
| **`EXP-01`** | `Q1` | `deployments` | `Confirmed` | `Contradicted` | `SpanEvidence`: `step-06:scripts-docker/build-and-run-catalog.sh:29-30`, `step-06:scripts-docker/docker-compose-catalog-native.yml:37-44` (`storefront-catalog` new in `step-06`; absent in `step-05` active compose `docker-compose-splitted-frontend-open.yml`). |
| **`EXP-02`** | `Q4` | `proxy_routes` | `Confirmed` | `Unclear` (`baseline_stage_unavailable` without an earlier baseline; `Contradicted` if an earlier baseline such as `step-04` is supplied) | `SpanEvidence`: `proxy@c52d943:nginx-catalog-native.conf:17-19,51-52` routes `/CustomerOrderServicesWeb/jaxrs/Product` to `storefront-catalog:8082`; `catalog-service@474422c:src/main/java/com/ibm/catalog/ProductResource.java:28` handles it; monolith handler is `shadowed`. At `step-05`, `proxy@2345af9:nginx-splitted-frontend-open.conf:9-10,29` routes it to `storefront-backend-open:9080`. |
| **`EXP-03`** | `Q5` | `databases` | `Confirmed` | `Unclear` (`component_absent_from_stage`: `catalog-service` does not exist in `step-05`) | `SpanEvidence`: `monolith@73ab85c:src/main/liberty/config/server.xml:54-76` + `monolith@73ab85c:src/main/resources/META-INF/persistence.xml:7-17` -> Db2 `ORDERDB` (`storefront-db2`); `catalog-service@474422c:src/main/resources/application.properties:6,10,16` -> Postgres `postgres` (`postgres`). Separate physical datastores; justification notes duplicated `PRODUCT` data (`monolith@73ab85c:src/main/java/org/pwte/example/service/CustomerOrderServicesImpl.java:77,185`). |
| **`EXP-04`** | `Q5` | `kafka` | `Confirmed` | `Contradicted` (`component_absent_from_stage` + no Kafka started in `step-05`) | `SpanEvidence`: `catalog-service@474422c:src/main/java/com/ibm/catalog/ProductResource.java:95-96` publishes `product-price-updated`; `monolith@73ab85c:src/main/java/org/pwte/example/ProductPriceChanged.java:14` + `monolith@73ab85c:src/main/resources/META-INF/microprofile-config.properties:1-3,6` consumes it via `step-06:scripts-docker/docker-compose-kafka.yml:22-37`. No Kafka started in `step-05`. |
| **`EXP-05`** | `Q5` | `http_clients` | `Confirmed` | `Unclear` (`component_absent_from_stage`: `catalog-service` does not exist in `step-05`) | `CoverageReceipt`: `domain=http_clients`, `coverageStatus="complete"`, pinned to `monolith@73ab85c` and `catalog-service@474422c`, `matchCount=0` (matches `AT-Q5` in [acceptance_baseline_catalogue.json](../backend/tests/fixtures/acceptance_baseline_catalogue.json)). |
| **`EXP-06`** | `Q4` | `proxy_routes` | `Contradicted` (deliberately false) | `Confirmed` | `SpanEvidence`: `proxy@c52d943:nginx-catalog-native.conf:17-19,42-43` routes `/CustomerOrderServicesWeb/jaxrs/Category` to `storefront-catalog:8082`, handled by `catalog-service@474422c:src/main/java/com/ibm/catalog/CategoryResource.java:17`; `monolith@73ab85c:src/main/java/org/pwte/example/resources/CategoryResource.java:22` is `shadowed`. |
| **`EXP-07`** | `out-of-scope` | none (`domains: []`) | `Unclear` | `Unclear` | Gap 7: No security-review or commit-approval facts exist in the knowledge graph; Step 1 emits `domains: []` (`outOfScopeReason`) and Step 2 deterministically returns `Unclear` (`unsupported_domain`) before Step 3. |

## 6. Affected Callers and Open Product Decisions for Customer Review

### 6.1 Affected Components and Callers

- **Backend LLM interface:** `migrator:backend/app/llm.py:47-193` (reused unchanged via `LlmProvider.complete()`).
- **Backend source previews:** `migrator:backend/app/source_fragments.py:73-79` (optional post-verdict preview enrichment).
- **Shared graph contracts:** `migrator:backend/shared_contracts/records.py` (extended with per-domain coverage fields alongside `#159` and `#181`–`#184`).
- **Neo4j persistence and queries:** `migrator:backend/code-ingestion-pipeline/src/migration_assistant/adapters/outbound/neo4j.py` and PR `#196`'s `Neo4jGraphStore`.
- **Frontend UI (pending customer decision):** `migrator:frontend/src/components/chat/ChatInterface.tsx`, `migrator:frontend/src/services/viewRouting.ts:4-8`, and `migrator:frontend/src/components/Navbar.tsx:14-106`.

### 6.2 Open Product Decisions for Customer Review

**[Open for customer review]** The team agreed to ask the customer next week before it locks the UI and input format:

1. **Input surface and UI:**
   - **Option A — Chat page mode:** The architect sends expectations in `ChatInterface.tsx`, which invokes the validation engine and renders structured verdicts with source evidence cards. Adds no new tab in `Navbar.tsx`, but is harder to version in Git and repeat across stages.
   - **Option B — Expectation file on a dedicated `Validate` tab (plus CLI):** Add a 4th tab (`{ id: 'validate', path: '/validate', label: 'Architecture Validation' }`) to `APP_VIEWS` in `viewRouting.ts`, prefilled from `ComparisonProvider`'s `target` and `legacy` snapshots, to upload or select a repository file. Matches current `#130` acceptance criteria and repeatable automated runs, at the cost of one new page.
   - **Option C — Hybrid:** Keep a repository file and CLI for repeatable tests and CI, and allow interactive checks from `Chat` (or `Validate`) over the same `POST /api/validate-architecture` endpoint.
2. **Expectation file format (when files stay in scope):**
   - **Structured YAML (`.yaml`):** Validated by Pydantic with locked `pyyaml==6.0.3`; easy for humans and AI agents to read and write (demonstrated in [step-06.yaml](../backend/expectations/step-06.yaml)).
   - **Plain-text bullet list (`.txt` / `.md`):** Minimal line-by-line format similar to `#130`'s example snippet.

Because the core backend validation engine accepts `ValidationRequest(evaluatedStage, evaluatedBaselineStage?, fileStage?, statements[])`, **all three UI options call the exact same backend engine**.
This decoupling keeps Phase 1 and Phase 2 completely unblocked.

## 7. Phased Implementation Plan and Verification

### 7.1 Phased Delivery

- **Phase 1 (Complete in Sprint 9 — Research and Curated Expectations):**
  - [architecture-validation-research.md](architecture-validation-research.md) (this document) linked in [README.md](README.md).
  - [step-06.yaml](../backend/expectations/step-06.yaml) with automated integrity tests in [test_architecture_expectations_fixture.py](../backend/tests/test_architecture_expectations_fixture.py).
  - Detailed design specification in [2026-12-11-architecture-validation-design.md](../docs/superpowers/specs/2026-12-11-architecture-validation-design.md).
- **Phase 2 (Optional in Sprint 9 — Unblocked Backend Core):**
  - Implement the UI-independent Approach 2 validator engine (`ValidationRequest`, `ValidationReport`, `SpanEvidence`, `CoverageReceipt`, Step 1 planner, Step 2 `code_symbols` adapter + `(stage, component, domain)` coverage gate, Step 3 judge + Python citation check).
  - Add a CLI runner (like `backend/app/stage_compare.py`) and offline unit and integration tests against `backend/tests/fixtures/catalog-step-06-handoff/` with `MockLlmProvider` to prove `Confirmed` and `Contradicted` on `code_symbols` and deterministic `Unclear` for unloaded components (`monolith`) and absent runtime extractors (`#181`–`#184`).
- **Phase 3 (Postponed Until `#159`, `#181`–`#184`, and Customer UI Decision):**
  - Add Neo4j query adapters for `deployments`, `proxy_routes`, `http_clients`, `databases`, and `kafka`.
  - Expose `POST /api/validate-architecture` and wire the customer-selected UI (Chat mode, `Validate` tab, or both).
  - Enable full `step-05` -> `step-06` Neo4j integration tests over [step-06.yaml](../backend/expectations/step-06.yaml).

### 7.2 Verification Commands

Run from `backend/` (per [testing.md](development/testing.md)):

```bash
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked ty check
uv run --locked pytest -ra
```

Verify the Phase 1 curated expectations directly:

```bash
uv run --locked pytest tests/test_architecture_expectations_fixture.py -v
```
