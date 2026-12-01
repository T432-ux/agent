# API Update: Module Logs Before Container Creation

- Document version: 1.0
- Date: 2026-10-14
- Applicable software: Apex Core 1.1.7.1 with the Backend module log precreate fix
- API version: v1; module manifest schema: unchanged
- Base document: [../API.md](../API.md)
- Implementation: implemented for legacy Compose modules in this source. The same behavior for arbitrary manifest owned executors is unsupported by this update.

## Change summary and compatibility

Opening a log view before a legacy Compose container exists no longer exposes Docker's `No such container` message as a module error. A snapshot returns an empty list; a live subscription stays idle, then attaches when the container appears. When that container is recreated, the subscription attaches to its replacement. Log reads never start a module. The Start POST still reports the actual start operation's result independently.

Routes, request schemas, successful response schemas, and authentication are unchanged. Existing frontend clients need no change. A client may keep a log WebSocket open before Start and should use the Start POST response and module status endpoint to determine lifecycle outcome. A quiet log stream is not a Start success or failure signal. No migration is required.

## Shared protocol

- Authentication: unchanged trusted LAN module API; no new token, cookie, or header.
- Path parameter: `module_id` is a registered module name, for example `robot` or `teleop`.
- Unknown module: the existing unknown module handling remains in force.
- Requests do not create a container except the explicit Start POST.

## `GET /api/v1/modules/{module_id}/logs`

Purpose: read a bounded snapshot of module logs.

- Headers: none required. Request content type: no body. Success content type: `application/json`.
- Query: `lines` is optional, integer 1–2000, default 200.
- Example: `GET /api/v1/modules/teleop/logs?lines=50`.
- Success: HTTP 200, `{"ok":true,"data":{"module":string,"service":string,"lines":integer,"logs":string[]}}`. If the legacy Compose container is absent, `logs` is `[]`.

```json
{"ok":true,"data":{"module":"teleop","service":"apex-teleop.service","lines":50,"logs":[]}}
```

- Errors: invalid `lines` returns HTTP 422 with FastAPI validation `detail`; unknown module returns the existing module error response; a real Docker read failure while the same container exists remains an error. Example invalid query: `{"detail":[{"loc":["query","lines"],"msg":"Input should be greater than or equal to 1","type":"greater_than_equal"}]}`. The exact validation wording depends on the installed FastAPI/Pydantic version.
- Timing: synchronous bounded read; no wait for container creation. The existing host-control read timeout is 30 seconds.

## `WS /ws/v1/logs/{module_id}`

Purpose: stream current and future module log lines.

- Headers: normal WebSocket upgrade headers; no additional authentication header. Request body/content type: none. Response transport/content type: WebSocket JSON text frames.
- Path parameter: `module_id`, as above. No query parameters.
- Example connection: `ws://localhost:8080/ws/v1/logs/teleop`.
- Success: WebSocket upgrade (HTTP 101). For each log line, the existing frame schema applies:

```json
{"type":"log","module":"teleop","service":"apex-teleop.service","line":"teleop ready"}
```

- Container absent: no error frame or log frame is sent; the connection stays open. The server checks for container creation about once per second and attaches when it appears. On container recreation it attaches to the new container. A stopped container may leave the stream idle until replacement. Clients may reconnect normally after network loss; no new reconnect protocol is required.
- Errors: unknown module sends `{"type":"error","message":"\"Unknown module 'xxx'\""}` and closes with code 1008. A real host-control/log failure may send an error and close with code 1011; Docker's missing-container race is not treated as a module Start failure. No fixed client timeout is required for an idle stream.

## `POST /api/v1/modules/{module_id}/start`

Purpose: explicitly start a module. This endpoint is included to clarify result ownership; its existing contract is unchanged.

- Headers: none required. Request body/content type: none. Path parameter: `module_id`; no query parameters.
- Example: `POST /api/v1/modules/teleop/start`.
- Success: HTTP 200 with existing `{"ok":true,"data":{"action":"start","module":"teleop","service":"apex-teleop.service","status":{...}}}` schema. Example minimal excerpt:

```json
{"ok":true,"data":{"action":"start","module":"teleop","service":"apex-teleop.service","status":{"state":"running","healthy":true}}}
```

- Errors: unknown module is HTTP 404; Teleop Robot prerequisite rejection is HTTP 409; an actual start-operation failure is HTTP 500 with the existing module action handler. An actual start failure is not hidden by the log fix. Example actual start failure: `{"detail":"start failed"}`.
- Timing: synchronous start operation with the existing host-control timeout (70 seconds); log subscription does not delay or replace the response.

## Verification

Focused tests cover absent container snapshot/stream, appearance and recreation, existing container logs, and independent Start success/failure. Live validation must avoid physically starting Robot or Teleop solely to test this contract.
