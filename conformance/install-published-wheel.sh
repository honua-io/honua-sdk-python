#!/usr/bin/env bash
# Installs one published honua-sdk wheel and one published honua-gp wheel into an isolated environment for a live job.
#
# Usage: conformance/install-published-wheel.sh <environment directory> <lock file>...
#
# The environment names both wheels: SDK_PACKAGE_VERSION and GP_PACKAGE_VERSION are exact versions, and
# SDK_PACKAGE_DIGEST and GP_PACKAGE_DIGEST have the form sha256:<64 hex>.
#
# Appends the interpreter to $GITHUB_ENV.
set -euo pipefail

environment="${1:?an environment directory is required}"
shift
for package in SDK GP; do
  version="${package}_PACKAGE_VERSION"
  digest="${package}_PACKAGE_DIGEST"
  [[ "${!version:-}" =~ ^[0-9][0-9A-Za-z.]*$ ]] || { echo "::error::an exact ${version} is required"; exit 1; }
  [[ "${!digest:-}" =~ ^sha256:[0-9a-f]{64}$ ]] || { echo "::error::${digest} must be sha256:<64 hex>"; exit 1; }
done
locks=()
for lock in "$@"; do
  locks+=(-r "${lock}")
done

python -m venv "${environment}"
"${environment}/bin/python" -m pip install --require-hashes --only-binary=:all: "${locks[@]}"
requirements="${environment}/honua-wheel-requirements.txt"
{
  printf 'honua-sdk==%s --hash=%s\n' "${SDK_PACKAGE_VERSION}" "${SDK_PACKAGE_DIGEST}"
  printf 'honua-gp==%s --hash=%s\n' "${GP_PACKAGE_VERSION}" "${GP_PACKAGE_DIGEST}"
} > "${requirements}"
"${environment}/bin/python" -m pip install --require-hashes --only-binary=:all: --no-deps -r "${requirements}"

{
  echo "HONUA_SDK_CERT_PYTHON=${environment}/bin/python"
  echo "HONUA_SDK_INSTALL_ROOT=${environment}"
} >> "${GITHUB_ENV:-/dev/null}"
