# Recording default ACL inheritance contract

Document version: 1.0. Date: 2026-10-13 (Asia/Shanghai).

Applicable software: Apex Core 1.1.7.1 recording-fix source after the recording default ACL correction; applies to its next formal Core Deb after installation on Orin/Humble and N1100 with Humble Common Runtime 1.0.3. API/schema versions: HTTP `/api/v1` and `marvin_msgs/srv/JsonCommand` and `VideoCapture` schemas unchanged. Base document: [API.md](../API.md), Recording interfaces.

## Change summary, compatibility, migration

Implemented in this source: the Host storage helper closes the `other` entry in the default ACL on the configured recording root and `recorded_bags`. The existing `apex-recording` group access remains. The Teleop container receives that group as a supplemental group. New session, `video`, `data`, and Camera `record_<timestamp>` directories then inherit setgid mode `2770` even when the pre-existing root had default world read/traverse. Camera remains an unprivileged `apex-camera` group member. No world write is granted. Existing HTTP routes, request schemas, successful response schemas, and UI flow are unchanged. The changed runtime contract takes effect after installing the new Core Deb and recreating the Teleop container; no frontend migration is needed. A source checkout alone does not change an installed package. Existing bags are not rewritten or deleted.

If Camera start fails, Core closes its data writer, keeps `is_recording=false`, and reports failure to the Backend/API. A failed bag directory may remain for diagnosis. An already running Teleop container must be restarted through the supported lifecycle after upgrading to acquire the supplemental group; this document does not authorize physical Teleop startup.

Authentication: existing deployment API policy; no new token, header, or per-request role. HTTP content type: `application/json` for requests and responses. ROS services use DDS serialization and have no HTTP headers or per-request authentication. Path and query parameters: none for the endpoints below.

## `POST /api/v1/record/start`

Purpose: start data and Camera video MCAP recording through the existing Backend/Core flow. Headers: `Content-Type: application/json` when a body is sent, plus any existing deployment auth header. Request schema: optional object `{ "topics": [string, ...] }`; omitted or `{}` records all allowed topics. Example: `{ "topics": ["/tj/joint_states"] }`.

Success: HTTP 200, schema `{ "ok": true, "data": { "status": string } }`; example `{"ok":true,"data":{"status":"started"}}`. Existing `status="already recording or no node"` remains possible. The successful start requires both data and Camera video writer startup. The new session, `video`, `data`, and Camera `record_<timestamp>` paths have setgid group mode `2770` under the configured root.

Errors: HTTP 503, schema `{ "detail": string }`, for unavailable or failed `recorder/control` or Camera video start. Example: `{"detail":"Video recorder rejected start: create output directory: errno=13 (Permission denied): ..."}`. HTTP 422 remains the framework's invalid-request response. There is no new numeric application error code. A failed Camera start does not produce a successful recording state.

Behavior and timeouts: start is synchronous until both writers report startup; recording then proceeds asynchronously. Backend waits up to 15 seconds for Core control; Core waits up to 1 second for Camera service discovery and up to 10 seconds for Camera response. A timed-out Camera start may later finish remotely; Core sends a best-effort stop. Check status and Camera logs before retrying. No automatic reconnect is added.

## `GET /api/v1/record/status`

Purpose: inspect Core recording state. Headers: existing deployment auth header if configured. Request schema/example: no body. Success: HTTP 200 with `{ "ok": true, "data": { "is_recording": boolean, "topics": array, "subscribed_topics": array } }`; example `{"ok":true,"data":{"is_recording":false,"topics":[],"subscribed_topics":[]}}`. Errors: HTTP 503 `{ "detail": "Service unavailable: recorder/control" }` if Core is absent or times out; no new error code. Synchronous, with the same Backend 15-second control timeout; no reconnect guarantee.

## `POST /api/v1/record/stop`

Purpose: stop/finalize existing data and Camera video bags. Headers: existing deployment auth header; no body required. Request schema/example: empty body. Success: HTTP 200, schema `{ "ok": true, "data": { "status": string } }`; example `{"ok":true,"data":{"status":"stopped"}}`. Existing `status="not recording or no node"` remains possible. Errors: HTTP 503 `{ "detail": string }` for unavailable/timed-out Core control; no new error code. Synchronous stop/finalize, with Backend 15-second control timeout; no automatic reconnect.

## `recorder/control` and `/recorder/set_recording` (ROS 2 services)

`recorder/control` uses `marvin_msgs/srv/JsonCommand`; purpose is Core start, stop and status. Request schema: `string command_json`, example `{"action":"start"}`. Success schema: `bool success`, `string message`, `string result_json`, for example `success=true`, `result_json="{\"status\":\"started\"}"`. Camera start failure returns `success=false`, a diagnostic `message`, and `result_json` with `status="error"` and `error_message`.

`/recorder/set_recording` uses `marvin_msgs/srv/VideoCapture`; purpose is Camera writer start/stop. Request schema: `bool start_stop`, `string save_dir`; example `{start_stop: true, save_dir: '/home/nvidia/BAG_STORAGE/recorded_bags/example/video'}`. Success schema/example: `{success: true, message: ''}`. Error schema/example: `{success: false, message: 'create output directory: errno=13 (Permission denied): ...'}`. ROS services have no HTTP status, headers, path/query parameters, or new error code. Core's Camera wait is at most 10 seconds after 1-second discovery; no automatic reconnect is added.

## Verification

The source-focused recording permission and API compatibility tests pass. A first N1100 recording exposed mode `770` without the group; the next formal Core fixed that and passed N1100 with 451 video messages. Tianzhun then recorded 451 video messages but its pre-existing default ACL caused Camera `record_<timestamp>` and data directories to inherit `2775`. This update closes that default ACL entry. A new formal Core Deb and fresh dual-host `2770` checks remain to be executed before this contract may be reported as product E2E PASS. Camera source and its existing formal Debs are unchanged by this update.
