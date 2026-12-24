#!/usr/bin/env bash
# Starts the seeded Honua Server that every live job tests, from the image and seed revision in server-pin.json.
#
# Usage: conformance/start-server.sh [start|logs|stop]     needs Docker, git, curl, jq and Python 3
#
#   start   start and seed the server, then write its addresses and credentials to <state>/server.env
#   logs    print the container logs
#   stop    remove the containers and their volumes
#
# Environment:
#   HONUA_SERVER_IMAGE        image to test instead of the pinned one; its fixtures come from the revision it was built from
#   HONUA_SERVER_SEED_REF     revision the image must have been built from; checked, never assumed
#   HONUA_DEV_GRANT_EDITION   development license grant (Enterprise); empty for none
#   HONUA_LICENSING_MODE      Enabled or Disabled (Enabled)
#   HONUA_SERVER_PORT         HTTP port on the loopback address (5000)
#   HONUA_SERVER_STATE_DIR    working directory (artifacts/conformance/server)
#   COMPOSE_PROJECT_NAME      container name prefix (honua-python-live)
set -euo pipefail

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
repository_root=$(dirname -- "${script_dir}")
state_dir="${HONUA_SERVER_STATE_DIR:-${repository_root}/artifacts/conformance/server}"
server_root="${state_dir}/honua-server"
override_file="${state_dir}/compose.override.yml"
environment_file="${state_dir}/server.env"
port="${HONUA_SERVER_PORT:-5000}"
base_url="http://localhost:${port}"
api_key='ClientCompatAdmin123!'
export COMPOSE_PROJECT_NAME="${COMPOSE_PROJECT_NAME:-honua-python-live}"
compose=(docker compose -f "${server_root}/docker/client-compat/compose.yml" -f "${override_file}")

fail() {
  echo "::error::$1" >&2
  exit 1
}

pin() {
  jq -er --arg name "$1" '.[$name]' "${script_dir}/server-pin.json"
}

image_revision() {
  docker image inspect "$1" --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}'
}

fetch_fixtures() {
  rm -rf "${server_root:?}"
  git init --quiet "${server_root}"
  git -C "${server_root}" remote add origin https://github.com/honua-io/honua-server.git
  git -C "${server_root}" sparse-checkout set --no-cone \
    /docker/client-compat/ /tests/seed/ /src/Honua.Server/appsettings.Development.json
  git -C "${server_root}" fetch --quiet --depth 1 --filter=blob:none --end-of-options origin "$1"
  git -C "${server_root}" checkout --quiet FETCH_HEAD
}

write_override() {
  cat > "${override_file}" <<YAML
services:
  postgres:
    # PostGIS 3.4 on PostgreSQL 16 with pgRouting, for the routing network.
    image: pgrouting/pgrouting@sha256:40ab96510c284ca753958bb41d39962a076be779dda73426c814e496afe3594d
    volumes:
      - ${script_dir}/seed/init-postgis.sql:/docker-entrypoint-initdb.d/10-postgis.sql:ro
  honua:
    image: $1
    ports:
      - "127.0.0.1:${port}:5000"
      - "127.0.0.1::5001"
    environment:
      # The seed activates its metadata for Development, not for Production.
      ASPNETCORE_ENVIRONMENT: Development
      Capabilities__Experimental__sync.offline__Enabled: "true"
      Capabilities__Experimental__scene.catalog__Enabled: "true"
      Capabilities__Experimental__versioning.branch__Enabled: "true"
      Capabilities__Experimental__realtime.feature-streams__Enabled: "true"
      Licensing__DevGrantEdition: "${HONUA_DEV_GRANT_EDITION-Enterprise}"
      Licensing__Mode: ${HONUA_LICENSING_MODE:-Enabled}
      # The geoprocessing eval submits dozens of jobs as one caller within a minute.
      ExecutionAdmission__MaxSubmissionsPerWindow: "0"
      # Every layer with more rows than this spans several pages, whatever page size a client asks for.
      Limits__Query__MaxRecordCount: "400"
      Limits__Query__DefaultRecordCount: "400"
      PUBLIC_BASE_URL: ${base_url}
YAML
}

wait_until_ready() {
  for _ in $(seq 1 60); do
    if curl -fsS "${base_url}/healthz/ready" >/dev/null 2>&1; then
      return 0
    fi
    sleep 2
  done
  fail "Honua Server did not become ready"
}

apply_sql() {
  "${compose[@]}" exec -T postgres psql -v ON_ERROR_STOP=1 -U postgres -d honua_compat < "$1"
}

seed_server() {
  apply_sql "${script_dir}/seed/spatial-join-layer.sql"
  "${compose[@]}" build --quiet seed
  local seed_stays_up
  seed_stays_up=$("${compose[@]}" config --format json | jq '.services.seed | has("healthcheck")')
  if [[ "${seed_stays_up}" == true ]]; then
    "${compose[@]}" up -d --no-deps --wait --wait-timeout 900 seed
  else
    "${compose[@]}" run --rm --no-deps seed
  fi
  # A running server republishes metadata from memory and drops what SQL stored in the meantime. Apply the
  # metadata edits again while it is stopped; apply.sh starts it.
  "${compose[@]}" stop honua
  apply_sql "${server_root}/docker/client-compat/seed/geoservices-surfaces.sql"
  GITHUB_ENV="${environment_file}" HONUA_BASE_URL="${base_url}" HONUA_API_KEY="${api_key}" \
    bash "${script_dir}/seed/apply.sh" "${compose[@]:2}"
}

start() {
  local image="${HONUA_SERVER_IMAGE:-$(pin serverImage)}"
  docker pull --quiet "${image}"
  local digest revision seed_revision cut_at grpc_address
  # A tag can move while the server starts, so run the digest it names now.
  if [[ "${image}" != *@sha256:* ]]; then
    image=$(docker image inspect "${image}" --format '{{ index .RepoDigests 0 }}')
  fi
  digest="${image##*@}"
  [[ "${digest}" =~ ^sha256:[0-9a-f]{64}$ ]] || fail "${image} has no immutable digest"
  revision=$(image_revision "${image}")
  [[ "${revision}" =~ ^[0-9a-f]{40}$ ]] || fail "${image} does not name the revision it was built from"
  if [[ -n "${HONUA_SERVER_SEED_REF:-}" ]]; then
    seed_revision="${HONUA_SERVER_SEED_REF}"
  elif [[ "${image}" == "$(pin serverImage)" ]]; then
    seed_revision=$(pin seedRevision)
  else
    seed_revision="${revision}"
  fi

  mkdir -p "${state_dir}"
  fetch_fixtures "${seed_revision}"
  seed_revision=$(git -C "${server_root}" rev-parse HEAD)
  [[ "${revision}" == "${seed_revision}" ]] \
    || fail "image revision ${revision} does not match seed revision ${seed_revision}"
  write_override "${image}"
  : > "${environment_file}"

  # The server owns its schema: it migrates an empty database first, and the seed follows.
  "${compose[@]}" up -d --no-build honua
  wait_until_ready
  seed_server

  cut_at=$(git -C "${server_root}" show -s --format=%cI HEAD)
  grpc_address=$("${compose[@]}" port honua 5001)
  [[ "${grpc_address}" =~ ^127\.0\.0\.1:[0-9]+$ ]] || fail "the gRPC endpoint has no loopback address"
  {
    echo "HONUA_BASE_URL=${base_url}"
    echo "HONUA_GRPC_TARGET=localhost:${grpc_address##*:}"
    echo "HONUA_SERVICE_ID=test_service"
    echo "HONUA_LAYER_ID=0"
    echo "HONUA_API_KEY=${api_key}"
    echo "HONUA_SERVER_IMAGE=${image}"
    echo "HONUA_SERVER_IMAGE_DIGEST=${digest}"
    echo "HONUA_SERVER_COMMIT=${revision}"
    echo "HONUA_CANDIDATE_CUT_AT=${cut_at}"
    echo "HONUA_SEED_PROFILE=client-compat"
    echo "HONUA_DATABASE_CONTAINER=$("${compose[@]}" ps -q postgres)"
  } >> "${environment_file}"
  echo "Honua Server ${revision} (${digest}) is ready at ${base_url}"
  echo "Environment: ${environment_file}"
}

case "${1:-start}" in
  start) start ;;
  logs) "${compose[@]}" logs --no-color ;;
  stop) "${compose[@]}" --profile multidim-fixture down --volumes --remove-orphans ;;
  *) fail "unknown command: $1" ;;
esac
