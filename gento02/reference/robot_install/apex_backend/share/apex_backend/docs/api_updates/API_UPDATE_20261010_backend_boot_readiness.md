# Backend boot readiness and host-control reconnect API

Document version: 1.0
Date: 2026-10-10 (Asia/Shanghai)
Applicable software: Apex_backend frozen baseline
94f7b6e105e63eddd43a0b67badcf3d1cc996321 plus this uncommitted boot-race patch;
Apex Deb 1.1.7.1 release candidate, Humble and Jazzy Compose deployments.
API version: v1. JSON/schema versions: unchanged; no new versioned wire schema.
Base contract: [API.md](../API.md).

## Change, compatibility and migration

Implemented in source: systemd -> container-control READY -> apex-stack ->
Docker Backend. Backend restart policy is `no`; Docker cannot auto-restore it.
The controller sends READY only after successful socket bind, chmod 0660,
chown root/configured GID and socket-type verification. READY means host-control
transport readiness, not HTTP/ROS/module health. HTTP becomes available later.
No URL, request, response, authentication or HTTP error code changes.

Both Compose files bind the read-only parent `/run/apex-host-control`, with
`create_host_path: false`. No direct socket-file bind remains. Controller
restart preserves the parent directory and new connections see the replacement
socket. Existing connections/streams may fail and must reconnect. No automatic
retry/replay of module actions is introduced: inspect operation state before
retrying a mutating request. Each HostControlClient request opens a fresh socket.
Restarting the controller can stop the dependent stack via Requires; an operator
must start apex-stack if inactive. A full controller stop/start may replace the
runtime directory and requires Backend recreation through the stack.

Install/upgrade delegates from Apex_Deploy packaging/postinst to backend
`docker/install_stack.sh`. The installer migrates only an empty legacy
`backend.sock/` via rmdir before service stops/rollback; non-empty directories,
regular files and symlinks fail closed. The daemon accepts absent paths and
replaces stale Unix sockets; all other types fail without deletion. Upgrade
also changes persisted existing Backend restart policy to no before controller
activation. Native development behavior is unchanged.

Source implementation and local tests are available; patched-device and 20/20
reboot release verification are pending. No official package was built/installed.
Automatic Docker crash recovery and unsafe deletion are unsupported.

## Authentication, headers and content type

The HTTP read endpoints below require no token in the existing trusted-LAN
contract. Optional request header: `Accept: application/json`. No request body
or Content-Type is required; response Content-Type is `application/json`.
Host-control transport is a Unix stream at `/run/apex-host-control/backend.sock`,
newline-delimited UTF-8 JSON (no HTTP headers). SO_PEERCRED permits UID 0 and
APEX_HOST_CONTROL_UID; filesystem mode 0660, root/configured GID. Authentication
has not changed.

## GET /api/v1/system/permissions

Purpose: inspect current host-control access. Path/query parameters: none.
Request schema/body: none. Example:

```sh
curl -H 'Accept: application/json' http://127.0.0.1:8080/api/v1/system/permissions
```

Success: HTTP 200, `{ok: true, data: Permissions}`. Permissions fields:
user:string, euid:integer, root:boolean, ready:boolean, mode:string,
socket:string, checks:array of {label:string, command:array[string],
allowed:boolean, returncode:integer, error:string}, message:string.
Checks vary with configured modules. Example (abbreviated checks array):

```json
{"ok":true,"data":{"user":"apex","euid":1000,"root":false,"ready":true,"mode":"compose-control-socket","socket":"/run/apex-host-control/backend.sock","checks":[],"message":"Apex backend host control permissions are ready."}}
```

Control connection/authentication/timeout failures remain HTTP 200 with
`data.ready=false`; no new machine error code. Error example:

```json
{"ok":true,"data":{"user":"apex","euid":1000,"root":false,"ready":false,"mode":"host-control-socket","socket":"/run/apex-host-control/backend.sock","checks":[],"message":"Host control socket unavailable (/run/apex-host-control/backend.sock): [Errno 2] No such file or directory"}}
```

Synchronous: permissions socket client timeout is 5 seconds. Boot may instead
produce connection refusal before HTTP starts; this is not an HTTP response.
Reconnect with a new request after control readiness. No asynchronous task ID.

## GET /api/v1/system/errors

Purpose: read Backend logs and current permissions (native mode uses journal).
Path parameters: none. Query: `lines`, integer 1..1000, default 100.
Headers/authentication: shared read-endpoint rules above.
Request schema/body: none. Example:

```sh
curl -H 'Accept: application/json' 'http://127.0.0.1:8080/api/v1/system/errors?lines=100'
```

Success: HTTP 200, `{ok:true, data:{lines:integer, errors:array[string],
permissions:Permissions}}`, using the complete Permissions schema above.
Example:

```json
{"ok":true,"data":{"lines":100,"errors":[],"permissions":{"user":"apex","euid":1000,"root":false,"ready":true,"mode":"compose-control-socket","socket":"/run/apex-host-control/backend.sock","checks":[],"message":"Apex backend host control permissions are ready."}}}
```

Unavailable control remains HTTP 200; errors contains diagnostic strings and
permissions.ready=false, with the Permissions error object above. Example data
errors: `["Host control socket unavailable (/run/apex-host-control/backend.sock): [Errno 2] No such file or directory"]`.
Invalid lines produces HTTP 422, standard FastAPI validation detail (no new code):

```json
{"detail":[{"loc":["query","lines"],"msg":"ensure this value is greater than or equal to 1","type":"value_error.number.not_ge","ctx":{"limit_value":1}}]}
```

Synchronous: permissions check up to 5 seconds plus log client timeout of 30
seconds (host log command timeout 30 seconds); not an asynchronous API. Any
stream using host control must reconnect after controller restart; no replay.

## Unix host-control permissions operation

Method: one JSON request on a Unix stream; path: socket path above (no HTTP
method/status). Purpose: transport access probe used by the HTTP permissions
endpoint. Path/query parameters and headers: none. Request schema/example:
`{"op":"permissions"}` followed by newline. Success schema: ok:boolean,
ready:boolean, mode:string, socket:string, project:string, services:array[string].
Example: `{"ok":true,"ready":true,"mode":"compose-control-socket","socket":"/run/apex-host-control/backend.sock","project":"apex","services":["backend","camera","dnsmasq","robot","teleop","tool"]}`.
Services is the existing generic compatibility list, not ownership of Camera.
Error schema/example: `{"ok":false,"error":"UID 1001 is not authorized"}`.
Other errors include malformed JSON/unsupported operations, with string error
and no machine code. Socket connection failure yields no JSON response.
Synchronous, one response per request, client timeout 5 seconds.

## Verification notes

Automated tests cover both Compose ownership/mount contracts, notify ordering,
absent/stale sockets, rejection/preservation of unexpected types, failed
initialization without READY, filesystem and abstract sd_notify addresses,
STOPPING, reconnect requests after controller restart, safe migration and the
original Docker-created-directory regression. Real `docker compose config`
validates effective Humble/Jazzy mounts and restart policy. Camera ownership
regression tests remain required. Patched device health, actual container inode
visibility and 20 distinct reboot cycles must pass before release. Local socket
reconnect tests do not constitute a container-mount or device reboot PASS.
