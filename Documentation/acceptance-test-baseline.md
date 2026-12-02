# Migration-Status Acceptance-Test Baseline

This document establishes the repeatable acceptance-test baseline for SunsetTracker (Issue `#31`), built on the agreed functional requirements (`Documentation/preliminary-functional-requirements.md`, `FR-06`–`FR-09`) and the verified ground truth for the `legacy-example-stages` reference system (`Documentation/migration-verification.md`).

The machine-readable catalogue lives at [`backend/tests/fixtures/acceptance_baseline_catalogue.json`](../backend/tests/fixtures/acceptance_baseline_catalogue.json) and is decoupled from any specific graph database, parser, or LLM provider so future implementations can be evaluated against the same expectations.

---

## 1. Selected Reference Baseline & Comparison Stages

| Role | Stage | Origin SHA | Summary |
| :--- | :--- | :--- | :--- |
| **Primary Baseline** | `step-06` | `842d550` | `catalog-service` (Quarkus + Postgres) extracted; `monolith` refactored to cloud-native WAR/CDI with Kafka consumer `ProductPriceChanged`; `proxy` routes `/Category` and `/Product` to `storefront-catalog:8082`. |
| **Comparison Stage** | `step-05` | `fba9759` | Pre-extraction Open Liberty `monolith` (EAR/EJB) serving both Catalog and Customer/Order; `catalog-service` does not exist yet. |

---

## 2. Shared Acceptance-Test Catalogue & Information Mapping

| ID | FR / Ground Truth | Question | Required Information to Answer | Executable in Prototype |
| :--- | :--- | :--- | :--- | :--- |
| **AT-Q1** | FR-06, FR-07 / Q1 | How far along is the migration overall and per bounded context? | Bounded contexts (`Catalog`, `Customer/Order`), active target services in `stage.json`, REST operations per component, DB ownership (Db2 vs. Postgres). | Planned |
| **AT-Q2** | FR-07 / Q2 | Which legacy features have no target counterpart yet? | Active monolith JAX-RS resources/endpoints, target service endpoints in the same context, proxy route mappings. | Planned |
| **AT-Q3** | FR-07 / Q3 | Where are the Product and Category endpoints implemented in the Catalog service? | Class/method symbols in `legacy-example-catalog-service`, JAX-RS `@Path` annotations, pinned source spans (path, line range, commit SHA). | **Yes (`step-06`)** |
| **AT-Q4** | FR-06 / Q4 | Which parts of the legacy system have already been switched off or made unreachable? | Proxy routing rules, monolith resources still in code but bypassed by proxy, unreferenced DB tables, frozen legacy copies. | Planned |
| **AT-Q5** | FR-08 / Q5 | Which legacy and target components remain coupled through shared tables, messaging routes, or direct calls? | Proxy path splitting, Kafka producers/consumers (`product-price-updated`), duplicated DB tables, absence/presence of direct HTTP calls. | Planned |
| **AT-Q6** | FR-09 / Q8 | Which legacy components or tables are plausible next decommissioning candidates? | Unreachable monolith classes, duplicated DB tables superseded by target service, unused DB tables, leftover EJB/test stubs. | Planned |

---

## 3. Expected Answers & Supporting Evidence (`step-06` vs. `step-05`)

Full expected answers and evidence pointers for each question are stored in `backend/tests/fixtures/acceptance_baseline_catalogue.json`. Highlights:

### `AT-Q3` (Currently Executable End-to-End)
* **`step-06` Expected Answer:** Catalog endpoints are implemented in `CategoryResource` and `ProductResource` inside `legacy-example-catalog-service`.
* **`step-06` Expected Evidence:**
  * `legacy-example-catalog-service@474422cf156eb9bcce4267578b089a15edcc3733`:
    * `src/main/java/com/ibm/catalog/CategoryResource.java#L17-L17` (`@Path("/CustomerOrderServicesWeb/jaxrs/Category")`)
    * `src/main/java/com/ibm/catalog/ProductResource.java#L28-L28` (`@Path("/CustomerOrderServicesWeb/jaxrs/Product")`)
* **`step-05` Expected Answer:** `catalog-service` does not exist in `step-05`; Catalog endpoints are still served by `monolith`.

### Stage Comparison Scenario (`CMP-STEP05-TO-STEP06-CATALOG`)
* Compares `AT-Q3` between `step-05` and `step-06`:
  * `step-05`: no `legacy-example-catalog-service` snapshot/stage loaded (`stage_not_loaded`).
  * `step-06`: resolves `CategoryResource` and `ProductResource` with pinned GitHub URLs and exact `@Path` fragments.

---

## 4. Running the Automated Acceptance Tests

From `backend/`:

```bash
uv run pytest tests/test_acceptance_baseline.py -v
```

What `tests/test_acceptance_baseline.py` verifies:
1. **Catalogue Integrity:** Every question in `acceptance_baseline_catalogue.json` defines `requiredInformation`, `expectedAnswers["step-06"]`, and `expectedEvidence`.
2. **Executable `AT-Q3` Scenario (`step-06`):** Runs `AT-Q3` through the FastAPI `/api/chat` endpoint using the `step-06` entity & source fixtures (`catalog-service-step-06-entities.jsonl`, `catalog-service-step-06-sources.jsonl`), verifying NDJSON `sources`, `evidence` (exact file paths, line numbers, GitHub URLs, and `@Path` fragments), and grounded `content`.
3. **Stage Comparison (`step-05` vs. `step-06`):** Executes `CMP-STEP05-TO-STEP06-CATALOG` across both stages and verifies that `step-05` reports `stage_not_loaded` while `step-06` returns the 2 expected `catalog-service` route fragments.

---

## 5. Manual Test Script

To test a running backend instance manually (for example started via `./run-tester.sh` or `uvicorn app.main:app`):

```bash
./scripts/manual_acceptance_test.sh
```

You can override the target URL or stage:

```bash
BASE_URL=http://localhost:8000 STEP_ID=step-06 ./scripts/manual_acceptance_test.sh
```

The script checks `/api/health`, submits `AT-Q3` to `/api/chat` for `step-06` (verifying `CategoryResource.java` and `ProductResource.java` in the response), and submits the `step-05` comparison query to confirm stage isolation.

---

## 6. Reusing This Baseline for Future Implementations

To evaluate a new ingestion tool, graph schema, or LLM provider against this baseline:
1. Load `backend/tests/fixtures/acceptance_baseline_catalogue.json`.
2. For each question, run it against the candidate system at `step-06` (and `step-05` for comparison scenarios).
3. Check whether the returned answer covers `expectedAnswers[stage].keyFacts` and whether the cited evidence matches `expectedEvidence` (component, `path`, `symbol`, line range, and `commitSha`).
4. Mark `executableInPrototype: true` in the catalogue as additional questions (`AT-Q1`, `AT-Q2`, `AT-Q4`, `AT-Q5`, `AT-Q6`) are wired into the query pipeline.
