# Camera configuration ownership, Core Schema v2

2026-10-30. Camera parameters and service integration move to the independent
Camera Debian package. Core no longer accepts `camera` or
`deployment.wrist_camera` patches; these return HTTP 422 `config_owner_moved`
with `detail.context.config_url=/api/v1/modules/camera/config`. Mixed patches
are rejected atomically.

Core v1 state, effective runtime and candidate are archived below
`<Core config root>/migrations/core-config-v1/<old candidate revision>/` before
upgrading the stored schema. Core pending non-camera changes remain pending;
Core rollback never restores Camera fields. Camera imports the applied runtime
using its own migration tool and leaves existing independent Camera settings
untouched.

`GET /api/v1/module-configs` discovers package-owned providers. The following
routes use `/api/v1/modules/{module}/config` as their base:

| Method | Suffix | Behavior |
| --- | --- | --- |
| GET | empty | Independent module snapshot |
| GET | `/schema` | Schema and Core write security mode |
| POST | `/validate` | Read-only validation |
| PATCH | empty | Save candidate without restarting |
| GET | `/apply-readiness` | Module blockers |
| POST | `/apply` | Apply `{revision,confirm:true}` |
| GET | `/history` | Module history |
| POST | `/rollback` | New candidate from `{target_revision,base_revision}` |
| GET | `/runtime` | Applied revision, runtime state, stream discovery |

PATCH/validate use `{base_revision,schema_version,patch}`. They do not require
`expected_robot_model`. Camera `config` uses the native
`quad_csi_quickview.ros__parameters` tree. Every result retains the existing
`{ok:true,data:...}` envelope. Provider business errors retain their HTTP status
and structured detail, including revision conflicts and recording blockers.

The package-owned provider runs on the host through the existing restricted
controller, using root-owned registration and executable paths. It changes its
effective identity to the deployment account for user data, retaining the saved
root identity only for its fixed service operations. This avoids sudo escalation
inside the controller's NoNewPrivileges boundary. Backend does not import Camera
code or execute arbitrary client-provided commands.

Shared ROS context is published as `/etc/apex/module-runtime.env`, pointing to
the applied Core revision's communication environment. Providers declare
`restart_on_context` dependencies; Camera settings/revisions remain separate.
Recording sessions still pass their explicit `VideoCapture.save_dir`; changing
Core storage does not rewrite Camera's standalone recording defaults.

Frontend must provide an independent Camera form and revision lifecycle. Existing
module start/stop/status/logs and recording routes remain available. Use discovery
to distinguish legacy Core, missing provider, unavailable provider and unsupported
protocol. Stream discovery returns signaling connection descriptions with no
loopback-host assumptions for remote clients.
