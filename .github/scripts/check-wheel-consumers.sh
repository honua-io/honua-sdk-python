#!/usr/bin/env bash
# Resolve only declared dependencies, offline from the verified wheelhouse.
set -euo pipefail
wheelhouse=$(realpath "$1")
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
for profile in minimal extras; do
  sdk=honua-sdk
  if [[ $profile == extras ]]; then
    sdk='honua-sdk[grpc,geopandas,analytics]'
  fi
  target="$work/$profile"
  python -m pip download --only-binary=:all: --no-index --find-links "$wheelhouse" \
    --find-links packages/honua-sdk/dist --find-links packages/honua-admin/dist \
    --find-links packages/honua-gp/dist --dest "$target/wheels" "$sdk" honua-admin honua-gp
  python .github/scripts/lock-smoke-wheels.py "$target/wheels" "$target/smoke.lock"
  python -m venv "$target/venv"
  bin="$target/venv/bin"
  "$bin/python" -m pip install --no-index --require-hashes --find-links "$target/wheels" -r "$target/smoke.lock"
  "$bin/python" -m pip check
  "$bin/python" -I tests/wheel_consumer.py "$profile"
  "$bin/honua" --help >/dev/null
  "$bin/honua-admin" --help >/dev/null
  "$bin/honua-gp" --help >/dev/null
done
