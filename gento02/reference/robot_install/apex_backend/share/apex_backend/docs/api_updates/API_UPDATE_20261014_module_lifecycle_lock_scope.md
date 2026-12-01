# API Update: Module Lifecycle Lock Scope

- Document version: 1.1
- Date: 2026-10-14
- Applicable software: Core 1.1.7.1, Backend source repair after `7c10c326d18d842afbcf6646d2fecbff5f6e8c48`; API v1, existing request/response schemas unchanged.
- Base contract: [../API.md](../API.md).
- Implementation status: source implemented and isolated tests executed. The release checkpoint records the exact formal artifact deployment and original UI acceptance for each release; isolated timings are not live hardware timings.

## Change summary and compatibility

Systemd manifest lifecycle commands serialize on a lock for the actual unit. They no longer hold the shared Compose writer lock while waiting for systemd. This prevents a cycle when the Tool unit calls legacy apexctl, which legitimately acquires that writer lock itself. Aliases of the same unit remain serialized. Manifest Compose writers and legacy apexctl retain the shared writer lock. Status/health/log operations remain free of lifecycle locks.

Routes, authentication, bodies, success/error schemas and WebSocket frames are unchanged. No asynchronous job API, early success, synthetic state, heartbeat or required frontend upgrade is introduced. Real unit/container startup, health checks and graceful shutdown/finalization still complete before their existing successful operation returns. No shutdown timeout or recording behavior is shortened. There is no promise that every hardware operation completes in one second.

## Common protocol

Authentication remains the existing trusted-LAN module API, with no new token/cookie requirement. No new application header is required. HTTP responses use `application/json`. POST lifecycle actions have no request body; the existing client may send `Content-Type: application/json` without a body. WebSocket uses the standard Upgrade/Connection/Sec-WebSocket headers and JSON text frames.

Path parameter `module_id`: registered module identifier, e.g. `camera`, `robot`, `teleop`, `tool`, `dnsmasq`. Unknown identifiers remain errors. Logging never starts a module.

## POST `/api/v1/modules/{module_id}/start`, `/stop`, `/restart`

Purpose: synchronously execute the specified lifecycle action and return the actual status query. Request schema: no body, no query parameters. Examples:

```http
POST /api/v1/modules/tool/start
POST /api/v1/modules/tool/stop
POST /api/v1/modules/tool/restart
```

Success: HTTP 200, existing envelope `{"ok":true,"data":{"action":string,"module":string,"service":string,"status":ModuleStatus}}`. `action` is the requested action; `module` is the path identifier. ModuleStatus is the existing status object with module identity, `state`, `active_state`, `sub_state`, `result`, `healthy`, `error` and available executor/container detail. Success means the underlying command succeeded; the returned status is observed, not fabricated from the requested action.

```json
{"ok":true,"data":{"action":"start","module":"tool","service":"apex-tool-overlay.service","status":{"id":"tool","service":"apex-tool-overlay.service","state":"running","active_state":"active","sub_state":"exited","result":"success","healthy":true,"error":false}}}
```

Compatibility service aliases and additional status fields retain their current platform-specific values. The example abbreviates that existing object.

Errors: unknown module HTTP 404 `{"detail":"\"Unknown module 'unknown'\""}`; actual lifecycle failure HTTP 500, e.g. `{"detail":"ERROR: Failed to start unit"}`; Teleop Start/Restart prerequisite failure HTTP 409 with the existing detail object, e.g. `{"detail":{"message":"Teleop start rejected","reason":"Robot Control must be active"}}`. There is no new fixed error code. Actual executor diagnostics continue to propagate.

Timing: synchronous. Existing host-control lifecycle timeout remains 70 seconds for Start/Stop and 90 seconds for Restart; systemd executor limits remain 45 seconds for Start/Stop and 60 seconds for Restart. Waiting for a conflicting command on the same unit can still consume the caller's timeout. Independent systemd units do not wait behind the shared Compose writer lock. Actual legacy Compose health readiness and Robot graceful recording shutdown retain existing limits; no caller may assume a fixed completion time.

## GET `/api/v1/modules/{module_id}/status` and GET `/api/v1/modules`

Purpose: observe a module or all registered modules. Request: no body or query parameters; example `GET /api/v1/modules/tool/status`. Success HTTP 200: respectively `{"ok":true,"data":ModuleStatus}` and `{"ok":true,"data":ModuleStatus[]}`.

```json
{"ok":true,"data":{"id":"tool","service":"apex-tool-overlay.service","state":"stopped","active_state":"inactive","sub_state":"dead","result":"success","healthy":false,"error":false}}
```

Existing status detail fields remain available. Unknown individual module returns HTTP 404; executor/control failures retain existing errors or the existing `control-error` status diagnostics. Reads do not acquire lifecycle locks. Queries remain synchronous; the existing host-control status timeout is 25 seconds. Listing still queries registered modules in its existing order; this repair does not introduce a status cache or assert a measured all-module latency.

## GET `/api/v1/modules/{module_id}/logs?lines=200`

Purpose: bounded real log snapshot. Query `lines`: integer 1–2000, default 200; no body. Success HTTP 200:

```json
{"ok":true,"data":{"module":"tool","service":"apex-tool-overlay.service","lines":200,"logs":["actual device log line"]}}
```

Unknown module HTTP 404, invalid lines HTTP 422 with FastAPI validation detail, actual executor failure HTTP 500 `{"detail":"permission denied accessing Docker socket"}`. Logging remains synchronous with its existing host-control timeout 30 seconds. Existing stdout/stderr preservation and confirmed absent-container semantics remain unchanged. No lifecycle lock is acquired.

## WS `/ws/v1/modules` and `/ws/v1/logs/{module_id}`

Purpose: original status updates and original real log stream; no body/query parameters. Handshake HTTP 101, then unchanged JSON frames:

```json
{"type":"module_status","data":[{"id":"tool","active_state":"active","state":"running"}]}
{"type":"log","module":"tool","service":"apex-tool-overlay.service","line":"actual device log line"}
```

Status elements use the full existing ModuleStatus schema; examples abbreviate it. Status push remains a query followed by the existing one-second sleep, so this repair does not guarantee a one-second maximum status delay. Existing log errors use `{"type":"error","message":"actual executor error"}` and close 1011; unknown log module closes 1008 with its existing error frame. Absent legacy containers stay connected/idle; same-ID restart and new-ID replacement follow actual logs. Disconnect cleanup is unchanged. Clients reconnect using the existing URL/protocol after network loss; no new heartbeat is required. Original UI's idle Connecting/WAITING display remains a separate display behavior.

## Verification notes

Actual deployed Tool logs show repeated 45-second systemctl timeouts before inner Compose starts/stops. A local real-systemd fixture with no devices/network reproduces the writer-lock cycle for Start and Stop using a shortened one-second test watchdog, then measures the corrected source on the same fixture. Real process lock tests verify same-unit alias serialization, independent units/read paths, retained Compose writer serialization and unchanged failure/status semantics. No real module is started/stopped by the CLI. Live before/after UI timings require authorized deployment and onsite retest and are recorded in that release checkpoint; no five-module fixed delay or p95 is claimed.
