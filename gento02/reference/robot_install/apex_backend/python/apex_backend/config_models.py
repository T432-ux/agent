from __future__ import annotations

import copy
import json
from pathlib import Path
import math
import os
import re
from typing import Any


CURRENT_SCHEMA_VERSION = 3
CONFIG_API_VERSION = "1.0"

PRO_ARM_MODELS = (
    "m3s_615",
    "m6s_696",
    "m6s_809",
    "m6s_lite_615",
    "m6s_lite_680",
    "m6s_lite_750",
)
PRO_BASE_MODELS = ("legacy", "new", "m6stand", "m6litestand", "user")
GENTO_MODELS = (
    "Gento_luna_v2",
    "Gento_luna_v3_615",
    "Gento_luna_v3_680",
    "Gento_luna_v3_750",
    "Gento_skye_v1",
    "Gento_skye_v2_920",
)
# API model names are independent of the lowercase factory resource filenames.
GENTO_FACTORY_MODELS = {
    "Gento_luna_v2": "luna_v2",
    "Gento_luna_v3_615": "luna_v3_615",
    "Gento_luna_v3_680": "luna_v3_680",
    "Gento_luna_v3_750": "luna_v3_750",
    "Gento_skye_v1": "skye_v1",
    "Gento_skye_v2_920": "skye_v2_920",
}
GENTO_MODEL_ALIASES = {
    "luna": "Gento_luna_v2",
    "skye": "Gento_skye_v1",
    "sky": "Gento_skye_v1",
    "lunav3": "Gento_luna_v3_615",
    "luna_v3": "Gento_luna_v3_615",
    "lunav3615": "Gento_luna_v3_615",
    "lunav3680": "Gento_luna_v3_680",
    "lunav3750": "Gento_luna_v3_750",
    "luna680": "Gento_luna_v3_680",
    "luna750": "Gento_luna_v3_750",
    "skyev2": "Gento_skye_v2_920",
    "skye_v2": "Gento_skye_v2_920",
    "skye920": "Gento_skye_v2_920",
    "gento_skye_v2": "Gento_skye_v2_920",
    "luna_v2": "Gento_luna_v2",
    "luna_v3_615": "Gento_luna_v3_615",
    "luna_v3_680": "Gento_luna_v3_680",
    "luna_v3_750": "Gento_luna_v3_750",
    "skye_v1": "Gento_skye_v1",
    "skye_v2_920": "Gento_skye_v2_920",
    "gento_luna_v2": "Gento_luna_v2",
    "gento_luna_v3_615": "Gento_luna_v3_615",
    "gento_luna_v3_680": "Gento_luna_v3_680",
    "gento_luna_v3_750": "Gento_luna_v3_750",
    "gento_skye_v1": "Gento_skye_v1",
    "gento_skye_v2_920": "Gento_skye_v2_920",
}
RELEASE_MANIFEST = Path("/opt/kernelmind/apex/release-manifest.json")


def installed_product() -> str | None:
    """Read package-owned identity; source checkouts retain both product contexts."""
    if not RELEASE_MANIFEST.exists():
        return None
    with RELEASE_MANIFEST.open(encoding="utf-8") as stream:
        product = json.load(stream).get("robot_platform")
    if product not in {None, "pro", "gento"}:
        raise ValueError("Unsupported Core robot_platform")
    return product


def normalize_gento_model(model: str) -> str:
    model = model.strip().lower()
    return GENTO_MODEL_ALIASES.get(model, model)


PRO_RECORDING_ALLOWED_TOPICS = (
    "/joint_states",
    "/info/gripper_feedback_L",
    "/info/gripper_feedback_R",
    "/info/eef_left",
    "/info/eef_right",
    "/info/go_home_status",
    "/control/joint_cmd_A",
    "/control/joint_cmd_B",
    "/control/ik_request",
    "/control/gripperValueL",
    "/control/gripperValueR",
    "/hand_left/joint_commands",
    "/hand_left/joint_states",
    "/hand_right/joint_commands",
    "/hand_right/joint_states",
)
PRO_RECORDING_GLOBAL_TOPICS = (
    "/hand_left/joint_commands",
    "/hand_left/joint_states",
    "/hand_right/joint_commands",
    "/hand_right/joint_states",
)
ARM_AXIS_OFFSETS_M = {
    "m6s_696": 0.1745,
    "m3s_615": 0.1586,
    "m6s_lite_615": 0.1586,
    "m6s_lite_680": 0.1586,
    "m6s_lite_750": 0.1586,
    "m6s_809": 0.1745,
}
ARM_MOUNT_ANGLE_RAD = 1.5700001

DEFAULT_HOME = [
    1.7, -1.1, -1.1, -2.0, -0.37, 0.13, 0.55,
    -1.7, -1.1, 1.1, -2.0, 0.37, 0.13, -0.55,
]
DEFAULT_HOME_VELOCITY = [0.2] * 14
DEFAULT_HOME_ACCELERATION = [0.5] * 14
DEFAULT_TOOL_PARAMETERS = [0.6, 0.0, 0.0, 50.0, 0.004, 0.0, 0.0, 0.004, 0.0, 0.03]
DEFAULT_M6_K = [6.0, 6.0, 6.0, 5.0, 3.0, 2.0, 2.0]
DEFAULT_M6_D = [0.5, 0.5, 0.5, 0.5, 0.5, 0.2, 0.2]
DEFAULT_M3_K = [2.0, 2.0, 2.0, 1.6, 0.5, 1.0, 1.0]
DEFAULT_M3_D = [0.6, 0.6, 0.6, 0.4, 0.2, 0.2, 0.2]
DEFAULT_GENTO_TOOL_PARAMETERS = [
    0.73403243, 0.00948, 0.43569, 50.65469, 0.00264171,
    0.00000450, 0.00000041, 0.00295455, 0.00001032, 0.00068539,
]
GENTO_PD_DEFAULTS = {
    "Gento_luna_v2": {
        "left": {
            "k": [2.4, 2.4, 1.8, 1.8, 1.5, 1.5, 1.5],
            "d": [0.18] * 7,
        },
        "right": {
            "k": [2.4, 2.4, 1.8, 1.8, 1.5, 1.5, 1.5],
            "d": [0.18] * 7,
        },
        "body": {
            "k": [50.0, 50.0, 50.0, 30.0, 30.0, 20.0],
            "d": [5.0, 5.0, 5.0, 5.0, 5.0, 5.0],
        },
    },
    "Gento_skye_v1": {
        "left": {
            "k": [3.0, 3.0, 2.4, 2.4, 1.8, 1.8, 1.8],
            "d": [0.18] * 7,
        },
        "right": {
            "k": [3.0, 3.0, 2.4, 2.4, 1.8, 1.8, 1.8],
            "d": [0.18] * 7,
        },
        "body": {
            "k": [28.0, 26.0, 28.0, 14.0, 6.0, 4.0],
            "d": [5.5, 3.7, 2.0, 2.2, 2.0, 0.6],
        },
    },
}

GENTO_PD_DEFAULTS["Gento_luna_v3_615"] = copy.deepcopy(GENTO_PD_DEFAULTS["Gento_luna_v2"])
GENTO_PD_DEFAULTS["Gento_luna_v3_680"] = copy.deepcopy(GENTO_PD_DEFAULTS["Gento_luna_v2"])
GENTO_PD_DEFAULTS["Gento_luna_v3_750"] = copy.deepcopy(GENTO_PD_DEFAULTS["Gento_luna_v2"])
GENTO_PD_DEFAULTS["Gento_skye_v2_920"] = copy.deepcopy(GENTO_PD_DEFAULTS["Gento_skye_v1"])

def split_pro_robot_model(robot_model: str) -> tuple[str, str]:
    match = re.fullmatch(r"pro_(.+)_(legacy|new|m6stand|m6litestand|user)", robot_model)
    if not match or match.group(1) not in PRO_ARM_MODELS:
        raise ValueError(
            "robot_model must use pro_<arm_model>_<base_model>, for example "
            "pro_m6s_696_new"
        )
    return match.group(1), match.group(2)


def active_profile_path(config: dict[str, Any]) -> tuple[str, str]:
    deployment = config["deployment"]
    platform = deployment["robot_platform"]
    model = deployment["robot_model"]
    if platform == "pro":
        arm_model, _ = split_pro_robot_model(model)
        return "pro", arm_model
    if platform == "gento":
        normalized = normalize_gento_model(model)
        if normalized not in GENTO_MODELS:
            raise ValueError("Unsupported Gento robot_model")
        return "gento", normalized
    raise ValueError("robot_platform must be pro or gento")


def canonical_stand_dimensions(arm_model: str, base_model: str) -> dict[str, float] | None:
    if base_model == "user":
        return None
    if base_model == "m6stand":
        return {"shoulder_width_m": 0.443, "height_m": 1.121}
    if base_model == "m6litestand":
        return {"shoulder_width_m": 0.4112, "height_m": 1.121}
    return {
        "shoulder_width_m": round(
            2.0 * (0.026 + ARM_AXIS_OFFSETS_M[arm_model]), 4
        ),
        "height_m": 1.121,
    }


def stand_geometry(
    robot_model: str, shoulder_width_m: float, height_m: float
) -> dict[str, float]:
    arm_model, _ = split_pro_robot_model(robot_model)
    axis_offset = ARM_AXIS_OFFSETS_M[arm_model]
    mount_distance = shoulder_width_m - 2.0 * axis_offset * math.sin(
        ARM_MOUNT_ANGLE_RAD
    )
    if mount_distance <= 0.0:
        raise ValueError(
            "shoulder_width_m is too small for the selected arm model"
        )
    return {
        "joint1_axis_distance_m": float(shoulder_width_m),
        "arm_mount_center_distance_m": round(mount_distance, 7),
        "joint1_axis_height_m": float(height_m),
        "arm_axis_offset_m": axis_offset,
        "arm_mount_angle_rad": ARM_MOUNT_ANGLE_RAD,
    }


def _qp_tasks() -> dict[str, dict[str, float]]:
    return {
        "left_hand": {"position_cost": 20.0, "orientation_cost": 3.0, "lm_damping": 0.01},
        "right_hand": {"position_cost": 20.0, "orientation_cost": 3.0, "lm_damping": 0.01},
        "left_elbow": {"position_cost": 0.0, "orientation_cost": 1.0, "lm_damping": 0.01},
        "right_elbow": {"position_cost": 0.0, "orientation_cost": 1.0, "lm_damping": 0.01},
    }


def _joint_damping_weights() -> dict[str, float]:
    values: dict[str, float] = {}
    for suffix in ("L", "R"):
        for index, value in enumerate((1.0, 1.0, 1.0, 1.0, 0.3, 0.5, 0.5), 1):
            values[f"Joint{index}_{suffix}"] = value
    return values


def _pro_profile(arm_model: str) -> dict[str, Any]:
    is_m3 = arm_model == "m3s_615"
    k = DEFAULT_M3_K if is_m3 else DEFAULT_M6_K
    d = DEFAULT_M3_D if is_m3 else DEFAULT_M6_D
    return {
        "robot_control": {
            "robot_ip": "6.6.7.190",
            "impedance": {
                "left": {"k": list(k), "d": list(d)},
                "right": {"k": list(k), "d": list(d)},
            },
            "tool_parameters": {
                "left": list(DEFAULT_TOOL_PARAMETERS),
                "right": list(DEFAULT_TOOL_PARAMETERS),
            },
        },
        "teleop": {
            "use_incremental_control": True,
            "arm_length_scale": 1.1,
            "home_joints": list(DEFAULT_HOME),
            "home_velocity_limits": list(DEFAULT_HOME_VELOCITY),
            "home_acceleration_limits": list(DEFAULT_HOME_ACCELERATION),
        },
        "qp_control": {
            "joint_damping_weights": _joint_damping_weights(),
            "tasks": _qp_tasks(),
        },
    }


def _gento_profile(model: str) -> dict[str, Any]:
    return {
        "robot_control": {
            "robot_ip": "6.6.7.190",
            "pd_cmd_cycle_time_ms": 2,
            "publish_cmd_pos_debug": False,
            "check_cmd_timestamp": True,
            "impedance": copy.deepcopy(GENTO_PD_DEFAULTS[model]),
            "tool_parameters": {
                "left": list(DEFAULT_GENTO_TOOL_PARAMETERS),
                "right": list(DEFAULT_GENTO_TOOL_PARAMETERS),
            },
            "speed_ratio": 100,
            "accel_ratio": 100,
        }
    }


def default_config(bag_storage_root: str | None = None) -> dict[str, Any]:
    if bag_storage_root is None:
        bag_storage_root = os.environ.get("BAG_STORAGE_ROOT", "").strip()
    if not bag_storage_root:
        host_home = os.environ.get("APEX_RUN_HOME", "").strip()
        if not host_home or not host_home.startswith("/") or host_home in {"/", "/root"}:
            raise ValueError("BAG_STORAGE_ROOT or host-resolved APEX_RUN_HOME is required; run the installation initializer")
        bag_storage_root = os.path.join(host_home, "BAG_STORAGE")
    if bag_storage_root.startswith("/"):
        bag_storage_root = os.path.normpath(bag_storage_root)
    return {
        "schema_version": CURRENT_SCHEMA_VERSION,
        "revision": 0,
        "deployment": {
            "robot_platform": "pro",
            "compute_platform": "orin",
            "robot_model": "pro_m6s_696_new",
            "teleop_mode": "controller",
            "ros": {
                "namespace": "tj",
                "domain_id": 55,
                "localhost_only": False,
                "dds": "fastdds",
                "cyclonedds_interface": "eth0",
            },
            "stand": {"shoulder_width_m": 0.401, "height_m": 1.121},
        },
        "profiles": {
            "pro": {arm: _pro_profile(arm) for arm in PRO_ARM_MODELS},
            "gento": {model: _gento_profile(model) for model in GENTO_MODELS},
        },
        "storage": {
            "bag_storage_root": bag_storage_root,
        },
        "recording": {
            "pro": {
                "allowed_topics": list(PRO_RECORDING_ALLOWED_TOPICS),
                "global_topics": list(PRO_RECORDING_GLOBAL_TOPICS),
            },
        },
        # Vendor and future-version values that this backend does not interpret.
        # Migrations preserve this object verbatim.
        "extensions": {},
    }


def cloned_defaults(bag_storage_root: str | None = None) -> dict[str, Any]:
    return copy.deepcopy(default_config(bag_storage_root))
