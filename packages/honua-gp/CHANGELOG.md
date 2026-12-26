# Changelog

## [0.4.0](https://github.com/honua-io/honua-sdk-python/compare/python-gp-v0.3.1...python-gp-v0.4.0) (2026-12-26)


### ⚠ BREAKING CHANGES

* **sdk:** gp.chain, gp.buffer, the other layer calls and LayerReference.from_catalog_layer take StorageLayerId(12) instead of 12. LayerReference.layer_id is now storage_layer_id. The option of the vector chain example is now --storage-layer-id.
* **sdk:** a request whose JSON body holds a credential, such as a data connection with a password, raises ValueError when its address is plain HTTP and not loopback, unless allow_insecure_http=True.
* **gp:** UpdateCursor raises HonuaGpConfigurationError instead of HonuaGpUnsupportedError when a row sets an existing shape to None, and reset sends the buffered edits.
* **gp:** SpatialJoin raises HonuaGpConfigurationError for a bare layer id without env.workspace, because the server does not list its fields.
* **gp:** the tools under honua_gp.sa raise HonuaGpConfigurationError for env.extent, env.mask, env.cellSize, env.snapRaster and env.outputCoordinateSystem.
* **gp:** UpdateCursor raises HonuaGpUnsupportedError when a row sets an existing shape to None.
* **sdk:** LayerReference.from_query_result() and LayerSelection.out_fields are removed, because the server takes neither. output_crs works in a chain only; a single process raises ValueError for it.
* **sdk:** a Service URL or a named layer that a protocol cannot address raises HonuaCapabilityNotSupportedError instead of ValueError or TypeError.
* **gp:** refuse a field_info that MakeFeatureLayer would not apply ([#597](https://github.com/honua-io/honua-sdk-python/issues/597))
* **gp:** make one buffer per feature unless asked to dissolve ([#596](https://github.com/honua-io/honua-sdk-python/issues/596))
* **gp:** process tools raise HonuaGpConfigurationError for arguments they used to ignore, including a Buffer dissolve_field without dissolve_option='LIST' and a SpatialJoin search_radius without match_option='WITHIN_A_DISTANCE'.

### Features

* **gp,agents:** tighten cursor validation, preserve timed-out jobs, drop raw admin bridge ([557ea06](https://github.com/honua-io/honua-sdk-python/commit/557ea06fb542f910210501b1e8c2d93b0b7fd86d))
* **gp,agents:** tighten cursor validation, preserve timed-out jobs, drop raw admin bridge ([dcb96fb](https://github.com/honua-io/honua-sdk-python/commit/dcb96fb1545d3f980e54da49782232478e9df419))
* **sdk,gp:** add Source.count/statistics, typed WFS/WMS/WMTS capabilities ([b3973ef](https://github.com/honua-io/honua-sdk-python/commit/b3973ef87ab7ca79cd1b3584698711537663ee19))
* **sdk,gp:** typed Source count/statistics and OWS capabilities (PY-059, PY-060, PY-061) ([604509a](https://github.com/honua-io/honua-sdk-python/commit/604509a2887988183ccf81379a2d03159146b66a))
* **sdk:** name a catalog layer by a StorageLayerId and label its results ([#693](https://github.com/honua-io/honua-sdk-python/issues/693)) ([1903353](https://github.com/honua-io/honua-sdk-python/commit/19033539f8a8a5271066790159a0015bd85215ce))


### Bug Fixes

* **gp,ows:** narrow count fallback errors and scope Style name parsing ([9141bf0](https://github.com/honua-io/honua-sdk-python/commit/9141bf0ea8b7b0ab53549a8a23b54dea8eb89c2c))
* **gp:** accept a shape column named beside * in an update cursor ([306e621](https://github.com/honua-io/honua-sdk-python/commit/306e621c399610d214040f93fe2e76d5d70ef9ba)), closes [#674](https://github.com/honua-io/honua-sdk-python/issues/674)
* **gp:** avoid duplicate query when returnCountOnly is ignored ([f56841a](https://github.com/honua-io/honua-sdk-python/commit/f56841adad15bdd92cd720ffe0ba13ef8f6ac458))
* **gp:** bring the columns of the join layer into a spatial join ([166bbfb](https://github.com/honua-io/honua-sdk-python/commit/166bbfb4ec8cab28c7ebd0dddf34791fa72f5adb)), closes [#672](https://github.com/honua-io/honua-sdk-python/issues/672)
* **gp:** check a server address against the client in use, and read the unit of a layer named like a number ([#542](https://github.com/honua-io/honua-sdk-python/issues/542), [#544](https://github.com/honua-io/honua-sdk-python/issues/544)) ([c6bbbc8](https://github.com/honua-io/honua-sdk-python/commit/c6bbbc88a34bec76bff0c2e5a002d5391641609e))
* **gp:** compare a repeated row update with the shape of the last one ([21b9768](https://github.com/honua-io/honua-sdk-python/commit/21b97681de33c48cdcfef52f96c04c0160c92267)), closes [#675](https://github.com/honua-io/honua-sdk-python/issues/675)
* **gp:** confirm a layer before reading its unit, and run the evaluation on layers that exist ([#542](https://github.com/honua-io/honua-sdk-python/issues/542), [#544](https://github.com/honua-io/honua-sdk-python/issues/544)) ([6af5357](https://github.com/honua-io/honua-sdk-python/commit/6af5357491a1b252a5c1b783ef8d27a3029a408a))
* **gp:** confirm the input layer of every process tool, and refuse any filter over the server's limit ([#542](https://github.com/honua-io/honua-sdk-python/issues/542), [#543](https://github.com/honua-io/honua-sdk-python/issues/543), [#545](https://github.com/honua-io/honua-sdk-python/issues/545)) ([8499940](https://github.com/honua-io/honua-sdk-python/commit/849994051278d9d33d20411b2924b99f08351c7c))
* **gp:** correct cursor resets, join filters, labels and queued jobs ([#688](https://github.com/honua-io/honua-sdk-python/issues/688)) ([8204495](https://github.com/honua-io/honua-sdk-python/commit/82044956b82925045920c233cb2cb55af56abb29))
* **gp:** drop the old sign-in for a client on another server, and treat blank options as unset ([#542](https://github.com/honua-io/honua-sdk-python/issues/542), [#544](https://github.com/honua-io/honua-sdk-python/issues/544), [#545](https://github.com/honua-io/honua-sdk-python/issues/545)) ([f7ffab9](https://github.com/honua-io/honua-sdk-python/commit/f7ffab9da52c2c2c044eb2df6e8176596187e81e))
* **gp:** expand * in cursors and write a shape only when it changed ([09359dc](https://github.com/honua-io/honua-sdk-python/commit/09359dc0923f3127d72e053b4db3ca855aa167dc)), closes [#674](https://github.com/honua-io/honua-sdk-python/issues/674) [#675](https://github.com/honua-io/honua-sdk-python/issues/675)
* **gp:** keep a layer on the server that its address names ([#598](https://github.com/honua-io/honua-sdk-python/issues/598)) ([61878ac](https://github.com/honua-io/honua-sdk-python/commit/61878ac681f8fcae912721793525e5125d2fc018))
* **gp:** keep the values of the target layer in a spatial join as they are ([0fa1771](https://github.com/honua-io/honua-sdk-python/commit/0fa1771b21e9fe594fdf6570d5e7b1980a406651)), closes [#672](https://github.com/honua-io/honua-sdk-python/issues/672)
* **gp:** make one buffer per feature unless asked to dissolve ([#596](https://github.com/honua-io/honua-sdk-python/issues/596)) ([0175fe6](https://github.com/honua-io/honua-sdk-python/commit/0175fe6e5e36400302624542f084a5f16d8cb3b4))
* **gp:** open the exported layer through the shared reader ([#541](https://github.com/honua-io/honua-sdk-python/issues/541)) ([c19d3f4](https://github.com/honua-io/honua-sdk-python/commit/c19d3f40fb652c5dc5b5792e7d8c79fa42f34c1f))
* **gp:** read * on a job result without features as no rows ([6e67899](https://github.com/honua-io/honua-sdk-python/commit/6e67899392e805e75c654d71f60c6afd726b5dbe)), closes [#674](https://github.com/honua-io/honua-sdk-python/issues/674)
* **gp:** refuse a field_info that MakeFeatureLayer would not apply ([#597](https://github.com/honua-io/honua-sdk-python/issues/597)) ([84f7df4](https://github.com/honua-io/honua-sdk-python/commit/84f7df43b8e512c3677c89705a60694d23b65c18))
* **gp:** refuse a spatial join that cannot tell the target rows apart ([2184c32](https://github.com/honua-io/honua-sdk-python/commit/2184c321b4159e608b02173d064a43bb30bea2e1)), closes [#672](https://github.com/honua-io/honua-sdk-python/issues/672)
* **gp:** refuse every argument a tool cannot use before it runs ([#545](https://github.com/honua-io/honua-sdk-python/issues/545)) ([cca0231](https://github.com/honua-io/honua-sdk-python/commit/cca02313ae51aa0d72cfe5279bad7f36206383cf))
* **gp:** refuse the environment settings that raster tools cannot apply ([3f5d49e](https://github.com/honua-io/honua-sdk-python/commit/3f5d49ed8cff50e1c9e06faa9e829c56d9a88065)), closes [#673](https://github.com/honua-io/honua-sdk-python/issues/673)
* **gp:** refuse to make a layer from another server's address ([#542](https://github.com/honua-io/honua-sdk-python/issues/542)) ([289503b](https://github.com/honua-io/honua-sdk-python/commit/289503bf6bf2614e5908f0ac4dfdb9d84bb6b560))
* **gp:** send the selected ids of a layer in the input the server declares for them ([#685](https://github.com/honua-io/honua-sdk-python/issues/685)) ([ed3f688](https://github.com/honua-io/honua-sdk-python/commit/ed3f6885204a8eb3e751b66baeef877641c046ef))
* **gp:** tell a kept shape from a cleared one in an update cursor ([3e93e1a](https://github.com/honua-io/honua-sdk-python/commit/3e93e1a785ed26bba8e225e540755b81c6007779)), closes [#675](https://github.com/honua-io/honua-sdk-python/issues/675)
* keep a hole in the polygon part that surrounds it, whatever the order of the rings ([#675](https://github.com/honua-io/honua-sdk-python/issues/675)) ([aa1a2e6](https://github.com/honua-io/honua-sdk-python/commit/aa1a2e692f5f7a11535af730bf3edb94a8955f49))
* **sdk,admin,gp:** harden printing, repr, session auth, portal headers, gRPC pool and input checks ([fb6a1a1](https://github.com/honua-io/honua-sdk-python/commit/fb6a1a1dfcb66a7a38d5f3401550ca9c9d123424))
* **sdk,gp:** fix printing, bounded repr, gp session auth, portal headers and grpc pool ([#701](https://github.com/honua-io/honua-sdk-python/issues/701)) ([cffbf69](https://github.com/honua-io/honua-sdk-python/commit/cffbf69e079e314159bb4e51f3b70252c1f25780))
* **sdk,gp:** prefer latest_wkid over wkid and unwrap factoryCode once ([c47f40b](https://github.com/honua-io/honua-sdk-python/commit/c47f40b2f053e6f5c578a4599e961e82a9f507d7))
* **sdk:** keep a password out of printed sessions and out of plain HTTP bodies ([#696](https://github.com/honua-io/honua-sdk-python/issues/696)) ([628cb56](https://github.com/honua-io/honua-sdk-python/commit/628cb563615a4d33362e2916af65cd8b3acacdcb))
* **sdk:** make each live write once and only to the rows it names ([#554](https://github.com/honua-io/honua-sdk-python/issues/554)) ([90e92eb](https://github.com/honua-io/honua-sdk-python/commit/90e92ebb8fb659e43302dcc0f35eec699a9069eb))
* **sdk:** read every row past the page limit of the server ([#553](https://github.com/honua-io/honua-sdk-python/issues/553)) ([e4bc9e8](https://github.com/honua-io/honua-sdk-python/commit/e4bc9e8c9fc34e171266f7ed37794220edac8d6f))
* **sdk:** report deeply nested JSON, limit the root tileset, and keep FlatGeobuf values ([#684](https://github.com/honua-io/honua-sdk-python/issues/684)) ([cf08282](https://github.com/honua-io/honua-sdk-python/commit/cf082826f4f267a9b89fea7f9b180b739c8a9eca))
* **sdk:** send geoprocessing requests that the server accepts, in the coordinate system they are in ([88bb855](https://github.com/honua-io/honua-sdk-python/commit/88bb8553d1f2a56f7ec90c4fe0ee4773af08b1eb))


### Documentation

* **gp:** name the tools that refuse an empty selection ([#685](https://github.com/honua-io/honua-sdk-python/issues/685)) ([9ddd26d](https://github.com/honua-io/honua-sdk-python/commit/9ddd26de856b3b33722856ed0be4865c2fc833dc))
* **gp:** say that a spatial join gives one row per target feature ([1b68747](https://github.com/honua-io/honua-sdk-python/commit/1b687470ce441e95e72c34c7dba507be48e02fed)), closes [#672](https://github.com/honua-io/honua-sdk-python/issues/672)
* **gp:** say which raster tools have their own argument for a setting ([82899e9](https://github.com/honua-io/honua-sdk-python/commit/82899e95a30c09bca3a7fd904deacf57f89d049c)), closes [#673](https://github.com/honua-io/honua-sdk-python/issues/673)
* run every documented example against an offline server ([#560](https://github.com/honua-io/honua-sdk-python/issues/560)) ([10a1614](https://github.com/honua-io/honua-sdk-python/commit/10a161400ebda3977df5e5b1adff5ad6f3eeaef3))
* type-check every Python example against the installed packages ([#560](https://github.com/honua-io/honua-sdk-python/issues/560)) ([a0f7269](https://github.com/honua-io/honua-sdk-python/commit/a0f7269b0f6db02ac4df64143b67cdf6a97cb5dd))

## [0.3.1](https://github.com/honua-io/honua-sdk-python/compare/python-gp-v0.3.0...python-gp-v0.3.1) (2026-12-18)


### Bug Fixes

* unblock trunk conformance, clean-code, and honua-gp resolution ([#523](https://github.com/honua-io/honua-sdk-python/issues/523)) ([b9f7554](https://github.com/honua-io/honua-sdk-python/commit/b9f7554be4f4fff5d35aa895978ec41507bb50f5))

## [0.3.0](https://github.com/honua-io/honua-sdk-python/compare/python-gp-v0.2.0...python-gp-v0.3.0) (2026-12-07)


### ⚠ BREAKING CHANGES

* strip issue links and ticket and history comments

### refactor

* strip issue links and ticket and history comments ([39b32a2](https://github.com/honua-io/honua-sdk-python/commit/39b32a265a49d502c71922c5235ec8f0f21725bb))


### Features

* **sdk:** wire Wave 2 factories, expand compat gate, lint honua-gp, and reconcile coverage ([#500](https://github.com/honua-io/honua-sdk-python/issues/500)) ([42a01f5](https://github.com/honua-io/honua-sdk-python/commit/42a01f5d32a7f01bb0d1354db23f0188dfae6adb))

## [0.2.0](https://github.com/honua-io/honua-sdk-python/compare/python-gp-v0.1.5...python-gp-v0.2.0) (2026-12-01)


### ⚠ BREAKING CHANGES

* **sdk:** 

### Features

* **sdk:** finalize 1.0 native vocabulary, gRPC-first layer defaults, portal compat move, and frozen gRPC models ([#482](https://github.com/honua-io/honua-sdk-python/issues/482)) ([2b759fb](https://github.com/honua-io/honua-sdk-python/commit/2b759fb207d5fbc2133e1e195bc14955b244deed))


### Bug Fixes

* **sdk,gp:** close session clients, surface edit batch errors, sync grpc capabilities & docs ([#474](https://github.com/honua-io/honua-sdk-python/issues/474)) ([8fb880f](https://github.com/honua-io/honua-sdk-python/commit/8fb880fc420389cf9cf91d8aeb1b3fdcfd47cde1))

## [0.1.5](https://github.com/honua-io/honua-sdk-python/compare/python-gp-v0.1.4...python-gp-v0.1.5) (2026-11-30)


### Bug Fixes

* **release:** hash-pin PyYAML in publish lock and add honua-gp typecheck gate ([#467](https://github.com/honua-io/honua-sdk-python/issues/467)) ([871b6c2](https://github.com/honua-io/honua-sdk-python/commit/871b6c285f3e83a8af44b2418dfcf4f6bf4e6542))

## [0.1.4](https://github.com/honua-io/honua-sdk-python/compare/python-gp-v0.1.3...python-gp-v0.1.4) (2026-11-30)


### Features

* **honua-gp:** implement 8 process-backed tools, golden evals, and regenerate compatibility matrix ([#454](https://github.com/honua-io/honua-sdk-python/issues/454)) ([c70044b](https://github.com/honua-io/honua-sdk-python/commit/c70044b4fde03064a8b87bb7a9259ed94912929a))
* **honua-gp:** promote SelectLayerByLocation and NumPy array bridges ([#460](https://github.com/honua-io/honua-sdk-python/issues/460)) ([3a95675](https://github.com/honua-io/honua-sdk-python/commit/3a95675bafc4fa825a1443526861fbfb5651c98e))

## [0.1.3](https://github.com/honua-io/honua-sdk-python/compare/python-gp-v0.1.2...python-gp-v0.1.3) (2026-11-23)


### Bug Fixes

* **gp:** canary without Redis, workspace layer names, README link ([#428](https://github.com/honua-io/honua-sdk-python/issues/428)) ([41e7a16](https://github.com/honua-io/honua-sdk-python/commit/41e7a16aba99506d49e4893508337d2a98f2ea32))
* **sdk,gp:** harden URL safety, 3D geometry conversion, pagination, and GP parity ([#426](https://github.com/honua-io/honua-sdk-python/issues/426)) ([72a1daf](https://github.com/honua-io/honua-sdk-python/commit/72a1daf3049f9c9502b2ad2f5e35593c70d9cad7))


### Documentation

* **honua-gp:** replace stale Redis durable-job requirement with PostgreSQL ([#431](https://github.com/honua-io/honua-sdk-python/issues/431)) ([#432](https://github.com/honua-io/honua-sdk-python/issues/432)) ([e5848d1](https://github.com/honua-io/honua-sdk-python/commit/e5848d19418788b8689f05ccb6b681c1482b076b))

## [0.1.2](https://github.com/honua-io/honua-sdk-python/compare/python-gp-v0.1.1...python-gp-v0.1.2) (2026-11-13)


### Documentation

* lead customer migrations with gRPC and cloud-native files ([#401](https://github.com/honua-io/honua-sdk-python/issues/401)) ([f8c0f81](https://github.com/honua-io/honua-sdk-python/commit/f8c0f813f9b26aa45369343848b800f5a598ede5))

## [0.1.1](https://github.com/honua-io/honua-sdk-python/compare/python-gp-v0.1.0...python-gp-v0.1.1) (2026-11-13)


### Documentation

* **gp:** address the published layer explicitly in quickstart ([#383](https://github.com/honua-io/honua-sdk-python/issues/383)) ([4fd8f69](https://github.com/honua-io/honua-sdk-python/commit/4fd8f6991a717f0b6bd6fe447cc3b7dda0b12433))

## [0.1.0](https://github.com/honua-io/honua-sdk-python/compare/python-gp-v0.1.0...python-gp-v0.1.0) (2026-11-10)


### Documentation

* **gp:** address the published layer explicitly in quickstart ([#383](https://github.com/honua-io/honua-sdk-python/issues/383)) ([4fd8f69](https://github.com/honua-io/honua-sdk-python/commit/4fd8f6991a717f0b6bd6fe447cc3b7dda0b12433))

## [0.1.0](https://github.com/honua-io/honua-sdk-python/compare/python-gp-v0.1.0...python-gp-v0.1.0) (2026-11-09)


### ⚠ BREAKING CHANGES

* the honua_sdk.migration module, the honua-migrate console script and the scanner exports of honua_admin are removed.
* **sdk:** constructing a client with credentials and a plain http:// base URL on a non-loopback host now raises ValueError (HonuaGpConfigurationError in honua_gp). Use an https:// base URL, a loopback host, or opt in with allow_insecure_http=True / HONUA_ALLOW_INSECURE_HTTP=1. The `honua` CLI no longer forwards arbitrary unknown commands, and forwards JS-only commands only to HONUA_JS_CLI or an installed @honua/sdk-js launcher.

### refactor

* remove local source conversion tooling ([#345](https://github.com/honua-io/honua-sdk-python/issues/345)) ([623cc86](https://github.com/honua-io/honua-sdk-python/commit/623cc86ca0ea7ed98a51638889e19ef39db4913a))


### Features

* **gp:** enable Apache-licensed trusted publication ([#378](https://github.com/honua-io/honua-sdk-python/issues/378)) ([8dc9a2a](https://github.com/honua-io/honua-sdk-python/commit/8dc9a2a5d3ceb16c1e809f5accfd918332fd2a61))
* **honua-arcpy:** promote 6 high-frequency GP tools from stub to working via layer-aware projection adapter ([#120](https://github.com/honua-io/honua-sdk-python/issues/120)) ([617ec80](https://github.com/honua-io/honua-sdk-python/commit/617ec80e83f4e35e2f1a3f091506e263a239c4a5))
* **honua-gp:** add arcpy Spatial Analyst (honua_gp.sa) raster/surface tools ([#175](https://github.com/honua-io/honua-sdk-python/issues/175)) ([e72a872](https://github.com/honua-io/honua-sdk-python/commit/e72a8729cb764db465fb0d1e40834fabbc634590))
* **honua-gp:** implement management.Describe / ListFields via FeatureServer schema ([#169](https://github.com/honua-io/honua-sdk-python/issues/169)) ([cee95be](https://github.com/honua-io/honua-sdk-python/commit/cee95bef68a8927dfe924e040e8661389816dd22))


### Bug Fixes

* **eval:** seed the SpatialJoin join layer before honua-server starts ([#200](https://github.com/honua-io/honua-sdk-python/issues/200)) ([953f2b3](https://github.com/honua-io/honua-sdk-python/commit/953f2b3ba2cbb2d947b13c8ac5848cebe1860a76))
* fail closed when the audit redactor cannot be imported ([#361](https://github.com/honua-io/honua-sdk-python/issues/361)) ([f2a9641](https://github.com/honua-io/honua-sdk-python/commit/f2a9641740b8fa0430bf0006f64b595961010eb5))
* **gp-eval:** parse inline OGC value outputs, refresh buffer oracles ([#234](https://github.com/honua-io/honua-sdk-python/issues/234)) ([40ecf73](https://github.com/honua-io/honua-sdk-python/commit/40ecf7318573214fb6c702b12ebd56b3ad47ba60))
* **gp:** bless live response oracles for 9 unblessed scripts + gate future regrowth ([#229](https://github.com/honua-io/honua-sdk-python/issues/229)) ([5ad6c66](https://github.com/honua-io/honua-sdk-python/commit/5ad6c66809f66ae5627786dc3c608fbc97ec0897))
* **gp:** pin eval goldens to the calendar DateOnly contract ([#340](https://github.com/honua-io/honua-sdk-python/issues/340)) ([a5fe626](https://github.com/honua-io/honua-sdk-python/commit/a5fe626a45851be94fd9b9e1c5459fc72675b02a))
* **gp:** repair initial public release notes ([#380](https://github.com/honua-io/honua-sdk-python/issues/380)) ([efc7a71](https://github.com/honua-io/honua-sdk-python/commit/efc7a71b44209746172bc347fa1ef40d7d5cbfcf))
* **honua-gp:** bind GP outputs to real job results, reject unapplied semantics ([#227](https://github.com/honua-io/honua-sdk-python/issues/227)) ([a8dded9](https://github.com/honua-io/honua-sdk-python/commit/a8dded9e5b7bfffaa1c82b4d5a598fb081b68ee0)), closes [#226](https://github.com/honua-io/honua-sdk-python/issues/226)
* **honua-gp:** bootstrap env, resolve FeatureServer URLs, prove installed GetCount ([#206](https://github.com/honua-io/honua-sdk-python/issues/206)) ([296a4d0](https://github.com/honua-io/honua-sdk-python/commit/296a4d030a6598e4f5e8e140d07c991f28d7c78a))
* **honua-gp:** dissolve a bound GP output through geometry.dissolve ([#240](https://github.com/honua-io/honua-sdk-python/issues/240)) ([9251027](https://github.com/honua-io/honua-sdk-python/commit/9251027ebb803a71e2aa348242e5ee041a4a91ff)), closes [#226](https://github.com/honua-io/honua-sdk-python/issues/226)
* **honua-gp:** get ephemeral-server-smoke supported-surface to 100% ([#157](https://github.com/honua-io/honua-sdk-python/issues/157)) ([#163](https://github.com/honua-io/honua-sdk-python/issues/163)) ([8ec86a0](https://github.com/honua-io/honua-sdk-python/commit/8ec86a03c6ed1ffe57c0c94b63e4b1a94a0ca8d3))
* **honua-gp:** reclassify data-management CalculateField/Copy as unsupported stubs ([#159](https://github.com/honua-io/honua-sdk-python/issues/159)) ([acdce9d](https://github.com/honua-io/honua-sdk-python/commit/acdce9d228e629655068d5ee2b01e041eb8c0a1d))
* **honua-gp:** type results gone after success as missing_output; pin 548b7a5 ([#241](https://github.com/honua-io/honua-sdk-python/issues/241)) ([df70d6c](https://github.com/honua-io/honua-sdk-python/commit/df70d6c1aceb000cf5895d40f03c2ce98cb5c5a7)), closes [#226](https://github.com/honua-io/honua-sdk-python/issues/226)
* **sdk:** refuse credentials over plain HTTP to non-loopback hosts and delegate CLI to @honua/sdk-js ([#328](https://github.com/honua-io/honua-sdk-python/issues/328)) ([ea8a119](https://github.com/honua-io/honua-sdk-python/commit/ea8a1195a4bf4c4a266fcf1a2fd4077810996c85))


### Documentation

* **honua-gp:** correct README coverage to match the compatibility matrix ([#152](https://github.com/honua-io/honua-sdk-python/issues/152)) ([8c5dfe2](https://github.com/honua-io/honua-sdk-python/commit/8c5dfe280b4b07d9f79b546e29af01fe9279c7c7))
* neutral wording in honua-gp docstrings and docs ([#356](https://github.com/honua-io/honua-sdk-python/issues/356)) ([08d4113](https://github.com/honua-io/honua-sdk-python/commit/08d4113a801ce22b60463ae021dc843a4dc21caa))
* neutralize Python client and geometry terminology ([#367](https://github.com/honua-io/honua-sdk-python/issues/367)) ([5f8b245](https://github.com/honua-io/honua-sdk-python/commit/5f8b245179550d1799a09a0efa1154604291e86a))
* **okf:** bring honua-sdk-python into the OKF bundle ([#231](https://github.com/honua-io/honua-sdk-python/issues/231)) ([42ae6e1](https://github.com/honua-io/honua-sdk-python/commit/42ae6e12d4f426dee015c21991404a2681492cc5))
* **okf:** give the pages a resource, so the bundle is a graph ([#233](https://github.com/honua-io/honua-sdk-python/issues/233)) ([04b4631](https://github.com/honua-io/honua-sdk-python/commit/04b46319c28fcd879e42c9bc8d5015c775f12192))

## Pre-release development history

### Public distribution

`honua-gp` now uses Apache-2.0, matching the SDK and Admin packages. Releases
use immutable `python-gp-v*` tags and trusted PyPI publishing, with reproducible
wheel/sdist builds, registry hash verification, provenance and wheel SBOM
attestations, and a fresh anonymous install check.

### Unpublished re-export distribution removed

The unpublished legacy import alias has been removed. Use the canonical
`honua_gp` package. See `docs/migration/gp-import.md`.

### Results gone after a successful job are a typed failure (#226)

When a job succeeded but its `/jobs/{id}/results` fetch answered 404 or 410,
the tool raised `ExecuteError` with the transport class name
(`HonuaHttpError`) as its `error_kind`. It now raises
`error_kind="missing_output"` with the HTTP error as its cause. As before, a
prior output under the same name stays bound and a new name stays unbound.

- On honua-server 548b7a5 this is what a caller sees once a successful job's
  record has left the job store (retention expiry or store loss). The server
  keeps that record for a fixed 7 days and rebuilds expired result packages
  from it.
- The live proof deletes a real successful job's record from the server's
  Redis before its results are read (`HONUA_GP_LIVE_REDIS`).

### Dissolve takes a bound GP output (#226)

`management.Dissolve` refused the bound output of `analysis.Buffer` (or any
other layer-aware tool) because `generalization.dissolve` only reads a server
layer. It now dissolves that result through honua-server's `geometry.dissolve`.

- Each output feature's geometry is sent as base64 WKB (`wkbs`) with the
  result's spatial reference (`srid`): the collection's `srid` / `inputSrid`
  member, otherwise the input layer's FeatureServer spatial reference.
  `dissolve_field` values become `groupKeys` and are restored on each dissolved
  feature.
- A where clause, a selection on the output, an empty result, a null or empty
  geometry, a 4D geometry, a missing `dissolve_field` attribute or an unknown
  spatial reference raise `HonuaGpConfigurationError` before submission. A
  group the server was not asked for raises `unreadable_output`.
- Synchronous execution results (the execute response is the results document)
  are bound like job results.
- The audit record carries the dispatched process id and a placeholder instead
  of the WKB, so the eval request fingerprint is the same in stub and live mode.
- Live proof on the pinned candidate: Buffer 25 m (NONE) -> GetCount /
  SearchCursor -> Dissolve, graded by an independent cluster count.
  `SpatialJoin` and `Project` still refuse a bound output.

### GP tool outputs bound to real job results (#226)

`analysis.Buffer`, `analysis.SpatialJoin`, `management.Dissolve` and
`management.Project` registered the output name as an alias before the job ran
and resolved it like a workspace name. A later `GetCount` or `SearchCursor`
against the output therefore read the workspace's layer 0: against a seeded
honua-server, `GetCount` on a 25 m dissolved Buffer output returned the input's
10 points instead of 1 polygon.

- honua-server returns these outputs by value (`outputFeatureLayer.value`, a
  GeoJSON FeatureCollection). After the job succeeds the output name is bound
  to that result, and `GetCount`, `da.SearchCursor` and `MakeFeatureLayer` read
  it. Where clauses, edits, `Describe`, `ListFields` and chaining it into
  another layer-aware tool raise, because nothing is persisted server-side.
- A successful job with no FeatureLayer output raises `ExecuteError`
  (`missing_output`); a by-reference href, a non-FeatureCollection value or a
  truncated collection raises `unreadable_output`. An empty collection is a
  zero-feature result.
- A failed, cancelled or expired job keeps any prior alias; a name without one
  stays unresolvable instead of falling back to layer 0.
- Nondefault `line_side` / `line_end_type` / `method`, `join_operation` /
  `join_type` / `field_mapping` / `distance_field_name`, `statistics_fields` /
  `multi_part` / `unsplit_lines`, and `transform_method` / `in_coor_system` /
  `preserve_shape` / `max_deviation` / `vertical` raise before submission.
- A selection on an input layer is sent as the process `where`; a selection on
  an input the process cannot filter and unapplied `gp.env` settings
  (`outputCoordinateSystem`, `extent`, `XYTolerance`, `XYResolution`,
  `geographicTransformations`) raise before submission.
- `analysis.Buffer` and `management.Project` are reclassified from supported to
  partial for these deviations.
- New tests: fake-transport coverage for every binding and failure case, a
  live-server test (`test_output_binding_live.py`) with oracles computed from
  the raw FeatureServer input, and the live eval script `buffer_output_chain`.

### Environment configuration and FeatureServer layer URLs (#205)

A `GetCount` compatibility probe failed twice before reaching the
server: `import honua_gp` with `HONUA_BASE_URL` set still raised
`HonuaGpConfigurationError`, and a FeatureServer layer URL resolved as a
`workspace-relative` name, so the query went to a nonexistent endpoint.

- The first lazy client build now applies `HONUA_BASE_URL` / `HONUA_API_KEY` /
  `HONUA_BEARER_TOKEN` when no `base_url` is configured, so a script can call a
  tool right after import. Only unset settings are filled: explicit
  credentials and injected clients are kept.
- `rest/services/<service>/FeatureServer/<layer>` paths and full URLs
  (including a deployment path prefix such as `/gis`, a query string, and
  percent-escaped service names) resolve to `honua://services/<service>/<layer>`.
- A full URL naming a different server than the configured one raises
  `HonuaGpResolveError` before any request, instead of answering from the
  configured server. Foldered services (`rest/services/<folder>/<service>`)
  raise too, because the SDK would send the folder as one escaped path segment.
- `resolve_layer_id` raised `NameError` for an invalid layer id; it now raises
  `HonuaGpResolveError`.
- New tests: an installed-package consumer (non-editable installs, a separate
  interpreter, env-only configuration, a real HTTP layer server), the GetCount
  wire path over `httpx.MockTransport`, and the live eval script
  `get_count_feature_server_url` graded against the client-compat seed's ten
  layer-0 rows.

### `management.Describe` / `management.ListFields` promoted from stub to partial

The highest-frequency real-world blocker across migrated scripts was schema
introspection: almost every gp script calls `gp.Describe(...)` or
`gp.ListFields(...)`, and both were previously stubs. Both now fetch a
dataset's typed `LayerSchema` via
`honua_sdk.HonuaClient.feature_server(service_id).schema(layer_id)` (the
FeatureServer layer-metadata endpoint) and project it onto gp-shaped
return values:

- `Describe(dataset)` returns a `DescribeResult` with `.shapeType`, `.fields`,
  `.spatialReference` (a new minimal `SpatialReferenceInfo` wrapper exposing
  `.factoryCode` / `.wkid` and, when advertised, `.name`), `.OIDFieldName`,
  `.dataType`, and `.catalogPath`.
- `ListFields(dataset, wild_card=None, field_type=None)` returns a
  `list[FieldDescribe]`, filtered client-side by name glob and/or gp
  field-type vocabulary (`String` / `Integer` / `Double` / `Geometry` / `OID`
  / ...). `FieldDescribe.type` is normalized from honua-server's raw
  server field-type tokens via a new mapping table.

Both are `status="partial"`: precision/scale, raster Describe properties, the
`data_type` filter argument, and a verified `catalogPath` are not modelled --
see the `management.Describe` / `management.ListFields` manifest notes in
`_compat.py` for the complete list of documented deviations.

- **Renamed** the distribution and import namespace from `honua-gp` /
  `honua_gp`; first-party symbols and environment variables now use the
  canonical package prefix. The console entry point is `honua-gp`. The old
  alias was never published and has been removed.

## Earlier development

### Spatial Analyst (`honua_gp.sa`) -- 16 raster/surface tools wrapped

Adds an `gp.sa`-style surface (`honua_gp.sa`) covering 16 of honua-server's
20 raster/surface GDAL-worker processes: `Slope`, `Aspect`, `Hillshade`,
`Contour`, `Viewshed`, `Roughness`, `TPI`, `TRI`, `Clip` (raster), `Mosaic`,
`Reclassify`, `ProjectRaster`, `Resample`, `RasterCalculator`, `Idw`, and
`ZonalStatisticsAsTable`. GeoServices REST tool names mirror honua-server's GPServer
`GeoServicesTaskAliases` where a mapping exists.

Each tool projects its gp signature onto the target raster/surface process
and runs it as an asynchronous OGC API Processes job, auto-wrapped as a single
`geoprocess` step inside the canonical `honua-geoprocessing` plan (raster
process ids 404 on direct execution). Dispatch reuses the existing
`session.processes_client()` + submit/poll machinery via the new
`honua_gp._raster_tools` module, building the flat process-input bag from
`honua_sdk`'s public `RasterReference` / `LayerReference` model and consuming
outputs through `honua_sdk`'s kind-routed `consume_result`. Raster inputs are
honua-native (`honua_gp.RasterReference` -- layer id / raster id / GeoTIFF bytes
-- or raw bytes). Raster-output tools return a lazy `honua_gp.RasterResult`
handle (`.to_xarray()` / `.raster_bytes` / `.to_geodataframe()` / `.consume()`,
so the optional `raster` / `geopandas` extras load only on demand);
`ZonalStatisticsAsTable` returns the Table-kind JSON (per-zone aggregate dicts).

Three tools are honest `stub` manifest entries that raise
`HonuaGpUnsupportedError`. `sa.Histogram` (`raster.histogram`) and
`sa.SpectralIndex` (`raster.spectral-index`) have no clean single gp Spatial
Analyst tool-name analog and no GPServer GeoServices REST alias, so a name is not guessed.
`sa.Kriging` (`raster.interpolate-kriging`) never produces output server-side:
the job executor fails before any raster work because stock GDAL bundles no
kriging backend, so it fails for every possible input. It is refused
client-side (rather than counted as a working migration target) with a hint
pointing at the working `sa.Idw`.

Live-verified against `ghcr.io/honua-io/honua-server:nightly-aot`: `Slope`,
`ZonalStatisticsAsTable`, and `Idw` submissions are accepted and pass the
server's catalog validation (malformed plans -- unknown process, missing
required parameter, invalid enum -- are rejected with HTTP 400), reaching
`accepted`/`Queued`. The AOT image bundles no GDAL worker, so raster jobs do not
execute to completion; submission-accepted is the honestly verified ceiling.

### Layer-aware projection adapter -- 6 GP tools promoted from stub to working

Audit pass 8 downgraded every process-backed analysis/management entry to a
stub because the shim emitted an gp-style ``input_features`` / ``result``
payload that honua-server's ``BuiltInProcessCatalog`` rejects. This change
lands the projection adapter that resolves the mismatch for the **layer-aware**
process families and re-promotes the six high-frequency GP tools that map
cleanly onto them.

- **New ``honua_gp._process_tools`` projection adapter + ``_process_jobs``
  submit-and-poll loop.** honua-server runs every built-in geoprocessing
  operation as an asynchronous OGC API Processes job (``POST .../execution``
  returns a ``201`` ``OgcStatusInfo`` with a ``jobID`` + ``accepted`` status).
  ``_process_jobs.submit_and_wait`` POSTs ``{"inputs": {...}}``, polls
  ``/jobs/{id}`` until a terminal state (``successful`` / ``failed`` /
  ``dismissed``), fetches ``/jobs/{id}/results`` on success, and raises
  ``ExecuteError`` on failure / dismissal / timeout. ``_process_tools`` owns the
  per-tool gp-signature -> typed-process-input projection and returns an
  gp-style ``Result`` (``result[0]`` / ``str(result)`` is the output, and a
  later GP call resolves the registered output alias).
- **Six tools promoted.** Each input feature class / layer alias is projected to
  a numeric ``layerId`` via the new ``honua_gp._resolve.resolve_layer_id``
  (reusing the existing alias map / ``honua://`` URI / ``HONUA_GP_PATH_MAP``
  resolution):
  - ``analysis.Buffer`` -> ``analytics.buffer-aggregate`` (``in_features`` ->
    ``layerId``; linear distance split into ``distance`` + ``unit``;
    ``dissolve_option`` NONE/ALL -> ``dissolve`` false/true). **supported.**
  - ``analysis.SpatialJoin`` -> ``analytics.spatial-join`` (``target_features``
    -> ``layerId``, ``join_features`` -> ``joinLayerId``, ``match_option`` ->
    ``predicate``: INTERSECT/CONTAINS/WITHIN/WITHIN_A_DISTANCE+``search_radius``
    -> intersects/contains/within/dwithin). **partial** (join_operation /
    join_type / field_mapping not modelled).
  - ``management.Dissolve`` -> ``generalization.dissolve`` (``in_features`` ->
    ``layerId``, ``dissolve_field`` -> ``groupByFields``). **partial**
    (statistics_fields not modelled).
  - ``management.CalculateField`` -> ``data-management.calculate-field``
    (``in_table`` -> ``layerId``, ``field`` -> ``fieldName``, ``expression`` ->
    ``expression``). **partial** (expression must pass the FeatureServer.Edits
    allow-list; gp PYTHON3 ``!field!`` syntax is rejected server-side).
  - ``management.Copy`` / ``CopyFeatures`` -> ``data-management.copy-features``
    (``in_features`` -> ``sourceLayerId``, ``out_feature_class`` ->
    ``targetLayerName``). **supported.**
  - ``management.Project`` -> ``conversion.feature-project`` (``in_dataset`` ->
    ``layerId``, ``out_coor_system`` EPSG/WKID -> ``targetSrid``). **supported.**
- **Honest stubs retained where no catalog op maps.** ``analysis.Clip`` /
  ``Intersect`` / ``Union`` / ``Erase`` stay stubs: honua-server only exposes
  the single-WKB ``geometry.*`` family (``geometry.clip`` / ``geometry.intersect``
  / ``geometry.union`` / ``geometry.difference``), which operates on one
  base64-WKB geometry at a time, not on feature classes. ``management.Delete``
  stays a stub because gp.Delete removes a whole dataset while
  ``data-management.delete-features`` only deletes filtered features inside a
  layer. The schema-shaped admin entries (AddField/DeleteField/Rename/
  ListFields/Describe) and the no-op-mapping entries (Append/Merge/Create*/Sort/
  SelectLayerByLocation/Near/...) remain stubs with tracking tickets.
- **Contract test now enforces (not just vacuously asserts) the catalog
  subset.** ``test_compat_manifest.py::test_process_backed_entries_match_honua_server_catalog``
  walks the six re-promoted ``backend="process"`` entries and asserts each
  ``param_map`` value is a subset of the matching honua-server process inputs;
  the snapshot gained ``analytics.buffer-aggregate`` / ``generalization.dissolve``.
- **Coverage shifted from 4 supported + 3 partial + 38 stubs to
  7 supported + 6 partial + 32 stubs.** Both compatibility-matrix copies were
  regenerated (byte-equal). The eval suite stays at 50 scripts: the promoted
  tools moved from the ``expected_failure_*`` block into supported scripts that
  submit a stub-backed async job and assert the Result; local stub pass rate
  **50/50 (100%)**, supported-surface **24/24 (100%)**. New tests:
  ``tests/test_process_tools.py`` (per-tool projection + job lifecycle) and
  ``tests/test_process_jobs.py`` (submit/poll/timeout/failure).

### Initial development (2026-05-22)

Initial development of the `honua_gp` compatibility layer covering 45
top-of-corpus gp functions (15 analysis, 20 management, 10 data-access).
Dispatches through `honua_sdk`, `honua_admin`, and
`honua_sdk.protocols.OgcProcessesClient` -- no direct REST/gRPC plumbing.

- Dispatch core, audit JSONL logger, path resolver, env/session shim.
- Compatibility matrix generated from in-code manifest.
- `honua-gp assess` CLI producing a source-analysis report.
- 50-script eval suite + `eval/run_eval.py` harness writing JUnit + JSON.
- End-to-end Buffer / Clip / ApplyEdits example.
- CI lane `honua-gp-eval.yml` reusing the staging-integration container
  pattern.
- Legacy suffix aliases (`Buffer_analysis`, `Clip_analysis`,
  `GetCount_management`, ...) so unmodified gp scripts continue to
  import.

### Known limitations

- `AddField`, `DeleteField`, `Rename`, `ListFields`, and `Describe` are
  shipped as stubs that raise `HonuaGpUnsupportedError`.
  `HonuaAdminClient` does not yet expose per-layer schema mutation or
  reading; the stubs surface the gap with a replacement hint and a
  `honua-server#layer-schema-mutate` / `honua-server#layer-schema-read`
  tracking ticket so the migration scanner picks them up.
- `GetCount`, `SelectLayerByAttribute`, and `SearchCursor` are `partial`:
  they run on Honua with documented deviations, and `honua-gp assess`
  reports them separately from APIs that run unchanged.
- `SourceDescriptor` mappings emitted by `_resolve.descriptor_mapping`
  default to `geoservices-feature-service` and treat unrecognized paths as
  `service_id=<name>, layer_id=0`. Customers with non-default layer IDs
  should configure `HONUA_GP_PATH_MAP`.

### Fixes (review pass 2)

- Cursors (`da.SearchCursor`, `da.UpdateCursor`) now AND-combine the
  alias-resident `where` from `MakeFeatureLayer` / `SelectLayerByAttribute`
  with any cursor-supplied `where_clause`. Previously the alias filter was
  dropped, so a selected layer could iterate, update, or delete rows
  outside the selection.
- `SelectLayerByAttribute` honours `invert_where_clause=True` and rejects
  `selection_type="SWITCH_SELECTION"` (gp's OID-set toggle that cannot
  be modelled as a SQL where clause) with `HonuaGpUnsupportedError`.
  Unknown selection types now raise `HonuaGpConfigurationError`.
- `_layer_count` no longer swallows backend exceptions and silently
  returns `Selection(count=0)`. Source-facade failures from
  `SelectLayerByAttribute` and `GetCount` are wrapped in `ExecuteError`
  (with the original cause attached) and surface in the audit JSONL with
  the real `error_kind`.
- The process dispatcher honours `gp.env.overwriteOutput`. With it
  unset (the default), a second process call that targets the same output
  name raises `HonuaGpConfigurationError` instead of silently
  re-running over the prior output. Audit projection moved inside
  `record_call` so the overwrite error is recorded.
- `HONUA_GP_PATH_MAP` entries apply inside list-valued source
  parameters (e.g. `analysis.Intersect`, `analysis.Union`,
  `analysis.SpatialJoin` `target_features` / `join_features`).
  Source-valued parameters are now declared via
  `FunctionEntry.source_params` in the manifest.

### Fixes (review pass 3)

- Cursor backend failures (`Source.iter_features`, `Source.apply_edits`)
  now surface as `ExecuteError` with `function`, `error_kind`,
  `compat_anchor`, and `cause` attached. Previously a `RuntimeError`
  raised from `iter_features` leaked past the cursor and the
  `except gp.ExecuteError:` idiom missed it.
- Cursor close-time failures (a flush raised during `__exit__` after the
  user block exited cleanly) now route the close-time exception into the
  audit context, so the JSONL record reflects `status="error"` /
  `error_kind="<RealException>"` instead of recording `status="ok"`
  while the caller saw an exception.
- `HONUA_GP_PATH_MAP` no longer rewrites non-source string arguments.
  The dispatcher only resolves parameters declared in
  `FunctionEntry.source_params` / `output_params`. Other strings
  (`dissolve_option`, `expression`, CRS strings, distances, etc.) pass
  through unchanged so a path-map entry that happens to collide with an
  gp literal like `"ALL"` cannot silently corrupt the process payload.
- `SelectLayerByAttribute` now commits `alias.where` / `alias.selection`
  only after the backend count succeeds. A failed selection leaves the
  alias in its prior state, so subsequent cursors do not iterate against
  a selection that never reached the server.
- `selection_type="SWITCH_SELECTION"` raises a targeted
  `HonuaGpUnsupportedError` whose `function` reads
  `management.SelectLayerByAttribute(selection_type=SWITCH_SELECTION)`
  and whose `replacement_hint` points at `invert_where_clause=True`. The
  prior code claimed the whole `SelectLayerByAttribute` function was
  unimplemented, contradicting the compatibility matrix.
- `da.SearchCursor` / `da.UpdateCursor` now preserve a zero-valued
  `OBJECTID` (or `FID`) when resolving `OID@`. The previous
  `attrs.get('OBJECTID') or ...` falsy chain collapsed `0` to `None`,
  which caused `updateRow` / `deleteRow` to raise
  `HonuaGpConfigurationError` against legitimate rows with OID 0.

### Fixes (review pass 4)

- `honua-gp assess` now canonicalizes
  `gp.management.CopyFeatures` to the canonical `management.Copy`
  manifest entry. The shim already exposed
  `management.CopyFeatures = Copy`, but `assess` keyed straight off the
  scanner's qualified name, so SDK / admin inventories of
  `CopyFeatures` calls dropped into the out-of-scope bucket. Existing
  `Copy` scans aggregate with `CopyFeatures` scans into a single row.
- Unsupported shim calls now write an audit JSONL line. `raise_unsupported`
  wraps the rejection in `record_call(...)`, and every stub (analysis,
  management, da) plus the targeted `SelectLayerByAttribute(selection_type=SWITCH_SELECTION)`
  refusal forwards their `args` / `kwargs` so the audit row carries the
  redacted payload, `status="error"`, and `error_kind="unsupported"`.
  Operators can now correlate every shim call -- including refused
  ones -- through the JSONL stream the docs already promised.
- `SearchCursor.__next__` / `UpdateCursor.__next__` call
  `_ensure_open()` before producing a row, so direct
  `next(cursor)` invocations raise
  `HonuaGpConfigurationError` before context-enter and after
  context-exit instead of (a) silently yielding rows from a cached
  iterator after `__exit__`, or (b) wrapping the bare `AttributeError`
  on `_source` in an `ExecuteError` that mislabels the failure as a
  backend error.
- `eval/run_eval.py` `_classify` now honours the golden
  `audit_lines` count inside the `expected_failure` branch. Previously
  the branch returned `pass` as long as the script exited cleanly and
  printed the marker, so a regression that lost the refusal-time audit
  line would slip through. The check now matches the regular branch,
  and the new audit-wrapped stubs make every expected-failure golden's
  `audit_lines: 1` actually enforceable.

### Fixes (review pass 5)

- `honua-gp matrix --check` now runs the drift comparison *before*
  any `--output` write, so a caller pointing both flags at the same
  path (the `honua-gp-eval.yml` CI gate previously did this) cannot
  rewrite the committed file with fresh-rendered text and then compare
  it to itself, masking real drift. The CI workflow now passes only
  `--check` (no `--output`); a regression test
  (`tests/test_cli.py::test_matrix_check_runs_before_output_so_same_path_cannot_mask_drift`)
  pins the new behavior so a future caller that accidentally adds
  `--output` back will still get a non-zero exit on drift.
- `management.SelectLayerByAttribute` now wraps its pre-dispatch
  validation paths (missing layer alias, unknown `selection_type`) in
  `record_call`, so the documented "every shim call writes one JSONL
  line" contract holds for those refusals. The `SWITCH_SELECTION`
  rejection is still detected before the surrounding `record_call` so
  `raise_unsupported`'s variant-scoped audit line stays the single
  audit record for that mode (no double-audit).
- Updated the matrix CLI examples in `docs/honua-gp/README.md` to
  use explicit file paths (`--check docs/honua-gp/compatibility-matrix.md`,
  `--output docs/honua-gp/compatibility-matrix.md`) instead of the
  argument-free `--check` / directory-form `--output` that the parser
  never accepted.

### Fixes (review pass 6)

- `dispatch_process` now rolls back any output aliases it registered
  during input projection when `processes.execute(...)` raises.
  Previously a transport failure left the output alias (e.g.
  `roads_buffer`) in `HonuaSession._layers`, so a retry of the same
  call tripped the duplicate-output guard with
  `HonuaGpConfigurationError` and never reached the process client.
  The dispatcher captures each output's prior alias (None if it did
  not exist) during `_project_to_process_inputs` and restores that
  state under the session lock on exception. Tests
  (`test_failed_process_rolls_back_output_alias`,
  `test_failed_process_restores_prior_output_alias_under_overwrite`)
  pin both the absent-prior and overwrite-true-prior cases.
- `management.GetCount` now performs alias lookup, path resolution,
  and the backend call entirely inside the surrounding `record_call`,
  so pre-dispatch failures (`GetCount(None)` ->
  `HonuaGpResolveError`; unconfigured session ->
  `HonuaGpConfigurationError`) write the documented JSONL audit
  line with the real `error_kind` instead of bypassing the audit. A
  regression test (`test_get_count_resolve_failure_is_audited`) pins
  the contract.
- `.github/workflows/honua-gp-eval.yml` `paths:` filters now
  include `docs/honua-gp/**`, so a PR that only touches the
  top-level docs copy of the compatibility matrix still triggers the
  matrix drift gate and the byte-equal cross-copy test. Previously
  such a PR bypassed the workflow entirely.
- `packages/honua-gp/README.md` layout block drops the stale
  `_client.py` entry (session client construction lives in
  `_session.py`) and the stale `docs/scanner-handoff.md` entry (the
  scanner-handoff page lives in the workspace `docs/honua-gp/`
  tree, not the package docs directory). Added a short paragraph
  pointing readers to the correct locations.

### Fixes (review pass 8)

- **Honest manifest -- process-backed entries downgraded to stubs.**
  Audit pass 8 compared the shim's emitted payloads against
  honua-server's ``BuiltInProcessCatalog`` and found a contract
  mismatch: the manifest mapped ``in_features``/``out_feature_class``
  to ``input_features``/``result``, but honua-server's
  ``geometry.buffer``/``geometry.clip``/``geometry.intersect``/
  ``geometry.union``/``geometry.difference``/``geometry.dissolve``
  expect raw base64-WKB (``wkb`` / ``targetWkb`` / ``wkbs``) plus
  ``srid``, and ``analytics.spatial-join``/
  ``data-management.copy-features``/``data-management.delete-features``/
  ``data-management.calculate-field``/``conversion.feature-project``
  expect ``layerId``-shaped references. Eleven entries
  (``analysis.Buffer``, ``analysis.Clip``, ``analysis.Intersect``,
  ``analysis.Union``, ``analysis.Erase``, ``analysis.SpatialJoin``,
  ``management.CalculateField``, ``management.Dissolve``,
  ``management.Copy``, ``management.Delete``, ``management.Project``)
  are now ``backend="not_implemented", status="stub"`` and raise
  ``HonuaGpUnsupportedError`` with a per-function
  ``honua-server#...`` tracking ticket pointing at the projection
  adapter that needs to land before they can be re-promoted. The
  prior gp-style payloads would have been rejected by live OGC
  Processes validation despite passing the in-tree stub eval; the
  downgrade makes the migration tool surface the real coverage and
  unblocks future adapter work.
- **Contract test pinned the invariant.** New
  ``tests/test_compat_manifest.py::test_process_backed_entries_match_honua_server_catalog``
  walks every ``backend="process"`` entry and asserts that the
  ``param_map`` values are a subset of the matching honua-server
  process inputs. The snapshot is a hand-maintained dictionary in
  the test file (kept in lock-step with
  ``Honua.Server.Features.Geoprocessing.BuiltInProcessCatalog``). The
  invariant currently holds vacuously (no entries are
  ``backend="process"``); the moment a future change promotes one
  back to ``process``, the test enforces that the payload matches
  the server contract.
- **Coverage shifted to source/session surface.** The MVP surface is now
  4 supported entries plus 3 partial entries. 38 entries are
  stubs that the migration tool surfaces with a replacement hint and
  tracking ticket. ``docs/honua-gp/compatibility-matrix.md`` and
  ``packages/honua-gp/docs/compatibility-matrix.md`` were
  regenerated to reflect the downgrade; ``eval/_generate_scripts.py``
  moved every previously process-backed script into the
  ``expected_failure_*`` block so the 50-script eval suite remains
  at 50 and the harness validates every refusal via the audit JSONL
  contract. Local eval pass rate: **50/50 (100%)** against the stub
  transport, with all 39 expected-failure scripts producing the
  documented refusal audit line.
- **Unknown ``gp.env.*`` attributes no longer crash client
  construction.** Writes such as ``gp.env.extent``,
  ``gp.env.MTolerance``, or ``gp.env.geographicTransformations``
  previously landed in ``HonuaSession.extra_client_options``, which
  ``_build_client`` forwarded into ``honua_sdk.HonuaClient(**kwargs)``.
  ``HonuaClient`` has a closed keyword signature, so the next backend
  call raised ``TypeError: HonuaClient.__init__() got an unexpected
  keyword argument 'extent'`` before the first request. The env
  proxy now stashes unknown attrs in a separate
  ``HonuaSession.extra_env_options`` bag that is **not** forwarded to
  the SDK constructor; ``configure(..., **client_kwargs)`` remains
  the only path that populates ``extra_client_options``. Regression
  tests live in ``tests/test_env.py`` (``test_env_unknown_attribute_falls_into_extra_env_options``,
  ``test_env_unknown_attribute_does_not_break_client_construction``).

### Fixes (review pass 7)

- `HonuaSession.configure(...)` now invalidates the cached
  `_client` / `_admin` / `_processes` references whenever
  connection-relevant fields (`base_url`, `api_key`, `bearer_token`,
  or extra `**client_kwargs`) change. Previously a script that called
  `configure(base_url="a", api_key="k1")`, dispatched once, then
  called `configure(base_url="b", api_key="k2")` would keep using the
  client built against the first URL/auth, silently sending traffic
  to the wrong deployment until `reset()` was invoked. Explicit
  `client=` / `admin_client=` / `processes_client=` arguments are
  still applied *after* the invalidation, so they continue to win in
  the same call. Idempotent reconfigures (re-passing the same values)
  do not invalidate the cache. Regression tests live in the new
  `tests/test_session.py`.
- `eval/run_eval.py::_run_script` now unconditionally rebuilds the
  subprocess `PYTHONPATH` from `_build_pythonpath(...)` instead of
  using `env.setdefault`. The prior `setdefault` left a host-provided
  `PYTHONPATH` untouched, so eval scripts on CI / shell hosts where
  `PYTHONPATH` was already set could fail to import `honua_gp` /
  `honua_sdk` / `honua_admin` unless those packages happened to be
  pre-installed. `_build_pythonpath` already preserves existing
  entries and de-duplicates against the appended extras, so behavior
  on hosts without `PYTHONPATH` is unchanged. Two regression tests
  (`test_run_script_always_rebuilds_pythonpath_when_host_sets_it`,
  `test_run_script_builds_pythonpath_when_host_has_none`) cover both
  cases in `tests/test_eval_harness.py`.

### Fixes (review pass 9)

- **Live smoke gating no longer hides supported-surface regressions.**
  `eval/run_eval.py` gained `--require-supported-pass-rate <N>`, an
  independent gate that tracks the pass rate of non-`expected_failure`
  scripts and exits non-zero if it falls below the supplied threshold.
  `.github/workflows/honua-gp-eval.yml` passes `1.0` in the live
  smoke step, so a regression on any of the 11 supported scripts now
  fails the run even though the 39 expected-failure scripts alone
  would keep the headline `--pass-threshold 0.70` satisfied (the
  previous setup produced a ~78% pass rate even when every supported
  script failed). The new flag defaults to `0.0` so the stub-mode CI
  lane is unchanged. Tests: `tests/test_eval_harness.py::
  {test_main_fails_when_supported_pass_rate_below_required,
  test_main_passes_when_supported_pass_rate_meets_required}`.
- **Live smoke redirects legacy script names to seeded data.** The
  supported eval scripts reference `roads` / `segments_attrs` (legacy
  demo names baked into the generator). The seeded client-compat
  compose target exposes `test_service` / layer 0 instead, so the
  live smoke step now sets `HONUA_GP_PATH_MAP` to redirect both
  names to `honua://services/test_service/0` via the shim's existing
  alias map. Operators may override the redirect via the
  `HONUA_GP_PATH_MAP` repo variable when their `HONUA_BASE_URL`
  deployment exposes `transport` natively.
- **Ephemeral smoke health probe waits on the right endpoint.** The
  local-stack readiness loop now polls `/healthz/ready` (the
  endpoint the compose healthcheck uses) instead of the unregistered
  `/health`, and exits non-zero with a `::error::` annotation plus a
  tail of the honua-server logs when the loop exhausts its 60-attempt
  / 120-second budget. The prior loop fell through silently on
  exhaustion and ran the smoke against an unproven-ready server.
- **Stub replacement hints no longer recommend stubbed siblings.**
  Four stubs whose `replacement_hint` pointed at sibling shims that
  were themselves stubbed after pass 8 (`analysis.MultipleRingBuffer`
  -> `analysis.Buffer`; `analysis.SymmetricalDifference` -> "Compose
  Union minus Intersect; both processes are supported";
  `analysis.Identity` -> `analysis.Intersect`;
  `management.SelectLayerByLocation` -> `analysis.Buffer +
  analysis.Intersect`) were rewritten to either acknowledge the
  shared projection-adapter blocker explicitly or point at the
  underlying `honua_sdk.protocols.OgcProcessesClient.execute(...)`
  call directly. Both compatibility-matrix copies were regenerated;
  the package-local and workspace copies remain byte-equal. A new
  contract test
  (`tests/test_compat_manifest.py::test_stub_hints_do_not_recommend_stubbed_sibling_shims`)
  pins the invariant by asserting no stub's `replacement_hint`
  contains `honua_gp.<family>.<func>` for any `<func>` that is
  itself a stub.
- **`honua-gp assess` docs no longer claim `CopyFeatures` reports
  as supported.** `docs/honua-gp/README.md` and
  `docs/honua-gp/scanner-handoff.md` previously said that
  canonicalized `CopyFeatures` calls land in the `supported` bucket
  via `management.Copy`. Audit pass 8 downgraded `management.Copy`
  to a stub; the docs now explain that canonicalization preserves
  the aggregation invariant but the row's status follows the
  manifest, so `CopyFeatures` calls report under **Stubs** (tracking
  `honua-server#gp-copy-features-adapter`) until the projection
  adapter lands.

### Fixes (review pass 10)

- **`InsertCursor.reset()` no longer silently drops buffered inserts.**
  `BaseCursor.reset()` calls `_reset()`, and `InsertCursor._reset`
  cleared `_inserts` / `_inserted`. Because `_close` only flushes
  when the buffer is non-empty, an `insertRow(...); reset(); <context
  exit>` sequence committed nothing to the backend, raised nothing,
  and emitted an `audit JSONL line with `status="ok"`. Real
  `gp.da.InsertCursor` does not expose `reset()`. The shim now
  overrides `InsertCursor.reset` to call `_ensure_open()` (so a
  pre-context use surfaces the standard configuration error first)
  then raises `HonuaGpConfigurationError` with a message
  pointing callers at `flush()` or `__exit__`. The audit JSONL
  carries the refusal with `status="error"` and
  `error_kind="configuration"`. Regression tests:
  `tests/test_da_cursors.py::{test_insert_cursor_reset_refuses_to_drop_buffered_inserts,
  test_insert_cursor_reset_does_not_clear_buffer_before_raising,
  test_insert_cursor_reset_outside_context_raises_configuration_error}`.
- **Cursor row-length mismatches surface as `ExecuteError`.**
  `_payload_for_row` used `zip(row, fields, strict=True)`, so a
  short or long row argument to `UpdateCursor.updateRow` /
  `InsertCursor.insertRow` raised a bare `ValueError` that the
  documented `except gp.ExecuteError:` idiom did not catch.
  `_payload_for_row` now compares `len(row)` against `len(fields)`
  before the zip and raises `HonuaGpConfigurationError` (an
  `ExecuteError` subclass) with the expected / got counts in the
  message. The audit JSONL records the failure with the real
  `error_kind`. Same regression-test family in
  `tests/test_da_cursors.py::{test_update_cursor_update_row_length_mismatch_raises_configuration_error,
  test_update_cursor_update_row_short_row_raises_configuration_error,
  test_insert_cursor_insert_row_length_mismatch_raises_configuration_error,
  test_row_length_mismatch_caught_by_execute_error}`.
- **`HonuaGpUnsupportedError.compat_anchor` URLs resolve.**
  `_compat.COMPAT_REPO_DOC` was `"docs/compatibility-matrix.md"`, a
  path that does not exist in this repo (the committed copies are
  `docs/honua-gp/compatibility-matrix.md` and
  `packages/honua-gp/docs/compatibility-matrix.md`). Every
  unsupported-error message embedded the bad path, so a user who
  pasted the URL into the repo browser got a 404. The constant
  now points at `docs/honua-gp/compatibility-matrix.md` (the
  public-facing copy) and carries a comment explaining why the
  byte-equal package-local copy was not chosen. Regression test:
  `tests/test_compat_manifest.py::test_compat_repo_doc_points_at_a_committed_matrix_copy`
  asserts the path resolves from the repo root and that
  `anchor_for(...)` builds URLs against the same path.
- **Admin client honours `configure(..., **client_kwargs)`.**
  `HonuaSession._build_admin_client` started with an empty `kwargs`
  dict, so options the docs promised would forward into the admin
  client (`timeout`, `transport`, `auth_provider`,
  `follow_redirects`, `max_retries`) were silently dropped --
  `_build_client` already mirrored them into the data client. The
  admin builder now starts from `dict(self.extra_client_options)`
  and layers the session-level credentials via `setdefault`, so a
  test-only `transport=` or a tuned `timeout=` reaches both
  clients. Regression test:
  `tests/test_session.py::test_configure_forwards_extra_client_options_to_admin_client`.
