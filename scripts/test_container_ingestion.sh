#!/usr/bin/env bash
set -euo pipefail

BASE_URL="${BASE_URL:-http://127.0.0.1:8000}"
STEP_ID="${STEP_ID:-step-06}"
POLL_INTERVAL="${POLL_INTERVAL:-2}"
POLL_ATTEMPTS="${POLL_ATTEMPTS:-300}"
BASE_URL="${BASE_URL%/}"

if [[ ! "$STEP_ID" =~ ^step-[a-z0-9-]+$ ]]; then
    printf 'Invalid STEP_ID: %s\n' "$STEP_ID" >&2
    exit 2
fi
if [[ ! "$POLL_INTERVAL" =~ ^[1-9][0-9]*$ || ! "$POLL_ATTEMPTS" =~ ^[1-9][0-9]*$ ]] ||
    (( POLL_INTERVAL < 1 || POLL_ATTEMPTS < 1 )); then
    printf 'POLL_INTERVAL and POLL_ATTEMPTS must be positive integers.\n' >&2
    exit 2
fi

printf 'Checking that %s is an available stage.\n' "$STEP_ID"
stages="$(curl -fsS "$BASE_URL/api/ingestion/stages")"
if ! python3 -c '
import json, sys
payload = json.load(sys.stdin)
sys.exit(0 if sys.argv[1] in payload.get("stages", []) else 1)
' "$STEP_ID" <<<"$stages"; then
    printf 'Stage %s is not listed by %s.\n' "$STEP_ID" "$BASE_URL/api/ingestion/stages" >&2
    exit 1
fi

printf 'Starting containerized ingestion for %s.\n' "$STEP_ID"
job="$(curl -fsS -X POST "$BASE_URL/api/ingestion" \
    -H 'Content-Type: application/json' \
    -d "{\"stepId\":\"$STEP_ID\"}")"
status="$(python3 -c 'import json,sys; print(json.load(sys.stdin)["status"])' <<<"$job")"

if [[ "$status" != running && "$status" != success && "$status" != failed ]]; then
    printf 'Backend returned unexpected ingestion status: %s\n' "$status" >&2
    exit 1
fi

attempt=0
while [[ "$status" == running ]] && (( attempt < POLL_ATTEMPTS )); do
    ((attempt += 1))
    sleep "$POLL_INTERVAL"
    job="$(curl -fsS "$BASE_URL/api/ingestion")"
    status="$(python3 -c 'import json,sys; print(json.load(sys.stdin)["status"])' <<<"$job")"
    printf 'Ingestion status: %s (%d/%d)\n' "$status" "$attempt" "$POLL_ATTEMPTS"
    if [[ "$status" != running && "$status" != success && "$status" != failed ]]; then
        printf 'Backend returned unexpected ingestion status: %s\n' "$status" >&2
        exit 1
    fi
done

if [[ "$status" == failed ]]; then
    python3 -c '
import json, sys
payload = json.load(sys.stdin)
error = payload.get("error") or "unknown error"
print("Ingestion failed: " + error, file=sys.stderr)
' <<<"$job"
    exit 1
fi
if [[ "$status" != success ]]; then
    printf 'Ingestion did not finish within %d polling attempts.\n' "$POLL_ATTEMPTS" >&2
    exit 1
fi

python3 -c '
import json, sys
payload = json.load(sys.stdin)
snapshot = payload.get("snapshotId")
entities = payload.get("entityCount")
relationships = payload.get("relationshipCount")
if not isinstance(snapshot, str) or not snapshot:
    raise SystemExit("Successful ingestion returned no snapshot ID.")
if not isinstance(entities, int) or entities < 1:
    raise SystemExit("Successful ingestion returned no persisted entities.")
if not isinstance(relationships, int) or relationships < 0:
    raise SystemExit("Successful ingestion returned an invalid relationship count.")
print(f"PASS: {entities} entities and {relationships} relationships persisted in snapshot {snapshot}.")
' <<<"$job"
