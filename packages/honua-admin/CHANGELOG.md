# Changelog

## Unreleased

### Bug fixes

- Allow the paired SDK 0.3 release in the Admin dependency range so both packages can be installed together.

### Breaking changes

- Replace `layer unpublish` with `layer disable` in `honua-admin` and in `honua` when this admin package is installed. The command disables serving and retains the Layer definition; `layer enable` restores serving. Update scripts to use `disable`. The `datasource` command path remains unchanged and manages Connections.

## [0.6.0](https://github.com/honua-io/honua-sdk-python/compare/python-admin-v0.5.0...python-admin-v0.6.0) (2026-12-26)


### ⚠ BREAKING CHANGES

* **sdk:** a client refuses api_key together with bearer_token or auth_provider, and a portal client refuses its token together with either. Use an auth_provider that returns both headers if a gateway needs both. The same holds for a honua_gp session that is configured with both. A wrong type that raised TypeError now raises HonuaInvalidArgumentError, and max_retries must be a whole number.
* **sdk:** CogSession.from_stac_asset() with credentials needs the origin of the asset in CogSessionOptions.approved_origins.
* **sdk:** ServiceListPage.total, ServiceListPage.layer_total and PublishedLayerPage.total are None when the server gives no count. They were 0 before.
* **sdk:** a client whose base_url differs from the base_url of the HTTP client passed as client= raises ValueError. The base_url was ignored before.
* **sdk:** calls that returned an empty list, an empty object or {"raw": ...} for such a response raise HonuaResponseError, a subclass of HonuaHttpError. Admin calls that returned the response text for a body that is not JSON raise it too.

### Features

* **admin:** add exact_types option to PublishLayerRequest ([#701](https://github.com/honua-io/honua-sdk-python/issues/701)) ([efc422b](https://github.com/honua-io/honua-sdk-python/commit/efc422bcc5726d528a08dffd0b51833a427bf94a))
* **admin:** expose serviceLayerIndex on PublishedLayerSummary and CLI ([#706](https://github.com/honua-io/honua-sdk-python/issues/706)) ([14bb076](https://github.com/honua-io/honua-sdk-python/commit/14bb076c7b466315837a7bd1df18895e6c61e2b3))


### Bug Fixes

* **admin:** redact credentials when printing ExportStreamMetadata and StreamRequestConfig ([c836db4](https://github.com/honua-io/honua-sdk-python/commit/c836db4984f0e172fa9b903ebbc15ee508b09552))
* **sdk,admin,gp:** harden printing, repr, session auth, portal headers, gRPC pool and input checks ([fb6a1a1](https://github.com/honua-io/honua-sdk-python/commit/fb6a1a1dfcb66a7a38d5f3401550ca9c9d123424))
* **sdk,admin:** align replica reply shapes, expose serviceLayerIndex, drain loopback POST body ([9325eb1](https://github.com/honua-io/honua-sdk-python/commit/9325eb168f869b31ea77272674b441c5c1b2df07))
* **sdk,admin:** check numeric passwords and header lists, raise SDK errors on bad inputs ([#701](https://github.com/honua-io/honua-sdk-python/issues/701)) ([298cbdd](https://github.com/honua-io/honua-sdk-python/commit/298cbdd31c8070c33ee52688490eb71ecf4ee539))
* **sdk:** check streamed content for error reports ([e7bf4a9](https://github.com/honua-io/honua-sdk-python/commit/e7bf4a995a5d0a22950e32d93187da620d13ec4f)), closes [#562](https://github.com/honua-io/honua-sdk-python/issues/562)
* **sdk:** export under_base_path, which the module documents ([#656](https://github.com/honua-io/honua-sdk-python/issues/656)) ([d3a066a](https://github.com/honua-io/honua-sdk-python/commit/d3a066a1782f62e0d6f03c5f9127a6d04a632882))
* **sdk:** follow the proxy variables over gRPC and the routes of a supplied client ([#646](https://github.com/honua-io/honua-sdk-python/issues/646)) ([f688c4c](https://github.com/honua-io/honua-sdk-python/commit/f688c4cae12aec6ac92fba672799951df40f89a7))
* **sdk:** keep object IDs and references exact at the edges of an edit ([3328fbb](https://github.com/honua-io/honua-sdk-python/commit/3328fbb37ffc9b6ebf464acd32c3c063333209df))
* **sdk:** keep reads, tokens and source addresses intact when a server or network misbehaves ([#647](https://github.com/honua-io/honua-sdk-python/issues/647)) ([4b28bc0](https://github.com/honua-io/honua-sdk-python/commit/4b28bc00aa6c2ed6589d839a9e718595b2ec460a))
* **sdk:** keep the export limit while checking for an error report ([2d3f5bd](https://github.com/honua-io/honua-sdk-python/commit/2d3f5bd332ed873aa0528c55f867c8424b71e7ab)), closes [#562](https://github.com/honua-io/honua-sdk-python/issues/562)
* **sdk:** mask addresses in notebook cards and take the plain HTTP opt-in of a client to its rasters ([#676](https://github.com/honua-io/honua-sdk-python/issues/676)) ([2954923](https://github.com/honua-io/honua-sdk-python/commit/29549233afe90efb56ad4125939a60360f1b4af2))
* **sdk:** open a feature service of a portal over the HTTP client of the caller ([#655](https://github.com/honua-io/honua-sdk-python/issues/655)) ([9bbaad1](https://github.com/honua-io/honua-sdk-python/commit/9bbaad1075d76fc7b69d9bf4f69e32f879634792)), closes [#647](https://github.com/honua-io/honua-sdk-python/issues/647) [#656](https://github.com/honua-io/honua-sdk-python/issues/656)
* **sdk:** raise when a success response is not a usable answer ([82ec6d4](https://github.com/honua-io/honua-sdk-python/commit/82ec6d4016d7002800075f96b6d8fe7c9405bbfa)), closes [#562](https://github.com/honua-io/honua-sdk-python/issues/562)
* **sdk:** read a null list of any admin model as empty ([#656](https://github.com/honua-io/honua-sdk-python/issues/656)) ([a0dcbed](https://github.com/honua-io/honua-sdk-python/commit/a0dcbed31aef9ae594939285c0130207dd977ed6))
* **sdk:** refuse unusable arguments and two ways to sign in with an SDK error ([#654](https://github.com/honua-io/honua-sdk-python/issues/654)) ([1e57dfe](https://github.com/honua-io/honua-sdk-python/commit/1e57dfe7e677936f2b16168d66eb5e7df3a3f7c9))
* **sdk:** report deeply nested JSON, limit the root tileset, and keep FlatGeobuf values ([#684](https://github.com/honua-io/honua-sdk-python/issues/684)) ([cf08282](https://github.com/honua-io/honua-sdk-python/commit/cf082826f4f267a9b89fea7f9b180b739c8a9eca))
* **sdk:** report what the server answered in admin, style, record and process calls ([#656](https://github.com/honua-io/honua-sdk-python/issues/656)) ([c7564ad](https://github.com/honua-io/honua-sdk-python/commit/c7564ad7f6741538b3160a57f796a4348c91c22f))
* **sdk:** retry export downloads from another origin over the caller's routes ([#646](https://github.com/honua-io/honua-sdk-python/issues/646)) ([01b99a9](https://github.com/honua-io/honua-sdk-python/commit/01b99a9b9a5c70b8442f03b39e6d235fcd3df153))
* **sdk:** send credentials only to the configured origin and over https, and print none ([#676](https://github.com/honua-io/honua-sdk-python/issues/676)) ([f521aa5](https://github.com/honua-io/honua-sdk-python/commit/f521aa5eb6a0b5f933ab8870490b237ba3de082f))
* **sdk:** use the proxy that the environment names ([#646](https://github.com/honua-io/honua-sdk-python/issues/646)) ([2f73cf0](https://github.com/honua-io/honua-sdk-python/commit/2f73cf0ca29c088ca93fedff13f5eb86b06e0479))


### Documentation

* **sdk:** correct inaccurate per-call claims and historical docstring wording ([3b4ebfa](https://github.com/honua-io/honua-sdk-python/commit/3b4ebfa58a50237c852c1a1042aec8a9141bb5cc))
* **sdk:** correct inaccurate per-call claims and historical docstring wording ([8a24127](https://github.com/honua-io/honua-sdk-python/commit/8a24127df09a98f26b8604ca2c67d1203fca264b))

## [0.5.0](https://github.com/honua-io/honua-sdk-python/compare/python-admin-v0.4.3...python-admin-v0.5.0) (2026-12-07)


### ⚠ BREAKING CHANGES

* remove deprecated aliases and shims

### refactor

* remove deprecated aliases and shims ([393fd94](https://github.com/honua-io/honua-sdk-python/commit/393fd94ee1edf7abb69912905c9e82177454e59f))


### Features

* **sdk:** add OData CRUD, OpenTelemetry, SSE/MCP/OGC Styles parity, geometry ops, and sync codegen ([#499](https://github.com/honua-io/honua-sdk-python/issues/499)) ([2618e82](https://github.com/honua-io/honua-sdk-python/commit/2618e82fd3ce22b881243905c26695f99d4e7d7d))
* **sdk:** wire Wave 2 factories, expand compat gate, lint honua-gp, and reconcile coverage ([#500](https://github.com/honua-io/honua-sdk-python/issues/500)) ([42a01f5](https://github.com/honua-io/honua-sdk-python/commit/42a01f5d32a7f01bb0d1354db23f0188dfae6adb))


### Documentation

* **admin:** describe problem responses from file import ([#504](https://github.com/honua-io/honua-sdk-python/issues/504)) ([20173aa](https://github.com/honua-io/honua-sdk-python/commit/20173aa00964abbbc9fd142672fe94a8cb57dfec))

## [0.4.3](https://github.com/honua-io/honua-sdk-python/compare/python-admin-v0.4.2...python-admin-v0.4.3) (2026-12-01)


### Features

* **sdk:** add Admin Alerts/Webhooks/Schedules, AI framework adapters, and local CSV/FGB helpers ([#490](https://github.com/honua-io/honua-sdk-python/issues/490)) ([b598257](https://github.com/honua-io/honua-sdk-python/commit/b5982576473451425d882718c80d347bad4a86b2))

## [0.4.2](https://github.com/honua-io/honua-sdk-python/compare/python-admin-v0.4.1...python-admin-v0.4.2) (2026-12-01)


### Features

* **admin,sdk:** add dataset import/export, static map, printing, and temporal clients ([#478](https://github.com/honua-io/honua-sdk-python/issues/478)) ([c04564e](https://github.com/honua-io/honua-sdk-python/commit/c04564e2fff236deae00798f6ba9a6328979727f))
* **sdk:** pool gRPC channels, enable gRPC Source analytics/schema, default gRPC TLS & native DX ([#477](https://github.com/honua-io/honua-sdk-python/issues/477)) ([25a4e0f](https://github.com/honua-io/honua-sdk-python/commit/25a4e0fac911bf1cc1443b9b3acb56ea943ca122))


### Bug Fixes

* **sdk,gp:** close session clients, surface edit batch errors, sync grpc capabilities & docs ([#474](https://github.com/honua-io/honua-sdk-python/issues/474)) ([8fb880f](https://github.com/honua-io/honua-sdk-python/commit/8fb880fc420389cf9cf91d8aeb1b3fdcfd47cde1))

## [0.4.1](https://github.com/honua-io/honua-sdk-python/compare/python-admin-v0.4.0...python-admin-v0.4.1) (2026-11-30)


### Bug Fixes

* **admin:** redact PostgreSQL connection URLs and cookie values in audit logs ([#472](https://github.com/honua-io/honua-sdk-python/issues/472)) ([23bfa5f](https://github.com/honua-io/honua-sdk-python/commit/23bfa5f974f2aa9a8089aab5d1e765b42ba7a05d))

## [0.4.0](https://github.com/honua-io/honua-sdk-python/compare/python-admin-v0.3.3...python-admin-v0.4.0) (2026-11-30)


### ⚠ BREAKING CHANGES

* Removed `get_manifest`, `apply_manifest`, `list_metadata_resources`, `get_metadata_resource`, `create_metadata_resource`, `update_metadata_resource`, and `delete_metadata_resource` from `HonuaAdminClient` and `AsyncHonuaAdminClient`.

### Features

* add Arrow/Parquet queries, generated honua_admin.raw client, and SceneClient example ([#450](https://github.com/honua-io/honua-sdk-python/issues/450)) ([19cfa0c](https://github.com/honua-io/honua-sdk-python/commit/19cfa0c17421d41318fad0f6d3c05d9c32ba3220))
* **sdk:** add fluent GP builders, typed responses, open_scene, and admin job diagnostics ([#459](https://github.com/honua-io/honua-sdk-python/issues/459)) ([aa0e941](https://github.com/honua-io/honua-sdk-python/commit/aa0e941e565ee4ff063593355db401cd0c147a09))


### Bug Fixes

* **release:** use PEP 440 compatible-release pin for honua-admin dependency on honua-sdk ([#466](https://github.com/honua-io/honua-sdk-python/issues/466)) ([a07204e](https://github.com/honua-io/honua-sdk-python/commit/a07204e3b98d976ff6e1cbd23f0bfa0f0ecbf198))
* **sdk:** harden GeoServices retries, reactive auth refresh, and error parsing ([#448](https://github.com/honua-io/honua-sdk-python/issues/448)) ([581e912](https://github.com/honua-io/honua-sdk-python/commit/581e91282916e3aa4fabc5615f1207e0eecb8216))

## [0.3.3](https://github.com/honua-io/honua-sdk-python/compare/python-admin-v0.3.2...python-admin-v0.3.3) (2026-11-23)


### Documentation

* repair published package guidance and runnable admin example ([#408](https://github.com/honua-io/honua-sdk-python/issues/408)) ([bfc2d53](https://github.com/honua-io/honua-sdk-python/commit/bfc2d534d5d51e99c7eb3be57ba89114997aabd0))
* verify the installed wheel attestation ([#420](https://github.com/honua-io/honua-sdk-python/issues/420)) ([d16faec](https://github.com/honua-io/honua-sdk-python/commit/d16faecd6a29ef137e3b85fb2148f3bb6e6d998d)), closes [#419](https://github.com/honua-io/honua-sdk-python/issues/419)

## [0.3.2](https://github.com/honua-io/honua-sdk-python/compare/python-admin-v0.3.1...python-admin-v0.3.2) (2026-11-13)


### Documentation

* lead customer migrations with gRPC and cloud-native files ([#401](https://github.com/honua-io/honua-sdk-python/issues/401)) ([f8c0f81](https://github.com/honua-io/honua-sdk-python/commit/f8c0f813f9b26aa45369343848b800f5a598ede5))

## [0.3.1](https://github.com/honua-io/honua-sdk-python/compare/python-admin-v0.3.0...python-admin-v0.3.1) (2026-11-13)


### Bug Fixes

* **admin:** match the server storage layer identifier ([#393](https://github.com/honua-io/honua-sdk-python/issues/393)) ([66e8176](https://github.com/honua-io/honua-sdk-python/commit/66e81763490519c9a069812fa35e417c864f14d4))

## [0.3.0](https://github.com/honua-io/honua-sdk-python/compare/python-admin-v0.2.2...python-admin-v0.3.0) (2026-11-08)


### ⚠ BREAKING CHANGES

* **cli:** name Layer disable accurately and align Connection help ([#376](https://github.com/honua-io/honua-sdk-python/issues/376))

### Features

* **admin:** add folder management and publishing metadata ([#371](https://github.com/honua-io/honua-sdk-python/issues/371)) ([fba5aa8](https://github.com/honua-io/honua-sdk-python/commit/fba5aa8f59d754d3c5f4dba82aa43b5cc5a7d766))


### Bug Fixes

* **admin:** accept nightly server compatibility with warnings ([#373](https://github.com/honua-io/honua-sdk-python/issues/373)) ([33b19df](https://github.com/honua-io/honua-sdk-python/commit/33b19df065a3f16ecde2914c40790f1b3fb5859c))
* **cli:** name Layer disable accurately and align Connection help ([#376](https://github.com/honua-io/honua-sdk-python/issues/376)) ([837e5ee](https://github.com/honua-io/honua-sdk-python/commit/837e5ee4d497406af7ce4dd625f958a6a08749ed))
* **release:** allow the paired SDK 0.3 dependency ([#377](https://github.com/honua-io/honua-sdk-python/issues/377)) ([6929e35](https://github.com/honua-io/honua-sdk-python/commit/6929e353709912a7137df4cbac472d85420c8fdc))

## [0.2.2](https://github.com/honua-io/honua-sdk-python/compare/python-admin-v0.2.1...python-admin-v0.2.2) (2026-11-07)


### Features

* page the admin service and layer lists ([#362](https://github.com/honua-io/honua-sdk-python/issues/362)) ([eee2d3e](https://github.com/honua-io/honua-sdk-python/commit/eee2d3e4a898bdb53753bdd6d45ef471193f46b2))


### Documentation

* neutral wording in honua-gp docstrings and docs ([#356](https://github.com/honua-io/honua-sdk-python/issues/356)) ([08d4113](https://github.com/honua-io/honua-sdk-python/commit/08d4113a801ce22b60463ae021dc843a4dc21caa))
* neutralize Python client and geometry terminology ([#367](https://github.com/honua-io/honua-sdk-python/issues/367)) ([5f8b245](https://github.com/honua-io/honua-sdk-python/commit/5f8b245179550d1799a09a0efa1154604291e86a))

## [0.2.1](https://github.com/honua-io/honua-sdk-python/compare/python-admin-v0.2.0...python-admin-v0.2.1) (2026-11-04)


### Documentation

* show how to verify a release's build provenance ([#354](https://github.com/honua-io/honua-sdk-python/issues/354)) ([712beb1](https://github.com/honua-io/honua-sdk-python/commit/712beb11be58d4f0378b424dff3903dab56b2eaf))

## [0.2.0](https://github.com/honua-io/honua-sdk-python/compare/python-admin-v0.1.13...python-admin-v0.2.0) (2026-11-04)


### ⚠ BREAKING CHANGES

* the honua_sdk.migration module, the honua-migrate console script and the scanner exports of honua_admin are removed.
* **sdk:** constructing a client with credentials and a plain http:// base URL on a non-loopback host now raises ValueError (HonuaGpConfigurationError in honua_gp). Use an https:// base URL, a loopback host, or opt in with allow_insecure_http=True / HONUA_ALLOW_INSECURE_HTTP=1. The `honua` CLI no longer forwards arbitrary unknown commands, and forwards JS-only commands only to HONUA_JS_CLI or an installed @honua/sdk-js launcher.

### refactor

* remove local source conversion tooling ([#345](https://github.com/honua-io/honua-sdk-python/issues/345)) ([623cc86](https://github.com/honua-io/honua-sdk-python/commit/623cc86ca0ea7ed98a51638889e19ef39db4913a))


### Bug Fixes

* **sdk:** refuse credentials over plain HTTP to non-loopback hosts and delegate CLI to @honua/sdk-js ([#328](https://github.com/honua-io/honua-sdk-python/issues/328)) ([ea8a119](https://github.com/honua-io/honua-sdk-python/commit/ea8a1195a4bf4c4a266fcf1a2fd4077810996c85))

## [0.1.13](https://github.com/honua-io/honua-sdk-python/compare/python-admin-v0.1.12...python-admin-v0.1.13) (2026-10-26)


### Bug Fixes

* **admin:** decode table discovery when maxLength is omitted ([#317](https://github.com/honua-io/honua-sdk-python/issues/317)) ([32684c6](https://github.com/honua-io/honua-sdk-python/commit/32684c6976f53a08d4f6566f2ae8726de1040362))
* **admin:** derive the runtime server floor from the capability baseline ([#321](https://github.com/honua-io/honua-sdk-python/issues/321)) ([b795f53](https://github.com/honua-io/honua-sdk-python/commit/b795f5304f796967241164756264c2e39fe5c66a))

## [0.1.12](https://github.com/honua-io/honua-sdk-python/compare/python-admin-v0.1.11...python-admin-v0.1.12) (2026-10-11)


### Features

* **admin:** add multipart uploads and service access policy ([#285](https://github.com/honua-io/honua-sdk-python/issues/285)) ([5f42d16](https://github.com/honua-io/honua-sdk-python/commit/5f42d16e8e8ee4493d1ab0fc15aac1c6fdc6f619))

## [0.1.11](https://github.com/honua-io/honua-sdk-python/compare/python-admin-v0.1.10...python-admin-v0.1.11) (2026-10-06)


### Bug Fixes

* **cli:** bound proposal wait sleeps and reject oversized stdin bodies ([ca855f5](https://github.com/honua-io/honua-sdk-python/commit/ca855f52b85ebcfb7d6ff97eac8cc7a9b098831f))
* **cli:** reject non-finite --wait-timeout and bound --body - on raw stdin bytes ([776c710](https://github.com/honua-io/honua-sdk-python/commit/776c71080b9c1297e05bc1f581da877404d2629a))
* post-merge review findings from [#264](https://github.com/honua-io/honua-sdk-python/issues/264) ([0cfd569](https://github.com/honua-io/honua-sdk-python/commit/0cfd5698af3244d7eb18cf1e56b6dee06c3134fa))

## [0.1.10](https://github.com/honua-io/honua-sdk-python/compare/python-admin-v0.1.9...python-admin-v0.1.10) (2026-10-04)


### Features

* **cli:** ship the operator workflow in the PyPI command-line clients ([#264](https://github.com/honua-io/honua-sdk-python/issues/264)) ([0d637c7](https://github.com/honua-io/honua-sdk-python/commit/0d637c786c758085618ba5c633fd0a9a69ba5cf6))

## [0.1.9](https://github.com/honua-io/honua-sdk-python/compare/python-admin-v0.1.8...python-admin-v0.1.9) (2026-09-29)


### Bug Fixes

* **admin:** hold every server release line to the one 1.0.0 floor ([#224](https://github.com/honua-io/honua-sdk-python/issues/224)) ([2e91603](https://github.com/honua-io/honua-sdk-python/commit/2e91603fe540136cb42bc9259bd8da9c2b4f8890))
* **client:** align compatibility and redirect handling ([#220](https://github.com/honua-io/honua-sdk-python/issues/220)) ([f2714f0](https://github.com/honua-io/honua-sdk-python/commit/f2714f092e1c1c0bbaabc9da64b30a14c4bcaa6d))
* **release:** reconcile Python package publication ([#208](https://github.com/honua-io/honua-sdk-python/issues/208)) ([f253264](https://github.com/honua-io/honua-sdk-python/commit/f2532648be815e2c7f7db337907e36626c536264))

## [0.1.8](https://github.com/honua-io/honua-sdk-python/compare/python-admin-v0.1.7...python-admin-v0.1.8) (2026-08-10)


### Features

* **migration:** server-attested toolbox translation verdicts ([#194](https://github.com/honua-io/honua-sdk-python/issues/194)) ([d9e8058](https://github.com/honua-io/honua-sdk-python/commit/d9e805810b9caace799254eff138dca36244f188))

## [0.1.7](https://github.com/honua-io/honua-sdk-python/compare/python-admin-v0.1.6...python-admin-v0.1.7) (2026-08-05)


### Bug Fixes

* address SDK quality audit backlog ([#165](https://github.com/honua-io/honua-sdk-python/issues/165)) ([9993c62](https://github.com/honua-io/honua-sdk-python/commit/9993c62fbe6bbd69627b47a8c5274d10099cb007))
* **admin:** await async auth applier in async admin client ([#150](https://github.com/honua-io/honua-sdk-python/issues/150)) ([47fbbbf](https://github.com/honua-io/honua-sdk-python/commit/47fbbbf8b4e93fd9b47997d862f85dbdd06cf8e6))


### Documentation

* pre-PyPI README refresh for release-frozen long_descriptions ([#190](https://github.com/honua-io/honua-sdk-python/issues/190)) ([217dbb3](https://github.com/honua-io/honua-sdk-python/commit/217dbb38cc051e3fcbfd44cf9712e7826d96160c))
* README refresh follow-ups - honest install docs and Alpha classifiers ([#187](https://github.com/honua-io/honua-sdk-python/issues/187)) ([af82420](https://github.com/honua-io/honua-sdk-python/commit/af82420932564eb14cb26d5de856b0571b97ce01))

## [0.1.6](https://github.com/honua-io/honua-sdk-python/compare/python-admin-v0.1.5...python-admin-v0.1.6) (2026-06-28)


### Performance

* **sdk:** fix conversion, pagination-memory, and transport-reuse lifecycle issues ([#142](https://github.com/honua-io/honua-sdk-python/issues/142)) ([52db7f9](https://github.com/honua-io/honua-sdk-python/commit/52db7f924c52994a6a32036df7c67219442b2806)), closes [#131](https://github.com/honua-io/honua-sdk-python/issues/131)

## [0.1.5](https://github.com/honua-io/honua-sdk-python/compare/python-admin-v0.1.4...python-admin-v0.1.5) (2026-06-27)


### Bug Fixes

* round-1 audit fixes — geocoding base path, limit=0 crash, gRPC M-only geometry, conformance probes, license text ([#138](https://github.com/honua-io/honua-sdk-python/issues/138)) ([e4644c8](https://github.com/honua-io/honua-sdk-python/commit/e4644c837cb66b54867278d284de7205f7de9bcf))

## [0.1.4](https://github.com/honua-io/honua-sdk-python/compare/python-admin-v0.1.3...python-admin-v0.1.4) (2026-06-10)


### Features

* add styleId-keyed OGC styles client ([#90](https://github.com/honua-io/honua-sdk-python/issues/90)) ([#91](https://github.com/honua-io/honua-sdk-python/issues/91)) ([0b4069c](https://github.com/honua-io/honua-sdk-python/commit/0b4069c61dd1086b97926b2f06e0a569d34cd7e0))

## [0.1.3](https://github.com/honua-io/honua-sdk-python/compare/python-admin-v0.1.2...python-admin-v0.1.3) (2026-05-31)


### Features

* add desktop GIS Python API migration scanner ([#59](https://github.com/honua-io/honua-sdk-python/issues/59)) ([#60](https://github.com/honua-io/honua-sdk-python/issues/60)) ([7813832](https://github.com/honua-io/honua-sdk-python/commit/78138322b235e9a31504c794db2bbde18d445a15))
* Demo: geospatial ETL pipeline and analyst notebook for Python SDK ([#14](https://github.com/honua-io/honua-sdk-python/issues/14)) ([ec132a2](https://github.com/honua-io/honua-sdk-python/commit/ec132a286cd136f869873f300c57c219eaf4ee22))
* Python SDK notebooks/examples and staging integration tests (#honua-sdk-python-3) ([e1fdd84](https://github.com/honua-io/honua-sdk-python/commit/e1fdd84cf5001c79780a412b20fb7a6eef8dd5d0))
* **scenes:** Python scene + elevation + offline-package clients (honua-server[#1198](https://github.com/honua-io/honua-sdk-python/issues/1198)) ([#71](https://github.com/honua-io/honua-sdk-python/issues/71)) ([6a518c1](https://github.com/honua-io/honua-sdk-python/commit/6a518c1f703623283d7c08349917b67f343054f4))

## [0.1.1](https://github.com/honua-io/honua-sdk-python/compare/python-admin-v0.1.0...python-admin-v0.1.1) (2026-04-28)


### Features

* Demo: geospatial ETL pipeline and analyst notebook for Python SDK ([#14](https://github.com/honua-io/honua-sdk-python/issues/14)) ([ec132a2](https://github.com/honua-io/honua-sdk-python/commit/ec132a286cd136f869873f300c57c219eaf4ee22))
* Python SDK notebooks/examples and staging integration tests (#honua-sdk-python-3) ([e1fdd84](https://github.com/honua-io/honua-sdk-python/commit/e1fdd84cf5001c79780a412b20fb7a6eef8dd5d0))

## [0.1.0](https://github.com/honua-io/honua-sdk-python/compare/python-admin-v0.0.2...python-admin-v0.1.0) (2026-04-28)


### Features

* add package-scoped compatibility gate coverage and release validation for admin packaging ([#28](https://github.com/honua-io/honua-sdk-python/pull/28))
* stabilize the shared SDK/admin utility boundary and update admin to depend on the matching SDK release floor ([#41](https://github.com/honua-io/honua-sdk-python/pull/41))


### Bug Fixes

* fix SDK/admin review findings before the 0.1.0 packaging pass ([#29](https://github.com/honua-io/honua-sdk-python/pull/29))

## [0.0.2](https://github.com/honua-io/honua-sdk-python/compare/python-admin-v0.0.1...python-admin-v0.0.2) (2026-04-25)


### Features

* Demo: geospatial ETL pipeline and analyst notebook for Python SDK ([#14](https://github.com/honua-io/honua-sdk-python/issues/14)) ([ec132a2](https://github.com/honua-io/honua-sdk-python/commit/ec132a286cd136f869873f300c57c219eaf4ee22))
* Python SDK notebooks/examples and staging integration tests (#honua-sdk-python-3) ([e1fdd84](https://github.com/honua-io/honua-sdk-python/commit/e1fdd84cf5001c79780a412b20fb7a6eef8dd5d0))
