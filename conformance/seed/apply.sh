#!/usr/bin/env bash
# Extends the server's client-compat fixture with the data the SDK operation catalog reads:
# local geocoder rows, a pgRouting network, a temporal column, and an S3 (LocalStack) COG
# and Zarr datacube registered through the admin API. Writes the registered ids to $GITHUB_ENV.
#
# Usage: apply.sh <compose args...>   e.g. apply.sh -f compose.yml -f override.yml
set -euo pipefail

seed_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
compose=(docker compose "$@")
base_url="${HONUA_BASE_URL:-http://localhost:5000}"
api_key="${HONUA_API_KEY:?HONUA_API_KEY is required}"
bucket="honua-multidim-fixtures"
work="$(mktemp -d)"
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
  curl -sS --fail-with-body -X POST "${base_url}$1" -H "X-API-Key: ${api_key}" -H "Content-Type: application/json" -d "$2"
}

for script in geocoder.sql routing.sql temporal.sql; do
  echo "Applying ${script}"
  "${compose[@]}" exec -T postgres psql -v ON_ERROR_STOP=1 -U postgres -d honua_compat < "${seed_dir}/${script}"
done

"${compose[@]}" --profile multidim-fixture up -d --no-build --wait localstack
"${compose[@]}" restart honua
wait_ready

curl -fsS "${base_url}/api/v1/rasters/cog/cog/0/1.tif" -o "${work}/test-layer.tif"
python3 "${seed_dir}/build_zarr_store.py" "${work}/certification.zarr"
"${compose[@]}" cp "${work}/." localstack:/tmp/seed
"${compose[@]}" exec -T localstack awslocal s3 mb "s3://${bucket}"
"${compose[@]}" exec -T localstack awslocal s3 cp /tmp/seed/test-layer.tif "s3://${bucket}/cog/test-layer.tif"
"${compose[@]}" exec -T localstack awslocal s3 cp --recursive /tmp/seed/certification.zarr \
  "s3://${bucket}/zarr/certification.zarr"

# Cloud rasters and Zarr stores bind to a positive storage layer id: the seeded raster layer.
raster_layer=2000
cog="$(admin_post /api/v1/admin/cloud-rasters \
  "{\"layerId\":${raster_layer},\"name\":\"sdk-certification-cog\",\"provider\":\"AwsS3\",\"bucket\":\"${bucket}\",\"objectKey\":\"cog/test-layer.tif\"}")"
zarr="$(admin_post /api/v1/admin/zarr-stores \
  "{\"layerId\":${raster_layer},\"name\":\"sdk-certification-zarr\",\"provider\":\"AwsS3\",\"bucket\":\"${bucket}\",\"rootPath\":\"zarr/certification.zarr\"}")"
echo "Registered cloud raster: ${cog}"
echo "Registered Zarr store: ${zarr}"
{
  echo "HONUA_CERT_COG_ID=$(jq -er '.id' <<< "${cog}")"
  echo "HONUA_CERT_ZARR_LAYER_ID=$(jq -er '.layerId' <<< "${zarr}")"
} >> "${GITHUB_ENV:-/dev/null}"
