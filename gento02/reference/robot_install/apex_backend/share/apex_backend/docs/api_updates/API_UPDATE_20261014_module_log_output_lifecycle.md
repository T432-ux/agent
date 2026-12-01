# API Update: Module Log Output and Lifecycle

- Document version: 1.1
- Date: 2026-10-14
- Applicable software: Apex Core 1.1.7.1 with the targeted Backend repair after baseline Backend `2658889d21e5b599570c77cce4d5a35d6bdbbe82`
- API version: v1; request and response schema versions unchanged
- Base document: [../API.md](../API.md)
- Status: implemented and verified by targeted source tests. Formal package deployment and original UI acceptance are recorded separately in the release checkpoint; source test success alone does not establish deployed acceptance.

## Change summary

Legacy Compose log snapshots and live streams now include both application stdout and stderr. Absent containers remain idle without container creation. Same-ID stop/start and new-ID replacement both resume log following. Real Docker permission/daemon failures remain errors. Client disconnect cancels the Backend subscription and terminates its host log process and children, including when no logs arrive.

Robot Start's shared-storage preflight skips redundant group/mode changes when the existing directory already meets the recording contract. Required repairs and failures still propagate; shared group, setgid, inherited ACL and no-world-write policies are retained.
The deployed host controller has `RestrictSUIDSGID=yes`; this blocks the old unconditional `chmod g+s` even on an already-valid directory. The repaired preflight passes under that same restriction. The service restriction is retained; missing SGID provisioning still requires the authorized package/storage setup context.

## Compatibility and migration

Routes, successful schemas, Start request, authentication, and WebSocket frame types are unchanged. No heartbeat or synthetic log frame is added. Start results come from the start operation, independently of log activity. This source repair does not fix the shipped frontend's connection indicator: its `onopen` only logs to the console, and its UI marks LIVE only after the first log frame, resetting to WAITING every five seconds. That idle display behavior is recorded separately; this Backend repair does not modify the original frontend or require a frontend upgrade. Real running-module log delivery must be verified using the original UI.

## Common protocol

- Authentication: unchanged trusted-LAN module API; no new token/cookie requirement.
- Headers: no application header required. HTTP actions have no body and need no Content-Type; responses are `application/json`. WebSocket uses standard upgrade headers and JSON text frames.
- Path parameter: `module_id`, a registered module such as `robot`, `teleop`, `camera`, `tool`, or `dnsmasq`.
- Lifecycle methods are explicitly invoked; requesting logs never creates/starts a container.

## GET `/api/v1/modules/{module_id}/logs`

Purpose: read a bounded log snapshot.

- Query: `lines`, optional integer 1–2000, default 200. No request body.
- Request example: `GET /api/v1/modules/robot/logs?lines=50`.
- Success: HTTP 200; schema `{"ok":true,"data":{"module":string,"service":string,"lines":integer,"logs":string[]}}`. The absent legacy container returns `logs:[]`. Application stdout and stderr are both ordinary entries.

```json
{"ok":true,"data":{"module":"robot","service":"apex-robot.service","lines":50,"logs":["REAL_STDOUT","REAL_STDERR"]}}
```

- Errors: unknown module HTTP 404 `{"detail":"\"Unknown module 'unknown'\""}`; invalid `lines` HTTP 422 with FastAPI `detail` validation array; Docker execution error HTTP 500 `{"detail":"permission denied accessing Docker socket"}`. Messages reflect the actual failed operation and are not fixed error codes.
- Timing: synchronous snapshot. Docker inspect timeout 10 seconds and snapshot command timeout 30 seconds; existing host request timeout 30 seconds remains. No wait for container creation.

## WS `/ws/v1/logs/{module_id}`

Purpose: follow the module's real log output.

- Path parameter: `module_id`. No query parameters or request body.
- Connection example: `ws://6.6.7.100:8080/ws/v1/logs/robot`.
- Success: HTTP 101 handshake, then zero or more JSON log frames with unchanged schema:

```json
{"type":"log","module":"robot","service":"apex-robot.service","line":"REAL_STDERR"}
```

- Runtime: absent container stays idle; creation, same-ID restart and new-ID replacement attach to actual logs. Both Docker output streams are forwarded. The first log frame is not a handshake acknowledgement; an idle connection is still connected. No client heartbeat or reconnect schema is introduced. On network loss, clients may reconnect using the existing URL.
- Errors: unknown module sends `{"type":"error","message":"\"Unknown module 'unknown'\""}` then closes 1008. Real log/host-control failures send `{"type":"error","message":"Cannot connect to Docker daemon"}` then close 1011; exact text comes from the operation. Missing-container races alone are retried and do not become fatal errors.
- Timing: asynchronous long-lived stream. Idle subscriptions have no timeout; container lookup polls about every 0.5 seconds, with each inspect bounded to 10 seconds. On client disconnect, the log process group is terminated, with a two-second grace before forced termination if needed.

## POST `/api/v1/modules/{module_id}/start`

Purpose: explicitly start a module and report the actual operation result.

- Path parameter: `module_id`. No query parameters or request body.
- Request example: `POST /api/v1/modules/robot/start`.
- Success: HTTP 200; schema `{"ok":true,"data":{"action":"start","module":string,"service":string,"status":ModuleStatus}}`. ModuleStatus retains its existing identity, runtime and lifecycle fields, including `id`, `service`, `state`, `active_state`, `sub_state`, `result`, `healthy`, `error`, and available container details.

```json
{"ok":true,"data":{"action":"start","module":"robot","service":"apex-robot.service","status":{"id":"robot","service":"apex-robot.service","state":"running","active_state":"active","sub_state":"running","result":"success","healthy":true,"error":false}}}
```

- Errors: unknown module HTTP 404; Teleop Robot prerequisite HTTP 409, for example `{"detail":{"message":"Teleop start rejected","reason":"Robot Control must be active"}}`; actual executor/storage failure HTTP 500, for example `{"detail":"chmod: changing permissions of '/home/nvidia/BAG_STORAGE': Operation not permitted"}`. Examples abbreviate available diagnostics; no error or success schema is changed.
- Timing: synchronous, existing host-control Start timeout 70 seconds. Logs hold no lifecycle lock and do not replace/delay the Start result. A failed required permission repair continues to fail explicitly.

## Verification

Opt-in local tests use unique Docker containers with network disabled, no devices, no physical module executor, and the real Backend/host-control transport. They check real stdout/stderr via GET and WebSocket, precreate attachment, same-ID restart, replacement, concurrent status/start, disconnect cleanup, and actual Start failure. Permission/daemon error fixtures check HTTP/WS error propagation. A disposable systemd unit reproduces the `RestrictSUIDSGID` failure and proves that the repaired helper succeeds under that same restriction; missing mode bits are repaired outside it. Production UI acceptance remains open until formal deployment and an original-UI retest; no physical acceptance is claimed by the isolated tests.
