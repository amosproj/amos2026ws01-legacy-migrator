#!/usr/bin/env bash
set -euo pipefail

if (( $# > 0 )); then
    printf 'Usage: %s\n' "$0"
    if [[ $# == 1 && "$1" == --help ]]; then exit 0; fi
    exit 2
fi

root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
cd -- "$root"

for program in docker ollama curl; do
    command -v "$program" >/dev/null || { printf 'Install %s first. See SETUP.md.\n' "$program" >&2; exit 1; }
done

wait_for() {
    for (( attempt = 1; attempt <= 60; attempt++ )); do
        if "$@" >/dev/null 2>&1; then return 0; fi
        sleep 1
    done
    return 1
}

find_port() {
    local service="$1" preferred="$2"
    shift 2
    if [[ ! "$preferred" =~ ^[0-9]{1,5}$ ]] || (( 10#$preferred < 1 || 10#$preferred > 65535 )); then
        printf 'Invalid port for %s: %s\n' "$service" "$preferred" >&2
        return 1
    fi
    local first port
    first=$((10#$preferred))
    for (( port = first; port < first + 20 && port <= 65535; port++ )); do
        if [[ " $* " == *" $port "* ]]; then continue; fi
        if ! ( : >"/dev/tcp/127.0.0.1/$port" ) 2>/dev/null; then
            printf '%s\n' "$port"
            return 0
        fi
    done
    printf 'No free loopback port for %s near %s. Free a port and try again.\n' "$service" "$first" >&2
    return 1
}

ollama_ready() {
    curl --noproxy '*' -fsS --max-time 2 "http://127.0.0.1:${TESTER_OLLAMA_PORT}/api/version" |
        grep -Eq '"version"[[:space:]]*:[[:space:]]*"[^"]+"'
}

platform="$(uname -s)"
if ! docker info >/dev/null 2>&1; then
    case "$platform" in
        Darwin) open -a Docker ;;
        Linux)
            if [[ "$(docker context show)" == desktop-linux ]]; then
                systemctl --user start docker-desktop
            else
                systemctl --user start docker 2>/dev/null || sudo systemctl start docker
            fi
            ;;
        *) printf 'Start Docker first. See SETUP.md.\n' >&2; exit 1 ;;
    esac
    wait_for docker info || { printf 'Docker did not become ready.\n' >&2; exit 1; }
fi
docker compose version >/dev/null

compose=(docker compose --project-name "sunsettracker-tester-$$"
    -f docker-compose.tester.yml -f docker-compose.tester.remote.yml)
docker_context="$(docker context show)"
TESTER_FRONTEND_PORT="$(find_port frontend 3000)"
TESTER_BACKEND_PORT="$(find_port backend 8000)"
TESTER_OLLAMA_PORT=11434
reuse_ollama=false
if ollama_ready 2>/dev/null; then
    reuse_ollama=true
else
    TESTER_OLLAMA_PORT="$(find_port Ollama "$TESTER_OLLAMA_PORT")"
fi
export TESTER_FRONTEND_PORT TESTER_BACKEND_PORT TESTER_OLLAMA_PORT
if [[ "$platform" == Linux && "$docker_context" != desktop-linux ]]; then
    compose+=(-f docker-compose.tester.linux.yml)
    TESTER_NEO4J_PORT="$(find_port Neo4j "${TESTER_NEO4J_PORT:-7687}" \
        "$TESTER_FRONTEND_PORT" "$TESTER_BACKEND_PORT" "$TESTER_OLLAMA_PORT")"
    export TESTER_NEO4J_PORT
    printf 'Neo4j will listen on 127.0.0.1:%s.\n' "$TESTER_NEO4J_PORT"
fi
if [[ -z "${SUNSETTRACKER_SSH_KEY:-}" && -n "${SSH_AUTH_SOCK:-}" ]] &&
    ssh-add -l >/dev/null 2>&1; then
    agent_socket="$SSH_AUTH_SOCK"
    if [[ "$platform" == Darwin || "$docker_context" == desktop-linux ]]; then
        agent_socket=/run/host-services/ssh-auth.sock
    fi
    auth=(--volume "$agent_socket:/run/reference-ssh-agent:ro"
        --env SSH_AUTH_SOCK=/run/reference-ssh-agent)
else
    ssh_key="${SUNSETTRACKER_SSH_KEY:-$HOME/.ssh/id_ed25519}"
    if [[ ! -f "$ssh_key" ]]; then
        printf 'Load your GitHub key into ssh-agent or set SUNSETTRACKER_SSH_KEY to its path. See SETUP.md.\n' >&2
        exit 1
    fi
    ssh_key="$(cd -- "$(dirname -- "$ssh_key")" && pwd -P)/$(basename -- "$ssh_key")"
    auth=(--volume "$ssh_key:/run/reference-ssh-key:ro")
fi
docker volume create sunsettracker-reference-checkout >/dev/null

ollama_pid=
compose_started=
cleanup() {
    if [[ -n "$compose_started" ]]; then "${compose[@]}" down --volumes || true; fi
    if [[ -n "$ollama_pid" ]]; then kill "$ollama_pid" 2>/dev/null || true; fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

export OLLAMA_HOST="127.0.0.1:$TESTER_OLLAMA_PORT"
if $reuse_ollama; then
    printf 'Reusing Ollama on %s.\n' "$OLLAMA_HOST"
else
    printf 'Starting Ollama on %s.\n' "$OLLAMA_HOST"
    ollama serve &
    ollama_pid=$!
    wait_for ollama_ready || { printf 'Ollama did not become ready on %s.\n' "$OLLAMA_HOST" >&2; exit 1; }
fi

export LLM_NAME="${LLM_NAME:-qwen3.5:2b}"
if ! ollama show "$LLM_NAME" >/dev/null 2>&1; then ollama pull "$LLM_NAME"; fi

printf 'Importing step-06.\n'
pull_options=()
if [[ -z "${SUNSETTRACKER_BACKEND_IMAGE:-}" && -z "${SUNSETTRACKER_FRONTEND_IMAGE:-}" ]]; then
    pull_options+=(--pull always)
fi
compose_started=1
"${compose[@]}" up --no-build "${pull_options[@]}" -d --wait neo4j
"${compose[@]}" run --rm --no-deps "${pull_options[@]}" "${auth[@]}" ingestion
if ! "${compose[@]}" up --no-build "${pull_options[@]}" -d --wait backend frontend; then
    "${compose[@]}" logs backend frontend || true
    exit 1
fi
printf 'Open http://127.0.0.1:%s. API: http://127.0.0.1:%s. Press Ctrl+C to stop.\n' \
    "$TESTER_FRONTEND_PORT" "$TESTER_BACKEND_PORT"
"${compose[@]}" logs --follow backend frontend
