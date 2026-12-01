# Gento canonical model names

Date: 2026-10-16. API v1 and configuration schema v1 remain unchanged.

The canonical `robot_model` values are case-sensitive:

| Previous input | Canonical response/configuration value |
| --- | --- |
| `luna`, `luna_v2` | `Gento_luna_v2` |
| `luna_v3_615` | `Gento_luna_v3_615` |
| `luna_v3_680` | `Gento_luna_v3_680` |
| `skye`, `skye_v1` | `Gento_skye_v1` |
| `skye_v2_920` | `Gento_skye_v2_920` |

Frontend consumers should use these canonical values in
`POST /api/v1/backend_connect` → `data.robot.robot_model` and in
`GET /api/v1/config` → `data.active.robot_model` /
`data.config.deployment.robot_model`. JSON Schema options, configuration history,
runtime environment and new configuration writes also use the canonical names.
`robot_platform` remains `gento`.

Existing lowercase model names and historical aliases (`sky`, `lunav3`,
`luna_v3`, `luna680`, `skye920`, etc.) remain accepted as inputs.
Existing schema-v1 configuration is migrated on read: the active model token
and corresponding `profiles.gento` keys are renamed together.
Custom impedance, tool and other profile parameters are retained. If both old
and canonical profile keys exist, explicit canonical values take precedence and
missing values are filled from the old profile. A subsequent save persists the
canonical configuration. Old `expected_robot_model` tokens remain accepted for
the corresponding canonical model, while revision conflict checks still apply.

Robot/Teleop launch selections, installer options and shell defaults use the
canonical names. An explicit mapping resolves them to existing lowercase
factory files such as `robot_param_luna_v2.yaml` and `teleop_skye_v1.launch.py`.
URDF directories use `Gento_Luna_*` / `Gento_Skye_*` names; these resource paths are independent of `robot_model`.
Robot SDK calls, joint names, motion algorithms and numerical tuning are unchanged.

Core and Backend must be delivered together through the pinned submodule
commit. An existing Deb does not include this source change: synchronize the
new source and rebuild the Core Deb. Camera and Common Runtime need no rebuild.
