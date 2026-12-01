# Apex Unified Config API Update: User Stand Derived Geometry

- Document version: 1.0
- Date: 2026-09-20
- Applicable software: Apex Backend after this update
- API version: 1.0
- Configuration schema version: 1 (unchanged)
- Base document: `docs/API.md` and `docs/APEX_CONFIG_INTEGRATION.md`
- Status: Implemented

## Change summary

`GET /api/v1/config` and `POST /api/v1/config/validate` now return a read-only
`data.derived_geometry` object for Pro stand previews. The persisted
`deployment.stand.shoulder_width_m` field keeps its existing meaning: the
distance between the left and right Joint1 rotation axes, in metres.

The new `arm_mount_center_distance_m` value is the distance between the two
arm Base mounting reference centres. It is not a flange-surface distance.
No derived value is persisted, rendered into runtime configuration, or passed
to Robot, Teleop, or QP in place of `shoulder_width_m`.

## Compatibility and migration

- Existing request bodies and physically valid persisted configuration remain
  valid. A previously accepted user-stand width that produces a zero or
  negative mounting-centre span is now rejected as invalid geometry.
- Configuration schema version remains 1.
- Existing clients may ignore the additive response field.
- `derived_geometry` is response-only. Sending it in `PATCH /api/v1/config` or
  `POST /api/v1/config/validate` under `patch` is rejected as an unknown
  top-level patch field.
- Pro named stands use the existing canonical stand dimensions before derived
  geometry is calculated. Their canonical values do not change.
- For Gento configurations, `derived_geometry.stand` is `null` because the Pro
  dual-arm stand model does not apply.

## Geometry contract

For a Pro arm model:

```text
arm_mount_center_distance_m =
  joint1_axis_distance_m
  - 2 * arm_axis_offset_m * sin(arm_mount_angle_rad)
```

`arm_mount_angle_rad` is `1.5700001`, matching
`marvin_CCS_matrix.urdf.xacro`. Arm-axis offsets are selected by the Backend's
canonical arm model table:

- `0.1586 m`: `m3s_615`, `m6s_lite_615`, `m6s_lite_680`, `m6s_lite_750`
- `0.1745 m`: `m6s_696`, `m6s_809`

The returned stand object is:

```json
{
  "joint1_axis_distance_m": 1.4,
  "arm_mount_center_distance_m": 1.0828001,
  "joint1_axis_height_m": 1.121,
  "arm_axis_offset_m": 0.1586,
  "arm_mount_angle_rad": 1.5700001
}
```

If the resulting mount-centre distance is zero or negative, validation fails
on `deployment.stand.shoulder_width_m` with code `invalid_geometry`.

## Authentication and content type

Both endpoints are read-only and do not require `X-Apex-Config-Token`.
Responses use `application/json`. `POST /api/v1/config/validate` requires
`Content-Type: application/json`.

## Endpoint: Read current configuration

### Method and path

`GET /api/v1/config`

### Purpose and behavior

Returns the persisted configuration, state, active profile, and derived
geometry computed from that same persisted configuration. The operation is
synchronous, idempotent, does not save a revision, and does not restart a
module. Clients should use a 30-second timeout.

### Headers

| Header | Required | Value |
|---|---|---|
| `Accept` | No | `application/json` |

There are no path parameters, query parameters, or request body.

### Success response

Status: `200 OK`

Relevant schema:

```json
{
  "ok": true,
  "data": {
    "config": {
      "deployment": {
        "robot_model": "pro_m3s_615_user",
        "stand": {
          "shoulder_width_m": 1.4,
          "height_m": 1.121
        }
      }
    },
    "derived_geometry": {
      "stand": {
        "joint1_axis_distance_m": 1.4,
        "arm_mount_center_distance_m": 1.0828001,
        "joint1_axis_height_m": 1.121,
        "arm_axis_offset_m": 0.1586,
        "arm_mount_angle_rad": 1.5700001
      }
    }
  }
}
```

Other existing response fields are unchanged and remain documented in the
base document.

### Errors

| Status | Code | Meaning |
|---|---|---|
| `500` | `config_error` | Stored configuration cannot be read, migrated, validated, or rendered. |

Example:

```json
{
  "detail": {
    "code": "config_error",
    "message": "Configuration validation failed",
    "errors": []
  }
}
```

## Endpoint: Validate configuration draft

### Method and path

`POST /api/v1/config/validate`

### Purpose and behavior

Validates a complete draft patch without saving it. Derived geometry is
computed from the merged candidate configuration, not from the currently
persisted robot model. The operation is synchronous, idempotent for the same
revision and body, and does not restart a module. Clients should use a
30-second timeout. No reconnect or polling behavior is required.

### Headers

| Header | Required | Value |
|---|---|---|
| `Content-Type` | Yes | `application/json` |
| `Accept` | No | `application/json` |

There are no path or query parameters.

### Request schema

| Field | Type | Required | Description |
|---|---|---|---|
| `base_revision` | integer >= 0 | Yes | Revision returned by `GET /api/v1/config`. |
| `schema_version` | integer or null | No | Must be 1 when supplied. |
| `expected_robot_model` | string | Yes | Current persisted robot model used for optimistic concurrency. |
| `patch` | object | Yes | Non-empty candidate patch; `derived_geometry` is not accepted. |

Example:

```json
{
  "base_revision": 5,
  "schema_version": 1,
  "expected_robot_model": "pro_m6s_696_new",
  "patch": {
    "deployment": {
      "robot_model": "pro_m3s_615_user",
      "stand": {
        "shoulder_width_m": 1.4,
        "height_m": 1.121
      }
    }
  }
}
```

### Success response

Status: `200 OK`

```json
{
  "ok": true,
  "data": {
    "valid": true,
    "normalized_patch": {
      "deployment": {
        "robot_model": "pro_m3s_615_user",
        "stand": {
          "shoulder_width_m": 1.4,
          "height_m": 1.121
        }
      }
    },
    "derived_geometry": {
      "stand": {
        "joint1_axis_distance_m": 1.4,
        "arm_mount_center_distance_m": 1.0828001,
        "joint1_axis_height_m": 1.121,
        "arm_axis_offset_m": 0.1586,
        "arm_mount_angle_rad": 1.5700001
      }
    },
    "changed_paths": [
      "deployment.robot_model",
      "deployment.stand.shoulder_width_m"
    ],
    "affected_modules": ["robot", "teleop"],
    "restart_required": ["apex-robot.service", "apex-teleop.service"],
    "warnings": []
  }
}
```

The existing `active_profile` response field is omitted from this abbreviated
example but remains present.

### Errors

| Status | Code | Meaning |
|---|---|---|
| `400` | `invalid_request` | Patch shape or candidate geometry is invalid. |
| `409` | `revision_conflict` | Revision, schema version, or expected robot model is stale. |
| `422` | FastAPI validation error | Required request fields or JSON types are invalid. |
| `500` | `config_error` | Stored configuration cannot be read or initialized. |

Invalid geometry example:

```json
{
  "detail": {
    "code": "invalid_request",
    "message": "Configuration validation failed",
    "errors": [
      {
        "path": "deployment.stand.shoulder_width_m",
        "message": "shoulder_width_m is too small for the selected arm model",
        "code": "invalid_geometry"
      }
    ]
  }
}
```

## Frontend integration

- Keep the form label and stored field as Joint1-axis centre distance:
  `deployment.stand.shoulder_width_m`.
- Place Joint1 axes using `joint1_axis_distance_m`.
- Render the stand beam or Base mounting-centre span using
  `arm_mount_center_distance_m`.
- For an unsaved draft, call `/validate` and use the returned candidate-derived
  values. Do not save merely to refresh the preview.
- Do not calculate arm offsets in the frontend and never write a derived value
  back into `shoulder_width_m`.

## Verification notes

Automated tests cover m3 and m6 offsets, persisted GET semantics, candidate
validate semantics, named stand canonical dimensions, invalid geometry,
response-only persistence, history, and rollback behavior. Frontend source is
not included in this repository, so frontend rendering integration is a
documented contract rather than an implemented UI change.
