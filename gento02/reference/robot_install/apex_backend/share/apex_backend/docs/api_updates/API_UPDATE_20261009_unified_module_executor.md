# API Update: Unified Module Executor

- Document version: 1.0
- Date: 2026-10-09
- Applicable software: Apex Core source after `TASK=APEXCTL_UNIFIED_MODULE_EXECUTOR`
- API version: `v1`
- Module manifest schema version: 1 (unversioned YAML baseline)
- Base document: [../API.md](../API.md)
- Implementation status: implemented in source and covered by mocked focused tests; no formal DEB,
  Runtime image, package installation, or production Camera manifest was built by this task

## Change summary

The existing generic module endpoints keep their methods and paths. Their implementation now routes
through `apexctl`, which selects a systemd or Docker Compose executor from the module-owned manifest.
Clients continue to use the module name and never select an execution backend.

`ModuleStatus` adds the primary normalized `state` field:

`not_installed | disabled | stopped | starting | running | stopping | degraded | failed | unknown`

This update also adds `GET /api/v1/modules/{module_id}/health`. Health is independent of lifecycle
state. A running process is not reported healthy unless its configured health implementation says so.

## Compatibility and migration

- Existing list, status, start, stop, restart, and logs paths are unchanged.
- Existing compatibility fields such as `service`, `active_state`, `sub_state`, `result`, `healthy`,
  `error`, `runtime`, and `runtime_service` remain present where previously returned.
- New clients should treat `state` as the primary lifecycle contract.
- For manifest-backed modules, status returns `healthy=null`; use the health endpoint instead.
- Existing modules with no manifest retain the fixed Compose/native compatibility path. Apex does not
  guess an execution backend for an ambiguous legacy entry.
- A module switches execution backend by replacing only its manifest `execution` block. No frontend
  route or request change is required.
- Module packages own concrete files under `/etc/apex/modules.d/`. This update does not install a
  production Camera or Tool manifest.

## Common protocol

- Authentication: unchanged from the base API. These lifecycle reads and actions add no new token or
  cookie requirement in the current trusted-LAN deployment model.
- Request content type: lifecycle actions have no body. `Content-Type` is therefore optional.
- Success content type: `application/json`.
- Success envelope: `{"ok":true,"data":...}`.
- Path parameter: `module_id` is a registered module name matching
  `^[a-z][a-z0-9_-]{0,63}$`.
- The public response does not require the client to understand systemd or Docker Compose.

Normalized execution mapping includes:

| Runtime state | `state` |
|---|---|
| systemd active | `running` |
| systemd inactive | `stopped` |
| systemd activating | `starting` |
| systemd deactivating | `stopping` |
| systemd failed | `failed` |
| Compose running | `running` |
| Compose created, or exited with code 0 | `stopped` |
| Compose exited with nonzero code, or dead | `failed` |
| Compose restarting/starting | `starting` |
| missing manifest runtime file/unit | `not_installed` or `unknown` with diagnostic detail |

Raw runtime values may appear under diagnostic fields, but are not the primary state contract.

## GET `/api/v1/modules`

Purpose: list registered modules with normalized lifecycle status.

- Headers: none required.
- Path/query parameters: none.
- Request body: none.
- Success: `200 OK`; `data` is `ModuleStatus[]`.

```json
{
  "ok": true,
  "data": [
    {
      "id": "camera",
      "name": "Camera",
      "service": "apex-camera.service",
      "state": "running",
      "active_state": "active",
      "healthy": null,
      "error": false,
      "runtime": "docker-compose",
      "runtime_service": "camera"
    }
  ]
}
```

Behavior is synchronous. Each module status command has a bounded executor timeout; clients should
allow at least 20 seconds for a full list on a slow host.

## GET `/api/v1/modules/{module_id}/status`

Purpose: return one normalized `ModuleStatus`.

- Headers: none required.
- Path parameter: `module_id`, required.
- Query parameters/body: none.
- Success: `200 OK`; `data` is one `ModuleStatus`.

```http
GET /api/v1/modules/camera/status
```

```json
{
  "ok": true,
  "data": {
    "id": "camera",
    "name": "Camera",
    "description": "",
    "service": "apex-camera.service",
    "state": "stopped",
    "load_state": "loaded",
    "active_state": "inactive",
    "sub_state": "stopped",
    "result": "success",
    "healthy": null,
    "error": false,
    "runtime": "systemd",
    "runtime_service": "apex-camera.service",
    "detail": {"ActiveState": "inactive"}
  }
}
```

The request is synchronous with a 15–25 second internal status/control timeout.

## POST lifecycle endpoints

| Method and path | Purpose |
|---|---|
| `POST /api/v1/modules/{module_id}/start` | Start the module, then return status |
| `POST /api/v1/modules/{module_id}/stop` | Stop the module, then return status |
| `POST /api/v1/modules/{module_id}/restart` | Restart the module, then return status |

- Headers: none required; there is no request body.
- Path parameter: `module_id`, required.
- Query parameters: none.
- Request schema/example: empty body.
- Success: `200 OK`; `data` contains `action`, `module`, compatibility `service`, and
  post-action `status: ModuleStatus`.

```http
POST /api/v1/modules/camera/restart
```

```json
{
  "ok": true,
  "data": {
    "action": "restart",
    "module": "camera",
    "service": "apex-camera.service",
    "status": {
      "id": "camera",
      "state": "running",
      "active_state": "active",
      "healthy": null,
      "error": false,
      "runtime": "docker-compose",
      "runtime_service": "camera"
    }
  }
}
```

Actions are synchronous. Systemd start/stop use a 45-second bound and restart uses 60 seconds.
Compose start/stop use 70 seconds and restart uses 90 seconds. Clients should set timeouts above the
corresponding bound. Teleop's existing Robot readiness `409` guard is unchanged.

## GET `/api/v1/modules/{module_id}/logs`

Purpose: return bounded logs from journald or Docker Compose without exposing the backend choice.

- Headers: none required.
- Path parameter: `module_id`, required.
- Query parameter: `lines`, optional integer, default 200, range 1–2000.
- Request body: none.
- Success: `200 OK`; `data.logs` is an array of lines.

```http
GET /api/v1/modules/camera/logs?lines=50
```

```json
{
  "ok": true,
  "data": {
    "module": "camera",
    "service": "apex-camera.service",
    "lines": 50,
    "logs": ["2026-10-09T10:00:00 camera started"]
  }
}
```

The HTTP operation is synchronous and bounded to 20 seconds for journald or 30 seconds for Compose.
Existing WebSocket log reconnect behavior is unchanged.

## GET `/api/v1/modules/{module_id}/health`

Purpose: run or query the module-owned health implementation independently of process state.

- Headers: none required.
- Path parameter: `module_id`, required.
- Query parameters/body: none.
- Success: `200 OK`; `data.process_state` is the lifecycle state and `data.state` is
  `healthy`, `unhealthy`, `unknown`, or `disabled`.

```http
GET /api/v1/modules/camera/health
```

```json
{
  "ok": true,
  "data": {
    "module": "camera",
    "process_state": "running",
    "state": "healthy",
    "healthy": true,
    "returncode": 0,
    "output": "camera ready"
  }
}
```

When no health adapter is configured:

```json
{
  "ok": true,
  "data": {
    "module": "camera",
    "process_state": "running",
    "state": "unknown",
    "healthy": null,
    "message": "No health check configured"
  }
}
```

Command health is synchronous; the process-state query and 15-second health command have a 40-second
host-control bound. The manifest contains one trusted absolute
executable path, executed as one argv element without a shell. Arguments and shell fragments are not
supported.

## Errors

| HTTP status | Condition | Response example |
|---|---|---|
| `404` | Unknown module | `{"detail":"Unknown module 'x'"}` |
| `409` | Existing Teleop Robot-readiness guard rejected start/restart | `{"detail":{"message":"Teleop start rejected"}}` |
| `422` | Invalid `lines` query value | FastAPI validation response |
| `500` | Executor permission, timeout, runtime, or health command failure | `{"detail":"permission denied"}` |

Invalid manifests fail closed before execution. Examples include unknown `execution.type`, missing
`unit`, missing `compose_file` or `service`, relative Compose paths, malformed names/types, or an
unsupported health type. These deployment errors are surfaced by the control plane and never treated
as a successful action.

## Manifest contract used by this API

Systemd example:

```yaml
name: camera
enabled: true
execution:
  type: systemd
  unit: apex-camera.service
```

Docker Compose example:

```yaml
name: camera
enabled: true
execution:
  type: docker_compose
  compose_file: /opt/kernelmind/apex_camera/compose/camera-compose.yaml
  service: camera
```

The module package owns this concrete manifest and its unit/Compose file. Apex Core owns validation,
dispatch, normalized status, health, logs, and the API. Compose content, Camera devices, NVIDIA/Argus,
CUDA, image tags, and Camera health details are intentionally unsupported in Apex Core.

## Verification notes

Focused mocked tests verify both schemas, missing/invalid fields, structured argv without `shell=True`,
systemd and Compose action/log commands, normalized states, dispatcher selection, health separation,
Backend route delegation, and an actual `apexctl status camera` run where only `camera.yaml` changes
from systemd to Docker Compose. No real service, Camera hardware, formal artifact, or installed package
is used by these tests.
