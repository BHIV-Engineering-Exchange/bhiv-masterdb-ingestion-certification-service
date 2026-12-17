#!/usr/bin/env bash
set -euo pipefail
umask 077

# MasterDB VM Deployment and Immutable-Digest Rollback Script
# Usage:
#   vm_deploy_rollback.sh deploy  <image_digest_ref>
#   vm_deploy_rollback.sh rollback

ACTION="${1:-}"
IMAGE_REF="${2:-}"

DEPLOY_DIR="${DEPLOY_DIR:-MASTERDB}"
CONTAINER_NAME="${CONTAINER_NAME:-masterdb-api}"
POSTGRES_CONTAINER="${POSTGRES_CONTAINER:-masterdb-postgres}"
START_PORT="${START_PORT:-30308}"
HEALTH_RETRIES="${HEALTH_RETRIES:-40}"
HEALTH_INTERVAL="${HEALTH_INTERVAL:-5}"
PG_RETRIES="${PG_RETRIES:-40}"
PG_INTERVAL="${PG_INTERVAL:-3}"

DOCKER_BIN="${DOCKER_BIN:-docker}"
CURL_BIN="${CURL_BIN:-curl}"

validate_immutable_image_ref() {
  local ref="$1"
  if [ -z "$ref" ]; then
    echo "ERROR: Immutable image reference is required (e.g. repo/image@sha256:...)." >&2
    return 1
  fi
  if [[ "$ref" == *":latest" ]]; then
    echo "ERROR: Mutable ':latest' image tags are prohibited in production deployments." >&2
    return 1
  fi
  if [[ ! "$ref" =~ ^.+@sha256:[0-9a-fA-F]{64}$ ]]; then
    echo "ERROR: Image reference must include an immutable @sha256:<64-hex> digest; got '$ref'." >&2
    return 1
  fi
}

resolve_host_port() {
  local port="$START_PORT"
  local existing_port
  existing_port="$($DOCKER_BIN inspect -f '{{range $p, $conf := .NetworkSettings.Ports}}{{if $conf}}{{(index $conf 0).HostPort}}{{end}}{{end}}' "$CONTAINER_NAME" 2>/dev/null || true)"
  if [ -n "$existing_port" ]; then
    echo "$existing_port"
    return 0
  fi
  echo "$port"
}

check_api_health_and_ready() {
  local port="$1"
  local healthy="false"
  local i status
  for i in $(seq 1 "$HEALTH_RETRIES"); do
    status="$($DOCKER_BIN inspect -f '{{.State.Health.Status}}' "$CONTAINER_NAME" 2>/dev/null || echo "starting")"
    echo "API container health ($i/$HEALTH_RETRIES): $status"
    if [ "$status" = "healthy" ]; then
      if "$CURL_BIN" -fsS "http://127.0.0.1:${port}/health" >/dev/null 2>&1 && \
         "$CURL_BIN" -fsS "http://127.0.0.1:${port}/ready" >/dev/null 2>&1; then
        healthy="true"
        break
      fi
      echo "Container healthy but /health or /ready HTTP check not yet 200."
    fi
    sleep "$HEALTH_INTERVAL"
  done
  [ "$healthy" = "true" ]
}

write_resolved_compose() {
  local target_file="$1"
  local image_ref="$2"
  local host_port="$3"
  cat > "$target_file" <<EOF
services:
  postgres:
    image: postgres:16-alpine
    container_name: ${POSTGRES_CONTAINER}
    environment:
      POSTGRES_DB: \${POSTGRES_DB}
      POSTGRES_USER: \${POSTGRES_USER}
      POSTGRES_PASSWORD: \${POSTGRES_PASSWORD}
    volumes:
      - masterdb_postgres_data:/var/lib/postgresql/data
    healthcheck:
      test:
        - CMD-SHELL
        - pg_isready -U \${POSTGRES_USER} -d \${POSTGRES_DB}
      interval: 10s
      timeout: 5s
      retries: 10
      start_period: 10s
    restart: unless-stopped
    networks:
      - masterdb-network

  api:
    image: ${image_ref}
    container_name: ${CONTAINER_NAME}
    ports:
      - "${host_port}:8000"
    env_file:
      - .env
    depends_on:
      postgres:
        condition: service_healthy
    volumes:
      - masterdb_datasets:/app/datasets
      - masterdb_reports:/app/reports
    healthcheck:
      test:
        - CMD
        - curl
        - -f
        - http://localhost:8000/health
      interval: 30s
      timeout: 10s
      retries: 3
      start_period: 20s
    restart: unless-stopped
    networks:
      - masterdb-network

volumes:
  masterdb_postgres_data:
    name: masterdb_postgres_data
  masterdb_datasets:
    name: masterdb_datasets
  masterdb_reports:
    name: masterdb_reports

networks:
  masterdb-network:
    name: masterdb-network
    driver: bridge
EOF
}

perform_rollback() {
  local prev_ref_file="history/previous_image.ref"
  local prev_compose
  local prev_env
  local host_port="${MASTERDB_PORT:-$START_PORT}"

  if [ ! -s "$prev_ref_file" ]; then
    echo "ERROR: No previous immutable image reference found at $prev_ref_file." >&2
    return 1
  fi
  local prev_image_ref
  prev_image_ref="$(cat "$prev_ref_file")"

  if ! $DOCKER_BIN image inspect "$prev_image_ref" >/dev/null 2>&1; then
    echo "Previous image $prev_image_ref not present locally; attempting pull..."
    $DOCKER_BIN pull "$prev_image_ref"
  fi

  prev_compose="$(ls -t history/compose_*.yml 2>/dev/null | head -n 1 || true)"
  if [ -z "$prev_compose" ]; then
    echo "ERROR: No previous compose snapshot found in history/." >&2
    return 1
  fi

  prev_env="$(ls -t history/env_*.bak 2>/dev/null | head -n 1 || true)"
  if [ -n "$prev_env" ] && [ -f "$prev_env" ]; then
    cp "$prev_env" .env
    chmod 600 .env
  fi

  echo "Rolling back API to immutable image: $prev_image_ref"
  $DOCKER_BIN compose stop api || true
  $DOCKER_BIN compose rm -f api || true
  cp "$prev_compose" docker-compose.yml
  export MASTERDB_PORT="$host_port"
  $DOCKER_BIN compose up -d api

  if ! check_api_health_and_ready "$host_port"; then
    echo "ERROR: Rollback API failed health/readiness verification." >&2
    $DOCKER_BIN compose ps || true
    $DOCKER_BIN compose logs --tail=100 api || true
    return 1
  fi

  echo "Rollback to $prev_image_ref verified healthy and ready on port $host_port."
}

mkdir -p "$DEPLOY_DIR/history"
cd "$DEPLOY_DIR"

case "$ACTION" in
  deploy)
    validate_immutable_image_ref "$IMAGE_REF"

    HOST_PORT="$(resolve_host_port)"
    export MASTERDB_PORT="$HOST_PORT"

    # Capture running container's immutable digest/ID and config before replacement
    if $DOCKER_BIN inspect "$CONTAINER_NAME" >/dev/null 2>&1; then
      PREV_IMAGE="$($DOCKER_BIN inspect -f '{{if .RepoDigests}}{{index .RepoDigests 0}}{{else}}{{.Image}}{{end}}' "$CONTAINER_NAME" 2>/dev/null || true)"
      if [ -z "$PREV_IMAGE" ]; then
        echo "ERROR: Unable to capture currently running image digest for $CONTAINER_NAME." >&2
        exit 1
      fi
      if ! $DOCKER_BIN image inspect "$PREV_IMAGE" >/dev/null 2>&1; then
        echo "ERROR: Previous image '$PREV_IMAGE' is not available locally for safe rollback." >&2
        exit 1
      fi
      TIMESTAMP="$(date -u +%Y%m%d_%H%M%S)"
      printf '%s\n' "$PREV_IMAGE" > history/previous_image.ref
      if [ -f docker-compose.yml ]; then
        cp docker-compose.yml "history/compose_${TIMESTAMP}.yml"
      else
        write_resolved_compose "history/compose_${TIMESTAMP}.yml" "$PREV_IMAGE" "$HOST_PORT"
      fi
      if [ -f .env ]; then
        cp .env "history/env_${TIMESTAMP}.bak"
        chmod 600 "history/env_${TIMESTAMP}.bak"
      fi
      echo "Captured previous immutable image for rollback: $PREV_IMAGE"
    fi

    # Start and verify PostgreSQL
    $DOCKER_BIN compose up -d postgres
    PG_HEALTHY="false"
    for i in $(seq 1 "$PG_RETRIES"); do
      STATUS="$($DOCKER_BIN inspect -f '{{.State.Health.Status}}' "$POSTGRES_CONTAINER" 2>/dev/null || echo "starting")"
      echo "PostgreSQL health ($i/$PG_RETRIES): $STATUS"
      if [ "$STATUS" = "healthy" ]; then
        PG_HEALTHY="true"
        break
      fi
      sleep "$PG_INTERVAL"
    done
    if [ "$PG_HEALTHY" != "true" ]; then
      echo "ERROR: PostgreSQL failed health check." >&2
      $DOCKER_BIN logs --tail=100 "$POSTGRES_CONTAINER" || true
      exit 1
    fi

    # Pull immutable target image
    PULL_SUCCESS="false"
    for attempt in 1 2 3; do
      echo "Pull attempt $attempt of 3 for $IMAGE_REF..."
      if $DOCKER_BIN pull "$IMAGE_REF"; then
        PULL_SUCCESS="true"
        break
      fi
      sleep 5
    done
    if [ "$PULL_SUCCESS" != "true" ]; then
      echo "ERROR: Failed to pull immutable image $IMAGE_REF." >&2
      exit 1
    fi

    write_resolved_compose docker-compose.yml "$IMAGE_REF" "$HOST_PORT"
    $DOCKER_BIN compose stop api || true
    $DOCKER_BIN compose rm -f api || true
    $DOCKER_BIN compose up -d api

    if ! check_api_health_and_ready "$HOST_PORT"; then
      echo "ERROR: New API deployment failed health/readiness check; initiating automatic rollback..." >&2
      $DOCKER_BIN compose ps || true
      $DOCKER_BIN compose logs --tail=100 api || true
      perform_rollback
      exit 1
    fi

    echo "MASTERDB DEPLOYMENT SUCCESSFUL: $IMAGE_REF on port $HOST_PORT"
    ;;

  rollback)
    HOST_PORT="$(resolve_host_port)"
    export MASTERDB_PORT="$HOST_PORT"
    perform_rollback
    ;;

  *)
    echo "ERROR: Invalid action '$ACTION'. Expected 'deploy' or 'rollback'." >&2
    exit 1
    ;;
esac
