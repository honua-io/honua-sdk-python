# Changelog

## Unreleased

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
## [0.7.2](https://github.com/honua-io/honua-sdk-python/compare/python-sdk-v0.7.1...python-sdk-v0.7.2) (2026-12-28)


### Features

* **migration:** add automated upgrade codemods for major SDK API renames ([#747](https://github.com/honua-io/honua-sdk-python/issues/747)) ([0ba2419](https://github.com/honua-io/honua-sdk-python/commit/0ba24198665afb272a7f2137199256f5684e64ef))

## [0.7.1](https://github.com/honua-io/honua-sdk-python/compare/python-sdk-v0.7.0...python-sdk-v0.7.1) (2026-12-28)


### Features

* **geoparquet:** add native GeoParquet 2.0 geometry/geography decoding ([#744](https://github.com/honua-io/honua-sdk-python/issues/744)) ([904a8cc](https://github.com/honua-io/honua-sdk-python/commit/904a8cc96f72042bfe96835d236df385703c63db))
* **mcp:** add prompts/list and prompts/get support ([#743](https://github.com/honua-io/honua-sdk-python/issues/743)) ([d9520ed](https://github.com/honua-io/honua-sdk-python/commit/d9520ed77993757ce5a14abb4c129c2c1e15ae44))

## [0.7.0](https://github.com/honua-io/honua-sdk-python/compare/python-sdk-v0.6.1...python-sdk-v0.7.0) (2026-12-27)


### ⚠ BREAKING CHANGES

* **sdk:** a client refuses api_key together with bearer_token or auth_provider, and a portal client refuses its token together with either. Use an auth_provider that returns both headers if a gateway needs both. The same holds for a honua_gp session that is configured with both. A wrong type that raised TypeError now raises HonuaInvalidArgumentError, and max_retries must be a whole number.
* **sdk:** gp.chain, gp.buffer, the other layer calls and LayerReference.from_catalog_layer take StorageLayerId(12) instead of 12. LayerReference.layer_id is now storage_layer_id. The option of the vector chain example is now --storage-layer-id.
* **sdk:** a request whose JSON body holds a credential, such as a data connection with a password, raises ValueError when its address is plain HTTP and not loopback, unless allow_insecure_http=True.
* **sdk:** fetching a scene asset raises ValueError when its address is signed and is plain HTTP, unless allow_insecure_http=True, and raises HonuaError when a redirect repeats the signature at another origin.
* **sdk:** a parameter called token needs https or a loopback address, unless allow_insecure_http=True, in every request except one for a STAC or OGC API list.
* **sdk:** a parameter called token in the address that connect_source() gets, or in the address of a PMTiles archive, a coverage or a result file, needs https or a loopback address, unless allow_insecure_http=True.
* **gp:** UpdateCursor raises HonuaGpConfigurationError instead of HonuaGpUnsupportedError when a row sets an existing shape to None, and reset sends the buffered edits.
* **sdk:** the lengths, times, breaks and ranks of the routing results, and the coordinates of ReverseGeocodeResult, can be None.
* **sdk:** a request that may have a body raises HonuaError on a redirect to another origin with any status, also one that turns it into a GET.
* **sdk:** CogSession.from_stac_asset() with credentials needs the origin of the asset in CogSessionOptions.approved_origins.
* **sdk:** the GeoTIFF helpers refuse data in any other raster format.
* **sdk:** agent tools for admin operations accept only the request headers Accept, Accept-Language, If-Match and If-None-Match.
* **sdk:** synchronize() with a store sends the stored position when no replica_server_gen is given, and raises HonuaReplicaSyncError for one that is later than it. The rule that a manualReview push waits for a finished pull applies to queued edits, not to push_edits(edits=...).
* **sdk:** `push_edits(conflict_handling="manualReview")` raises `HonuaReplicaSyncError` when the last pull into the store did not finish. `resolve_conflict()` also requeues or discards edits with an `outcome_unknown`.
* **sdk:** `last_resume_cursor` no longer moves to `event.head` when a `StreamResetEvent` arrives. It moves at the end of the baseline that follows. `max_attempts` counts a connection that delivered nothing and closed within 30 seconds as a failed attempt.
* **sdk:** build_offline_package raises HonuaSceneError for a scene without bounds whose root tile has no usable region, and for tilesets with tiles that cannot be fetched. CogSessionOptions.headers makes a redirect an error, also with a client that follows redirects.
* **sdk:** edit_session() and read_session() raise when the server refuses to start the session or to save the edits. An event of a server-sent event stream that is cut off before its empty line is no longer delivered.
* **sdk:** after pull_changes() a push with conflict_handling="manualReview" no longer sends an edit to a feature that the pull changed. The edit waits in the queue, with an open conflict in the store, until resolve_conflict() is called.
* **sdk:** the realtime client and HonuaMcpClient no longer follow redirects, also when the supplied HTTP client is set to follow them. Configure the final address of the server.
* **sdk:** an edit whose spatialReference has no EPSG or ESRI code raises HonuaInvalidFeatureError, and a spatial filter in an unknown system or an OGC write with a crs that is no identifier raises ValueError.
* **sdk:** execute_dataframe raises ValueError for a GeoDataFrame whose coordinate system has no EPSG code. A status request that fails while waiting for a job raises GeoprocessingPollError, which holds the job id and is not a HonuaHttpError; the HTTP error is its cause.
* **sdk:** a negative limit raises ValueError over every protocol. It returned no rows over HTTP before. Tables of iter_arrow over gRPC have the object ID field as a column, and hold JSON values as text.
* **sdk:** open_scene prefers the 3D Tiles endpoint over the first one in the list, and fetch_tileset refuses a terrain endpoint.
* **sdk:** build_offline_package raises HonuaSceneError where it returned a package without the tiles past max_tilesets, or one larger than max_package_bytes.
* **sdk:** CogSessionOptions refuses a client together with a transport, and its timeout defaults to None: 30 seconds, or the timeout of the client.
* **sdk:** ServiceListPage.total, ServiceListPage.layer_total and PublishedLayerPage.total are None when the server gives no count. They were 0 before.
* **sdk:** apply_edits raises HonuaInvalidFeatureError, and replace_item, create_item and patch_item raise ValueError, for a geometry whose coordinate system is unknown. A Shapely geometry in update_row is in the system that the row was read in.
* **sdk:** a client whose base_url differs from the base_url of the HTTP client passed as client= raises ValueError. The base_url was ignored before.
* **sdk:** a query with both bbox and spatial_filter raises ValueError. The bbox was ignored before.
* **sdk:** LayerReference.from_query_result() and LayerSelection.out_fields are removed, because the server takes neither. output_crs works in a chain only; a single process raises ValueError for it.
* **sdk:** FlatGeobufWriteOptions.crs and CsvReadOptions.crs default to None. The system then comes from the features or the file, and stays unknown when they state none. FlatGeobuf feature ids are the integer ids of the file with both backends.
* **sdk:** a frame of FeatureServer, gRPC or local rows that state no coordinate system has no CRS. FeatureStreamLayerCapability.crs is None when the server states none.
* **sdk:** `client.grpc()` takes its timeout from the client instead of 30 seconds, and `timeout=None` means the timeout of the client. The timeout of a stream limits the wait for each message, not the length of the whole read. Pass `httpx.Timeout(None)` for no limit.
* **sdk:** client.grpc(extra_metadata=...) raises HonuaError for a target other than the configured gRPC address, also on a client without a credential. An entry that holds a credential is subject to the same rule for plaintext channels as the credential of the client.
* **sdk:** push_edits() is a success only when no edit of the queue is rejected, withheld for a conflict or of unknown outcome. The result lists those edits, each with its rejection, in rejected_edits. A push of explicit edits is a success only when the server applied them all.
* **sdk:** resolve_conflict() accepts keep_client and keep_server only, and acts on the queued edit. LocalReplicaStore.next_upload() takes its limits as queued=QueueWindow(...).
* **sdk:** a client with a credential whose gRPC service has its own port has to name it with grpc_target.
* **sdk:** `crs` of `replace_item` and `patch_item` names the coordinate system of the geometry you send. It is no longer a query parameter.
* **sdk:** a Service URL or a named layer that a protocol cannot address raises HonuaCapabilityNotSupportedError instead of ValueError or TypeError.
* **sdk:** a ToolRegistry without an executor offers no tools to a framework, and metadata.truncated is no longer set when a call got exactly the number of rows it asked for.
* **sdk:** an agent tool call with an unknown argument, or a value of the wrong type, choice or range, is refused. LangChain and MCP servers no longer convert such values.
* **sdk:** ReplicaSyncClient.unregister_replica() and its async form return None instead of a bool, and raise HonuaResponseError when the reply does not confirm the removal.
* **sdk:** read_window raises HonuaCogError with code nodata-undeclared when a window has missing pixels and the file declares no usable nodata value. Pass fill_value to choose the value of those pixels. CogWindowData has two new required fields, valid_mask and nodata.
* **sdk:** filter, fields and sortby on STAC collection items raise HonuaCapabilityNotSupportedError. Use search_items for them.

### Features

* **auth:** allow callers to mark custom credential headers ([#701](https://github.com/honua-io/honua-sdk-python/issues/701)) ([17fc59e](https://github.com/honua-io/honua-sdk-python/commit/17fc59e9a90493f6d16c966fe0a94e903e044907))
* **geopandas:** add dissolve and sjoin helpers keeping unknown CRS mark ([#701](https://github.com/honua-io/honua-sdk-python/issues/701)) ([ba4e764](https://github.com/honua-io/honua-sdk-python/commit/ba4e7649a8efa512fd4177b5c5157165a9ae3b05))
* **gp,agents:** tighten cursor validation, preserve timed-out jobs, drop raw admin bridge ([557ea06](https://github.com/honua-io/honua-sdk-python/commit/557ea06fb542f910210501b1e8c2d93b0b7fd86d))
* **gp,agents:** tighten cursor validation, preserve timed-out jobs, drop raw admin bridge ([dcb96fb](https://github.com/honua-io/honua-sdk-python/commit/dcb96fb1545d3f980e54da49782232478e9df419))
* **sdk,docs:** add GeofenceMonitor/WKT helpers, MCP guide, GP analytics contract tests ([d246799](https://github.com/honua-io/honua-sdk-python/commit/d24679946ec82670023f87fe19712f9042bcf4cd))
* **sdk,docs:** add GeofenceMonitor/WKT helpers, MCP guide, GP analytics contract tests ([bb8b375](https://github.com/honua-io/honua-sdk-python/commit/bb8b3751103b57b7efdbd8d4e270776d62f7220e))
* **sdk,gp:** add Source.count/statistics, typed WFS/WMS/WMTS capabilities ([b3973ef](https://github.com/honua-io/honua-sdk-python/commit/b3973ef87ab7ca79cd1b3584698711537663ee19))
* **sdk,gp:** typed Source count/statistics and OWS capabilities (PY-059, PY-060, PY-061) ([604509a](https://github.com/honua-io/honua-sdk-python/commit/604509a2887988183ccf81379a2d03159146b66a))
* **sdk:** add client.edr()/sensorthings()/services() and require_layer() ([7d3c435](https://github.com/honua-io/honua-sdk-python/commit/7d3c435682b72704096ea6bee5becd4a0e24ae1f))
* **sdk:** add cross-protocol filters, location-allocation, and pystac helpers ([d43d3ce](https://github.com/honua-io/honua-sdk-python/commit/d43d3ce474fd4ad7059b3b6e4f097683ba54bfaa))
* **sdk:** add discovery/analytics agent tools and compact default responses ([756a2a2](https://github.com/honua-io/honua-sdk-python/commit/756a2a24431758ec5f25e79e5dd419918c5a82bc))
* **sdk:** add GeoDataFrame diffing and Source.save_edits() ([0a5147d](https://github.com/honua-io/honua-sdk-python/commit/0a5147d19128bf3548b500fd0c9b9076d601a3a8))
* **sdk:** add GeoDataFrame diffing and Source.save_edits() ([d82be07](https://github.com/honua-io/honua-sdk-python/commit/d82be07fdd2995d4a1bc2a63737e94c66adc9110))
* **sdk:** add OGC API EDR and SensorThings v1.1 protocol clients ([deaecf8](https://github.com/honua-io/honua-sdk-python/commit/deaecf8fdd206015735f182c617c98304db1208b))
* **sdk:** add OGC API EDR and SensorThings v1.1 protocol clients (PY-134) ([b398831](https://github.com/honua-io/honua-sdk-python/commit/b398831d9d875b7e9a4c17e600d505b8a729e419))
* **sdk:** add verified reads, layer pages(), and CLI --bbox ([32d2b51](https://github.com/honua-io/honua-sdk-python/commit/32d2b51de0d3a5b363a9619b5f48c62e9c7639a2))
* **sdk:** add verified reads, layer pages(), and CLI --bbox ([070dfd2](https://github.com/honua-io/honua-sdk-python/commit/070dfd258db4f1df563d27ff1a5c872e31af3d4e))
* **sdk:** attach ReadVerification metadata to Arrow tables and list gRPC in Source.query error ([f8ec234](https://github.com/honua-io/honua-sdk-python/commit/f8ec2349f1f4941aa6b17754255dfe47ed3cfba1))
* **sdk:** attach ReadVerification metadata to Arrow tables and list gRPC in Source.query error ([5df8a95](https://github.com/honua-io/honua-sdk-python/commit/5df8a95b6d11d04e7d5b59b9ce5927c9453af78f))
* **sdk:** cross-protocol filter AST, location-allocation, and pystac helpers (PY-136, PY-137) ([0367584](https://github.com/honua-io/honua-sdk-python/commit/0367584bce5e8dadb50f5cb637788f0330973bd1))
* **sdk:** discovery/analytics agent tools and compact default responses (PY-062, PY-063) ([b072667](https://github.com/honua-io/honua-sdk-python/commit/b072667ad5d0415930a348ab4f031043e0287fd0))
* **sdk:** name a catalog layer by a StorageLayerId and label its results ([#693](https://github.com/honua-io/honua-sdk-python/issues/693)) ([1903353](https://github.com/honua-io/honua-sdk-python/commit/19033539f8a8a5271066790159a0015bd85215ce))
* **sdk:** report a geoprocessing job that outlasts the wait ([#565](https://github.com/honua-io/honua-sdk-python/issues/565)) ([a6c29c3](https://github.com/honua-io/honua-sdk-python/commit/a6c29c3e248a2e1036a28f2ce6b117188ea683d7))
* **sdk:** typed client.services() listing and require_layer() (PY-058) ([24df27c](https://github.com/honua-io/honua-sdk-python/commit/24df27c9be1c031b10478371e871d8dd4afa532e))
* **sdk:** unify connect/capabilities, gRPC limits, and cross-transport errors ([7602635](https://github.com/honua-io/honua-sdk-python/commit/76026354493635ecd716d129de641601342a8a58))
* **sdk:** unify connect/capabilities, gRPC limits, and cross-transport errors ([a3cff96](https://github.com/honua-io/honua-sdk-python/commit/a3cff96ca65c0af446ce840d0827699ae69490fe))


### Bug Fixes

* **agent-tools:** report a finished job or an applied change when its answer is over the size limit ([#652](https://github.com/honua-io/honua-sdk-python/issues/652)) ([9e221c8](https://github.com/honua-io/honua-sdk-python/commit/9e221c81ca1faa808260ff84f77839b38c0a22ef))
* **agent-tools:** report limits lowered for host executors and make job submission repeatable ([#631](https://github.com/honua-io/honua-sdk-python/issues/631)) ([798ecee](https://github.com/honua-io/honua-sdk-python/commit/798eceee556a86b5134a5e80670019c8c0d4d245))
* **connect:** merge manifest with readiness and catalog discovery ([e0414e9](https://github.com/honua-io/honua-sdk-python/commit/e0414e906a6b80067d5ac0511d274fc87b38bc6a))
* **docs,cli:** correct transport error and capability docs, clarify legacy JS CLI message ([86c8d41](https://github.com/honua-io/honua-sdk-python/commit/86c8d419dd09d734c3652dd40a291c5ffcb9a478))
* **docs,cli:** correct transport error and capability docs, clarify legacy JS CLI message ([543b66b](https://github.com/honua-io/honua-sdk-python/commit/543b66b04f1ce5cf912c3c64a47de67643f60507))
* **edr,sta:** raise typed HTTP errors and validate path segments ([077d073](https://github.com/honua-io/honua-sdk-python/commit/077d073d0fe863f3fa09e4137a2b19ecb7537d48))
* **filters:** validate WKT grammar and format plain dates as CQL2 DATE ([eeb6b4c](https://github.com/honua-io/honua-sdk-python/commit/eeb6b4ce8b8421982ee235a63cb6a1ab06ce3763))
* **geofence:** preserve 15-digit coordinate precision and reject unknown rule options ([130b015](https://github.com/honua-io/honua-sdk-python/commit/130b0159cc4bed58dde2a1abb31d3999b6d97861))
* **geoprocessing:** guard LayerSelection out_fields in __new__ to satisfy PLR0913 ([#701](https://github.com/honua-io/honua-sdk-python/issues/701)) ([57de7fa](https://github.com/honua-io/honua-sdk-python/commit/57de7fa070819a5db0c65ca6d6c7e8b9c1cc6800))
* **geoprocessing:** preserve LayerSelection runtime signature on __new__ ([#701](https://github.com/honua-io/honua-sdk-python/issues/701)) ([b8e102a](https://github.com/honua-io/honua-sdk-python/commit/b8e102ae0194945aff1db5d8b01407564fe2f506))
* **geoprocessing:** raise HonuaInvalidArgumentError when out_fields is passed to LayerSelection ([#701](https://github.com/honua-io/honua-sdk-python/issues/701)) ([15f9c92](https://github.com/honua-io/honua-sdk-python/commit/15f9c924856398df4594f50f6b4350c1b847030d))
* **gp,ows:** narrow count fallback errors and scope Style name parsing ([9141bf0](https://github.com/honua-io/honua-sdk-python/commit/9141bf0ea8b7b0ab53549a8a23b54dea8eb89c2c))
* **gp:** correct cursor resets, join filters, labels and queued jobs ([#688](https://github.com/honua-io/honua-sdk-python/issues/688)) ([8204495](https://github.com/honua-io/honua-sdk-python/commit/82044956b82925045920c233cb2cb55af56abb29))
* **grpc:** read the latest WKID of a filter when its box crosses the antimeridian ([#664](https://github.com/honua-io/honua-sdk-python/issues/664)) ([1061fe6](https://github.com/honua-io/honua-sdk-python/commit/1061fe6ebb350e58e22cfa0a41e3f83074e01940))
* **grpc:** refuse offset-aware datetime edits with HonuaInvalidFeatureError ([#701](https://github.com/honua-io/honua-sdk-python/issues/701)) ([c2f3afc](https://github.com/honua-io/honua-sdk-python/commit/c2f3afc82c4ae1d3fabe54d692fd44a76f28f101))
* keep a hole in the polygon part that surrounds it, whatever the order of the rings ([#675](https://github.com/honua-io/honua-sdk-python/issues/675)) ([aa1a2e6](https://github.com/honua-io/honua-sdk-python/commit/aa1a2e692f5f7a11535af730bf3edb94a8955f49))
* **realtime:** retry first incomplete baseline once when cursor is None ([#701](https://github.com/honua-io/honua-sdk-python/issues/701)) ([3c4195a](https://github.com/honua-io/honua-sdk-python/commit/3c4195a5132cbcf91c266d0f7e56d745f4900bac))
* **sdk,admin,gp:** harden printing, repr, session auth, portal headers, gRPC pool and input checks ([fb6a1a1](https://github.com/honua-io/honua-sdk-python/commit/fb6a1a1dfcb66a7a38d5f3401550ca9c9d123424))
* **sdk,admin:** align replica reply shapes, expose serviceLayerIndex, drain loopback POST body ([9325eb1](https://github.com/honua-io/honua-sdk-python/commit/9325eb168f869b31ea77272674b441c5c1b2df07))
* **sdk,admin:** check numeric passwords and header lists, raise SDK errors on bad inputs ([#701](https://github.com/honua-io/honua-sdk-python/issues/701)) ([298cbdd](https://github.com/honua-io/honua-sdk-python/commit/298cbdd31c8070c33ee52688490eb71ecf4ee539))
* **sdk,gp:** fix printing, bounded repr, gp session auth, portal headers and grpc pool ([#701](https://github.com/honua-io/honua-sdk-python/issues/701)) ([cffbf69](https://github.com/honua-io/honua-sdk-python/commit/cffbf69e079e314159bb4e51f3b70252c1f25780))
* **sdk,gp:** prefer latest_wkid over wkid and unwrap factoryCode once ([c47f40b](https://github.com/honua-io/honua-sdk-python/commit/c47f40b2f053e6f5c578a4599e961e82a9f507d7))
* **sdk:** accept a CRS84 frame, and refuse coordinate systems that contradict each other ([#648](https://github.com/honua-io/honua-sdk-python/issues/648), [#650](https://github.com/honua-io/honua-sdk-python/issues/650), [#652](https://github.com/honua-io/honua-sdk-python/issues/652)) ([38b02c1](https://github.com/honua-io/honua-sdk-python/commit/38b02c1bd5aba70b4c2d11c1d65718d30cacad6c))
* **sdk:** accept any numeric type as a reverse geocoding coordinate ([#652](https://github.com/honua-io/honua-sdk-python/issues/652)) ([59b1f30](https://github.com/honua-io/honua-sdk-python/commit/59b1f3095d8fb90bcc9ef0635aa687654eed0bee))
* **sdk:** accept both replica reply shapes and store server Global ID on add ([#704](https://github.com/honua-io/honua-sdk-python/issues/704)) ([0f5d6f8](https://github.com/honua-io/honua-sdk-python/commit/0f5d6f88fc0236657a190a15d326a74d93cce9a2))
* **sdk:** allow upload summaries and zero-change replica entries without feature arrays ([#704](https://github.com/honua-io/honua-sdk-python/issues/704)) ([99d0534](https://github.com/honua-io/honua-sdk-python/commit/99d0534cf47fda8f344368b7b54a3e2b59d40696))
* **sdk:** answer counts and statistics over HTTP without the grpc extra ([#624](https://github.com/honua-io/honua-sdk-python/issues/624)) ([7c8e93a](https://github.com/honua-io/honua-sdk-python/commit/7c8e93acb1a4a9701200fd817b71fd7a47bc69ff))
* **sdk:** apply a filter, box, time range and order to GeoParquet and FlatGeobuf files ([#625](https://github.com/honua-io/honua-sdk-python/issues/625)) ([96a8c5c](https://github.com/honua-io/honua-sdk-python/commit/96a8c5cdc62a08e965731540c31a1571a054af4e))
* **sdk:** apply OData options in raw syntax to the whole selection of ids ([#629](https://github.com/honua-io/honua-sdk-python/issues/629)) ([7dfc98a](https://github.com/honua-io/honua-sdk-python/commit/7dfc98a56542c6bc4579e31f110e83713861f43d))
* **sdk:** apply the axis order and the filter refusal on every query path ([#577](https://github.com/honua-io/honua-sdk-python/issues/577), [#578](https://github.com/honua-io/honua-sdk-python/issues/578), [#579](https://github.com/honua-io/honua-sdk-python/issues/579)) ([61c1b96](https://github.com/honua-io/honua-sdk-python/commit/61c1b960fdfa8deeb48aa7092a38e5653af3b78b))
* **sdk:** apply the selection of the join layer in a catalog spatial join ([#648](https://github.com/honua-io/honua-sdk-python/issues/648)) ([1282fd6](https://github.com/honua-io/honua-sdk-python/commit/1282fd681d4a382f4d1327e88db07629f7a8c7fa))
* **sdk:** bound repeated masking and tighten the masked audit text ([#602](https://github.com/honua-io/honua-sdk-python/issues/602)) ([1d02b51](https://github.com/honua-io/honua-sdk-python/commit/1d02b51f7f89501f6b56522ac94d92dfc0db5d64))
* **sdk:** choose the route of a supplied client before its retries are removed ([#646](https://github.com/honua-io/honua-sdk-python/issues/646), [#667](https://github.com/honua-io/honua-sdk-python/issues/667)) ([0129534](https://github.com/honua-io/honua-sdk-python/commit/0129534834352bd829d67ee9c00cdbaaaeb6f6e4))
* **sdk:** clear tokens on sign-out, require the returned state, and keep local files and previews safe ([#676](https://github.com/honua-io/honua-sdk-python/issues/676)) ([0c606ce](https://github.com/honua-io/honua-sdk-python/commit/0c606ce65753275750e1d3a232f23cf987cce320))
* **sdk:** compare decimals exactly and times as times in local files ([#625](https://github.com/honua-io/honua-sdk-python/issues/625)) ([ba5a35a](https://github.com/honua-io/honua-sdk-python/commit/ba5a35a00a7a81e360f2f30e3566a0e8c72afd26))
* **sdk:** compare gRPC addresses exactly and read an IPv6 base URL ([#628](https://github.com/honua-io/honua-sdk-python/issues/628)) ([0018cb9](https://github.com/honua-io/honua-sdk-python/commit/0018cb9ccf5ea7ac38f9b4cb5bc48e877ffbec19))
* **sdk:** compare repeated uploads and direct downloads with lost changes ([#670](https://github.com/honua-io/honua-sdk-python/issues/670)) ([2b53440](https://github.com/honua-io/honua-sdk-python/commit/2b53440e97204de44cb5df21a836cab853774e61))
* **sdk:** complete remaining batch C items from [#701](https://github.com/honua-io/honua-sdk-python/issues/701) ([61ceedb](https://github.com/honua-io/honua-sdk-python/commit/61ceedb5b08429ba54eaea142e4bdf8ded090c79))
* **sdk:** compute statistics by group over OGC API Features and OData ([#624](https://github.com/honua-io/honua-sdk-python/issues/624)) ([d1119c6](https://github.com/honua-io/honua-sdk-python/commit/d1119c6417828603d2d84aeb1d02e6dc310371c7))
* **sdk:** continue at the head when the server refuses a baseline for limited rows or an outside source ([#675](https://github.com/honua-io/honua-sdk-python/issues/675)) ([ce1cd47](https://github.com/honua-io/honua-sdk-python/commit/ce1cd4755b46af43144ed6b476c509e5e18ee8ce))
* **sdk:** correct partial copies, removed geometries, failed saves and stream recovery ([#675](https://github.com/honua-io/honua-sdk-python/issues/675)) ([c56091d](https://github.com/honua-io/honua-sdk-python/commit/c56091df239960ef43e7f67543c6f897bfe1100b))
* **sdk:** count a parameter called token everywhere except in the lists that it pages ([#676](https://github.com/honua-io/honua-sdk-python/issues/676)) ([6b4f1ed](https://github.com/honua-io/honua-sdk-python/commit/6b4f1ede409d5cb3c322bba7b9e0a599ccb0f41c))
* **sdk:** count a token in the address of a connection or a file, and show map tooltips as text ([#676](https://github.com/honua-io/honua-sdk-python/issues/676)) ([685f092](https://github.com/honua-io/honua-sdk-python/commit/685f092763621ccfe5af148bde786b1e2d1745c6))
* **sdk:** decide an edit of a lost upload once a pull has changed its feature ([#670](https://github.com/honua-io/honua-sdk-python/issues/670)) ([bbf251e](https://github.com/honua-io/honua-sdk-python/commit/bbf251e9e6c7f08fa80a9397c6d0835bc2f78387))
* **sdk:** decode statistics from the Arrow and Parquet readers ([#586](https://github.com/honua-io/honua-sdk-python/issues/586)) ([9e8a8df](https://github.com/honua-io/honua-sdk-python/commit/9e8a8df1a4edfd1a4dccad2098cff3eef8ee92b5))
* **sdk:** derive a gRPC address from every base URL and keep the target of a connected source ([#628](https://github.com/honua-io/honua-sdk-python/issues/628)) ([4e4989c](https://github.com/honua-io/honua-sdk-python/commit/4e4989c0f3f5e715bb418236b36aa82b39299db3))
* **sdk:** detect repeated Arrow pages that carry no object id ([#587](https://github.com/honua-io/honua-sdk-python/issues/587)) ([f56f71e](https://github.com/honua-io/honua-sdk-python/commit/f56f71e389101abd3342ee74cf026a0f6ac8881c))
* **sdk:** do not discard an edit that a repeated upload may have applied ([#670](https://github.com/honua-io/honua-sdk-python/issues/670)) ([3cb8727](https://github.com/honua-io/honua-sdk-python/commit/3cb872783962f763fa85a01c403a2c0c28c49198))
* **sdk:** do not discard an edit that the server may have applied ([#670](https://github.com/honua-io/honua-sdk-python/issues/670)) ([409b6f2](https://github.com/honua-io/honua-sdk-python/commit/409b6f21f2872f6679a5026c4b356da9934b5e74))
* **sdk:** do not repeat an offline upload that the server may have forgotten ([#595](https://github.com/honua-io/honua-sdk-python/issues/595)) ([2651a9c](https://github.com/honua-io/honua-sdk-python/commit/2651a9c6e7a79b3e1327deccf399b28571a86a92))
* **sdk:** do not replace a refused credential of the call with the configured one ([#668](https://github.com/honua-io/honua-sdk-python/issues/668)) ([9a84948](https://github.com/honua-io/honua-sdk-python/commit/9a8494848270fbef59bc2de1286eb32dbd3458ae))
* **sdk:** do not send offline geometries of an unrecorded system ([bfee996](https://github.com/honua-io/honua-sdk-python/commit/bfee996b17699971203464db1914980c343c9a8b)), closes [#671](https://github.com/honua-io/honua-sdk-python/issues/671)
* **sdk:** end reads of rows without an id that make no progress ([#668](https://github.com/honua-io/honua-sdk-python/issues/668)) ([0e2624f](https://github.com/honua-io/honua-sdk-python/commit/0e2624f03653591414b8b3acc50525a113318639))
* **sdk:** export under_base_path, which the module documents ([#656](https://github.com/honua-io/honua-sdk-python/issues/656)) ([d3a066a](https://github.com/honua-io/honua-sdk-python/commit/d3a066a1782f62e0d6f03c5f9127a6d04a632882))
* **sdk:** extract multipoint helper and guard optional deps in audit tests ([7a10635](https://github.com/honua-io/honua-sdk-python/commit/7a106353fccc3f934966067c54cd8b424c57db69))
* **sdk:** find overtaken edits after a download that did not finish ([#670](https://github.com/honua-io/honua-sdk-python/issues/670)) ([e8f70f2](https://github.com/honua-io/honua-sdk-python/commit/e8f70f25d049f2fd50f32101a7c2ea53572818da))
* **sdk:** follow no redirect of a sign-in or an edit to another origin, whatever its status ([#676](https://github.com/honua-io/honua-sdk-python/issues/676)) ([bf9e326](https://github.com/honua-io/honua-sdk-python/commit/bf9e3266b0216cec111ba338c1dd0a79b2aff675))
* **sdk:** follow the proxy variables over gRPC and the routes of a supplied client ([#646](https://github.com/honua-io/honua-sdk-python/issues/646)) ([f688c4c](https://github.com/honua-io/honua-sdk-python/commit/f688c4cae12aec6ac92fba672799951df40f89a7))
* **sdk:** geocode with the address of a service that a portal opened ([#655](https://github.com/honua-io/honua-sdk-python/issues/655)) ([370de2e](https://github.com/honua-io/honua-sdk-python/commit/370de2ed39675c3367a0c63e43c6f1010ca684ce))
* **sdk:** give gRPC calls the timeout of the client and streams a limit per message ([#667](https://github.com/honua-io/honua-sdk-python/issues/667)) ([3f2310d](https://github.com/honua-io/honua-sdk-python/commit/3f2310d7c256342c62713bb69d97ac1c75b884e4))
* **sdk:** give gRPC the default port of a proxy, and test every call that opens its own client ([#646](https://github.com/honua-io/honua-sdk-python/issues/646)) ([1706f31](https://github.com/honua-io/honua-sdk-python/commit/1706f315f5722367a78325587a1272644424db6e))
* **sdk:** give gRPC the same connections and proxies as the HTTP calls of a client ([#646](https://github.com/honua-io/honua-sdk-python/issues/646)) ([912cd24](https://github.com/honua-io/honua-sdk-python/commit/912cd24ef81df531c81ae7fce1a3089bde6e9351))
* **sdk:** give scene asset requests the timeout of the client ([42baa7b](https://github.com/honua-io/honua-sdk-python/commit/42baa7b2317f8d3b1d6a82d8ca1b3f8f8091468d)), closes [#660](https://github.com/honua-io/honua-sdk-python/issues/660)
* **sdk:** give the offline replica example the server's side of its conflict ([#626](https://github.com/honua-io/honua-sdk-python/issues/626)) ([4bf41c8](https://github.com/honua-io/honua-sdk-python/commit/4bf41c84d66d7407f7adcbc04e5c159f1d5e2068))
* **sdk:** go on with a limited read when the server refuses a high offset ([#647](https://github.com/honua-io/honua-sdk-python/issues/647)) ([fdb3c0f](https://github.com/honua-io/honua-sdk-python/commit/fdb3c0f254da4b06c9cbd08b987f7ddcceb2ca34))
* **sdk:** go on with a realtime subscription whose baseline was cut short ([#695](https://github.com/honua-io/honua-sdk-python/issues/695)) ([32f39fe](https://github.com/honua-io/honua-sdk-python/commit/32f39fedeb212ce9a3c4bfdc5138ac25a06b394c))
* **sdk:** hand out a page that looks like the one before it only after the check ([#668](https://github.com/honua-io/honua-sdk-python/issues/668)) ([f14f0b7](https://github.com/honua-io/honua-sdk-python/commit/f14f0b7652d92ae9ce2870c4b6da11b957d4add8))
* **sdk:** harden filters, GeoPandas, OAuth PKCE/device, GP options, paging, and realtime cleanup ([f88fe13](https://github.com/honua-io/honua-sdk-python/commit/f88fe13c77e64d5c9f173a6586f534f78d02915c))
* **sdk:** harden filters, GeoPandas, OAuth PKCE/device, GP options, paging, and realtime cleanup ([cfa885f](https://github.com/honua-io/honua-sdk-python/commit/cfa885f1a842e5a3f51c301e4957cb53f2304700))
* **sdk:** harden GeoDataFrame diff ID, container, bool, and option checks ([ac14792](https://github.com/honua-io/honua-sdk-python/commit/ac14792066e97c8a7bfda346cf1e0917efed2033))
* **sdk:** harden OGC, EDR, SensorThings, routing, geocoding, scene, and paging validation ([da4408b](https://github.com/honua-io/honua-sdk-python/commit/da4408b36f99be386e71926ba1584cba1846d60c))
* **sdk:** harden OGC, EDR, SensorThings, routing, geocoding, scene, and paging validation ([da1af4b](https://github.com/honua-io/honua-sdk-python/commit/da1af4b80fa4d419b65fb5402ed4da783a77dc95))
* **sdk:** harden parsers and codecs against fuzz-found edge cases ([2150a5c](https://github.com/honua-io/honua-sdk-python/commit/2150a5ca16657eefdcfb526573a66441fdab97d0))
* **sdk:** harden parsers and codecs against fuzz-found edge cases ([e2c3083](https://github.com/honua-io/honua-sdk-python/commit/e2c3083809941ef3bebb683b34c339efcfb5292b))
* **sdk:** harden realtime, replica, pmtiles, vector-tile, terrain, and COG validation ([5b1deb8](https://github.com/honua-io/honua-sdk-python/commit/5b1deb8c0357b3f40b23180b2f19337417e0d13d))
* **sdk:** harden realtime, replica, pmtiles, vector-tile, terrain, and COG validation ([b84655f](https://github.com/honua-io/honua-sdk-python/commit/b84655fb69e5aa064c13da71ed82ac1c4f54b781))
* **sdk:** harden ring grouping, empty WKT, batch status, OAuth expiry/redaction, and SSE cleanup ([488c800](https://github.com/honua-io/honua-sdk-python/commit/488c800448d34ee708a09e6d0e0561ae007fb014))
* **sdk:** harden ring grouping, empty WKT, batch status, OAuth expiry/redaction, and SSE cleanup ([0719818](https://github.com/honua-io/honua-sdk-python/commit/071981844802391ee2c451b5bb9459135e7d073f))
* **sdk:** hold the addresses of scene assets to the rules for credentials ([#676](https://github.com/honua-io/honua-sdk-python/issues/676)) ([563ce06](https://github.com/honua-io/honua-sdk-python/commit/563ce06db0785bdb9e8be5d7253e641942012751))
* **sdk:** hold x, y in frames and tables of a CRS that puts north first ([#577](https://github.com/honua-io/honua-sdk-python/issues/577)) ([1a1b0a1](https://github.com/honua-io/honua-sdk-python/commit/1a1b0a14e15e946641b630dbd1de019b0277131c))
* **sdk:** join statistics pages whose numbers differ in width ([#586](https://github.com/honua-io/honua-sdk-python/issues/586)) ([23c0cba](https://github.com/honua-io/honua-sdk-python/commit/23c0cbaed698be36ab5a02483d20a6c9b47e90d9))
* **sdk:** keep a hole in its own part where parts overlap ([#669](https://github.com/honua-io/honua-sdk-python/issues/669)) ([3d19070](https://github.com/honua-io/honua-sdk-python/commit/3d19070aa8e0c8fc068a71df48d51b8bb8e59820))
* **sdk:** keep a hole whose rounded vertex lies just outside its polygon ([#669](https://github.com/honua-io/honua-sdk-python/issues/669)) ([029e1fc](https://github.com/honua-io/honua-sdk-python/commit/029e1fc491d893b48334575144643207e3c582e5))
* **sdk:** keep a password out of printed sessions and out of plain HTTP bodies ([#696](https://github.com/honua-io/honua-sdk-python/issues/696)) ([628cb56](https://github.com/honua-io/honua-sdk-python/commit/628cb563615a4d33362e2916af65cd8b3acacdcb))
* **sdk:** keep a replica conflict and its queued edits in step ([#626](https://github.com/honua-io/honua-sdk-python/issues/626)) ([ff64d0a](https://github.com/honua-io/honua-sdk-python/commit/ff64d0a1aa4c9faa100105d67c1afe32f323cc51))
* **sdk:** keep an island that fills a hole a part, whatever its first vertex ([#669](https://github.com/honua-io/honua-sdk-python/issues/669)) ([ed474f9](https://github.com/honua-io/honua-sdk-python/commit/ed474f997ef954b6ce51286ab320be29fd01749a))
* **sdk:** keep an island that is as wide as its hole ([#669](https://github.com/honua-io/honua-sdk-python/issues/669)) ([cf5753b](https://github.com/honua-io/honua-sdk-python/commit/cf5753be8202a4f57751786c270fe63e73f36cea))
* **sdk:** keep an upload whose resend is refused before its outcome is known ([#612](https://github.com/honua-io/honua-sdk-python/issues/612)) ([ebba407](https://github.com/honua-io/honua-sdk-python/commit/ebba407a602d6f13b5a2db285e8f07b5bc1830b5))
* **sdk:** keep edits in order behind an undecided one, and replace every position on a full copy ([#593](https://github.com/honua-io/honua-sdk-python/issues/593), [#595](https://github.com/honua-io/honua-sdk-python/issues/595)) ([4760947](https://github.com/honua-io/honua-sdk-python/commit/4760947537478dc30eda485c776a3bcff1eaf27f))
* **sdk:** keep equal rows apart when pages are compared, and check statistics answers ([#585](https://github.com/honua-io/honua-sdk-python/issues/585), [#586](https://github.com/honua-io/honua-sdk-python/issues/586)) ([ea98765](https://github.com/honua-io/honua-sdk-python/commit/ea9876573ae73700f37b94bb7e42f641b5b747bc))
* **sdk:** keep every digit of an integer column with nulls in a FlatGeobuf file ([#625](https://github.com/honua-io/honua-sdk-python/issues/625)) ([045dabb](https://github.com/honua-io/honua-sdk-python/commit/045dabb20e579212e6e771911c040ea8c3f8f16d))
* **sdk:** keep nulls, job state and masking exact in agent tool calls ([#564](https://github.com/honua-io/honua-sdk-python/issues/564), [#565](https://github.com/honua-io/honua-sdk-python/issues/565), [#566](https://github.com/honua-io/honua-sdk-python/issues/566), [#601](https://github.com/honua-io/honua-sdk-python/issues/601)) ([39fb3ee](https://github.com/honua-io/honua-sdk-python/commit/39fb3eef8682e769d2c59c319f042ff2f5091d32))
* **sdk:** keep offline edits in the coordinate system of their replica ([06e23dd](https://github.com/honua-io/honua-sdk-python/commit/06e23ddeda376b81d3be6219d79a081d1e49db4d)), closes [#671](https://github.com/honua-io/honua-sdk-python/issues/671)
* **sdk:** keep polygon parts that overlap as separate parts ([#669](https://github.com/honua-io/honua-sdk-python/issues/669)) ([b1fa9d7](https://github.com/honua-io/honua-sdk-python/commit/b1fa9d703afd8ef82a16a7c1e5b728316edeac96))
* **sdk:** keep reads, tokens and source addresses intact when a server or network misbehaves ([#647](https://github.com/honua-io/honua-sdk-python/issues/647)) ([4b28bc0](https://github.com/honua-io/honua-sdk-python/commit/4b28bc00aa6c2ed6589d839a9e718595b2ec460a))
* **sdk:** keep realtime and default clients off the proxy for loopback servers ([#646](https://github.com/honua-io/honua-sdk-python/issues/646)) ([ebb21d8](https://github.com/honua-io/honua-sdk-python/commit/ebb21d8c724ee089f493979ba52cff3d464a7b3b))
* **sdk:** keep set tuples hashable, release managed gRPC pool on last close, reject float limits ([#701](https://github.com/honua-io/honua-sdk-python/issues/701)) ([c7e88e2](https://github.com/honua-io/honua-sdk-python/commit/c7e88e2372df275cd9821d6ee3a3427f4e6da8ea))
* **sdk:** keep the axis order of a page whose features repeat its system ([730f3cb](https://github.com/honua-io/honua-sdk-python/commit/730f3cb741a6a7833762eeb3a05ea53fc9f650ef)), closes [#657](https://github.com/honua-io/honua-sdk-python/issues/657)
* **sdk:** keep the axis order on every feature of a page ([4c106f2](https://github.com/honua-io/honua-sdk-python/commit/4c106f27420ee706d68775deae3b386dc8676416)), closes [#657](https://github.com/honua-io/honua-sdk-python/issues/657)
* **sdk:** keep the classification of built-in agent tools and accept only harmless admin headers ([#676](https://github.com/honua-io/honua-sdk-python/issues/676)) ([a0e50a4](https://github.com/honua-io/honua-sdk-python/commit/a0e50a43783da5568899227253f4ea3dd048894f))
* **sdk:** keep the coordinate system of a layer given as a parameter, and holes that touch their part ([#650](https://github.com/honua-io/honua-sdk-python/issues/650), [#652](https://github.com/honua-io/honua-sdk-python/issues/652), [#675](https://github.com/honua-io/honua-sdk-python/issues/675)) ([a090c01](https://github.com/honua-io/honua-sdk-python/commit/a090c017f923f1c87a595b00e98e4c684650ae11))
* **sdk:** keep the coordinate system of the data on every feature, frame and table ([#658](https://github.com/honua-io/honua-sdk-python/issues/658), [#668](https://github.com/honua-io/honua-sdk-python/issues/668)) ([ff9a5dd](https://github.com/honua-io/honua-sdk-python/commit/ff9a5ddb7d0f17c84fdd5e7e79f69c1b05eca6b6))
* **sdk:** keep the coordinate system, the units and the time limit of geoprocessing calls ([#650](https://github.com/honua-io/honua-sdk-python/issues/650), [#652](https://github.com/honua-io/honua-sdk-python/issues/652), [#675](https://github.com/honua-io/honua-sdk-python/issues/675)) ([9a3030a](https://github.com/honua-io/honua-sdk-python/commit/9a3030a6c7003971d52492bf6b5ba257ddb81770))
* **sdk:** keep the CRS that the response states for a single item ([#576](https://github.com/honua-io/honua-sdk-python/issues/576)) ([f0f6d12](https://github.com/honua-io/honua-sdk-python/commit/f0f6d12dd48cf0f217fc1956f3ac1bfcfe22739b))
* **sdk:** keep the cursors of healthy subscriptions after a stream reset ([#675](https://github.com/honua-io/honua-sdk-python/issues/675)) ([9e39a83](https://github.com/honua-io/honua-sdk-python/commit/9e39a83aa55466a863b11d3b568ab8c32bb54955))
* **sdk:** keep the encoded path of the base URL in gRPC calls ([#627](https://github.com/honua-io/honua-sdk-python/issues/627)) ([8f600ac](https://github.com/honua-io/honua-sdk-python/commit/8f600ac5d50bcfce832c2cc0888d75afa704ab3d))
* **sdk:** keep the fraction of a statistic whose field is declared an integer ([#586](https://github.com/honua-io/honua-sdk-python/issues/586)) ([318ff99](https://github.com/honua-io/honua-sdk-python/commit/318ff994ebdb5c5f26e1aa829d0a467f96c1c780))
* **sdk:** keep the position of the fields of a stored replica ([#675](https://github.com/honua-io/honua-sdk-python/issues/675)) ([9a81960](https://github.com/honua-io/honua-sdk-python/commit/9a819604bdb5adf2c9cdb7eac76be28d11636217))
* **sdk:** keep the refresh token of the last sign-in only ([#668](https://github.com/honua-io/honua-sdk-python/issues/668)) ([6b6fa97](https://github.com/honua-io/honua-sdk-python/commit/6b6fa97919deb0270845997f45b2f9b543837913))
* **sdk:** keep the tools a low-level MCP server already has ([#588](https://github.com/honua-io/honua-sdk-python/issues/588)) ([ad87eff](https://github.com/honua-io/honua-sdk-python/commit/ad87eff0fde140eda4e57542b209d0eb857cb9b5))
* **sdk:** keep unusual argument names on servers with only a tool decorator ([#564](https://github.com/honua-io/honua-sdk-python/issues/564), [#566](https://github.com/honua-io/honua-sdk-python/issues/566)) ([bbe21d1](https://github.com/honua-io/honua-sdk-python/commit/bbe21d1a0cecb36e04a69905c7646d52517c9305))
* **sdk:** key async singleflight locks by weak loop ref and share fallback ([81ad02f](https://github.com/honua-io/honua-sdk-python/commit/81ad02f5a4ea5dffac63d4af632083f9eb488682))
* **sdk:** label every FlatGeobuf file and refuse pages in different systems ([060c331](https://github.com/honua-io/honua-sdk-python/commit/060c331f62cb0f3acb7a843a6623e8d91054538f)), closes [#658](https://github.com/honua-io/honua-sdk-python/issues/658) [#662](https://github.com/honua-io/honua-sdk-python/issues/662)
* **sdk:** leave a baseline that the server refuses or cuts short ([#675](https://github.com/honua-io/honua-sdk-python/issues/675)) ([45011d6](https://github.com/honua-io/honua-sdk-python/commit/45011d61e1e5dccca306bf4824f5155ccc2726dd))
* **sdk:** leave a cursor in place after an unrelated stream error ([#675](https://github.com/honua-io/honua-sdk-python/issues/675)) ([0af0bf2](https://github.com/honua-io/honua-sdk-python/commit/0af0bf259d148655231f8befc3d1f3099c8d76a9))
* **sdk:** leave the gRPC targets of a client without a credential alone ([#628](https://github.com/honua-io/honua-sdk-python/issues/628)) ([f3eb6fd](https://github.com/honua-io/honua-sdk-python/commit/f3eb6fd26fbe670e1da2a3ea30cc77338feeab89))
* **sdk:** let a header of the call replace the configured one over gRPC ([#668](https://github.com/honua-io/honua-sdk-python/issues/668)) ([a80adfc](https://github.com/honua-io/honua-sdk-python/commit/a80adfc81090bd5ed7c6091041ff3496a25a2ffd))
* **sdk:** let the edits queued before a withheld edit wait with it ([#626](https://github.com/honua-io/honua-sdk-python/issues/626)) ([53cb2c3](https://github.com/honua-io/honua-sdk-python/commit/53cb2c3b72f8b636de2b33e7823d8d753942d865))
* **sdk:** look up the axis order only for a geometry that needs it ([#577](https://github.com/honua-io/honua-sdk-python/issues/577)) ([f5335cb](https://github.com/honua-io/honua-sdk-python/commit/f5335cb83e5e6bcc06c460299aa877da11d68e06))
* **sdk:** make each live write once and only to the rows it names ([#554](https://github.com/honua-io/honua-sdk-python/issues/554)) ([90e92eb](https://github.com/honua-io/honua-sdk-python/commit/90e92ebb8fb659e43302dcc0f35eec699a9069eb))
* **sdk:** mark the pixels a COG window is missing instead of returning zeros ([#558](https://github.com/honua-io/honua-sdk-python/issues/558)) ([ba5e93f](https://github.com/honua-io/honua-sdk-python/commit/ba5e93fceffd0836afdadb619d00945d41977668))
* **sdk:** mask a value once, however often it is masked ([#602](https://github.com/honua-io/honua-sdk-python/issues/602)) ([dda87fa](https://github.com/honua-io/honua-sdk-python/commit/dda87fa3f4a9bfa7b961823398e2e8a2678b62ef))
* **sdk:** mask addresses in notebook cards and take the plain HTTP opt-in of a client to its rasters ([#676](https://github.com/honua-io/honua-sdk-python/issues/676)) ([2954923](https://github.com/honua-io/honua-sdk-python/commit/29549233afe90efb56ad4125939a60360f1b4af2))
* **sdk:** mask credentials in HTTP request ids and structured gRPC error details ([#632](https://github.com/honua-io/honua-sdk-python/issues/632)) ([6d87c82](https://github.com/honua-io/honua-sdk-python/commit/6d87c8213b7c9f22b0a92d8aeb04748238d21cb5))
* **sdk:** mask every field of a server error like its message ([#601](https://github.com/honua-io/honua-sdk-python/issues/601)) ([1b62d13](https://github.com/honua-io/honua-sdk-python/commit/1b62d134c01eb80e89713bade3e8d134f759e611))
* **sdk:** mask signatures and the form of a sign-in in printed objects, and run the new examples ([#676](https://github.com/honua-io/honua-sdk-python/issues/676)) ([4548bf9](https://github.com/honua-io/honua-sdk-python/commit/4548bf94f3cd621d1a3c52d18b0e3ebeb3cf2fa5))
* **sdk:** match each batch geocoding result to the input it was sent for ([#677](https://github.com/honua-io/honua-sdk-python/issues/677)) ([7e5c7c0](https://github.com/honua-io/honua-sdk-python/commit/7e5c7c0fc3198b165179cfcf59a7e5e716fdd90d))
* **sdk:** move only the subscription that was reset, and only when it can have no baseline ([#675](https://github.com/honua-io/honua-sdk-python/issues/675)) ([d80ffb3](https://github.com/honua-io/honua-sdk-python/commit/d80ffb3e746e42492724d7ceea1f037f29cdf99c))
* **sdk:** name the coordinate system of a geometry result read by job id ([3aa31a2](https://github.com/honua-io/honua-sdk-python/commit/3aa31a230ef0273b5ab8f1ef20a2e5cb2fa87bd9)), closes [#650](https://github.com/honua-io/honua-sdk-python/issues/650)
* **sdk:** name the coordinate system of every geometry process result ([#650](https://github.com/honua-io/honua-sdk-python/issues/650), [#652](https://github.com/honua-io/honua-sdk-python/issues/652)) ([9bd46e2](https://github.com/honua-io/honua-sdk-python/commit/9bd46e26e925c0507a828c821dcbf90796278859))
* **sdk:** name the right row to resume at, and find the service of a relative OData context ([#647](https://github.com/honua-io/honua-sdk-python/issues/647)) ([3d9e5d3](https://github.com/honua-io/honua-sdk-python/commit/3d9e5d37077537c7fb2bda16d014ef85a9b38257))
* **sdk:** open a conflict when a pull changes a feature with a queued edit ([#670](https://github.com/honua-io/honua-sdk-python/issues/670)) ([ca76309](https://github.com/honua-io/honua-sdk-python/commit/ca763098658e5fd7ea467cccedead765b69b43ff))
* **sdk:** open a feature service of a portal over the HTTP client of the caller ([#655](https://github.com/honua-io/honua-sdk-python/issues/655)) ([9bbaad1](https://github.com/honua-io/honua-sdk-python/commit/9bbaad1075d76fc7b69d9bf4f69e32f879634792)), closes [#647](https://github.com/honua-io/honua-sdk-python/issues/647) [#656](https://github.com/honua-io/honua-sdk-python/issues/656)
* **sdk:** open a host that a gRPC channel reads as a scheme ([#628](https://github.com/honua-io/honua-sdk-python/issues/628)) ([62483b4](https://github.com/honua-io/honua-sdk-python/commit/62483b4e8c45290801832d9e1a2ca806b87277b1))
* **sdk:** open one address per grpc-web target and keep the default protocol of a layer ([#628](https://github.com/honua-io/honua-sdk-python/issues/628)) ([ceaab74](https://github.com/honua-io/honua-sdk-python/commit/ceaab740815f1f04ea5f1bedadb2c8e9cd87719a))
* **sdk:** open the 3D Tiles endpoint, keep raised PMTiles limits and report cut H3 results ([9f1e340](https://github.com/honua-io/honua-sdk-python/commit/9f1e3405bcb46c1ce81dedaaa2d24987bcaa679a))
* **sdk:** pack multipoint flags into tuple to clear F3 clean-code check ([d87aefc](https://github.com/honua-io/honua-sdk-python/commit/d87aefc12eaff8590ad0235c2d65dc5bc266b1da))
* **sdk:** page statistics groups in an order that is the same for every page ([#586](https://github.com/honua-io/honua-sdk-python/issues/586)) ([7505b4c](https://github.com/honua-io/honua-sdk-python/commit/7505b4c2a823580a300eda4d07936e222d8e7cfa))
* **sdk:** place a ring by a point well inside it ([#669](https://github.com/honua-io/honua-sdk-python/issues/669)) ([7a380d9](https://github.com/honua-io/honua-sdk-python/commit/7a380d98c70347910313c3f2b197e8c6a73817e3))
* **sdk:** present the gRPC credential only to the configured origin ([#628](https://github.com/honua-io/honua-sdk-python/issues/628)) ([f07a597](https://github.com/honua-io/honua-sdk-python/commit/f07a597ba34dd9e3a918008c77677630369ba991))
* **sdk:** preserve zero decimal format and test deep JSON recursion cross-version ([5a7390c](https://github.com/honua-io/honua-sdk-python/commit/5a7390c69e03240f5ca9b56a6b77d27021c91aee))
* **sdk:** queue edits in constant time and plan only what a push sends ([#614](https://github.com/honua-io/honua-sdk-python/issues/614)) ([e03ebf5](https://github.com/honua-io/honua-sdk-python/commit/e03ebf5c533dd77a64728ba1136158dc414f0fc9))
* **sdk:** raise when the server does not confirm that a replica is unregistered ([#604](https://github.com/honua-io/honua-sdk-python/issues/604)) ([dc9d28e](https://github.com/honua-io/honua-sdk-python/commit/dc9d28ee06474d57505e0ba5418327d5526b2522))
* **sdk:** read a box over the antimeridian from local files and refuse an unknown column ([#625](https://github.com/honua-io/honua-sdk-python/issues/625)) ([7d26440](https://github.com/honua-io/honua-sdk-python/commit/7d26440ec82d72697cbab4ba5ab149381805a10d))
* **sdk:** read a gRPC port the same way in every transport ([#628](https://github.com/honua-io/honua-sdk-python/issues/628)) ([94d9923](https://github.com/honua-io/honua-sdk-python/commit/94d9923311e2c5078089b1ce83d19263f4be6a81))
* **sdk:** read a last linked page that looks like the page before it ([#647](https://github.com/honua-io/honua-sdk-python/issues/647)) ([a3b0308](https://github.com/honua-io/honua-sdk-python/commit/a3b030850cc57b503ae5fb47e0ac4b117b5e6c92))
* **sdk:** read any name of a coordinate system in bounded time ([c253b49](https://github.com/honua-io/honua-sdk-python/commit/c253b49474de7c65a458be153237748f7ae0ef98))
* **sdk:** read every row past the page limit of the server ([#553](https://github.com/honua-io/honua-sdk-python/issues/553)) ([e4bc9e8](https://github.com/honua-io/honua-sdk-python/commit/e4bc9e8c9fc34e171266f7ed37794220edac8d6f))
* **sdk:** read exact decimals and timestamps with an offset over gRPC ([#694](https://github.com/honua-io/honua-sdk-python/issues/694)) ([35f2a33](https://github.com/honua-io/honua-sdk-python/commit/35f2a336b581d584448669edceadbeb26d88523b))
* **sdk:** read features without a named coordinate system as longitude and latitude everywhere ([#650](https://github.com/honua-io/honua-sdk-python/issues/650), [#652](https://github.com/honua-io/honua-sdk-python/issues/652)) ([c571fdf](https://github.com/honua-io/honua-sdk-python/commit/c571fdf3e885a2b307ac6183e4cbaed8a54c94de))
* **sdk:** read gRPC targets with one address parser ([#628](https://github.com/honua-io/honua-sdk-python/issues/628)) ([22bd729](https://github.com/honua-io/honua-sdk-python/commit/22bd729c1ac9783280053310c3baff6da14567f5))
* **sdk:** read JSON tiles with a byte order mark and glTF 1.0 file names ([52534c1](https://github.com/honua-io/honua-sdk-python/commit/52534c13f2355c24b61cc2bb77d9cb91e013918c)), closes [#663](https://github.com/honua-io/honua-sdk-python/issues/663)
* **sdk:** read OData in the stored coordinate system, and report every value the server gives ([19a3d28](https://github.com/honua-io/honua-sdk-python/commit/19a3d28a463c38a9fef956b1e852e47d5f1c37ad))
* **sdk:** read OData in the stored coordinate system, and report every value the server gives ([#638](https://github.com/honua-io/honua-sdk-python/issues/638)) ([84c48e1](https://github.com/honua-io/honua-sdk-python/commit/84c48e17335d5c941975feb263c750010b35a384))
* **sdk:** read OData pages until one is empty when the server gives no link and no count ([#695](https://github.com/honua-io/honua-sdk-python/issues/695)) ([f1d251b](https://github.com/honua-io/honua-sdk-python/commit/f1d251bb2236045b4540718d092a817066d0818a))
* **sdk:** read rows without an id from a server that refuses to count ([#668](https://github.com/honua-io/honua-sdk-python/issues/668)) ([cee377d](https://github.com/honua-io/honua-sdk-python/commit/cee377d7364f23fcfc09b354cad9a832a9dcd620))
* **sdk:** read shared JPEG tables, internal masks and pixel-centre registration in COG windows ([#615](https://github.com/honua-io/honua-sdk-python/issues/615)) ([d8f3b5c](https://github.com/honua-io/honua-sdk-python/commit/d8f3b5cf2ec3983019bf58c81a3fd92bb49641f5))
* **sdk:** read the coordinate system of OGC API Features collections, and refuse a second geometry in another one ([#650](https://github.com/honua-io/honua-sdk-python/issues/650), [#652](https://github.com/honua-io/honua-sdk-python/issues/652), [#675](https://github.com/honua-io/honua-sdk-python/issues/675)) ([b0ff3b2](https://github.com/honua-io/honua-sdk-python/commit/b0ff3b2c483d485ed3bb98c0312affe75bcb58cb))
* **sdk:** read the coordinate system that a page states, and match a code only with its datum ([#658](https://github.com/honua-io/honua-sdk-python/issues/658), [#668](https://github.com/honua-io/honua-sdk-python/issues/668)) ([9e988e3](https://github.com/honua-io/honua-sdk-python/commit/9e988e36fa7e28ef3fe85afd4e293cf7b99716fe))
* **sdk:** read the server version from the server section of the capability manifest ([#630](https://github.com/honua-io/honua-sdk-python/issues/630)) ([42af86d](https://github.com/honua-io/honua-sdk-python/commit/42af86d6eb66a767b3c677796c491eb2545f7f08))
* **sdk:** rebuild a gRPC replica when the server can no longer continue it ([#613](https://github.com/honua-io/honua-sdk-python/issues/613)) ([5a877ba](https://github.com/honua-io/honua-sdk-python/commit/5a877ba149e1fdba271ce9a9b2f1e176b08b0bdf))
* **sdk:** recognise a credential header in the same way on every transport ([#643](https://github.com/honua-io/honua-sdk-python/issues/643)) ([f2bd5b0](https://github.com/honua-io/honua-sdk-python/commit/f2bd5b09494b8f19d75978034f975f0748c3979c))
* **sdk:** recognize feature data by the path below the base address ([#696](https://github.com/honua-io/honua-sdk-python/issues/696)) ([dce2dbb](https://github.com/honua-io/honua-sdk-python/commit/dce2dbb29c57e94e97a319d57e57e523b0e43fa1))
* **sdk:** refuse a repeated page of rows without an id that has only a self link ([#668](https://github.com/honua-io/honua-sdk-python/issues/668)) ([1cdd38d](https://github.com/honua-io/honua-sdk-python/commit/1cdd38decff8b7c8db4c141c504a51cca91c03f1))
* **sdk:** refuse a row mask in deletes over gRPC and name an unreadable address of every client ([#654](https://github.com/honua-io/honua-sdk-python/issues/654)) ([56866a8](https://github.com/honua-io/honua-sdk-python/commit/56866a889954411b50e88da7ce7914266b1963f2))
* **sdk:** refuse a server that counts its rows but ignores the offset ([#647](https://github.com/honua-io/honua-sdk-python/issues/647), [#668](https://github.com/honua-io/honua-sdk-python/issues/668)) ([f18a764](https://github.com/honua-io/honua-sdk-python/commit/f18a764dafd42f428978ad24df3551132b3d8699))
* **sdk:** refuse a source coordinate system that contradicts the features ([db74ef4](https://github.com/honua-io/honua-sdk-python/commit/db74ef4d8005e5fa81e9bc8a5ad0c2c835437acf)), closes [#650](https://github.com/honua-io/honua-sdk-python/issues/650)
* **sdk:** refuse an empty list as a process parameter ([583e30c](https://github.com/honua-io/honua-sdk-python/commit/583e30c63f31794eaf7a2d0e5d29c542a64397e5))
* **sdk:** refuse an empty write CRS, forget an expired checkpoint and read single-bit masks with every decoder ([#608](https://github.com/honua-io/honua-sdk-python/issues/608), [#613](https://github.com/honua-io/honua-sdk-python/issues/613), [#615](https://github.com/honua-io/honua-sdk-python/issues/615)) ([b8298ce](https://github.com/honua-io/honua-sdk-python/commit/b8298ce2c8cf06ef77c3f5e3ad285c4770d40400))
* **sdk:** refuse every scene that a package would hold incompletely ([7384f96](https://github.com/honua-io/honua-sdk-python/commit/7384f96749705628719b5f2d78439d2b6681334c))
* **sdk:** refuse objects for text parameters and keep rows without a geometry ([62f58ef](https://github.com/honua-io/honua-sdk-python/commit/62f58ef593af3aedc9e82ce17cb6d572de3031cc))
* **sdk:** refuse parameters that STAC collection items do not list ([#579](https://github.com/honua-io/honua-sdk-python/issues/579)) ([5fbb33a](https://github.com/honua-io/honua-sdk-python/commit/5fbb33aa4cf8787365c5c7c9daa0fa492430c6d6))
* **sdk:** refuse to build an offline package that would lack tiles ([ce2904e](https://github.com/honua-io/honua-sdk-python/commit/ce2904e06e449dcbe7a19d5a3eda005a4718ebaa))
* **sdk:** refuse to group statistics by an object or a list ([#624](https://github.com/honua-io/honua-sdk-python/issues/624)) ([7bcf7c7](https://github.com/honua-io/honua-sdk-python/commit/7bcf7c790bcd76ce67e3d7a6e631e04ba56121cf))
* **sdk:** refuse unknown and mistyped agent tool arguments ([#564](https://github.com/honua-io/honua-sdk-python/issues/564)) ([3210371](https://github.com/honua-io/honua-sdk-python/commit/3210371faa2aaf07b908ed5a45814c7b3c85d002))
* **sdk:** refuse unusable arguments and two ways to sign in with an SDK error ([#654](https://github.com/honua-io/honua-sdk-python/issues/654)) ([1e57dfe](https://github.com/honua-io/honua-sdk-python/commit/1e57dfe7e677936f2b16168d66eb5e7df3a3f7c9))
* **sdk:** reject non-finite scene bbox/coordinate arrays without shifting ordinates ([deca740](https://github.com/honua-io/honua-sdk-python/commit/deca7406f2c283c4c7eb66120d6328583d6a7cad))
* **sdk:** renew the token next to another header of the call ([#668](https://github.com/honua-io/honua-sdk-python/issues/668)) ([95bd3d7](https://github.com/honua-io/honua-sdk-python/commit/95bd3d74237432deae0862fa0612f4f09ef2c292))
* **sdk:** repeat a gRPC edit whose reply is lost under its key and send long OData filters in a batch request ([#629](https://github.com/honua-io/honua-sdk-python/issues/629)) ([43c16b4](https://github.com/honua-io/honua-sdk-python/commit/43c16b4ba713a45006a2c4bf5274dcef3d8a1b3c))
* **sdk:** repeat gRPC reads, send their headers and keep the types of frames, tables and schemas ([#668](https://github.com/honua-io/honua-sdk-python/issues/668)) ([60ae8a7](https://github.com/honua-io/honua-sdk-python/commit/60ae8a7a7534c9892694950d450f10fa83c5ef98))
* **sdk:** report a gRPC edit whose stream was reset as an edit without a reply ([#629](https://github.com/honua-io/honua-sdk-python/issues/629)) ([67373d1](https://github.com/honua-io/honua-sdk-python/commit/67373d16776349e62d79ba9ec3a74640116da558))
* **sdk:** report a missing cost as None and place reverse geocoding ([#652](https://github.com/honua-io/honua-sdk-python/issues/652)) ([29968dd](https://github.com/honua-io/honua-sdk-python/commit/29968dd9a697ad6430650a22527668a6f1a477bd))
* **sdk:** report a refused job dismissal ([#656](https://github.com/honua-io/honua-sdk-python/issues/656)) ([eb98a5d](https://github.com/honua-io/honua-sdk-python/commit/eb98a5d894167382013c9a0e83675c6a5688b50b))
* **sdk:** report a repeated submission as uncertain and read an OData Layer without row options ([#644](https://github.com/honua-io/honua-sdk-python/issues/644)) ([b607117](https://github.com/honua-io/honua-sdk-python/commit/b607117f81d1cab42f3f3c0518f627a0812aac0e))
* **sdk:** report deeply nested JSON, limit the root tileset, and keep FlatGeobuf values ([#684](https://github.com/honua-io/honua-sdk-python/issues/684)) ([cf08282](https://github.com/honua-io/honua-sdk-python/commit/cf082826f4f267a9b89fea7f9b180b739c8a9eca))
* **sdk:** report every queued edit that a push left unapplied ([#635](https://github.com/honua-io/honua-sdk-python/issues/635)) ([efb448c](https://github.com/honua-io/honua-sdk-python/commit/efb448c855572663d6d8d24237d9d37301207681))
* **sdk:** report JSON that is nested too deeply as a response error ([6e284e4](https://github.com/honua-io/honua-sdk-python/commit/6e284e4974768bb22d59f255ad9f1270464d10d1)), closes [#661](https://github.com/honua-io/honua-sdk-python/issues/661)
* **sdk:** report lost gRPC replies, refuse unknown conflict handling and retry batched OData reads ([#636](https://github.com/honua-io/honua-sdk-python/issues/636)) ([9a20023](https://github.com/honua-io/honua-sdk-python/commit/9a20023cf8e978b1686c37bfca62342170d7b96a))
* **sdk:** report rows cut off at a limit and retry only with a real idempotency key ([#553](https://github.com/honua-io/honua-sdk-python/issues/553), [#554](https://github.com/honua-io/honua-sdk-python/issues/554)) ([ac779bd](https://github.com/honua-io/honua-sdk-python/commit/ac779bd45e8212d64aa807ca5ea06884272dc9fa))
* **sdk:** report the system and decode the overviews that a COG states ([7be0795](https://github.com/honua-io/honua-sdk-python/commit/7be079597f6764fe08aa72c1ba40777c0423654d))
* **sdk:** report what the server answered in admin, style, record and process calls ([#656](https://github.com/honua-io/honua-sdk-python/issues/656)) ([c7564ad](https://github.com/honua-io/honua-sdk-python/commit/c7564ad7f6741538b3160a57f796a4348c91c22f))
* **sdk:** retry a posted H3 query like other reads ([#580](https://github.com/honua-io/honua-sdk-python/issues/580)) ([53178c8](https://github.com/honua-io/honua-sdk-python/commit/53178c8157032bc3df1c910a9c9b0c9d4a10e542))
* **sdk:** retry export downloads from another origin over the caller's routes ([#646](https://github.com/honua-io/honua-sdk-python/issues/646)) ([01b99a9](https://github.com/honua-io/honua-sdk-python/commit/01b99a9b9a5c70b8442f03b39e6d235fcd3df153))
* **sdk:** return a table for every statistics answer and page JSON groups in order ([#611](https://github.com/honua-io/honua-sdk-python/issues/611)) ([40bdf70](https://github.com/honua-io/honua-sdk-python/commit/40bdf70561b080c99a14a258a69f0085a64a84fb))
* **sdk:** return no rows for an empty area of an indexed FlatGeobuf file ([#625](https://github.com/honua-io/honua-sdk-python/issues/625)) ([ec043ec](https://github.com/honua-io/honua-sdk-python/commit/ec043ec7d210d96b7a9b75dcac4465c5446c1f6f))
* **sdk:** return the answer of a process run that is not JSON ([#656](https://github.com/honua-io/honua-sdk-python/issues/656)) ([7919fbf](https://github.com/honua-io/honua-sdk-python/commit/7919fbf601cfbda32ed0852a2830838fa3cd7a8c))
* **sdk:** return the same query result over every protocol ([#555](https://github.com/honua-io/honua-sdk-python/issues/555)) ([9ef5afb](https://github.com/honua-io/honua-sdk-python/commit/9ef5afb7961d32b4bde851dcba88ccca90e47748))
* **sdk:** run the shared agent tool cases ([#566](https://github.com/honua-io/honua-sdk-python/issues/566)) ([6009416](https://github.com/honua-io/honua-sdk-python/commit/60094169589ca70b452385618947d6783ee5ab20))
* **sdk:** say why a push with manual review needs a pull first ([#670](https://github.com/honua-io/honua-sdk-python/issues/670)) ([b18b4c3](https://github.com/honua-io/honua-sdk-python/commit/b18b4c351ca7e19ea6e1d1e781aa09c7f1e727dd))
* **sdk:** select the ids given as a set, one number or text, and refuse the rest ([#578](https://github.com/honua-io/honua-sdk-python/issues/578)) ([90fd2ac](https://github.com/honua-io/honua-sdk-python/commit/90fd2ac4feb63b76b4c6f401b43d5117534a3bb2))
* **sdk:** send credentials only to the configured origin and over https, and print none ([#676](https://github.com/honua-io/honua-sdk-python/issues/676)) ([f521aa5](https://github.com/honua-io/honua-sdk-python/commit/f521aa5eb6a0b5f933ab8870490b237ba3de082f))
* **sdk:** send every part of a spatial filter over gRPC ([#664](https://github.com/honua-io/honua-sdk-python/issues/664), [#669](https://github.com/honua-io/honua-sdk-python/issues/669)) ([0be5c8c](https://github.com/honua-io/honua-sdk-python/commit/0be5c8cf45dab6af98708c774adc8e61635432a5)), closes [#668](https://github.com/honua-io/honua-sdk-python/issues/668)
* **sdk:** send exactly one valid Content-Crs header and explain the refusal of rotated rasters ([#623](https://github.com/honua-io/honua-sdk-python/issues/623)) ([e9d5077](https://github.com/honua-io/honua-sdk-python/commit/e9d50772f2f46a1354ff24abafda22d1f112a4f8))
* **sdk:** send extra gRPC metadata only to the configured origin ([#637](https://github.com/honua-io/honua-sdk-python/issues/637)) ([06ced11](https://github.com/honua-io/honua-sdk-python/commit/06ced111c0868caebc4a2856f2874146cdba4728))
* **sdk:** send geoprocessing requests that the server accepts, in the coordinate system they are in ([88bb855](https://github.com/honua-io/honua-sdk-python/commit/88bb8553d1f2a56f7ec90c4fe0ee4773af08b1eb))
* **sdk:** send gRPC calls under the path of the base URL ([#627](https://github.com/honua-io/honua-sdk-python/issues/627)) ([c52bd46](https://github.com/honua-io/honua-sdk-python/commit/c52bd46a1150788998f69df695d74b23981adb4f))
* **sdk:** send realtime and MCP credentials to the configured origin only ([#676](https://github.com/honua-io/honua-sdk-python/issues/676)) ([65ae7a7](https://github.com/honua-io/honua-sdk-python/commit/65ae7a787f2b1b48f3a347385e82430bae0058e5))
* **sdk:** send the coordinate system of an OGC write in Content-Crs ([#608](https://github.com/honua-io/honua-sdk-python/issues/608)) ([a1a0e76](https://github.com/honua-io/honua-sdk-python/commit/a1a0e76a9895f0b2ecbb09ea0b479527354a2a3f))
* **sdk:** set an offline edit aside only when the server names it ([#554](https://github.com/honua-io/honua-sdk-python/issues/554)) ([7ab3eef](https://github.com/honua-io/honua-sdk-python/commit/7ab3eefbdc484fc538d49d90977cf7b993144b97))
* **sdk:** show both sides of a replica conflict and keep the chosen one ([#626](https://github.com/honua-io/honua-sdk-python/issues/626)) ([3f7b7aa](https://github.com/honua-io/honua-sdk-python/commit/3f7b7aa8e545c50a448c65416b56017de385e8f5))
* **sdk:** show the edits that the server applied in the local copy of a replica ([#626](https://github.com/honua-io/honua-sdk-python/issues/626)) ([6a13fda](https://github.com/honua-io/honua-sdk-python/commit/6a13fda049bca6c775b24bfb27d1d18b8e608d2a))
* **sdk:** singleflight auth refresh, anyio retry/wait, and mid-event SSE EOF ([6340e2d](https://github.com/honua-io/honua-sdk-python/commit/6340e2d168fe71b66d0ea5c53249bac84d179321))
* **sdk:** singleflight auth refresh, anyio retry/wait, and mid-event SSE EOF ([99544fa](https://github.com/honua-io/honua-sdk-python/commit/99544fac77432fc6bdbe7d19360a669b422d42fe))
* **sdk:** split an offline upload that exceeds the server's edit limit ([#594](https://github.com/honua-io/honua-sdk-python/issues/594)) ([03c356c](https://github.com/honua-io/honua-sdk-python/commit/03c356c4429afc2662c7f80ae6834bfd7b163818))
* **sdk:** split long id lists in gRPC Arrow reads, accept any stream limit and release the connection ([#627](https://github.com/honua-io/honua-sdk-python/issues/627)) ([d35f2f9](https://github.com/honua-io/honua-sdk-python/commit/d35f2f91e5fd9741f9ce821cb7a7c5a6b4983044))
* **sdk:** split the nodata lookup and update the vulnerable Arrow pin ([1692f48](https://github.com/honua-io/honua-sdk-python/commit/1692f483fe9740a7a11f71c20af1cc73444c0012))
* **sdk:** state when a refused OData batch read may be repeated ([#629](https://github.com/honua-io/honua-sdk-python/issues/629)) ([69b1f72](https://github.com/honua-io/honua-sdk-python/commit/69b1f72bb1d2ac1c49836716a464b11a089f8b24))
* **sdk:** stop a paged OData read at the caller's top ([#610](https://github.com/honua-io/honua-sdk-python/issues/610)) ([180a999](https://github.com/honua-io/honua-sdk-python/commit/180a999289251cd157189d86364aa6ca4cb1a091))
* **sdk:** store numpy times as times, and refuse latitude and longitude columns for an unknown system ([#657](https://github.com/honua-io/honua-sdk-python/issues/657), [#662](https://github.com/honua-io/honua-sdk-python/issues/662)) ([ce69f8f](https://github.com/honua-io/honua-sdk-python/commit/ce69f8f3045c6104e8a57010ce0b4a8f6ca54620))
* **sdk:** stream over gRPC up to a limit above the server's page maximum ([#609](https://github.com/honua-io/honua-sdk-python/issues/609)) ([5a925f5](https://github.com/honua-io/honua-sdk-python/commit/5a925f5871d40777aad0324ec9212dab6df84737))
* **sdk:** tell feature data in a request body from a credential ([#696](https://github.com/honua-io/honua-sdk-python/issues/696)) ([402b3b1](https://github.com/honua-io/honua-sdk-python/commit/402b3b1c6bb96a0b7b26b8d35aa706c250c9ba3f))
* **sdk:** tell holes from parts by where they lie, not by their direction ([#664](https://github.com/honua-io/honua-sdk-python/issues/664), [#669](https://github.com/honua-io/honua-sdk-python/issues/669)) ([207c753](https://github.com/honua-io/honua-sdk-python/commit/207c75369f2bdae587f11892525e3c053bab77f9))
* **sdk:** tell OData rows apart when their entity id is null ([#585](https://github.com/honua-io/honua-sdk-python/issues/585)) ([3db302a](https://github.com/honua-io/honua-sdk-python/commit/3db302ae3d2a4ce41bbca7d12c449d20e3c4c413))
* **sdk:** test the agent adapters on the frameworks they support ([#559](https://github.com/honua-io/honua-sdk-python/issues/559)) ([cdd5f80](https://github.com/honua-io/honua-sdk-python/commit/cdd5f800bfca04f4d787ae1247c9886a6ae052e6))
* **sdk:** treat a media type with q=0 as refused ([#603](https://github.com/honua-io/honua-sdk-python/issues/603)) ([b783b4c](https://github.com/honua-io/honua-sdk-python/commit/b783b4cd994ead8593c29d7c5af8400ece723243))
* **sdk:** treat a refused baseline after a finished one as refused ([#675](https://github.com/honua-io/honua-sdk-python/issues/675)) ([d4ab325](https://github.com/honua-io/honua-sdk-python/commit/d4ab3252dbb0b6152dcc8d949153c201714373f2))
* **sdk:** use the proxy of the environment in diagnostics and print large answers as their size ([#695](https://github.com/honua-io/honua-sdk-python/issues/695)) ([4909512](https://github.com/honua-io/honua-sdk-python/commit/4909512615299457700c8aea40fad9f8bc6f9d18))
* **sdk:** use the proxy that the environment names ([#646](https://github.com/honua-io/honua-sdk-python/issues/646)) ([2f73cf0](https://github.com/honua-io/honua-sdk-python/commit/2f73cf0ca29c088ca93fedff13f5eb86b06e0479))
* **sdk:** watch a gRPC stream with one thread and name a timeout that races a message ([#667](https://github.com/honua-io/honua-sdk-python/issues/667)) ([1ebb6e3](https://github.com/honua-io/honua-sdk-python/commit/1ebb6e314ef565cd444d76da517259429a8c1dc7))
* **sdk:** withdraw an upload whose feature another user has changed ([#670](https://github.com/honua-io/honua-sdk-python/issues/670)) ([e055d99](https://github.com/honua-io/honua-sdk-python/commit/e055d99182826c53b1ab608ee78a8e75eaa37478))
* **sdk:** write a geometry only with a code that the server reads ([6800869](https://github.com/honua-io/honua-sdk-python/commit/68008693ec52c76bc3db9de4f0e89efc0b39b688))
* **sdk:** write an empty date in a data frame as null ([#666](https://github.com/honua-io/honua-sdk-python/issues/666)) ([92e2a5e](https://github.com/honua-io/honua-sdk-python/commit/92e2a5ec5809904c648877f1a7c1960f640442a4))
* **sdk:** write dates in edits, explain filters that are too long and release dropped gRPC clients ([#645](https://github.com/honua-io/honua-sdk-python/issues/645)) ([5f48b9f](https://github.com/honua-io/honua-sdk-python/commit/5f48b9f9465de9249b52a0762a12d7cb5a7d99d1))
* **sdk:** write features in the coordinate system they were read in ([9b26a49](https://github.com/honua-io/honua-sdk-python/commit/9b26a493821c48e50f1d1eb9767244c19e4d1292))
* **sdk:** write local files in the coordinate system and with the values of the features ([#657](https://github.com/honua-io/honua-sdk-python/issues/657), [#662](https://github.com/honua-io/honua-sdk-python/issues/662), [#663](https://github.com/honua-io/honua-sdk-python/issues/663)) ([04f0d05](https://github.com/honua-io/honua-sdk-python/commit/04f0d05a6417db56a29bae267d25160b4260bd4e))
* **sdk:** write the decimals of a data frame without rounding them ([#694](https://github.com/honua-io/honua-sdk-python/issues/694)) ([bd6de9d](https://github.com/honua-io/honua-sdk-python/commit/bd6de9d140bbefa6c9f9de6fd1de1bcbd4b1d313))
* **sdk:** write the system that a replaced geometry names, on every read path ([feb2f71](https://github.com/honua-io/honua-sdk-python/commit/feb2f719e7109883824e288d96532dc7deae25e4)), closes [#665](https://github.com/honua-io/honua-sdk-python/issues/665) [#671](https://github.com/honua-io/honua-sdk-python/issues/671)


### Performance

* **sdk:** read a process filter with many brackets in linear time ([#693](https://github.com/honua-io/honua-sdk-python/issues/693)) ([eb85352](https://github.com/honua-io/honua-sdk-python/commit/eb853527e344ec0c588fd41d2fa96c48a261c70c))


### Documentation

* align capability claims, maturity labels, and changelog examples ([f6e6ef1](https://github.com/honua-io/honua-sdk-python/commit/f6e6ef13c47841e05b964f5cd38d01abc225c542))
* align capability claims, maturity labels, and changelog examples ([784d7da](https://github.com/honua-io/honua-sdk-python/commit/784d7dab5fd2254b44ce412014c0dbd8c2477dbf))
* refresh companion repo, agent-tools, and JS gRPC-Web references ([9349677](https://github.com/honua-io/honua-sdk-python/commit/9349677646aa3aa7f59fdaee48c46eee62e6aa21))
* refresh companion repo, agent-tools, and JS gRPC-Web references ([596c6dc](https://github.com/honua-io/honua-sdk-python/commit/596c6dcd6851cb8ca3639860908cf0ee772827d3))
* **sdk:** correct inaccurate per-call claims and historical docstring wording ([3b4ebfa](https://github.com/honua-io/honua-sdk-python/commit/3b4ebfa58a50237c852c1a1042aec8a9141bb5cc))
* **sdk:** correct inaccurate per-call claims and historical docstring wording ([8a24127](https://github.com/honua-io/honua-sdk-python/commit/8a24127df09a98f26b8604ca2c67d1203fca264b))
* **sdk:** describe a lost replica position in the present tense ([#613](https://github.com/honua-io/honua-sdk-python/issues/613)) ([6324c6c](https://github.com/honua-io/honua-sdk-python/commit/6324c6c5172b742e6d37f1c3f43595ddcb85f6d2))
* **sdk:** say when a download opens a conflict ([#670](https://github.com/honua-io/honua-sdk-python/issues/670)) ([3c3e157](https://github.com/honua-io/honua-sdk-python/commit/3c3e157065b27a4bc50f5e0fa3457b5ec0acfbca))
* **skills:** add draft starter skills and loopback cold-eval test ([3b1650b](https://github.com/honua-io/honua-sdk-python/commit/3b1650b8483be69498045558850c104e3fce3013))
* **skills:** add draft starter skills and loopback cold-eval test ([f86b57e](https://github.com/honua-io/honua-sdk-python/commit/f86b57ef93c7ed048da595806e1f6470bc9aa635))
* type-check every Python example against the installed packages ([#560](https://github.com/honua-io/honua-sdk-python/issues/560)) ([a0f7269](https://github.com/honua-io/honua-sdk-python/commit/a0f7269b0f6db02ac4df64143b67cdf6a97cb5dd))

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
