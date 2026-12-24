#!/usr/bin/env bash
# Extends the server's client-compat fixture with the data the SDK conformance suite reads: local
# geocoder rows, a pgRouting network, a temporal column, a layer that spans many response pages, and
# an S3 (LocalStack) Web Mercator COG and Zarr datacube registered through the admin API. Writes the
# registered ids to $GITHUB_ENV.
#
# The server must be stopped, so that it reads the metadata these scripts store; this script starts it.
#
# Usage: apply.sh <compose args...>   e.g. apply.sh -f compose.yml -f override.yml
set -euo pipefail

seed_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
compose=(docker compose "$@")
base_url="${HONUA_BASE_URL:-http://localhost:5000}"
api_key="${HONUA_API_KEY:?HONUA_API_KEY is required}"
bucket="honua-multidim-fixtures"
work=$(mktemp -d)
trap 'rm -rf "${work:?}"' EXIT

wait_ready() {
  for _ in $(seq 1 90); do
    if curl -fsS "${base_url}/healthz/ready" >/dev/null 2>&1; then
      return 0
    fi
    sleep 2
  done
  echo "::error::Honua did not become ready" >&2
  return 1
}

admin_post() {
  local body
  if ! body=$(curl -sS --fail-with-body -X POST "${base_url}$1" -H "X-API-Key: ${api_key}" \
    -H "Content-Type: application/json" -d "$2"); then
    echo "::error::POST $1 failed: ${body}" >&2
    return 1
  fi
  printf '%s' "${body}"
}

for script in geocoder.sql routing.sql temporal.sql large-layer.sql join-layer-fields.sql; do
  echo "Applying ${script}"
  "${compose[@]}" exec -T postgres psql -v ON_ERROR_STOP=1 -U postgres -d honua_compat < "${seed_dir}/${script}"
done

"${compose[@]}" --profile multidim-fixture up -d --no-build --wait localstack
"${compose[@]}" start honua
wait_ready

python3 "${seed_dir}/build_cog.py" "${work}/test-layer.tif"
python3 "${seed_dir}/build_zarr_store.py" "${work}/certification.zarr"
"${compose[@]}" cp "${work}/." localstack:/tmp/seed
"${compose[@]}" exec -T localstack awslocal s3 mb "s3://${bucket}"
"${compose[@]}" exec -T localstack awslocal s3 cp /tmp/seed/test-layer.tif "s3://${bucket}/cog/test-layer.tif"
"${compose[@]}" exec -T localstack awslocal s3 cp --recursive /tmp/seed/certification.zarr \
  "s3://${bucket}/zarr/certification.zarr"

# Cloud rasters and Zarr stores bind to a positive storage layer id: the seeded raster layer.
raster_layer=2000
cog_payload=$(printf '{"layerId":%s,"name":"sdk-certification-cog","provider":"AwsS3","bucket":"%s","objectKey":"cog/test-layer.tif"}' \
  "${raster_layer}" "${bucket}")
cog=$(admin_post /api/v1/admin/cloud-rasters "${cog_payload}")
zarr_payload=$(printf '{"layerId":%s,"name":"sdk-certification-zarr","provider":"AwsS3","bucket":"%s","rootPath":"zarr/certification.zarr"}' \
  "${raster_layer}" "${bucket}")
zarr=$(admin_post /api/v1/admin/zarr-stores "${zarr_payload}")
zarr_id=$(jq -er '.id' <<< "${zarr}")
cog_id=$(jq -er '.id' <<< "${cog}")
# Datacube tiles serve only scanned stores; the scan reads the consolidated metadata from S3.
scanned=$(admin_post "/api/v1/admin/zarr-stores/${zarr_id}/refresh" '{}')
echo "Registered cloud raster: ${cog}"
echo "Scanned Zarr store: ${scanned}"
{
  echo "HONUA_CERT_COG_ID=${cog_id}"
  echo "HONUA_CERT_ZARR_STORE_ID=${zarr_id}"
} >> "${GITHUB_ENV:-/dev/null}"
