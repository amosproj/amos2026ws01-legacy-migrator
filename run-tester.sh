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

compose=(docker compose --project-name "sunsettracker-tester-$$" -f docker-compose.tester.yml)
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
ollama_pid=
compose_started=
ssh_agent_started=false
ssh_agent_pid=
ssh_agent_dir=
cleanup() {
    if [[ -n "$compose_started" ]]; then "${compose[@]}" down --volumes || true; fi
    if [[ -n "$ollama_pid" ]]; then kill "$ollama_pid" 2>/dev/null || true; fi
    if $ssh_agent_started; then
        kill "$ssh_agent_pid" 2>/dev/null || true
        rmdir "$ssh_agent_dir" 2>/dev/null || true
    fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

SUNSETTRACKER_UID="$(id -u)"
SUNSETTRACKER_GID="$(id -g)"
export SUNSETTRACKER_UID SUNSETTRACKER_GID
if ! ssh-add -l >/dev/null 2>&1; then
    command -v ssh-agent >/dev/null || { printf 'Install OpenSSH client tools first. See SETUP.md.\n' >&2; exit 1; }
    ssh_agent_dir="$(mktemp -d "${TMPDIR:-/tmp}/sunsettracker-ssh-agent.XXXXXX")"
    agent_socket="$ssh_agent_dir/agent.sock"
    agent_output="$(ssh-agent -a "$agent_socket" -s)"
    ssh_agent_pid="$(printf '%s\n' "$agent_output" | sed -n 's/^SSH_AGENT_PID=\([0-9][0-9]*\);.*/\1/p')"
    if [[ -z "$ssh_agent_pid" ]]; then
        printf 'Could not start ssh-agent. See SETUP.md.\n' >&2
        exit 1
    fi
    export SSH_AUTH_SOCK="$agent_socket" SSH_AGENT_PID="$ssh_agent_pid"
    ssh_agent_started=true
fi
ssh_key=
if [[ -n "${SUNSETTRACKER_SSH_KEY:-}" ]]; then
    ssh_key="$SUNSETTRACKER_SSH_KEY"
elif ! ssh-add -l >/dev/null 2>&1; then
    ssh_key="$HOME/.ssh/id_ed25519"
else
    ssh_key=
fi
if [[ -n "$ssh_key" ]]; then
    if [[ ! -f "$ssh_key" ]]; then
        printf 'GitHub SSH key not found: %s. Load a key into ssh-agent or set SUNSETTRACKER_SSH_KEY. See SETUP.md.\n' "$ssh_key" >&2
        exit 1
    fi
    ssh-add "$ssh_key"
fi
if ! ssh-add -l >/dev/null 2>&1; then
    printf 'No SSH identities are loaded. Add a GitHub key with ssh-add and retry.\n' >&2
    exit 1
fi
agent_socket="$SSH_AUTH_SOCK"
if [[ "$platform" == Darwin || "$docker_context" == desktop-linux ]]; then
    agent_socket=/run/host-services/ssh-auth.sock
fi
export SUNSETTRACKER_SSH_AUTH_SOCK="$agent_socket"
docker volume create sunsettracker-reference-checkout >/dev/null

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
"${compose[@]}" run --rm --no-deps "${pull_options[@]}" volume-init
"${compose[@]}" run --rm --no-deps "${pull_options[@]}" ingestion
if ! "${compose[@]}" up --no-build "${pull_options[@]}" -d --wait backend frontend; then
    "${compose[@]}" logs backend frontend || true
    exit 1
fi
printf 'Open http://127.0.0.1:%s. API: http://127.0.0.1:%s. Press Ctrl+C to stop.\n' \
    "$TESTER_FRONTEND_PORT" "$TESTER_BACKEND_PORT"
"${compose[@]}" logs --follow backend frontend
