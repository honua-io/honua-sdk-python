---
type: guide
title: "Upgrade codemods for major SDK renames"
description: "Preview and apply automated AST-based rewrites for legacy Honua Python SDK names."
---
# Upgrade codemods

Use `honua_sdk.codemod` to migrate legacy parameter names, method names, and
Portal compatibility imports across a Python codebase while preserving
formatting, comments, and unrelated code.

It relies only on the Python standard library (`ast` and `tokenize`), so no
extra packages are required.

## What is rewritten

| Kind | Legacy name / import | Replacement |
| --- | --- | --- |
| Parameter | `outFields`, `out_fields` | `fields` |
| Parameter | `returnGeometry` | `includeGeometry` |
| Parameter | `return_geometry` | `include_geometry` |
| Parameter | `outSr`, `out_sr` | `crs` |
| Method | `exportWebMap` | `exportMap` |
| Method | `export_web_map` | `export_map` |
| Import | `HonuaPortalClient` from `honua_sdk`, `honua_sdk.portal`, or `honua_sdk.protocols` | `from honua_sdk.compat import HonuaPortalClient` |

Mixed imports are split cleanly so unrelated symbols remain on their original
import line, and aliases (`as ...`) are preserved.

## Usage

Preview changes with unified diffs (the default dry-run mode):

```bash
python -m honua_sdk.codemod path/to/your_project --dry-run
```

Apply changes in place:

```bash
python -m honua_sdk.codemod path/to/your_project --write
```

Fail CI if any legacy names remain:

```bash
python -m honua_sdk.codemod path/to/your_project --check
```

## Diagnostics and idempotency

- Running the codemod a second time produces zero diff (idempotent).
- Calls using `**kwargs` unpacking emit a `DYNAMIC_KWARGS` diagnostic on stderr
  so dynamic parameter dicts can be reviewed manually.
- Calls that already pass both a legacy name and its replacement (for example,
  `out_fields=` and `fields=`) emit a `KW_COLLISION` diagnostic and leave the
  legacy keyword untouched rather than generating duplicate arguments.
- Unparseable files emit a `SYNTAX_ERROR` diagnostic and are skipped.
