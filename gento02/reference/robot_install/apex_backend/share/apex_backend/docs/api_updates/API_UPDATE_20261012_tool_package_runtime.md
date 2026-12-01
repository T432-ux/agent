# API update: Tool package Runtime integration

Document version: 1.0. Date: 2026-10-12. Applicable software: corrected
Core 1.1.7.1 source and non-formal Tool 2.0.0 candidate; API v1; module YAML
schema 1; Runtime metadata schema 4; Common Runtime 1.0.3/humble-r2; SDK4.7.1/ABI4.7.
Base: [../API.md](../API.md).

## Implemented change and compatibility

Tool delivery now supplies a generic module manifest for apex-tool-overlay.service.
Its systemd facade delegates to the existing Common Compose Tool slot, avoiding
recursive manifest dispatch. ROS/Python execution and Wuji wheel setup use the
validated immutable Common Runtime, including on Ubuntu24/Jazzy hosts. No separate
Tool Runtime, host Humble installation or actuator health claim is supported.
Routes, requests, authentication and envelopes stay unchanged. Tool status now
uses manifest-backed normalization. Clients should use state, and tolerate
healthy=null. Old Tool packages require replacement by a USER-built corrected
artifact after independent dual-platform staging validation. Formal release and
physical Tool acceptance remain unexecuted.

## Common request and response contract

Authentication: no added token/cookie requirement for these trusted-LAN module
endpoints. Headers: none required; Accept: application/json optional. Success
content type: application/json. Bodyless requests have no Content-Type requirement.
Path module_id=tool (registered lowercase module name); no other path parameters.
Query: none except logs lines (integer 1..2000, default200). Request schema: no
body; example GET /api/v1/modules/tool/status or POST /api/v1/modules/tool/stop.

| Method/path | Purpose | Success status/schema |
|---|---|---|
| GET /api/v1/modules | List registered module status | 200, {ok:true,data:ModuleStatus[]} |
| GET /api/v1/modules/tool/status | Read lifecycle status | 200, {ok:true,data:ModuleStatus} |
| GET /api/v1/modules/tool/health | Read health independently | 200, {ok:true,data:ModuleHealth} |
| GET /api/v1/modules/tool/logs?lines=200 | Read bounded facade journal | 200, {ok:true,data:{module,service,lines,logs:string[]}} |
| POST /api/v1/modules/tool/start | Start facade/Common Tool slot | 200, {ok:true,data:{action,module,service,status:ModuleStatus}} |
| POST /api/v1/modules/tool/stop | Stop facade/Common Tool slot | same schema, action=stop |
| POST /api/v1/modules/tool/restart | Restart facade/Common Tool slot | same schema, action=restart |

ModuleStatus: id/name/service/state/active_state/runtime/runtime_service strings,
healthy nullable boolean, error boolean, with existing diagnostic fields. Lifecycle
state enum: not_installed,disabled,stopped,starting,running,stopping,degraded,failed,unknown.
Example status success:
```json
{"ok":true,"data":{"id":"tool","name":"Tool","service":"apex-tool-overlay.service","state":"stopped","active_state":"inactive","healthy":null,"error":false,"runtime":"systemd","runtime_service":"apex-tool-overlay.service"}}
```
List example uses the same object inside data:[...]. Action example:
```json
{"ok":true,"data":{"action":"stop","module":"tool","service":"apex-tool-overlay.service","status":{"id":"tool","state":"stopped","healthy":null,"runtime":"systemd"}}}
```
Health schema: module/process_state/state strings, healthy nullable boolean,
optional message. Health states healthy,unhealthy,unknown,disabled. Example:
```json
{"ok":true,"data":{"module":"tool","process_state":"stopped","state":"unknown","healthy":null,"message":"No health check configured"}}
```
Logs example:
```json
{"ok":true,"data":{"module":"tool","service":"apex-tool-overlay.service","lines":50,"logs":[]}}
```

## Errors and timing

404 unknown module: {"detail":"Unknown module 'x'"}. 422 invalid lines:
{"detail":[{"loc":["query","lines"],"msg":"Input should be greater than or equal to 1","type":"greater_than_equal"}]}.
500 executor/permission/timeout/invalid manifest: {"detail":"permission denied"}
(actual detail describes the failure). Existing Teleop409 guard is unaffected;
it is not a Tool-specific error. No new numeric error codes. Invalid manifest
or Runtime ABI fails closed; no fallback to host ROS.

All HTTP operations are synchronous. Status uses a15–25s internal control bound;
list clients should allow at least20s. Systemd start/stop45s, restart60s; journal
logs20s; health host-control40s. Set client timeouts above these bounds. No
asynchronous job or reconnect requirement is added. Existing WebSocket reconnect
contract unchanged. Facade running means lifecycle accepted, not actuator health.

## Verification notes

Task evidence records actual package installation and passive status/health
checks separately for Orin and N1100. Lifecycle start/restart is deliberately
not exercised: physical Tool operation is prohibited in this task. Non-actuating
container checks prove overlay discovery, ROS interfaces, Python and ELF closure.
No planned hardware behavior is represented as validated.
