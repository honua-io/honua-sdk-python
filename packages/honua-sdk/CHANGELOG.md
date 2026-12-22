# Changelog

## Unreleased

- `FeatureQueryResult.spatial_reference` retains the GeoServices spatial reference across pages. Arrow and GeoPandas conversions use it when the request omits the output CRS.
- When a feature attribute is named `geometry`, Arrow and GeoPandas conversions choose the first unused geometry name, starting at `geometry_1`.

- Add synchronous and asynchronous native gRPC feature edits with typed batch and per-feature errors; preserve auth, rollback, cancellation and explicit unsupported-RPC failures (#400).

## Unreleased

### Breaking changes

- When the updated `honua-admin` is installed, use `honua layer disable` instead of `honua layer unpublish`. Disabling retains the Layer definition. The `honua datasource` command path remains unchanged and manages Connections.

- Removed the offline Python source scanner, local toolbox parsers, translation CLI, and their public exports. Source-code classification and automatic conversion are no longer provided. Consumers of the migration package, its command-line entry point, or local scan functions must remove or replace those integrations. This is an intentional breaking change for a coordinated major release. Generic admin toolbox-manifest submission and server validation remain available independently of local parsing.

### Renamed

- `honua_sdk.workflow`: Workflow authoring names now say Workflow and Draft. They are renamed outright, with no deprecated aliases:

  | Old name | New name |
  | --- | --- |
  | `packages()` | `drafts()` |
  | `package()` | `draft()` |
  | `save_package()` | `save_draft()` |
  | `update_package()` | `update_draft()` |
  | `package_id=` parameter | `workflow_id=` |
  | `WORKFLOW_PACKAGE_SCHEMA_VERSION` | `WORKFLOW_SCHEMA_VERSION` |

  The renames apply to `HonuaWorkflow` and `AsyncHonuaWorkflow`. The server routes and the `packageId` wire field are unchanged.
## [0.6.1](https://github.com/honua-io/honua-sdk-python/compare/python-sdk-v0.6.0...python-sdk-v0.6.1) (2026-12-18)


### Features

* **grpc:** add a gRPC-Web transport and select it for HTTPS servers ([#515](https://github.com/honua-io/honua-sdk-python/issues/515)) ([6f9b08c](https://github.com/honua-io/honua-sdk-python/commit/6f9b08ca5649ea5fb37eecc5aca84b921dc49bcf))

## [0.6.0](https://github.com/honua-io/honua-sdk-python/compare/python-sdk-v0.5.1...python-sdk-v0.6.0) (2026-12-07)


### ⚠ BREAKING CHANGES

* strip issue links and ticket and history comments
* remove deprecated aliases and shims

### refactor

* remove deprecated aliases and shims ([393fd94](https://github.com/honua-io/honua-sdk-python/commit/393fd94ee1edf7abb69912905c9e82177454e59f))
* strip issue links and ticket and history comments ([39b32a2](https://github.com/honua-io/honua-sdk-python/commit/39b32a265a49d502c71922c5235ec8f0f21725bb))


### Features

* **observability:** complete OpenTelemetry gRPC, extra, retry, and receipt parity ([#511](https://github.com/honua-io/honua-sdk-python/issues/511)) ([25b316d](https://github.com/honua-io/honua-sdk-python/commit/25b316d3f2d0d02380cbfe30e0195f5b0888e8a1))
* **sdk:** add OData CRUD, OpenTelemetry, SSE/MCP/OGC Styles parity, geometry ops, and sync codegen ([#499](https://github.com/honua-io/honua-sdk-python/issues/499)) ([2618e82](https://github.com/honua-io/honua-sdk-python/commit/2618e82fd3ce22b881243905c26695f99d4e7d7d))
* **sdk:** wire Wave 2 factories, expand compat gate, lint honua-gp, and reconcile coverage ([#500](https://github.com/honua-io/honua-sdk-python/issues/500)) ([42a01f5](https://github.com/honua-io/honua-sdk-python/commit/42a01f5d32a7f01bb0d1354db23f0188dfae6adb))


### Bug Fixes

* **geoprocessing:** preserve declared coordinate frames in feature results ([#507](https://github.com/honua-io/honua-sdk-python/issues/507)) ([eb9dd56](https://github.com/honua-io/honua-sdk-python/commit/eb9dd5654de13f10984dd20611b7700b131dd05b))
* **grpc:** keep attribute conversion within the complexity budget ([#505](https://github.com/honua-io/honua-sdk-python/issues/505)) ([7704464](https://github.com/honua-io/honua-sdk-python/commit/7704464c16f4d6909b17372a375da32c68094043))
* **grpc:** read and write JSON field values ([#505](https://github.com/honua-io/honua-sdk-python/issues/505)) ([e5c8f81](https://github.com/honua-io/honua-sdk-python/commit/e5c8f81c69d85aa2c77cacca4785df7a7beb7c2b))
* **grpc:** read and write JSON field values ([#505](https://github.com/honua-io/honua-sdk-python/issues/505)) ([4a02c41](https://github.com/honua-io/honua-sdk-python/commit/4a02c41fe4481d82c1cc2b6abce66d8f3f848c49))

## [0.5.1](https://github.com/honua-io/honua-sdk-python/compare/python-sdk-v0.5.0...python-sdk-v0.5.1) (2026-12-01)


### Features

* **sdk:** add Admin Alerts/Webhooks/Schedules, AI framework adapters, and local CSV/FGB helpers ([#490](https://github.com/honua-io/honua-sdk-python/issues/490)) ([b598257](https://github.com/honua-io/honua-sdk-python/commit/b5982576473451425d882718c80d347bad4a86b2))
* **sdk:** add Branch Versioning, Offline Replica Sync, Terrain, and VectorTileServer clients ([#489](https://github.com/honua-io/honua-sdk-python/issues/489)) ([787d6e8](https://github.com/honua-io/honua-sdk-python/commit/787d6e8d34b09d5b338c02e77290037da4bd9743))


### Bug Fixes

* **sdk:** polish DX, docs, SOLID protocol boundaries, and native agent_tools ([#483](https://github.com/honua-io/honua-sdk-python/issues/483)) ([015e3a6](https://github.com/honua-io/honua-sdk-python/commit/015e3a69f8a99d29a37b43e23e5ecd6ea4f11276))

## [0.5.0](https://github.com/honua-io/honua-sdk-python/compare/python-sdk-v0.4.1...python-sdk-v0.5.0) (2026-12-01)


### ⚠ BREAKING CHANGES

* **sdk:** 

### Features

* **admin,sdk:** add dataset import/export, static map, printing, and temporal clients ([#478](https://github.com/honua-io/honua-sdk-python/issues/478)) ([c04564e](https://github.com/honua-io/honua-sdk-python/commit/c04564e2fff236deae00798f6ba9a6328979727f))
* **sdk:** add H3 aggregation, fluent GP analytics, batch geocoding, closest facility, Zarr xarray & geometry helpers ([#480](https://github.com/honua-io/honua-sdk-python/issues/480)) ([68d1bf0](https://github.com/honua-io/honua-sdk-python/commit/68d1bf08f90b56ab500f4360e4ba4fad9d89c39b))
* **sdk:** add real-time FeatureStream WebSocket client and OAuth2/OIDC auth providers ([#479](https://github.com/honua-io/honua-sdk-python/issues/479)) ([e0cd2dd](https://github.com/honua-io/honua-sdk-python/commit/e0cd2dd24de8ce7ecb17fcc62a014a3b8e50ec72))
* **sdk:** finalize 1.0 native vocabulary, gRPC-first layer defaults, portal compat move, and frozen gRPC models ([#482](https://github.com/honua-io/honua-sdk-python/issues/482)) ([2b759fb](https://github.com/honua-io/honua-sdk-python/commit/2b759fb207d5fbc2133e1e195bc14955b244deed))
* **sdk:** pool gRPC channels, enable gRPC Source analytics/schema, default gRPC TLS & native DX ([#477](https://github.com/honua-io/honua-sdk-python/issues/477)) ([25a4e0f](https://github.com/honua-io/honua-sdk-python/commit/25a4e0fac911bf1cc1443b9b3acb56ea943ca122))


### Bug Fixes

* **sdk,gp:** close session clients, surface edit batch errors, sync grpc capabilities & docs ([#474](https://github.com/honua-io/honua-sdk-python/issues/474)) ([8fb880f](https://github.com/honua-io/honua-sdk-python/commit/8fb880fc420389cf9cf91d8aeb1b3fdcfd47cde1))

## [0.4.1](https://github.com/honua-io/honua-sdk-python/compare/python-sdk-v0.4.0...python-sdk-v0.4.1) (2026-11-30)


### Bug Fixes

* **geoprocessing:** dispatch fluent buffer/dissolve by layer kind and validate overlay inputs ([#468](https://github.com/honua-io/honua-sdk-python/issues/468)) ([94c054a](https://github.com/honua-io/honua-sdk-python/commit/94c054a7e5c68e3725f7e89190a8a0f018556318))
* **raster:** bound codecs/streams, align WCS 1.x/429 errors, and harden auth/dtypes ([#471](https://github.com/honua-io/honua-sdk-python/issues/471)) ([e2137c5](https://github.com/honua-io/honua-sdk-python/commit/e2137c50d1d380beb8701f16fcdd9f00a655a7df))
* **security:** harden agent SSRF/redaction and scene URL canonicalization ([#469](https://github.com/honua-io/honua-sdk-python/issues/469)) ([2be9a91](https://github.com/honua-io/honua-sdk-python/commit/2be9a91cf1c54f029ac3a44dd09d6dd6972ae258))

## [0.4.0](https://github.com/honua-io/honua-sdk-python/compare/python-sdk-v0.3.3...python-sdk-v0.4.0) (2026-11-30)


### ⚠ BREAKING CHANGES

* Removed `get_manifest`, `apply_manifest`, `list_metadata_resources`, `get_metadata_resource`, `create_metadata_resource`, `update_metadata_resource`, and `delete_metadata_resource` from `HonuaAdminClient` and `AsyncHonuaAdminClient`.

### Features

* add Arrow/Parquet queries, generated honua_admin.raw client, and SceneClient example ([#450](https://github.com/honua-io/honua-sdk-python/issues/450)) ([19cfa0c](https://github.com/honua-io/honua-sdk-python/commit/19cfa0c17421d41318fad0f6d3c05d9c32ba3220))
* **agent-tools:** add JSON-Schema toolkit, safety policy, and skills benchmark runner ([#461](https://github.com/honua-io/honua-sdk-python/issues/461)) ([ae956ca](https://github.com/honua-io/honua-sdk-python/commit/ae956ca6d87ba13f678e26a39b480b6aeeff25df))
* **gp:** add typed GP lifecycle handles, vector chain composition, and contracts ([#452](https://github.com/honua-io/honua-sdk-python/issues/452)) ([15dab94](https://github.com/honua-io/honua-sdk-python/commit/15dab94ae5e6b3c1263d33472e52ac1de388a8a5))
* **portal:** add Portal facade repoint client ([#451](https://github.com/honua-io/honua-sdk-python/issues/451)) ([cb3ffda](https://github.com/honua-io/honua-sdk-python/commit/cb3ffda06550e8d6fc958116f4da895c8d48f55a))
* **protocols:** add Zarr, Routing, and PMTiles protocol clients ([#463](https://github.com/honua-io/honua-sdk-python/issues/463)) ([c57258c](https://github.com/honua-io/honua-sdk-python/commit/c57258cfa5b281cabffa27d257cd6b63be8bff00))
* **raster:** add COG session, OGC Coverages, WCS 2.0, and raster budget errors ([#457](https://github.com/honua-io/honua-sdk-python/issues/457)) ([6b70405](https://github.com/honua-io/honua-sdk-python/commit/6b70405e02a4c370688a416db3e6381b3e4948b7))
* **scene:** consume canonical discovery and scoped access-session contracts ([#453](https://github.com/honua-io/honua-sdk-python/issues/453)) ([1b32148](https://github.com/honua-io/honua-sdk-python/commit/1b32148ed8730eade6af73a1a16b4ee2ea361038))
* **sdk:** add connect front door, unified analytics/gRPC Source, notebook DX, and Portal-&gt;Source ([#462](https://github.com/honua-io/honua-sdk-python/issues/462)) ([d94c338](https://github.com/honua-io/honua-sdk-python/commit/d94c3386cfdaf15f63f3a72ba093c3c2630d1c90))
* **sdk:** add fluent GP builders, typed responses, open_scene, and admin job diagnostics ([#459](https://github.com/honua-io/honua-sdk-python/issues/459)) ([aa0e941](https://github.com/honua-io/honua-sdk-python/commit/aa0e941e565ee4ff063593355db401cd0c147a09))


### Bug Fixes

* **gp:** encode inline GeoJSON overlay inputs as data URIs and skip final chain layer conversion ([#464](https://github.com/honua-io/honua-sdk-python/issues/464)) ([48c45e7](https://github.com/honua-io/honua-sdk-python/commit/48c45e733991b4d3427fd5d1fa58990cb9d30f8d))
* **sdk:** declare anyio dependency and strip sensitive headers from HonuaHttpError ([#446](https://github.com/honua-io/honua-sdk-python/issues/446)) ([3bcddd6](https://github.com/honua-io/honua-sdk-python/commit/3bcddd6d5155579e23ab9bfff3cab7250e7e6c81))
* **sdk:** harden GeoServices retries, reactive auth refresh, and error parsing ([#448](https://github.com/honua-io/honua-sdk-python/issues/448)) ([581e912](https://github.com/honua-io/honua-sdk-python/commit/581e91282916e3aa4fabc5615f1207e0eecb8216))

## [0.3.3](https://github.com/honua-io/honua-sdk-python/compare/python-sdk-v0.3.2...python-sdk-v0.3.3) (2026-11-23)


### Features

* add typed native gRPC edit clients ([#405](https://github.com/honua-io/honua-sdk-python/issues/405)) ([d55fc15](https://github.com/honua-io/honua-sdk-python/commit/d55fc15ffaf2aca8ccfff0020cad637b91cde714))


### Bug Fixes

* **sdk,gp:** harden URL safety, 3D geometry conversion, pagination, and GP parity ([#426](https://github.com/honua-io/honua-sdk-python/issues/426)) ([72a1daf](https://github.com/honua-io/honua-sdk-python/commit/72a1daf3049f9c9502b2ad2f5e35593c70d9cad7))


### Documentation

* verify the installed wheel attestation ([#420](https://github.com/honua-io/honua-sdk-python/issues/420)) ([d16faec](https://github.com/honua-io/honua-sdk-python/commit/d16faecd6a29ef137e3b85fb2148f3bb6e6d998d)), closes [#419](https://github.com/honua-io/honua-sdk-python/issues/419)

## [0.3.2](https://github.com/honua-io/honua-sdk-python/compare/python-sdk-v0.3.1...python-sdk-v0.3.2) (2026-11-13)


### Documentation

* lead customer migrations with gRPC and cloud-native files ([#401](https://github.com/honua-io/honua-sdk-python/issues/401)) ([f8c0f81](https://github.com/honua-io/honua-sdk-python/commit/f8c0f813f9b26aa45369343848b800f5a598ede5))

## [0.3.1](https://github.com/honua-io/honua-sdk-python/compare/python-sdk-v0.3.0...python-sdk-v0.3.1) (2026-11-10)


### Bug Fixes

* **sdk:** preserve declared object IDs in feature queries ([#387](https://github.com/honua-io/honua-sdk-python/issues/387)) ([5367ad2](https://github.com/honua-io/honua-sdk-python/commit/5367ad2d1217322035f2998ce83fdb653dfe803c))

## [0.3.0](https://github.com/honua-io/honua-sdk-python/compare/python-sdk-v0.2.2...python-sdk-v0.3.0) (2026-11-08)


### ⚠ BREAKING CHANGES

* **cli:** name Layer disable accurately and align Connection help ([#376](https://github.com/honua-io/honua-sdk-python/issues/376))

### Features

* follow explicit Folder Service links in data reads ([#375](https://github.com/honua-io/honua-sdk-python/issues/375)) ([4742c92](https://github.com/honua-io/honua-sdk-python/commit/4742c92431e81294e4f7528e2cb8056389a0d5e6))


### Bug Fixes

* **cli:** name Layer disable accurately and align Connection help ([#376](https://github.com/honua-io/honua-sdk-python/issues/376)) ([837e5ee](https://github.com/honua-io/honua-sdk-python/commit/837e5ee4d497406af7ce4dd625f958a6a08749ed))

## [0.2.2](https://github.com/honua-io/honua-sdk-python/compare/python-sdk-v0.2.1...python-sdk-v0.2.2) (2026-11-07)


### Documentation

* neutral wording in honua-gp docstrings and docs ([#356](https://github.com/honua-io/honua-sdk-python/issues/356)) ([08d4113](https://github.com/honua-io/honua-sdk-python/commit/08d4113a801ce22b60463ae021dc843a4dc21caa))
* neutralize Python client and geometry terminology ([#367](https://github.com/honua-io/honua-sdk-python/issues/367)) ([5f8b245](https://github.com/honua-io/honua-sdk-python/commit/5f8b245179550d1799a09a0efa1154604291e86a))

## [0.2.1](https://github.com/honua-io/honua-sdk-python/compare/python-sdk-v0.2.0...python-sdk-v0.2.1) (2026-11-04)


### Documentation

* show how to verify a release's build provenance ([#354](https://github.com/honua-io/honua-sdk-python/issues/354)) ([712beb1](https://github.com/honua-io/honua-sdk-python/commit/712beb11be58d4f0378b424dff3903dab56b2eaf))

## [0.2.0](https://github.com/honua-io/honua-sdk-python/compare/python-sdk-v0.1.19...python-sdk-v0.2.0) (2026-11-04)


### ⚠ BREAKING CHANGES

* the honua_sdk.migration module, the honua-migrate console script and the scanner exports of honua_admin are removed.
* **sdk:** constructing a client with credentials and a plain http:// base URL on a non-loopback host now raises ValueError (HonuaGpConfigurationError in honua_gp). Use an https:// base URL, a loopback host, or opt in with allow_insecure_http=True / HONUA_ALLOW_INSECURE_HTTP=1. The `honua` CLI no longer forwards arbitrary unknown commands, and forwards JS-only commands only to HONUA_JS_CLI or an installed @honua/sdk-js launcher.

### refactor

* remove local source conversion tooling ([#345](https://github.com/honua-io/honua-sdk-python/issues/345)) ([623cc86](https://github.com/honua-io/honua-sdk-python/commit/623cc86ca0ea7ed98a51638889e19ef39db4913a))


### Bug Fixes

* **gp:** refuse foreign result hrefs ([#336](https://github.com/honua-io/honua-sdk-python/issues/336)) ([58b798e](https://github.com/honua-io/honua-sdk-python/commit/58b798e32896e793257b610ea82ff5c64885e797))
* **sdk:** refuse credentials over plain HTTP to non-loopback hosts and delegate CLI to @honua/sdk-js ([#328](https://github.com/honua-io/honua-sdk-python/issues/328)) ([ea8a119](https://github.com/honua-io/honua-sdk-python/commit/ea8a1195a4bf4c4a266fcf1a2fd4077810996c85))

## [0.1.19](https://github.com/honua-io/honua-sdk-python/compare/python-sdk-v0.1.18...python-sdk-v0.1.19) (2026-10-26)


### Features

* **cli:** read GP job diagnostics for inspect and logs ([#319](https://github.com/honua-io/honua-sdk-python/issues/319)) ([ea4f9b2](https://github.com/honua-io/honua-sdk-python/commit/ea4f9b2ce045a564af1a2c753b20d000dece00da)), closes [#301](https://github.com/honua-io/honua-sdk-python/issues/301)

## [0.1.18](https://github.com/honua-io/honua-sdk-python/compare/python-sdk-v0.1.17...python-sdk-v0.1.18) (2026-10-22)


### Bug Fixes

* **ogc:** resolve pagination next links against the final response URL ([#304](https://github.com/honua-io/honua-sdk-python/issues/304)) ([05bbf00](https://github.com/honua-io/honua-sdk-python/commit/05bbf004700d4097c2331f1414b5a47ed3611d5c))

## [0.1.17](https://github.com/honua-io/honua-sdk-python/compare/python-sdk-v0.1.16...python-sdk-v0.1.17) (2026-10-18)


### Features

* **cli:** delegate GP commands to the local devkit ([#300](https://github.com/honua-io/honua-sdk-python/issues/300)) ([e1f3cd7](https://github.com/honua-io/honua-sdk-python/commit/e1f3cd7163392bbb5abf7d1a21123e953a4e7c53))


### Bug Fixes

* **gp:** preserve synchronous execution results ([#297](https://github.com/honua-io/honua-sdk-python/issues/297)) ([5af013f](https://github.com/honua-io/honua-sdk-python/commit/5af013f2020528360d2cd9c4ba242db968191078))
* **grpc:** release RPCs when stream iterators close ([#306](https://github.com/honua-io/honua-sdk-python/issues/306)) ([4f25766](https://github.com/honua-io/honua-sdk-python/commit/4f2576687bd7d9136e31c0566d139705b54f323b))

## [0.1.16](https://github.com/honua-io/honua-sdk-python/compare/python-sdk-v0.1.15...python-sdk-v0.1.16) (2026-10-13)


### Bug Fixes

* **python-sdk:** keep published extras installs on the selected release ([#295](https://github.com/honua-io/honua-sdk-python/issues/295)) ([25ee47c](https://github.com/honua-io/honua-sdk-python/commit/25ee47cf9b8899e007208ec44927f8888549135f))

## [0.1.15](https://github.com/honua-io/honua-sdk-python/compare/python-sdk-v0.1.14...python-sdk-v0.1.15) (2026-10-11)


### Documentation

* **sdk-python:** document the honua-server capability baseline in the package README ([#291](https://github.com/honua-io/honua-sdk-python/issues/291)) ([91a92d2](https://github.com/honua-io/honua-sdk-python/commit/91a92d25c3dabbea62e54fd4ae6ef6042e79fe22))

## [0.1.14](https://github.com/honua-io/honua-sdk-python/compare/python-sdk-v0.1.13...python-sdk-v0.1.14) (2026-10-06)


### Bug Fixes

* regenerate canonical geospatial gRPC clients ([#270](https://github.com/honua-io/honua-sdk-python/issues/270)) ([093ae09](https://github.com/honua-io/honua-sdk-python/commit/093ae09ac78c68874104f2cbc506cc2664fb0224))
* **sdk-python:** FeatureServer pagination must continue past short pages and honour returnCountOnly ([#272](https://github.com/honua-io/honua-sdk-python/issues/272)) ([64871ab](https://github.com/honua-io/honua-sdk-python/commit/64871ab421c44d39c104594d64927e06436e356c))
* **sdk-python:** refuse cross-origin pagination links and resolve next links against the final response URL ([9932150](https://github.com/honua-io/honua-sdk-python/commit/993215005bcf1aff4adcda7fef92974e82879d7d))
* **sdk-python:** resolve pagination links against the response URL (no duplicated reverse-proxy base path) ([b1b5156](https://github.com/honua-io/honua-sdk-python/commit/b1b51569a19e9c26b9d713fafbc28d62be6355ef))
* **sdk-python:** resolve pagination links against the response URL (no duplicated reverse-proxy base path) ([dd3bdcb](https://github.com/honua-io/honua-sdk-python/commit/dd3bdcb8caf6085bae64e4bcebe4d191bd5745c5))


### Documentation

* make the getting-started docs run against the 2026.1 candidate ([#257](https://github.com/honua-io/honua-sdk-python/issues/257)) ([d92dd37](https://github.com/honua-io/honua-sdk-python/commit/d92dd37efaff61a57db38d7e3cb07247a4027d40))

## [0.1.13](https://github.com/honua-io/honua-sdk-python/compare/python-sdk-v0.1.12...python-sdk-v0.1.13) (2026-10-04)


### Features

* **cli:** ship the operator workflow in the PyPI command-line clients ([#264](https://github.com/honua-io/honua-sdk-python/issues/264)) ([0d637c7](https://github.com/honua-io/honua-sdk-python/commit/0d637c786c758085618ba5c633fd0a9a69ba5cf6))

## [0.1.12](https://github.com/honua-io/honua-sdk-python/compare/python-sdk-v0.1.11...python-sdk-v0.1.12) (2026-09-29)


### Features

* **errors:** expose terminal failure receipts ([#221](https://github.com/honua-io/honua-sdk-python/issues/221)) ([#222](https://github.com/honua-io/honua-sdk-python/issues/222)) ([741d484](https://github.com/honua-io/honua-sdk-python/commit/741d484b4d8aadca17ef4f4b4cacab76b06ab1ee))


### Bug Fixes

* **client:** align compatibility and redirect handling ([#220](https://github.com/honua-io/honua-sdk-python/issues/220)) ([f2714f0](https://github.com/honua-io/honua-sdk-python/commit/f2714f092e1c1c0bbaabc9da64b30a14c4bcaa6d))
* **cli:** forward console honua commands to the JavaScript CLI ([#246](https://github.com/honua-io/honua-sdk-python/issues/246)) ([806eea0](https://github.com/honua-io/honua-sdk-python/commit/806eea0ed08352f26d89cff78cc4510343bb3041))
* **release:** reconcile Python package publication ([#208](https://github.com/honua-io/honua-sdk-python/issues/208)) ([f253264](https://github.com/honua-io/honua-sdk-python/commit/f2532648be815e2c7f7db337907e36626c536264))

## [0.1.11](https://github.com/honua-io/honua-sdk-python/compare/python-sdk-v0.1.10...python-sdk-v0.1.11) (2026-08-10)


### Features

* **migration:** server-attested toolbox translation verdicts ([#194](https://github.com/honua-io/honua-sdk-python/issues/194)) ([d9e8058](https://github.com/honua-io/honua-sdk-python/commit/d9e805810b9caace799254eff138dca36244f188))

## [0.1.10](https://github.com/honua-io/honua-sdk-python/compare/python-sdk-v0.1.9...python-sdk-v0.1.10) (2026-08-05)


### Features

* add sanitized doctor diagnostics ([#171](https://github.com/honua-io/honua-sdk-python/issues/171)) ([#179](https://github.com/honua-io/honua-sdk-python/issues/179)) ([980097b](https://github.com/honua-io/honua-sdk-python/commit/980097b0f242193559bc2b464b9f4be60f3a129c))
* **geoprocessing:** wire raster/surface process inputs ([#173](https://github.com/honua-io/honua-sdk-python/issues/173)) ([772dd82](https://github.com/honua-io/honua-sdk-python/commit/772dd82457b0de1ac0053a671727460ef8bbb8ed))
* **migration:** codemod rules for honua_gp.sa raster/Spatial Analyst tools ([#176](https://github.com/honua-io/honua-sdk-python/issues/176)) ([2110537](https://github.com/honua-io/honua-sdk-python/commit/21105376373b3c7171b5b5f7b14af67a9e0f0b1a))
* **raster:** typed parser for ImageServer multidimensionalInfo ([#172](https://github.com/honua-io/honua-sdk-python/issues/172)) ([ad93983](https://github.com/honua-io/honua-sdk-python/commit/ad93983def926dd50bbafa5d7846df18bfec0f2f))
* **sdk:** raster result interop + typed transport protocol + retry codegen ([#155](https://github.com/honua-io/honua-sdk-python/issues/155)) ([a175423](https://github.com/honua-io/honua-sdk-python/commit/a175423f0f82bf9dd877488035969649d1f68cec)), closes [#124](https://github.com/honua-io/honua-sdk-python/issues/124)


### Bug Fixes

* address SDK quality audit backlog ([#165](https://github.com/honua-io/honua-sdk-python/issues/165)) ([9993c62](https://github.com/honua-io/honua-sdk-python/commit/9993c62fbe6bbd69627b47a8c5274d10099cb007))
* **admin:** await async auth applier in async admin client ([#150](https://github.com/honua-io/honua-sdk-python/issues/150)) ([47fbbbf](https://github.com/honua-io/honua-sdk-python/commit/47fbbbf8b4e93fd9b47997d862f85dbdd06cf8e6))
* **grpc:** emit envelope spatial filter ring clockwise ([#154](https://github.com/honua-io/honua-sdk-python/issues/154)) ([fbe70eb](https://github.com/honua-io/honua-sdk-python/commit/fbe70eb5d4db49ed4984b2e297a65e9ed5152ed6))
* **ogc:** guard OGC Features paging against a non-advancing next link ([#151](https://github.com/honua-io/honua-sdk-python/issues/151)) ([dec88bd](https://github.com/honua-io/honua-sdk-python/commit/dec88bdc7231bba41979bdcb363fb419599cb56b))
* **sdk:** honour with_options on protocol _text path; type protocol facades ([#156](https://github.com/honua-io/honua-sdk-python/issues/156)) ([89c48da](https://github.com/honua-io/honua-sdk-python/commit/89c48da2aaab2a6b567a12a191dff2fab2a81339))


### Documentation

* **migration:** SDK exposes no custom-code/local-execution path (ADR-0063) ([#177](https://github.com/honua-io/honua-sdk-python/issues/177)) ([1187116](https://github.com/honua-io/honua-sdk-python/commit/1187116be2a48b71b7df76f9ad81ad3b3286caae))
* pre-PyPI README refresh for release-frozen long_descriptions ([#190](https://github.com/honua-io/honua-sdk-python/issues/190)) ([217dbb3](https://github.com/honua-io/honua-sdk-python/commit/217dbb38cc051e3fcbfd44cf9712e7826d96160c))
* README refresh follow-ups - honest install docs and Alpha classifiers ([#187](https://github.com/honua-io/honua-sdk-python/issues/187)) ([af82420](https://github.com/honua-io/honua-sdk-python/commit/af82420932564eb14cb26d5de856b0571b97ce01))

## [0.1.9](https://github.com/honua-io/honua-sdk-python/compare/python-sdk-v0.1.8...python-sdk-v0.1.9) (2026-06-28)


### Bug Fixes

* **sdk:** harden cursor OID merge, async attachment I/O, link pagination, WFS-T, GeoServices error mapping ([#147](https://github.com/honua-io/honua-sdk-python/issues/147)) ([0ac130b](https://github.com/honua-io/honua-sdk-python/commit/0ac130b169d01a1f9f3cad322a37bae0de6b8b3a))

## [0.1.8](https://github.com/honua-io/honua-sdk-python/compare/python-sdk-v0.1.7...python-sdk-v0.1.8) (2026-06-28)


### Bug Fixes

* **grpc,retry:** refresh gRPC auth per call; release pooled conn during backoff ([#144](https://github.com/honua-io/honua-sdk-python/issues/144)) ([ed265f4](https://github.com/honua-io/honua-sdk-python/commit/ed265f470fc3cde0287cad9b4f8e82bb32225daa))

## [0.1.7](https://github.com/honua-io/honua-sdk-python/compare/python-sdk-v0.1.6...python-sdk-v0.1.7) (2026-06-28)


### Bug Fixes

* **query:** honour max_pages=None as unbounded and re-wind GeoJSON spatial-filter rings ([#145](https://github.com/honua-io/honua-sdk-python/issues/145)) ([cb1d97b](https://github.com/honua-io/honua-sdk-python/commit/cb1d97be9734a878871cae67dc18e4f2ae14e1c5))
* **sdk:** harden core client transport, async auth, and de-duplicate geocoding ([#141](https://github.com/honua-io/honua-sdk-python/issues/141)) ([fc85d18](https://github.com/honua-io/honua-sdk-python/commit/fc85d18ca5c0356542ce6cbf84447505a69d203d)), closes [#125](https://github.com/honua-io/honua-sdk-python/issues/125) [#126](https://github.com/honua-io/honua-sdk-python/issues/126) [#129](https://github.com/honua-io/honua-sdk-python/issues/129)


### Performance

* **sdk:** fix conversion, pagination-memory, and transport-reuse lifecycle issues ([#142](https://github.com/honua-io/honua-sdk-python/issues/142)) ([52db7f9](https://github.com/honua-io/honua-sdk-python/commit/52db7f924c52994a6a32036df7c67219442b2806)), closes [#131](https://github.com/honua-io/honua-sdk-python/issues/131)

## [0.1.6](https://github.com/honua-io/honua-sdk-python/compare/python-sdk-v0.1.5...python-sdk-v0.1.6) (2026-06-27)


### Features

* **honua-sdk:** geometry/schema/cursor parity for GP authoring ([#119](https://github.com/honua-io/honua-sdk-python/issues/119)) ([4a0d490](https://github.com/honua-io/honua-sdk-python/commit/4a0d490e28e55fbed9c8c1fbf8a8db2588fcc450))


### Bug Fixes

* correct GP interop CRS/ring-winding/job-id handling ([#137](https://github.com/honua-io/honua-sdk-python/issues/137)) ([#140](https://github.com/honua-io/honua-sdk-python/issues/140)) ([3c88dc5](https://github.com/honua-io/honua-sdk-python/commit/3c88dc5715fa3e10ebb4d0669ce31155b4f0d9d1))
* round-1 audit fixes — geocoding base path, limit=0 crash, gRPC M-only geometry, conformance probes, license text ([#138](https://github.com/honua-io/honua-sdk-python/issues/138)) ([e4644c8](https://github.com/honua-io/honua-sdk-python/commit/e4644c837cb66b54867278d284de7205f7de9bcf))

## [0.1.5](https://github.com/honua-io/honua-sdk-python/compare/python-sdk-v0.1.4...python-sdk-v0.1.5) (2026-06-27)


### Features

* **migration:** expand desktop GIS API codemod coverage + additional toolbox archive format + GP-service translation ([#100](https://github.com/honua-io/honua-sdk-python/issues/100)) ([ed84a72](https://github.com/honua-io/honua-sdk-python/commit/ed84a72e35e4349289392dd072d3e1a8dd43c1cb))


### Bug Fixes

* **sdk:** close auth credential leak on scheme downgrade and preserve base_url path prefix ([#134](https://github.com/honua-io/honua-sdk-python/issues/134)) ([eb0d3a6](https://github.com/honua-io/honua-sdk-python/commit/eb0d3a6236aec7b569abb74c377d29aa60b2ec6d))
* **sdk:** emit spec-mandatory params for STAC/WMS/WMTS typed helpers ([#135](https://github.com/honua-io/honua-sdk-python/issues/135)) ([c9da466](https://github.com/honua-io/honua-sdk-python/commit/c9da4667ad0f0d563cecf5b9cb7dbe967246ac88)), closes [#127](https://github.com/honua-io/honua-sdk-python/issues/127)
* **sdk:** retry, geocoding, and parsing robustness fixes ([#109](https://github.com/honua-io/honua-sdk-python/issues/109)) ([5285190](https://github.com/honua-io/honua-sdk-python/commit/52851904dbdb291b2d1533dc438e6d369606ffb0))
* **sdk:** surface GeoServices error envelopes and correct query total_count ([#133](https://github.com/honua-io/honua-sdk-python/issues/133)) ([44ff5ee](https://github.com/honua-io/honua-sdk-python/commit/44ff5ee1b0969b0210ed5644f21fd2570f928ee9)), closes [#122](https://github.com/honua-io/honua-sdk-python/issues/122) [#128](https://github.com/honua-io/honua-sdk-python/issues/128)

## [0.1.4](https://github.com/honua-io/honua-sdk-python/compare/python-sdk-v0.1.3...python-sdk-v0.1.4) (2026-06-10)


### Features

* **sdk-python:** add 3D Tiles tileset fetch + offline scene packaging ([#93](https://github.com/honua-io/honua-sdk-python/issues/93)) ([44b64a6](https://github.com/honua-io/honua-sdk-python/commit/44b64a6e20ac608bcac13fb01828f28261a0020a)), closes [#1198](https://github.com/honua-io/honua-sdk-python/issues/1198)

## [0.1.3](https://github.com/honua-io/honua-sdk-python/compare/python-sdk-v0.1.2...python-sdk-v0.1.3) (2026-05-31)


### Features

* **migration:** expand desktop GIS API tool coverage slice ([#82](https://github.com/honua-io/honua-sdk-python/issues/82)) ([#86](https://github.com/honua-io/honua-sdk-python/issues/86)) ([41d4270](https://github.com/honua-io/honua-sdk-python/commit/41d427088969350f731f89e296955cd83e5ea403))

## [0.1.2](https://github.com/honua-io/honua-sdk-python/compare/python-sdk-v0.1.1...python-sdk-v0.1.2) (2026-05-31)


### Features

* **cli:** add honua CLI (services/layers/style apply) for SDK parity with JS ([#76](https://github.com/honua-io/honua-sdk-python/issues/76)) ([1a04f03](https://github.com/honua-io/honua-sdk-python/commit/1a04f036dc3b36ffba18f2ba86c69c6fff479c5c))
* Demo: geospatial ETL pipeline and analyst notebook for Python SDK ([#14](https://github.com/honua-io/honua-sdk-python/issues/14)) ([ec132a2](https://github.com/honua-io/honua-sdk-python/commit/ec132a286cd136f869873f300c57c219eaf4ee22))
* Python SDK notebooks/examples and staging integration tests (#honua-sdk-python-3) ([e1fdd84](https://github.com/honua-io/honua-sdk-python/commit/e1fdd84cf5001c79780a412b20fb7a6eef8dd5d0))
* **scenes:** Python scene + elevation + offline-package clients (honua-server[#1198](https://github.com/honua-io/honua-sdk-python/issues/1198)) ([#71](https://github.com/honua-io/honua-sdk-python/issues/71)) ([6a518c1](https://github.com/honua-io/honua-sdk-python/commit/6a518c1f703623283d7c08349917b67f343054f4))
* **sdk:** reconcile desktop GIS Python API codemod hardening + GP/workflow clients onto trunk + reconciled server ([#75](https://github.com/honua-io/honua-sdk-python/issues/75)) ([934dada](https://github.com/honua-io/honua-sdk-python/commit/934dadad2b143dc8d66d3637c441b96cf3f1fc43))

## [0.1.1](https://github.com/honua-io/honua-sdk-python/compare/python-sdk-v0.1.0...python-sdk-v0.1.1) (2026-04-28)


### Features

* Demo: geospatial ETL pipeline and analyst notebook for Python SDK ([#14](https://github.com/honua-io/honua-sdk-python/issues/14)) ([ec132a2](https://github.com/honua-io/honua-sdk-python/commit/ec132a286cd136f869873f300c57c219eaf4ee22))
* Python SDK notebooks/examples and staging integration tests (#honua-sdk-python-3) ([e1fdd84](https://github.com/honua-io/honua-sdk-python/commit/e1fdd84cf5001c79780a412b20fb7a6eef8dd5d0))

## [0.1.0](https://github.com/honua-io/honua-sdk-python/compare/python-sdk-v0.0.2...python-sdk-v0.1.0) (2026-04-28)


### Features

* add unified feature query API across FeatureServer, OGC API Features, STAC, and OData ([#42](https://github.com/honua-io/honua-sdk-python/pull/42))
* add protocol iterators, public protocol typing helpers, OData query helpers, and WMS/WMTS response metadata wrappers ([#41](https://github.com/honua-io/honua-sdk-python/pull/41))
* add SDK/admin compatibility gate, protocol factory snapshots, and CI release gates ([#28](https://github.com/honua-io/honua-sdk-python/pull/28))
* add typed core endpoint helpers, refreshable auth providers, expanded protocol clients, and protocol smoke coverage ([#23](https://github.com/honua-io/honua-sdk-python/pull/23), [#24](https://github.com/honua-io/honua-sdk-python/pull/24), [#26](https://github.com/honua-io/honua-sdk-python/pull/26), [#27](https://github.com/honua-io/honua-sdk-python/pull/27), [#40](https://github.com/honua-io/honua-sdk-python/pull/40))


### Bug Fixes

* fix SDK review findings before the 0.1.0 packaging pass ([#29](https://github.com/honua-io/honua-sdk-python/pull/29))

## [0.0.2](https://github.com/honua-io/honua-sdk-python/compare/python-sdk-v0.0.1...python-sdk-v0.0.2) (2026-04-25)


### Features

* Demo: geospatial ETL pipeline and analyst notebook for Python SDK ([#14](https://github.com/honua-io/honua-sdk-python/issues/14)) ([ec132a2](https://github.com/honua-io/honua-sdk-python/commit/ec132a286cd136f869873f300c57c219eaf4ee22))
* Python SDK notebooks/examples and staging integration tests (#honua-sdk-python-3) ([e1fdd84](https://github.com/honua-io/honua-sdk-python/commit/e1fdd84cf5001c79780a412b20fb7a6eef8dd5d0))
