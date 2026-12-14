# Architecture Validation Phase 1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Deliver Phase 1 of issue `#130` — the curated `step-06` architectural expectation file (`backend/expectations/step-06.yaml`) with automated integrity tests and the team research document (`Documentation/architecture-validation-research.md`) indexed in `Documentation/README.md`.

**Architecture:** Phase 1 stays strictly focused on research, evidence-backed gap analysis, and a testable `step-06` expectation dataset derived from migration questions `Q1`, `Q4`, and `Q5`. It documents Approach 2 (two-step scoped graph query over six domains + deterministic per-`(stage, component, domain)` coverage gate + graph-facts-only LLM judge + Python citation check) while keeping the backend engine UI-independent so next week's customer UI decision (Chat page vs. file + dedicated `Validate` tab vs. both) does not block Phase 1 or Phase 2.

**Tech Stack:** Markdown, Mermaid (`flowchart TD` / `sequenceDiagram`), YAML (`pyyaml==6.0.3` already locked in `backend/pyproject.toml`), Python 3.12, `pytest`, `ruff`, `ty`, `uv`.

**Spec:** `docs/superpowers/specs/2026-12-11-architecture-validation-design.md`

## Global Constraints

- Stay strictly inside Phase 1 scope (research document + `step-06` expectation file + fixture tests + docs index); stop at the end of Task 2 for the user's Phase 2 decision gate.
- Add zero new third-party dependencies (`pyyaml==6.0.3` and `pydantic>=2` already live in `backend/pyproject.toml`).
- Store all expectation files in this repository under `backend/expectations/`, never in `legacy-example-stages`.
- Use real `step-06` proxy routes (`/CustomerOrderServicesWeb/jaxrs/Category` and `/CustomerOrderServicesWeb/jaxrs/Product`), and document `/catalog` only as the shorthand example from `#130`.
- Cite concrete repository evidence (`stage:path:line`, `repo@sha:path:line`, `migrator:path:line`) verified from `Documentation/stage-comparison-research.md`, `Documentation/migration-verification.md`, `backend/tests/fixtures/acceptance_baseline_catalogue.json`, and local code.
- Keep Chat page vs. file on a dedicated `Validate` tab (or both) explicitly marked `[Open for customer review]` for next week.
- Sign off all commits with `git commit -s` and tagged subjects (`docs:`, `test:`), and pass all `backend/` checks (`uv run --locked ruff check .`, `uv run --locked ruff format --check .`, `uv run --locked ty check`, `uv run --locked pytest -ra`).
- Write prose in clear, concise ASD-STE100 Simplified Technical English (active voice, short sentences, no contractions).

## Review Focus

- **Malformed or duplicate YAML entries:** Empty `statement`, duplicate `id`, or invalid verdict label (`expectedVerdictForTest`) breaks downstream parsers -> pinned by `test_step06_expectations_yaml_structure_and_uniqueness` in Task 1.
- **Route shorthand trap or leaked test metadata:** Use of `#130`'s `/catalog` shorthand as an active route or verdict hints inside `statement` text corrupts evaluation -> pinned by `test_step06_statements_use_real_routes_and_clean_text` in Task 1.
- **Incomplete `#130` acceptance coverage:** Absence of any of `Q1`, `Q4`, `Q5`, or any of `Confirmed`, `Contradicted`, `Unclear` fails issue `#130` criteria -> pinned by `test_step06_expectations_cover_required_questions_and_verdicts` in Task 1.
- **Broken relative links in research docs:** Dead Markdown links in `Documentation/architecture-validation-research.md` or `Documentation/README.md` break navigation -> pinned by the Python link check in Task 2.
- **Absent graph gaps or premature UI lock-in:** Omission of any of the 8 graph gaps (`#159`, `#181`–`#184`) or the open customer UI decision leaves teammates without a complete contract -> pinned by the structural check in Task 2.

---

## File Structure

| Action | Path | Single Responsibility |
|---|---|---|
| Create | `backend/expectations/step-06.yaml` | Curated `step-06` architectural expectation statements (with `baselineStage: "step-05"`) based on `Q1`, `Q4`, and `Q5`, covering `Confirmed`, `Contradicted`, and `Unclear`. |
| Create | `backend/tests/test_architecture_expectations_fixture.py` | Automated pytest integrity checks on `backend/expectations/step-06.yaml` (schema fields, uniqueness, required questions, all three verdicts, clean statement text, real routes). |
| Create | `Documentation/architecture-validation-research.md` | Full Phase 1 research document for `#130`: Approach 2 architecture, 6-domain graph contract, 8 verified gaps against `#159` and `#181`–`#184`, `SpanEvidence` + `CoverageReceipt` rules, `step-05` -> `step-06` walkthrough, open customer UI decision, and Phase 2 recommendation. |
| Modify | `Documentation/README.md` | Add a link to `Documentation/architecture-validation-research.md` under "Research and design records". |

---

### Task 1: Curated `step-06` Expectation File and Fixture Integrity Tests

**Files:**
- Create: `backend/expectations/step-06.yaml`
- Test: `backend/tests/test_architecture_expectations_fixture.py`

**Interfaces:**
- Consumes: Ground-truth facts in `Documentation/stage-comparison-research.md`, `Documentation/migration-verification.md`, and `backend/tests/fixtures/acceptance_baseline_catalogue.json`.
- Produces: `backend/expectations/step-06.yaml` with top-level keys `schemaVersion` (`"1.0.0"`), `stage` (`"step-06"`), `baselineStage` (`"step-05"`), `description`, and `expectations[]` items `{id, statement, questionRef, domains[], expectedVerdictForTest}` (`EXP-01` through `EXP-07`), validated by `backend/tests/test_architecture_expectations_fixture.py`.

- [ ] **Step 1: Write the failing fixture integrity tests in `backend/tests/test_architecture_expectations_fixture.py`**

Create `backend/tests/test_architecture_expectations_fixture.py` with these exact tests and assertions:

```python
"""Integrity tests for the curated step-06 architectural expectations (issue #130)."""

from pathlib import Path

import yaml

EXPECTATIONS_FILE = Path(__file__).resolve().parents[1] / "expectations" / "step-06.yaml"
VALID_VERDICTS = {"Confirmed", "Contradicted", "Unclear"}
VALID_DOMAINS = {
    "deployments",
    "proxy_routes",
    "http_clients",
    "databases",
    "kafka",
    "code_symbols",
}


def _load_expectations() -> dict:
    assert EXPECTATIONS_FILE.is_file(), f"Expected file at {EXPECTATIONS_FILE}"
    data = yaml.safe_load(EXPECTATIONS_FILE.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def test_step06_expectations_yaml_structure_and_uniqueness() -> None:
    data = _load_expectations()
    assert data["schemaVersion"] == "1.0.0"
    assert data["stage"] == "step-06"
    assert data["baselineStage"] == "step-05"
    assert isinstance(data["description"], str) and data["description"].strip()

    items = data["expectations"]
    assert isinstance(items, list) and len(items) >= 7

    seen_ids: set[str] = set()
    for item in items:
        item_id = item["id"]
        assert isinstance(item_id, str) and item_id.startswith("EXP-")
        assert item_id not in seen_ids, f"Duplicate expectation id: {item_id}"
        seen_ids.add(item_id)

        statement = item["statement"]
        assert isinstance(statement, str) and len(statement.strip()) >= 15
        assert item["questionRef"] in {"Q1", "Q3", "Q4", "Q5", "out-of-scope"}
        assert isinstance(item["domains"], list) and 1 <= len(item["domains"]) <= 3
        assert set(item["domains"]) <= VALID_DOMAINS
        assert item["expectedVerdictForTest"] in VALID_VERDICTS


def test_step06_expectations_cover_required_questions_and_verdicts() -> None:
    items = _load_expectations()["expectations"]
    verdicts = {item["expectedVerdictForTest"] for item in items}
    questions = {item["questionRef"] for item in items}

    assert verdicts == VALID_VERDICTS
    assert {"Q1", "Q4", "Q5"} <= questions

    contradicted = [i for i in items if i["expectedVerdictForTest"] == "Contradicted"]
    unclear = [i for i in items if i["expectedVerdictForTest"] == "Unclear"]
    assert len(contradicted) >= 1
    assert len(unclear) >= 1


def test_step06_statements_use_real_routes_and_clean_text() -> None:
    items = _load_expectations()["expectations"]
    statements = [item["statement"] for item in items]

    for statement in statements:
        lowered = statement.lower()
        assert "expectedverdict" not in lowered
        assert "deliberately false" not in lowered
        assert "/catalog " not in lowered and not lowered.endswith("/catalog")

    joined = " ".join(statements)
    assert "/CustomerOrderServicesWeb/jaxrs/Product" in joined
    assert "/CustomerOrderServicesWeb/jaxrs/Category" in joined
    assert "product-price-updated" in joined
```

- [ ] **Step 2: Run the new tests to verify they fail**

Run from `backend/`:

```bash
uv run --locked pytest tests/test_architecture_expectations_fixture.py -v
```

Expected: FAIL with `AssertionError: Expected file at .../backend/expectations/step-06.yaml`.

- [ ] **Step 3: Create `backend/expectations/step-06.yaml`**

Write `backend/expectations/step-06.yaml` with `schemaVersion: "1.0.0"`, `stage: "step-06"`, `baselineStage: "step-05"`, a short `description`, and these 7 curated items (note: `domains` and `expectedVerdictForTest` are test/documentation metadata that the validator strips before any LLM prompt):

- `EXP-01` (`Q1`, `domains: [deployments]`, `expectedVerdictForTest: "Confirmed"`): `"The catalog-service runs as a separate deployment."`
- `EXP-02` (`Q4`, `domains: [proxy_routes]`, `expectedVerdictForTest: "Confirmed"`): `"The /CustomerOrderServicesWeb/jaxrs/Product endpoint is no longer served by the monolith."`
- `EXP-03` (`Q5`, `domains: [databases]`, `expectedVerdictForTest: "Confirmed"`): `"The catalog-service and the monolith do not share a physical database table."`
- `EXP-04` (`Q5`, `domains: [kafka]`, `expectedVerdictForTest: "Confirmed"`): `"The catalog-service publishes price updates to the monolith on Kafka topic product-price-updated."`
- `EXP-05` (`Q5`, `domains: [http_clients]`, `expectedVerdictForTest: "Confirmed"`): `"The monolith makes no direct HTTP calls to catalog-service."`
- `EXP-06` (`Q4`, `domains: [proxy_routes]`, `expectedVerdictForTest: "Contradicted"`): `"The monolith serves all /CustomerOrderServicesWeb/jaxrs/Category requests."`
- `EXP-07` (`out-of-scope`, `domains: [code_symbols]`, `expectedVerdictForTest: "Unclear"`): `"The latest commit on catalog-service received approval from the security team."` (requires commit/review history absent from the static knowledge graph).

Add a short YAML comment at the top that explains two points: `stage` and `baselineStage` are overridable defaults, and `#130`'s `/catalog` shorthand corresponds to `/CustomerOrderServicesWeb/jaxrs/Category` and `/CustomerOrderServicesWeb/jaxrs/Product` in `legacy-example-stages`.

- [ ] **Step 4: Run tests, lint, format check, and typecheck to verify Task 1 passes**

Run from `backend/`:

```bash
uv run --locked pytest tests/test_architecture_expectations_fixture.py -v
uv run --locked ruff check tests/test_architecture_expectations_fixture.py
uv run --locked ruff format --check tests/test_architecture_expectations_fixture.py
uv run --locked ty check
```

Expected: 3 passed, 0 lint errors, 0 format issues, 0 type errors.

- [ ] **Step 5: Commit Task 1**

```bash
git add backend/expectations/step-06.yaml backend/tests/test_architecture_expectations_fixture.py
git commit -s -m "test: add curated step-06 architecture expectations and fixture checks"
```

---

### Task 2: Architecture Validation Research Document and Documentation Index

**Files:**
- Create: `Documentation/architecture-validation-research.md`
- Modify: `Documentation/README.md:16-24`

**Interfaces:**
- Consumes: `backend/expectations/step-06.yaml` (`EXP-01`..`EXP-07`), `docs/superpowers/specs/2026-12-11-architecture-validation-design.md`, `Documentation/stage-comparison-research.md`, `Documentation/stage-comparison-integration-plan.md`, `Documentation/migration-verification.md`, `Documentation/issue-35-insufficient-data/plan.md`, and `backend/tests/fixtures/acceptance_baseline_catalogue.json`.
- Produces: `Documentation/architecture-validation-research.md` (linked from `Documentation/README.md`) as the primary Sprint 9 research deliverable for issue `#130` and input contract for `#159` and `#181`–`#184`.

- [ ] **Step 1: Write `Documentation/architecture-validation-research.md`**

Create `Documentation/architecture-validation-research.md` with these exact 7 sections, written in ASD-STE100 Simplified Technical English and citing verified file/line locations (`stage:path:line`, `repo@sha:path:line`, `migrator:path:line`):

1. **`## 1. Goal, Scope, and Context`:** Restate issue `#130`, answer Rafael's comment directly, cite `stage-comparison-research.md` and `stage-comparison-integration-plan.md`, and list out-of-scope items (Mermaid Step 2, automatic code fixes, reference repository changes, duplication of `#181`–`#184`).
2. **`## 2. How to Supply Architecture Facts to the LLM`:**
   - Explain why two paths are excluded: raw LLM-generated Cypher (`architecture-contract.md`) and full-repo raw file scans (inactive-file traps in `stage-comparison-research.md` §2).
   - Explain why a different system prompt in `backend/app/query_service.py` alone is insufficient (`backend/app/graph_fragments.py` retrieves only Catalog Java symbols, and local Ollama models still need deterministic coverage gates and citation checks per `#35`).
   - Summarize the three evaluated approaches (Approach 1 One-Pass Summary, Approach 2 Two-Step Scoped Query + Judge [Selected], Approach 3 Multi-Step Agent Loop) and include a valid Mermaid `flowchart TD` diagram of Approach 2 (Step 1 domain selection over 6 domains -> Step 2 safe Neo4j queries + coverage gate -> Step 3 graph-facts-only LLM judge + Python citation check -> optional post-verdict preview enrichment via `source_fragments.py`).
3. **`## 3. Required Graph Data and Gap Analysis (#159, #181–#184)`:**
   - Map all six query domains (`deployments`, `proxy_routes`, `http_clients`, `databases`, `kafka`, `code_symbols`) plus stage context and dual-stage transition checks to `#159`, `#161`, `#181`, `#182`, `#183`, and `#184`.
   - Document all **8 concrete gaps** with exact evidence citations from the repo:
     - **Gap 1:** Per-`(component, domain)` `DomainCoverageStatus` (`"complete"`, `"partial"`, `"unknown"`) + `scannedFileCount` (`#159`, PR `#196`).
     - **Gap 2:** Umbrella files (`scripts-docker/`, `stage.json`, `STEPS.md`) and `Dockerfile*` glob absent from `local_git.py` and `reference-source.yaml` (`#181`).
     - **Gap 3:** Explicit `reachability: "active" | "shadowed"` status for dead monolith routes `CategoryResource` and `ProductResource` (`#182`).
     - **Gap 4:** Independent `http_clients` coverage status separate from nginx `proxy_routes` (`#182`).
     - **Gap 5:** Physical table identity `(datastore, table_name)` to separate physical sharing vs. duplicated catalog tables across Db2 and Postgres, plus `read`/`write`/`mapping_only`/`unused` access classification (`#183`).
     - **Gap 6:** Cross-component vs. self-consumption on Kafka topic `product-price-updated` (`#184`).
     - **Gap 7:** Absence of `Commit -[:CHANGED]-> File` commit-history nodes (commit-history statements return `Unclear`).
     - **Gap 8:** Dual-stage retrieval across `evaluatedBaselineStage` (`step-05`) and `evaluatedStage` (`step-06`) for transition claims (`#159`, `#161`).
4. **`## 4. Evidence Contract, Coverage Gate, and Verdict Rules`:**
   - Document Decisions `1A` (graph facts only in Step 3; optional post-verdict display previews via `source_fragments.py`), `2A` (`SpanEvidence` + commit-pinned `CoverageReceipt` for complete zero-match absence scans, aligned with `#159` and `#35`), and `3B` (override file stage defaults and report both `fileStage` and `evaluatedStage`).
   - Document the `(stage, component, domain)` coverage gate (`"complete"` vs. `"partial"` / `"unknown"`, plus `component_not_loaded` vs. `component_absent_from_stage`, `unsupported_domain`, and `baseline_stage_unavailable`) and the mandatory Python citation verification override to `Unclear`.
5. **`## 5. Concrete Walkthrough: step-05 to step-06 Examples`:**
   - Walk through every item (`EXP-01` through `EXP-07`) in `backend/expectations/step-06.yaml` with expected verdict, required domain(s), exact verified evidence locators (citing `stage-comparison-research.md` §3 and §6 and `acceptance_baseline_catalogue.json`), and what happens if run against `step-05` vs. `step-06`.
   - Explicitly explain the `#130` `/catalog` shorthand vs. the real `/CustomerOrderServicesWeb/jaxrs/Category` and `/Product` routes.
6. **`## 6. Affected Callers and Open Product Decisions for Customer Review`:**
   - List affected modules (`backend/app/llm.py`, `backend/app/source_fragments.py`, `backend/code-ingestion-pipeline/src/migration_assistant/adapters/outbound/neo4j.py`, `backend/shared_contracts/`, `frontend/src/components/chat/ChatInterface.tsx`, `frontend/src/services/viewRouting.ts`, `frontend/src/components/Navbar.tsx`).
   - Record the **[Open for customer review]** UI and input-channel choices for next week: Option A (Chat page mode), Option B (expectation file + dedicated `Validate` tab + CLI), Option C (Hybrid over one backend API), plus YAML vs. plain-text file format. Explain why the UI-independent core engine unblocks Phase 2.
7. **`## 7. Phased Implementation Plan and Verification`:**
   - Summarize Phase 1 (complete in this PR), Phase 2 (optional Sprint 9 unblocked slice: UI-independent validator engine + `code_symbols` adapter over `catalog-step-06-handoff` + `MockLlmProvider` + CLI + unit/integration tests), and Phase 3 (postponed until `#159`, `#181`–`#184`, and customer UI decision).
   - Provide exact verification commands (`uv run --locked pytest -ra`, `ruff`, `ty`) and acceptance checks.

- [ ] **Step 2: Link the new research document in `Documentation/README.md`**

In `Documentation/README.md` under `## Research and design records` (lines 16–24), add one bullet right after `Stage comparison research`:

```markdown
- [Architecture validation research](architecture-validation-research.md) defines the two-step LLM validation design, graph-data gaps (`#159`, `#181`–`#184`), and open UI decisions for `#130`.
```

- [ ] **Step 3: Run automated link and structural checks on the documentation**

Run from repository root:

```bash
python3 -c '
import re
from pathlib import Path

doc = Path("Documentation/architecture-validation-research.md")
readme = Path("Documentation/README.md")
text = doc.read_text(encoding="utf-8")

# 1. Verify required headings, all 8 gaps, all 7 EXP IDs, and open customer decision marker
for required in [
    "## 1.", "## 2.", "## 3.", "## 4.", "## 5.", "## 6.", "## 7.",
    "Gap 1", "Gap 2", "Gap 3", "Gap 4", "Gap 5", "Gap 6", "Gap 7", "Gap 8",
    "EXP-01", "EXP-02", "EXP-03", "EXP-04", "EXP-05", "EXP-06", "EXP-07",
    "Open for customer review", "CoverageReceipt", "SpanEvidence", "```mermaid",
]:
    assert required in text, f"Missing required marker: {required}"

assert "architecture-validation-research.md" in readme.read_text(encoding="utf-8")

# 2. Verify all relative markdown file links resolve on disk
for md_file in (doc, readme):
    content = md_file.read_text(encoding="utf-8")
    for target in re.findall(r"\[[^\]]+\]\(([^)]+)\)", content):
        if target.startswith(("http://", "https://", "#", "mailto:")):
            continue
        rel_path = target.split("#", 1)[0]
        if not rel_path:
            continue
        resolved = (md_file.parent / rel_path).resolve()
        assert resolved.exists(), f"Broken link in {md_file}: {target} -> {resolved}"

print("Documentation structure and links verified.")
'
```

Expected: `Documentation structure and links verified.` with exit code 0.

- [ ] **Step 4: Run full backend verification suite**

Run from `backend/`:

```bash
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked ty check
uv run --locked pytest -ra
```

Expected: All lint, format, type, and pytest checks pass (with current optional Neo4j and reference-source skips shown clearly).

- [ ] **Step 5: Commit Task 2**

```bash
git add Documentation/architecture-validation-research.md Documentation/README.md
git commit -s -m "docs: add architecture validation research and graph gap analysis (#130)"
```

- [ ] **Step 6: Pause at Phase 1 -> Phase 2 Decision Gate**

Present the verified Phase 1 deliverables (`backend/expectations/step-06.yaml`, `backend/tests/test_architecture_expectations_fixture.py`, `Documentation/architecture-validation-research.md`, and `Documentation/README.md`) to the user and ask whether to stop after Phase 1 or start a separate plan for optional Sprint 9 Phase 2 (UI-independent validator core + `code_symbols` + CLI + tests).
