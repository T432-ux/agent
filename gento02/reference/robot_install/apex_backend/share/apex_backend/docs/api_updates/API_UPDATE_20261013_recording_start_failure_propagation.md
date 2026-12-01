# Recording start failure propagation API update

Document version: 1.0. Date: 2026-10-13 (Asia/Shanghai).
Applicable software: Apex Core source candidate after 1.1.7.1; Orin/Humble and N1100/Jazzy integration. Formal packages are not yet rebuilt or installed. API/schema: HTTP v1 and `marvin_msgs/srv/JsonCommand`/`VideoCapture` schemas unchanged. Base document: [API.md](../API.md), Recording interfaces.

## Change summary and compatibility

Implemented in source: a recording start succeeds only after both data MCAP and Camera video MCAP have started. A failed Camera reply, unavailable service or response timeout now fails the Core command. Core closes an opened data writer and reports `is_recording=false`. An incomplete directory can remain for diagnosis. Existing successful request and response shapes are unchanged. Clients that treated a data-only recording as successful must now handle HTTP 503 and may retry after checking storage and Camera state. Already installed 1.1.7.1 artifacts retain the old behavior until rebuilt and installed. No path migration is implemented.

The Core host storage contract prepares the configured `BAG_STORAGE_ROOT/recorded_bags` with `apex-recording` group, setgid and default ACL. Private parent directories receive group traverse only. Unsupported ACL filesystems fail setup explicitly; automatic VFAT mount conversion is unsupported.

## Authentication, content type and timing

HTTP authentication is the deployment's existing Backend access policy; this change adds no token or header. HTTP request and response content type is `application/json`. The internal ROS services use DDS and ROS 2 serialization with deployment graph security; there is no per-request authentication or HTTP header on ROS services. Backend waits up to 15 seconds for `recorder/control`. Core waits up to 1 second for Camera service discovery and up to 10 seconds for its reply. Recording continues asynchronously after a successful start. A timed-out Camera start may still complete remotely; Core sends a best-effort stop, and the caller must inspect status and Camera logs before retrying. No automatic reconnect or retry is implemented.

## POST /api/v1/record/start

Purpose: start synchronized data and Camera video MCAP recording. Path parameters: none. Query parameters: none. Headers: existing deployment authentication headers, if configured; `Content-Type: application/json` for a body.

Request schema: optional JSON object `{ "topics": [string, ...] }`; omitted or empty body means all allowed topics. Example: `{ "topics": ["/tj/joint_states"] }`.

Success: HTTP 200, schema `{ "ok": true, "data": { "status": "started" } }`. Example: `{"ok":true,"data":{"status":"started"}}`. An already active recording retains the existing 200 response with `data.status="already recording or no node"`.

Errors: HTTP 503, schema `{ "detail": string }`, when Core/Camera service is unavailable, the Camera start response has `success=false`, or a response times out. Example: `{"detail":"Video recorder rejected start: create output directory: errno=13 (Permission denied): ..."}`. The OS text is diagnostic and not a stable machine code. HTTP 422 remains the framework's request-validation status for an invalid JSON body. No new numeric application error code is defined.

## `recorder/control` (ROS 2 service)

Method/path: ROS 2 `marvin_msgs/srv/JsonCommand` at `recorder/control`. Purpose: control and inspect the Core recorder. Headers, path parameters and query parameters: not applicable. Request schema: `string command_json`; start example: `{"action":"start","topics":["/tj/joint_states"]}`. Success response schema: `bool success`, `string message`, `string result_json`; example: `success=true, message="", result_json="{\"status\":\"started\"}"`. On Camera start failure: `success=false`, `message` contains the Camera failure, and `result_json` contains `status="error"` plus `error_message`. ROS services have no HTTP status; the Backend maps this failure to HTTP 503. A subsequent status command reports `is_recording=false`.

## `recorder/set_recording` (ROS 2 service)

Method/path: ROS 2 `marvin_msgs/srv/VideoCapture` at `/recorder/set_recording`. Purpose: start or stop the Camera MCAP writer. Headers, path parameters and query parameters: not applicable. Request schema: `bool start_stop`, `string save_dir`; example: `{start_stop: true, save_dir: '/home/nvidia/BAG_STORAGE/recorded_bags/example/video'}`. Success response: `{success: true, message: ''}`. Failure response: `{success: false, message: '<operation and error, including errno when available>'}`; example: `{success: false, message: 'create output directory: errno=13 (Permission denied): ...'}`. The failure response now determines whether the Core start succeeds. See the Camera repository's separate API update for Camera logging and storage details.

## Verification

Source regression tests exercise positive and negative Camera replies, recording status, directory modes and HTTP error mapping. Local release-mode compile and ACL identity simulation results are recorded in the task handoff. Physical product recording remains FAIL until rebuilt packages pass staged and Tianzhun validation. The old formal delivery archive is superseded.
