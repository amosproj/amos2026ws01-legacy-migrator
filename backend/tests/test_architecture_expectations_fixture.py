"""Integrity tests for the curated step-06 architectural expectations (issue #130)."""

from pathlib import Path

import yaml

EXPECTATIONS_FILE = Path(__file__).resolve().parents[1] / "expectations" / "step-06.yaml"
RESEARCH_DOC = (
    Path(__file__).resolve().parents[2] / "Documentation" / "architecture-validation-research.md"
)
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


def test_research_doc_resolves_pr196_coverage_status_conflict() -> None:
    text = RESEARCH_DOC.read_text(encoding="utf-8")
    assert "UnresolvedSymbolObservation" in text
    assert "catalog-step-06-handoff" in text
    assert '"unknown"' in text
    assert "DomainCoverageStatus" in text


def test_research_doc_distinguishes_absent_stage_component_and_fixes_exp03_step05() -> None:
    text = RESEARCH_DOC.read_text(encoding="utf-8")
    assert "component_absent_from_stage" in text
    assert "component_not_loaded" in text

    exp03_lines = [line for line in text.splitlines() if line.startswith("| **`EXP-03`**")]
    assert len(exp03_lines) == 1
    assert "Unclear or Contradicted" not in exp03_lines[0]
    assert "| `Unclear`" in exp03_lines[0]
