#!/usr/bin/env bash
# Installs one published honua-sdk wheel into an isolated environment for a live job.
#
# Usage: SDK_PACKAGE_VERSION=X.Y.Z SDK_PACKAGE_DIGEST=sha256:<64 hex> \
#          conformance/install-published-wheel.sh <environment directory> <lock file>...
#
# Appends the interpreter to $GITHUB_ENV.
set -euo pipefail

environment="${1:?an environment directory is required}"
shift
[[ "${SDK_PACKAGE_VERSION:-}" =~ ^[0-9][0-9A-Za-z.]*$ ]] || { echo "::error::an exact SDK_PACKAGE_VERSION is required"; exit 1; }
[[ "${SDK_PACKAGE_DIGEST:-}" =~ ^sha256:[0-9a-f]{64}$ ]] || { echo "::error::SDK_PACKAGE_DIGEST must be sha256:<64 hex>"; exit 1; }
locks=()
for lock in "$@"; do
  locks+=(-r "${lock}")
done

python -m venv "${environment}"
"${environment}/bin/python" -m pip install --require-hashes --only-binary=:all: "${locks[@]}"
requirement="${environment}/honua-sdk-wheel-requirement.txt"
printf 'honua-sdk==%s --hash=%s\n' "${SDK_PACKAGE_VERSION}" "${SDK_PACKAGE_DIGEST}" > "${requirement}"
"${environment}/bin/python" -m pip install --require-hashes --only-binary=:all: --no-deps -r "${requirement}"

{
  echo "HONUA_SDK_CERT_PYTHON=${environment}/bin/python"
  echo "HONUA_SDK_INSTALL_ROOT=${environment}"
} >> "${GITHUB_ENV:-/dev/null}"
