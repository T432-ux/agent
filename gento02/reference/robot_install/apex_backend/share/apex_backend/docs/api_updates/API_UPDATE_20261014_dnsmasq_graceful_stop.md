# API Update: dnsmasq graceful stop

- Document version: 1.0
- Date: 2026-10-14
- Software: Core 1.1.7.1 / Backend source after cd8387c; API v1, unchanged schemas.
- Base document: [../API.md](../API.md).
- Status: implemented source; release checkpoint records formal package installation and original UI acceptance separately.

## Change, compatibility and migration

dnsmasq now receives SIGTERM on Compose Stop/Restart, overriding the common ROS SIGINT signal. In the deployed Runtime dnsmasq 2.91, SIGINT produces exit code 5 and therefore the existing truthful status mapper returns failed; SIGTERM completes normal shutdown with exit code 0. No status mapping, success fabrication, asynchronous operation or shortened timeout is introduced. Other ROS modules retain SIGINT and existing grace periods, including Robot's 60 seconds. Camera recording/finalize paths are unchanged.

No frontend upgrade is required. Routes, request bodies, response envelopes, authentication and WebSocket frame structure remain unchanged. Install the new Core through the supported package workflow to publish the updated Compose template; an existing container must be created/reconciled with the new template before its StopSignal changes. Loading a Runtime image alone does not change a container's configured signal. Do not manually edit container state or suppress nonzero exits.

## Protocol

Authentication: existing trusted-LAN module API, no new token/cookie requirement. HTTP responses use application/json. Lifecycle POST requests have no body; existing Content-Type: application/json headers remain accepted. No required application headers, query parameters or new error codes. WebSocket uses standard Upgrade, Connection and Sec-WebSocket headers; frames are JSON text.

Path parameter module_id: registered module identifier; this change affects dnsmasq. Unknown identifiers remain 404. Examples below use dnsmasq explicitly.

## POST /api/v1/modules/dnsmasq/start, /stop, /restart

Purpose: synchronously perform the existing lifecycle action and return observed module status. Request schema: no body, no query parameters. Examples:

```http
POST /api/v1/modules/dnsmasq/start
POST /api/v1/modules/dnsmasq/stop
POST /api/v1/modules/dnsmasq/restart
```

HTTP 200 schema: {ok: true, data: {action: string, module: string, service: string, status: ModuleStatus}}. action equals start/stop/restart; module is dnsmasq; service is apex-dnsmasq.service. ModuleStatus retains id/name/description/service, state, load_state/unit_file_state/active_state/sub_state/result, exec_main_pid/exec_main_status, fragment_path, timestamps, healthy/error/runtime/runtime_service, and existing container_name/container_health fields. Runtime-specific additional detail remains unchanged. Abbreviated normal Stop example:

```json
{"ok":true,"data":{"action":"stop","module":"dnsmasq","service":"apex-dnsmasq.service","status":{"id":"dnsmasq","state":"stopped","active_state":"inactive","sub_state":"exited","result":"success","exec_main_status":0,"healthy":false,"error":false}}}
```

Start/Restart success returns the observed running/healthy state after existing readiness checks. Stop success means the actual stop command completed; an unrelated abnormal process exit is still reported by the returned status, never normalized to stopped. HTTP 500 preserves real executor errors, e.g. {"detail":"permission denied accessing Docker socket"}; unknown module routes return HTTP 404, e.g. {"detail":"\"Unknown module 'unknown'\""}. No new fixed error code.

Timing: synchronous. Existing host-control Start/Stop timeout 70 seconds and Restart timeout 90 seconds remain. Compose writers retain their shared exclusion lock, so concurrent module actions can queue. Existing Compose Stop waits up to its configured grace period (default timeout remains unchanged for dnsmasq); no kill -9, zero timeout or early successful response. Clients should keep existing HTTP timeout handling and inspect returned actual status.

## GET /api/v1/modules/dnsmasq/status and GET /api/v1/modules

Purpose: observe one module or all modules. No request body/query parameters or application headers. HTTP 200 schemas respectively {ok:true,data:ModuleStatus} and {ok:true,data:ModuleStatus[]}. Example:

```json
{"ok":true,"data":{"id":"dnsmasq","state":"stopped","active_state":"inactive","sub_state":"exited","result":"success","exec_main_status":0,"healthy":false,"error":false}}
```

Unknown module HTTP 404 as above; actual status failure preserves existing HTTP 500 diagnostics. These reads do not acquire the lifecycle writer lock. There is no artificial stopped/running cache.

## WS /ws/v1/modules

Purpose: original UI's observed module states. No body/path/query parameters. Successful handshake HTTP 101; unchanged frames contain full existing ModuleStatus objects:

```json
{"type":"module_status","data":[{"id":"dnsmasq","state":"stopped","exec_main_status":0,"healthy":false,"error":false}]}
```

Example abbreviates the other modules and status fields. The existing status query followed by one-second sleep remains; there is no fixed one-second maximum delay guarantee. Clients reconnect through the same URL/protocol after network loss. No heartbeat or new client-required protocol is added. Existing log GET/WS routes and error/close semantics are unaffected.

## Verification

Both Compose templates are resolved with YAML merge semantics to verify dnsmasq SIGTERM, ROS SIGINT and unchanged Robot grace. In an existing Runtime isolation with no network, devices or host mounts and DNS/DHCP disabled, actual dnsmasq reproduces SIGINT exit5 versus SIGTERM exit0. Release checks must verify the formal Deb's template, installed template and actual container Config.StopSignal. The user performs real original UI Start/Stop; the CLI observes HTTP, container exit and status frames. Source or isolated checks alone are not marked live UI PASS. No Camera/Tool/Runtime rebuild or frontend change is required.
