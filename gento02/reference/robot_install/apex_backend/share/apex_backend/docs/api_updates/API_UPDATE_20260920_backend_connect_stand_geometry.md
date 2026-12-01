# Backend Connect API Update: User Stand Mount Geometry

- Document version: 1.0
- Date: 2026-09-20
- Applicable software: Apex Backend after this update
- API version: v1 (unchanged)
- Configuration schema version: 1 (unchanged)
- Base document: `docs/API.md`
- Status: Implemented

## Change summary

`POST /api/v1/backend_connect` adds the nullable field
`data.robot.stand_arm_mount_center_distance_m`. It is the distance in metres
between the left and right arm Base mounting reference centres and is intended
only for a frontend's synthetic stand visual.

The existing `stand_shoulder_width_m` field is unchanged: it remains the
distance between the two Joint1 rotation axes and remains the canonical Robot,
Teleop, QP, and kinematic input.

## Compatibility and migration

- This is an additive response change; API and schema versions do not change.
- Existing clients may ignore the new field.
- New clients must fall back to `stand_shoulder_width_m` when the field is
  absent, `null`, non-finite, or not greater than zero.
- The field is derived by the Backend and is not accepted as configuration
  input or persisted in `config.yaml`.
- Named stand rendering behavior is unchanged.

## Authentication and content type

The endpoint does not require authentication. Requests and responses use
`application/json`.

## Endpoint

### Method and path

`POST /api/v1/backend_connect`

### Purpose

Performs the existing frontend/backend handshake and returns backend identity
and current robot geometry. The new field lets a frontend select the synthetic
user-stand visual width without duplicating arm geometry constants.

### Headers

| Header | Required | Value |
|---|---|---|
| `Content-Type` | No | `application/json` when a body is sent |
| `Accept` | No | `application/json` |

There are no path or query parameters.

### Request schema

The request body remains optional.

| Field | Type | Required | Description |
|---|---|---|---|
| `client_id` | string or null | No | Client identifier. |
| `client_name` | string or null | No | Client display name. |
| `client_version` | string or null | No | Client version. |
| `capabilities` | object, array, or null | No | Existing optional capability declaration. |

Example:

```json
{
  "client_id": "apexteleop",
  "client_name": "apex",
  "client_version": "1.0.40"
}
```

### Success response

Status: `200 OK`

```json
{
  "ok": true,
  "data": {
    "connected": true,
    "backend": {
      "name": "apex_backend",
      "api_version": "v1",
      "server_time_sec": 1789891200.0
    },
    "robot": {
      "robot_platform": "pro",
      "robot_model": "pro_m3s_615_user",
      "base_model": "user",
      "arm_model": "m3s_615",
      "stand_shoulder_width_m": 1.4,
      "stand_arm_mount_center_distance_m": 1.0828001,
      "stand_height_m": 1.121
    }
  }
}
```

Other existing robot and backend fields are unchanged. If geometry cannot be
derived, the request still succeeds and
`stand_arm_mount_center_distance_m` is `null`.

### Error responses

The additive field introduces no new endpoint-specific errors.

| Status | Code | Meaning |
|---|---|---|
| `422` | FastAPI validation error | An optional request field has an invalid JSON type. |
| `500` | `internal_error` | Existing unexpected Backend failure behavior. |

Validation example:

```json
{
  "detail": [
    {
      "loc": ["body", "client_id"],
      "msg": "Input should be a valid string",
      "type": "string_type"
    }
  ]
}
```

## Runtime behavior

The operation remains synchronous. Geometry is calculated from the same robot
snapshot already returned by the handshake; no extra config request, polling,
restart, reconnect, or asynchronous completion is required. Existing clients
may retain their current five-second handshake polling interval and timeout.

## Frontend selection contract

For a synthetic `user` stand only:

```text
visual_width =
  stand_arm_mount_center_distance_m > 0
    ? stand_arm_mount_center_distance_m
    : stand_shoulder_width_m
```

Joint1 placement continues to use `stand_shoulder_width_m`. The frontend must
not calculate or persist arm-axis offsets.

## Verification notes

- `pro_m3s_615_user`, Joint1 distance `1.4 m`: mount distance `1.0828001 m`.
- `pro_m6s_696_user`, Joint1 distance `1.4 m`: mount distance `1.0510001 m`.
- Geometry-helper failure returns `null` without breaking the handshake.
- Existing response paths and named-stand dimensions remain unchanged.
