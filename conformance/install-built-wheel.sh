#!/usr/bin/env bash
# Builds the wheels from this checkout and installs them into an isolated environment for a live job.
#
# Usage: conformance/install-built-wheel.sh <environment directory> <lock file>...
#
# Appends the interpreter and the identity of the honua-sdk wheel to $GITHUB_ENV.
set -euo pipefail

environment="${1:?an environment directory is required}"
shift
locks=()
for lock in "$@"; do
  locks+=(-r "${lock}")
done
source_sha=$(git rev-parse HEAD)

python -m pip install --require-hashes --only-binary=:all: -r .github/requirements/publish-python.lock
rm -rf dist
for package in honua-sdk honua-admin honua-gp; do
  python -m build --wheel --no-isolation --outdir dist "packages/${package}"
done
wheel=$(find dist -maxdepth 1 -name 'honua_sdk-*.whl' -type f -print -quit)
[[ -n "${wheel}" ]]
wheel_sha256=$(sha256sum "${wheel}" | cut -d ' ' -f 1)

python -m venv "${environment}"
"${environment}/bin/python" -m pip install --require-hashes --only-binary=:all: "${locks[@]}"
requirements="${environment}/honua-wheel-requirements.txt"
for built in "$(pwd)"/dist/*.whl; do
  printf '%s --hash=sha256:%s\n' "${built}" "$(sha256sum "${built}" | cut -d ' ' -f 1)"
done > "${requirements}"
"${environment}/bin/python" -m pip install --require-hashes --no-deps -r "${requirements}"

echo "Testing $(basename "${wheel}") (sha256:${wheel_sha256}) built from commit ${source_sha}"
{
  echo "HONUA_SDK_CERT_PYTHON=${environment}/bin/python"
  echo "HONUA_SDK_INSTALL_ROOT=${environment}"
  echo "HONUA_SDK_WHEEL_FILENAME=$(basename "${wheel}")"
  echo "HONUA_SDK_WHEEL_SHA256=${wheel_sha256}"
  echo "HONUA_SDK_WHEEL_SOURCE=github-actions"
  echo "HONUA_SDK_SOURCE_SHA=${source_sha}"
} >> "${GITHUB_ENV:-/dev/null}"
