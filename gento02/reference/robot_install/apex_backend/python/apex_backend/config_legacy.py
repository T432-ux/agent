from __future__ import annotations

import copy
import os
import shlex
from pathlib import Path
from typing import Any

import yaml

from apex_backend.config_models import (
    PRO_ARM_MODELS,
    GENTO_MODELS,
    GENTO_FACTORY_MODELS,
    normalize_gento_model,
    active_profile_path,
    cloned_defaults,
    split_pro_robot_model,
)


ENV_TO_CONFIG = {
    "BAG_STORAGE_ROOT": ("storage", "bag_storage_root"),
    "APEX_ROBOT_PLATFORM": ("deployment", "robot_platform"),
    "APEX_COMPUTE_PLATFORM": ("deployment", "compute_platform"),
    "APEX_ROBOT_MODEL": ("deployment", "robot_model"),
    "APEX_TELEOP_MODE": ("deployment", "teleop_mode"),
    "APEX_ROS_NAMESPACE": ("deployment", "ros", "namespace"),
    "APEX_DDS": ("deployment", "ros", "dds"),
    "APEX_CYCLONEDDS_INTERFACE": ("deployment", "ros", "cyclonedds_interface"),
}


def read_env_file(path: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        if path.is_symlink():
            raise ValueError(f"Broken deployment environment link: {path}")
        return result
    except OSError as exc:
        raise ValueError(f"Cannot read deployment environment {path}: {exc}") from exc
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:]
        try:
            fields = shlex.split(line, comments=True)
        except ValueError as exc:
            raise ValueError(f"Invalid deployment environment {path}: {exc}") from exc
        if len(fields) != 1 or "=" not in fields[0]:
            raise ValueError(f"Invalid deployment environment assignment in {path}")
        key, value = fields[0].split("=", 1)
        result[key] = value
    return result


def _set_path(config: dict[str, Any], path: tuple[str, ...], value: Any) -> None:
    node = config
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = value


def _normalize_robot_model(platform: str, model: str) -> str:
    aliases = {"m6_696": "m6s_696", "m3_615": "m3s_615", "m6_809": "m6s_809"}
    model = model.strip().lower()
    if platform != "pro":
        return normalize_gento_model(model)
    if model.startswith("pro_"):
        parts = model.split("_")
        base = parts[-1]
        arm = "_".join(parts[1:-1])
        return f"pro_{aliases.get(arm, arm)}_{base}"
    parts = model.split("_")
    if parts and parts[0] in {"legacy", "new", "m6stand", "m6litestand", "user"}:
        arm = "_".join(parts[1:])
        return f"pro_{aliases.get(arm, arm)}_{parts[0]}"
    return model


def _package_share(package: str) -> Path | None:
    try:
        from ament_index_python.packages import get_package_share_directory
        return Path(get_package_share_directory(package))
    except Exception:
        root = Path(__file__).resolve().parents[3]
        source_paths = {
            "marvin_ros_control": root / "robot_node/marvin_ros2_control",
            "marvin_teleop": root / "robot_node/marvin_teleop",
            "marvin_qp_controller": root / "robot_node/marvin_qp_controller",
            "apex_tool": root / "tools/apex_tool",
        }
        candidate = source_paths.get(package)
        return candidate if candidate and candidate.exists() else None


def _yaml(path: Path | None) -> dict[str, Any]:
    if path is None or not path.exists():
        return {}
    try:
        value = yaml.safe_load(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, yaml.YAMLError):
        return {}


def _ros_params(value: dict[str, Any]) -> dict[str, Any]:
    wildcard = value.get("/**", {})
    return wildcard.get("ros__parameters", {}) if isinstance(wildcard, dict) else {}


def _overlay_active_pro_profile(config: dict[str, Any], arm_model: str) -> None:
    profile = config["profiles"]["pro"][arm_model]
    control_share = _package_share("marvin_ros_control")
    common = _ros_params(_yaml(control_share / "config/robot_param_common.yaml" if control_share else None))
    model = _ros_params(_yaml(control_share / f"config/robot_param_{arm_model}.yaml" if control_share else None))
    robot = profile["robot_control"]
    if isinstance(common.get("robot_ip"), str):
        robot["robot_ip"] = common["robot_ip"]
    for yaml_key, config_key in (("left_tool", "left"), ("right_tool", "right")):
        if isinstance(common.get(yaml_key), list):
            robot["tool_parameters"][config_key] = copy.deepcopy(common[yaml_key])
    for yaml_key, config_key in (("left_kd", "left"), ("right_kd", "right")):
        if isinstance(model.get(yaml_key), dict):
            robot["impedance"][config_key] = copy.deepcopy(model[yaml_key])

    teleop_share = _package_share("marvin_teleop")
    teleop_params = _ros_params(_yaml(teleop_share / f"config/robot_param_{arm_model}.yaml" if teleop_share else None))
    teleop = profile["teleop"]
    mapping = {
        "use_incremental_control": "use_incremental_control",
        "position_scale": "arm_length_scale",
        "home_joints": "home_joints",
        "home_vel_limit": "home_velocity_limits",
        "home_acc_limit": "home_acceleration_limits",
    }
    for source, destination in mapping.items():
        if source in teleop_params:
            teleop[destination] = copy.deepcopy(teleop_params[source])

    qp_share = _package_share("marvin_qp_controller")
    tasks = _yaml(qp_share / f"config/{arm_model}/ik_tasks.yaml" if qp_share else None)
    if isinstance(tasks.get("joint_damping_weights"), dict):
        profile["qp_control"]["joint_damping_weights"] = copy.deepcopy(tasks["joint_damping_weights"])
    for task in tasks.get("tasks", []) if isinstance(tasks.get("tasks"), list) else []:
        name = task.get("name") if isinstance(task, dict) else None
        if name in profile["qp_control"]["tasks"]:
            for key in ("position_cost", "orientation_cost", "lm_damping"):
                if key in task:
                    profile["qp_control"]["tasks"][name][key] = task[key]


def _overlay_gento_profiles(config: dict[str, Any]) -> None:
    share = _package_share("marvin_ros_control")
    if share is None:
        return
    model_files = ((model, f"robot_param_{GENTO_FACTORY_MODELS[model]}.yaml") for model in GENTO_MODELS)
    for model, filename in model_files:
        params = _ros_params(_yaml(share / "config" / filename))
        robot = config["profiles"]["gento"][model]["robot_control"]
        scalar_mapping = {
            "robot_ip": "robot_ip",
            "pd_cmd_cycle_time_ms": "pd_cmd_cycle_time_ms",
            "publish_cmd_pos_debug": "publish_cmd_pos_debug",
            "check_cmd_timestamp": "check_cmd_timestamp",
            "speed_ratio": "speed_ratio",
            "accel_ratio": "accel_ratio",
        }
        for source, destination in scalar_mapping.items():
            if source in params:
                robot[destination] = copy.deepcopy(params[source])
        for source, destination in (
            ("left_pd", "left"), ("right_pd", "right"), ("body_pd", "body")
        ):
            if isinstance(params.get(source), dict):
                robot["impedance"][destination] = copy.deepcopy(params[source])
        for source, destination in (("left_tool", "left"), ("right_tool", "right")):
            if isinstance(params.get(source), list):
                robot["tool_parameters"][destination] = copy.deepcopy(params[source])


def import_legacy_config(env_file: Path | None = None) -> tuple[dict[str, Any], list[str]]:
    env_path = env_file or Path(os.environ.get("APEX_ENV_FILE", "/etc/apex/apex.env"))
    values = read_env_file(env_path)
    config = cloned_defaults(values.get("BAG_STORAGE_ROOT") or None)
    for key, path in ENV_TO_CONFIG.items():
        if key in values and values[key] != "":
            if key == "APEX_ROS_NAMESPACE":
                normalized = values[key].strip().strip("/")
            elif key == "BAG_STORAGE_ROOT":
                normalized = os.path.normpath(values[key].strip())
            else:
                normalized = values[key].strip().lower()
            _set_path(config, path, normalized)
    config["deployment"]["robot_model"] = _normalize_robot_model(
        config["deployment"]["robot_platform"], config["deployment"]["robot_model"]
    )
    if "ROS_DOMAIN_ID" in values:
        try:
            config["deployment"]["ros"]["domain_id"] = int(values["ROS_DOMAIN_ID"])
        except ValueError:
            pass
    if "ROS_LOCALHOST_ONLY" in values:
        config["deployment"]["ros"]["localhost_only"] = values["ROS_LOCALHOST_ONLY"].lower() in {"1", "true", "yes"}
    stand_fields = (
        ("APEX_STAND_SHOULDER_WIDTH_M", "shoulder_width_m"),
        ("APEX_STAND_HEIGHT_M", "height_m"),
    )
    for env_key, config_key in stand_fields:
        if env_key in values:
            try:
                config["deployment"]["stand"][config_key] = float(values[env_key])
            except ValueError:
                pass

    platform = config["deployment"]["robot_platform"]
    if platform == "pro":
        try:
            split_pro_robot_model(config["deployment"]["robot_model"])
        except ValueError:
            config["deployment"]["robot_model"] = "pro_m6s_696_new"
        # Seed every arm profile from its installed model YAML. A later model
        # switch must not inherit the old arm's tuning or a frontend defaults.
        for arm_model in PRO_ARM_MODELS:
            _overlay_active_pro_profile(config, arm_model)
    _overlay_gento_profiles(config)
    # apex.env is the customer's explicit deployment override. Apply it after
    # importing immutable factory YAML so the selected profile cannot overwrite
    # the installer/customer value during first-run migration.
    robot_ip = values.get("APEX_ROBOT_IP", "").strip()
    if robot_ip:
        profile_platform, profile_model = active_profile_path(config)
        config["profiles"][profile_platform][profile_model]["robot_control"][
            "robot_ip"
        ] = robot_ip
    config["revision"] = 0
    notes = [f"imported legacy configuration from {env_path}"]
    return config, notes
