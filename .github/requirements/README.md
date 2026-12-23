# Publication dependency lock

`publish-python.lock` is the only third-party dependency input used by the
Python publication workflow's typecheck, test, and build jobs. Pip installs it
with `--require-hashes` and `--only-binary=:all:`. Local Honua packages are then
installed editable with both dependency resolution and build isolation
disabled, so the exact Hatchling version in this lock controls the build
backend even during recovery of an older tag.

To update the lock, first review and edit the exact direct pins in
`publish-python.in`, then regenerate with the command recorded in the lock header:

```bash
uv pip compile .github/requirements/publish-python.in --universal --python-version 3.11 \
  --generate-hashes --output-file .github/requirements/publish-python.lock
```

`publish-python.in` pins pip to the version every other lock uses, because the
publication tests review pip's installed-file transformations.
`scripts/check_lock_pip_pins.py` fails CI when a lock leaves pip unpinned or the
locks disagree on its version.

Review all transitive changes and verify the resulting lock installs with hash
enforcement on the supported Python 3.11, 3.12, and 3.13 runners before merge.

## Installed-wheel consumers

The package job builds all three distributions and tests them outside the
checkout on Python 3.11, 3.12 and 3.13. To reproduce after building the wheels,
run from the repository root with the same interpreter that built them.

```bash
python -m pip download --require-hashes --only-binary=:all: -d wheelhouse \
  -r .github/requirements/ci-geopandas.lock -r .github/requirements/analytics.lock
bash .github/scripts/check-wheel-consumers.sh wheelhouse
```

Each profile resolves declared dependencies offline. The minimal install
checks the optional dependency error, package imports, type markers, CLIs,
and a Layer query. The extras install exercises gRPC models, GeoPandas, Arrow,
Polars and DuckDB. To update the analytics wheels, review the pins in
`analytics.in` and regenerate `analytics.lock` with the command in its header.

## Every extra and the agent frameworks

`ci-all-extras.lock` holds the newest libraries of the SDK's `all` extra. The
`all-extras` job installs the built wheels on top of it and refuses skipped
tests. `ai.lock` and `ai-oldest.lock` hold the newest and the oldest agent
frameworks that the `ai` extra supports, and the `agent-frameworks` job runs the
adapter tests on both. Regenerate each lock with the command in its header
after an extra changes in `packages/honua-sdk/pyproject.toml`.
