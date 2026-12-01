# API Update: Camera Service Ownership Remediation

Gento Humble exception (2026-10-15): Core now owns the native Camera 1.3.0
adapter files; see [the subsequent update](API_UPDATE_20261015_gento_native_camera_core_adapter.md).
The package-owned integration below remains applicable to Pro.

- Document version: 1.0
- Date: 2026-10-09
- Applicable software: Apex Core source after
  `TASK=APEX_CORE_CAMERA_SERVICE_OWNERSHIP_REMEDIATION`
- API version: `v1`
- Module manifest schema: existing unified module manifest schema
- Base document: [../API.md](../API.md)
- Implementation status: implemented and locally testable in source; no formal Deb, Runtime image,
  Camera package, install, commit, push, tag, or release was performed by this task

## Change summary

The public module methods, paths, module ID `camera`, request shapes, response envelopes, executor
schema, and compatibility `service=apex-camera.service` field are unchanged. Apex Core no longer
delivers a Camera systemd unit, production manifest, Compose service, launcher/config mutator, or
health executable.

The implemented runtime-semantic change is that the built-in logical `camera` slot no longer falls
back to Core's former fixed-stack Camera implementation. A Camera-owned manifest under
`/etc/apex/modules.d/camera.yaml` is now required to make Camera lifecycle operations available.
Without that package-owned manifest, Camera status is normalized as `not_installed`.

## Compatibility and migration

- Existing Frontend and Backend routes require no client changes.
- Existing Camera clients continue to use module ID `camera` and compatibility service name
  `apex-camera.service`.
- An installed Camera package may choose `execution.type=systemd` or
  `execution.type=docker_compose`; changing only the manifest execution block still switches the
  backend.
- Hosts upgrading from the Core-owned legacy facade remove that facade only when its old
  `apex-service-compat start camera` signature is present. A Camera-owned replacement at the same
  unit path is preserved.
- Deployment migration requirement: install the Camera package before expecting Camera start,
  stop, restart, logs, or health implementation behavior. Apex Core does not auto-create it.
- Implemented: optional-slot discovery, normalized absence, generic executor dispatch, and generic
  API compatibility.
- Not implemented by this task: the Camera Deb files, Camera Compose file, Camera health command,
  formal builds, hardware validation, or product E2E validation.

## Common protocol

- Authentication: unchanged trusted-LAN policy from the base API; these endpoints add no new token,
  cookie, or role requirement.
- Request content type: lifecycle actions have no body, so `Content-Type` is optional. GET requests
  have no body.
- Success content type: `application/json`.
- Success envelope: `{"ok":true,"data":...}`.
- Path parameter: `module_id` is a registered module name. Camera remains `camera`.
- Query parameter for logs: `lines`, optional integer, default `200`, range `1..2000`.
- All HTTP operations are synchronous. Systemd status is bounded to 15 seconds; systemd
  start/stop/restart to 45/45/60 seconds; Compose status/logs/actions to 20/30/70–90 seconds; health
  commands to 15 seconds. Clients should retain the existing endpoint timeouts.
- Existing WebSocket status polling and log-stream reconnect requirements are unchanged. When the
  Camera package is absent, clients should not open or retry a Camera log stream after observing
  `state=not_installed`; they should wait for package installation or registry change.

## Module status schema

The existing `ModuleStatus` object remains compatible. Relevant fields are:

| Field | Type | Camera absent value |
|---|---|---|
| `id` | string | `camera` |
| `name` | string | `Camera` |
| `service` | string | `apex-camera.service` |
| `state` | string | `not_installed` |
| `load_state` | string | `not-found` |
| `healthy` | boolean/null | `null` |
| `error` | boolean | `false` |
| `runtime` | string | `unknown` until a manifest selects an executor |
| `runtime_service` | string/null | `null` |
| `detail.reason` | string | `manifest_missing` |

## GET `/api/v1/modules`

Purpose: list all logical module slots and discovered package manifests.

- Headers, path parameters, query parameters, request body: none.
- Success: `200 OK`, `data: ModuleStatus[]`.

```json
{
  "ok": true,
  "data": [
    {
      "id": "camera",
      "name": "Camera",
      "service": "apex-camera.service",
      "state": "not_installed",
      "load_state": "not-found",
      "healthy": null,
      "error": false,
      "runtime": "unknown",
      "runtime_service": null,
      "detail": {"reason": "manifest_missing"}
    }
  ]
}
```

## GET `/api/v1/modules/{module_id}/status`

Purpose: return normalized lifecycle status for one module.

- Headers: none required.
- Path parameter: `module_id`, required.
- Query parameters and request body: none.
- Success: `200 OK`, `data: ModuleStatus`.

```http
GET /api/v1/modules/camera/status
```

The absent response is the Camera `ModuleStatus` shown above. Once a Camera-owned manifest is
installed, the same endpoint returns the selected systemd or Compose runtime status.

## POST lifecycle endpoints

| Method and path | Purpose |
|---|---|
| `POST /api/v1/modules/{module_id}/start` | Start through the manifest-selected executor |
| `POST /api/v1/modules/{module_id}/stop` | Stop through the manifest-selected executor |
| `POST /api/v1/modules/{module_id}/restart` | Restart through the manifest-selected executor |

- Headers: none required.
- Path parameter: `module_id`, required.
- Query parameters: none.
- Request schema/example: no request body.
- Success with an installed package: `200 OK`; unchanged `data` object containing `action`,
  `module`, compatibility `service`, and post-action `status`.

```json
{
  "ok": true,
  "data": {
    "action": "start",
    "module": "camera",
    "service": "apex-camera.service",
    "status": {"id": "camera", "state": "running"}
  }
}
```

When the Camera package is absent, the action is not attempted and the current API error mapping is:

```json
{"detail":"Module 'camera' is not installed"}
```

## GET `/api/v1/modules/{module_id}/logs`

Purpose: read bounded logs from the manifest-selected systemd or Compose executor.

- Headers: none required.
- Path parameter: `module_id`, required.
- Query parameter: `lines` as defined in Common protocol.
- Request body: none.
- Success with an installed package: `200 OK`, unchanged `{module,service,lines,logs}` data.
- Camera absent: no Core log source is substituted; returns the current service-action error envelope.

```json
{"detail":"Module 'camera' is not installed"}
```

## GET `/api/v1/modules/{module_id}/health`

Purpose: query the package-owned health implementation independently of process state.

- Headers: none required.
- Path parameter: `module_id`, required.
- Query parameters and request body: none.
- Success: `200 OK`.

Camera absent response:

```json
{
  "ok": true,
  "data": {
    "module": "camera",
    "process_state": "not_installed",
    "state": "unknown",
    "healthy": null
  }
}
```

With an installed manifest, behavior is unchanged: no `health` section returns
`state=unknown,healthy=null`; `health.type=command` invokes the single absolute executable path with
no shell, a 15-second bound, and maps exit code zero/nonzero to healthy/unhealthy.

## GET `/api/v1/system/services`

Purpose: compatibility alias for `GET /api/v1/modules`.

- Headers, path parameters, query parameters, request body: none.
- Success: `200 OK`, with the same Camera absent or installed status semantics described above.

## Error statuses and codes

| Status | Condition | Example |
|---|---|---|
| `404` | Unknown logical module ID | `{"detail":"Unknown module 'missing'"}` |
| `422` | Invalid `lines` query value | FastAPI validation detail |
| `500` | Installed-module executor failure, or action/log request for an uninstalled optional module | `{"detail":"Module 'camera' is not installed"}` |

No new application error code field is introduced. The status codes preserve the existing Backend
error mapping; clients should use `GET .../status` and its normalized `state` before mutation.

## Verification notes

Source-focused verification covers absence of Core-owned Camera assets, manifest schema acceptance,
generic systemd and Compose dispatch, `not_installed` behavior, Backend logical-slot compatibility,
documentation-only examples, and absence of Camera-specific `apexctl` dispatch. This is local source
evidence only and is not a formal package, install, hardware, remote-frozen, or product E2E result.
