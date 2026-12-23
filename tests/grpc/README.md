Run the gRPC interoperability regression against the server pinned in
`conformance/server-pin.json`:

```sh
python3 -m pytest tests/grpc -q --run-integration
```

The fixture starts the server with `conformance/start-server.sh`, in its own
Compose project and on a free loopback port, and removes the containers and
volumes when it ends. Docker, git, curl, jq and network access to the pinned
image and revision are required. Server output is kept in `server.log` in
pytest's temporary directory.

Four cases cover synchronous and asynchronous unary queries and streams,
including pagination, response metadata, attributes and geometry. There is no
local Python service implementation or mock transport. The normal local suite
leaves this live module out; a run that asks for it fails on infrastructure
errors instead of skipping cases.
