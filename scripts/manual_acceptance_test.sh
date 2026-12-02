#!/usr/bin/env bash
# Manual acceptance-test script for issue #31 (Migration-Status Acceptance-Test Baseline).
# Verifies /api/health, AT-Q3 on step-06, and stage comparison against step-05.

set -euo pipefail

BASE_URL="${BASE_URL:-http://localhost:8000}"
STEP_ID="${STEP_ID:-step-06}"
COMPARISON_STAGE="${COMPARISON_STAGE:-step-05}"

echo "==> 1. Checking backend health at ${BASE_URL}/api/health"
curl -fsS "${BASE_URL}/api/health"
echo ""

echo "==> 2. Running AT-Q3 against ${STEP_ID}"
STEP06_RESPONSE=$(curl -fsS -X POST "${BASE_URL}/api/chat" \
  -H "Content-Type: application/json" \
  -d "{\"query\": \"Where are the Product and Category endpoints implemented in the Catalog service?\", \"step_id\": \"${STEP_ID}\"}")
echo "${STEP06_RESPONSE}"

if echo "${STEP06_RESPONSE}" | grep -q "CategoryResource.java" && echo "${STEP06_RESPONSE}" | grep -q "ProductResource.java"; then
  echo "PASS: step-06 returned CategoryResource.java and ProductResource.java evidence."
else
  echo "WARN: step-06 response did not contain both expected Catalog resource files (check GRAPH_RUN_DIR)."
fi

echo "==> 3. Running stage comparison check against ${COMPARISON_STAGE}"
STEP05_RESPONSE=$(curl -fsS -X POST "${BASE_URL}/api/chat" \
  -H "Content-Type: application/json" \
  -d "{\"query\": \"Where are the Product and Category endpoints implemented in the Catalog service?\", \"step_id\": \"${COMPARISON_STAGE}\"}")
echo "${STEP05_RESPONSE}"

echo "==> Manual acceptance test run complete."
