from __future__ import annotations

import ipaddress
import math
import os
import re
from typing import Any

from apex_backend.config_models import (
    CURRENT_SCHEMA_VERSION,
    GENTO_MODELS,
    normalize_gento_model,
    installed_product,
    PRO_ARM_MODELS,
    PRO_BASE_MODELS,
    active_profile_path,
    split_pro_robot_model,
    stand_geometry,
)


class ConfigValidationError(ValueError):
    def __init__(self, errors: list[dict[str, str]]):
        super().__init__(errors[0]["message"] if errors else "Invalid configuration")
        self.errors = errors


def _error(errors: list[dict[str, str]], path: str, message: str, code: str) -> None:
    errors.append({"path": path, "message": message, "code": code})


def _object(value: Any, path: str, errors: list[dict[str, str]]) -> dict[str, Any]:
    if not isinstance(value, dict):
        _error(errors, path, "必须是对象", "type")
        return {}
    return value


def _strict_keys(
    value: dict[str, Any], allowed: set[str], path: str, errors: list[dict[str, str]]
) -> None:
    for key in value:
        if key not in allowed:
            _error(errors, f"{path}.{key}".strip("."), "未知配置项", "unknown_field")


def _number(
    value: Any,
    path: str,
    errors: list[dict[str, str]],
    minimum: float | None = None,
    maximum: float | None = None,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        _error(errors, path, "必须是数值，不能使用字符串或布尔值", "type")
        return 0.0
    result = float(value)
    if not math.isfinite(result):
        _error(errors, path, "必须是有限数值", "finite")
    elif minimum is not None and result < minimum:
        _error(errors, path, f"不能小于 {minimum}", "minimum")
    elif maximum is not None and result > maximum:
        _error(errors, path, f"不能大于 {maximum}", "maximum")
    return result


def _integer(
    value: Any,
    path: str,
    errors: list[dict[str, str]],
    minimum: int | None = None,
    maximum: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        _error(errors, path, "必须是整数", "type")
        return 0
    if minimum is not None and value < minimum:
        _error(errors, path, f"不能小于 {minimum}", "minimum")
    if maximum is not None and value > maximum:
        _error(errors, path, f"不能大于 {maximum}", "maximum")
    return value


def _boolean(value: Any, path: str, errors: list[dict[str, str]]) -> None:
    if not isinstance(value, bool):
        _error(errors, path, "必须是布尔值", "type")


def _number_array(
    value: Any,
    path: str,
    length: int,
    errors: list[dict[str, str]],
    minimum: float | None = None,
    maximum: float | None = None,
) -> list[float]:
    if not isinstance(value, list):
        _error(errors, path, "必须是数组", "type")
        return []
    if len(value) != length:
        _error(errors, path, f"必须包含 {length} 项", "array_length")
    return [
        _number(item, f"{path}[{index}]", errors, minimum, maximum)
        for index, item in enumerate(value)
    ]


def _validate_robot_control(value: Any, path: str, errors: list[dict[str, str]]) -> None:
    node = _object(value, path, errors)
    _strict_keys(node, {"robot_ip", "impedance", "tool_parameters"}, path, errors)
    robot_ip = node.get("robot_ip")
    if not isinstance(robot_ip, str):
        _error(errors, f"{path}.robot_ip", "必须是 IPv4 字符串", "type")
    else:
        try:
            address = ipaddress.ip_address(robot_ip)
            if address.version != 4:
                raise ValueError
        except ValueError:
            _error(errors, f"{path}.robot_ip", "不是合法 IPv4 地址", "format")

    impedance = _object(node.get("impedance"), f"{path}.impedance", errors)
    _strict_keys(impedance, {"left", "right"}, f"{path}.impedance", errors)
    for side in ("left", "right"):
        side_node = _object(impedance.get(side), f"{path}.impedance.{side}", errors)
        _strict_keys(side_node, {"k", "d"}, f"{path}.impedance.{side}", errors)
        _number_array(side_node.get("k"), f"{path}.impedance.{side}.k", 7, errors, 0.0)
        _number_array(side_node.get("d"), f"{path}.impedance.{side}.d", 7, errors, 0.0)

    tool = _object(node.get("tool_parameters"), f"{path}.tool_parameters", errors)
    _strict_keys(tool, {"left", "right"}, f"{path}.tool_parameters", errors)
    for side in ("left", "right"):
        _number_array(tool.get(side), f"{path}.tool_parameters.{side}", 10, errors)


def _validate_gento_robot_control(
    value: Any, path: str, errors: list[dict[str, str]]
) -> None:
    node = _object(value, path, errors)
    allowed = {
        "robot_ip", "pd_cmd_cycle_time_ms", "publish_cmd_pos_debug",
        "check_cmd_timestamp", "impedance", "tool_parameters",
        "speed_ratio", "accel_ratio",
    }
    _strict_keys(node, allowed, path, errors)
    robot_ip = node.get("robot_ip")
    if not isinstance(robot_ip, str):
        _error(errors, f"{path}.robot_ip", "必须是 IPv4 字符串", "type")
    else:
        try:
            address = ipaddress.ip_address(robot_ip)
            if address.version != 4:
                raise ValueError
        except ValueError:
            _error(errors, f"{path}.robot_ip", "不是合法 IPv4 地址", "format")
    _integer(node.get("pd_cmd_cycle_time_ms"), f"{path}.pd_cmd_cycle_time_ms", errors, 1, 1000)
    _boolean(node.get("publish_cmd_pos_debug"), f"{path}.publish_cmd_pos_debug", errors)
    _boolean(node.get("check_cmd_timestamp"), f"{path}.check_cmd_timestamp", errors)
    for key in ("speed_ratio", "accel_ratio"):
        _integer(node.get(key), f"{path}.{key}", errors, 1, 100)

    impedance = _object(node.get("impedance"), f"{path}.impedance", errors)
    _strict_keys(impedance, {"left", "right", "body"}, f"{path}.impedance", errors)
    for side, length in (("left", 7), ("right", 7), ("body", 6)):
        side_node = _object(impedance.get(side), f"{path}.impedance.{side}", errors)
        _strict_keys(side_node, {"k", "d"}, f"{path}.impedance.{side}", errors)
        _number_array(side_node.get("k"), f"{path}.impedance.{side}.k", length, errors, 0.0)
        _number_array(side_node.get("d"), f"{path}.impedance.{side}.d", length, errors, 0.0)

    tool = _object(node.get("tool_parameters"), f"{path}.tool_parameters", errors)
    _strict_keys(tool, {"left", "right"}, f"{path}.tool_parameters", errors)
    for side in ("left", "right"):
        _number_array(tool.get(side), f"{path}.tool_parameters.{side}", 10, errors)


def _validate_teleop(value: Any, path: str, errors: list[dict[str, str]]) -> None:
    node = _object(value, path, errors)
    allowed = {
        "use_incremental_control", "arm_length_scale", "home_joints",
        "home_velocity_limits", "home_acceleration_limits",
    }
    _strict_keys(node, allowed, path, errors)
    _boolean(node.get("use_incremental_control"), f"{path}.use_incremental_control", errors)
    _number(node.get("arm_length_scale"), f"{path}.arm_length_scale", errors, 0.1, 3.0)
    # Conservative broad bounds. Exact per-model limits can be tightened in a
    # future schema without changing the API shape.
    _number_array(node.get("home_joints"), f"{path}.home_joints", 14, errors, -6.5, 6.5)
    _number_array(
        node.get("home_velocity_limits"), f"{path}.home_velocity_limits", 14, errors, 0.001, 5.0
    )
    _number_array(
        node.get("home_acceleration_limits"),
        f"{path}.home_acceleration_limits", 14, errors, 0.001, 20.0,
    )


def _validate_qp(value: Any, path: str, errors: list[dict[str, str]]) -> None:
    node = _object(value, path, errors)
    _strict_keys(node, {"joint_damping_weights", "tasks"}, path, errors)
    weights = _object(node.get("joint_damping_weights"), f"{path}.joint_damping_weights", errors)
    expected_joints = {f"Joint{i}_{side}" for side in ("L", "R") for i in range(1, 8)}
    _strict_keys(weights, expected_joints, f"{path}.joint_damping_weights", errors)
    for joint in sorted(expected_joints):
        _number(weights.get(joint), f"{path}.joint_damping_weights.{joint}", errors, 0.0, 1000.0)

    tasks = _object(node.get("tasks"), f"{path}.tasks", errors)
    expected_tasks = {"left_hand", "right_hand", "left_elbow", "right_elbow"}
    _strict_keys(tasks, expected_tasks, f"{path}.tasks", errors)
    for task_name in sorted(expected_tasks):
        task = _object(tasks.get(task_name), f"{path}.tasks.{task_name}", errors)
        _strict_keys(task, {"position_cost", "orientation_cost", "lm_damping"}, f"{path}.tasks.{task_name}", errors)
        for key in ("position_cost", "orientation_cost", "lm_damping"):
            _number(task.get(key), f"{path}.tasks.{task_name}.{key}", errors, 0.0, 10000.0)


def validate_config(config: dict[str, Any]) -> dict[str, Any]:
    errors: list[dict[str, str]] = []
    root = _object(config, "", errors)
    _strict_keys(
        root,
        {
            "schema_version", "revision", "deployment", "profiles", "storage",
            "recording", "extensions",
        },
        "",
        errors,
    )
    if root.get("schema_version") != CURRENT_SCHEMA_VERSION:
        _error(errors, "schema_version", f"必须为 {CURRENT_SCHEMA_VERSION}", "schema_version")
    _integer(root.get("revision"), "revision", errors, 0)

    deployment = _object(root.get("deployment"), "deployment", errors)
    _strict_keys(
        deployment,
        {"robot_platform", "compute_platform", "robot_model", "teleop_mode", "ros", "stand"},
        "deployment", errors,
    )
    platform = deployment.get("robot_platform")
    try:
        product = installed_product()
    except (OSError, ValueError) as exc:
        _error(errors, "deployment.robot_platform", str(exc), "release_manifest")
    else:
        if product is not None and platform != product:
            _error(errors, "deployment.robot_platform", "平台必须与已安装 Core 产品一致", "product_mismatch")
    if platform not in {"pro", "gento"}:
        _error(errors, "deployment.robot_platform", "只支持 pro 或 gento", "enum")
    if deployment.get("compute_platform") not in {"orin", "thor"}:
        _error(errors, "deployment.compute_platform", "只支持 orin 或 thor", "enum")
    if deployment.get("teleop_mode") not in {"controller", "dexhand"}:
        _error(errors, "deployment.teleop_mode", "只支持 controller 或 dexhand", "enum")
    robot_model = deployment.get("robot_model")
    valid_pro_robot_model = False
    if not isinstance(robot_model, str):
        _error(errors, "deployment.robot_model", "必须是字符串", "type")
    elif platform == "pro":
        try:
            _, base_model = split_pro_robot_model(robot_model)
            if base_model not in PRO_BASE_MODELS:
                raise ValueError
            valid_pro_robot_model = True
        except ValueError as exc:
            _error(errors, "deployment.robot_model", str(exc), "format")
    elif platform == "gento" and normalize_gento_model(robot_model) not in GENTO_MODELS:
        _error(errors, "deployment.robot_model", "不支持的 Gento 型号", "enum")

    ros = _object(deployment.get("ros"), "deployment.ros", errors)
    _strict_keys(ros, {"namespace", "domain_id", "localhost_only", "dds", "cyclonedds_interface"}, "deployment.ros", errors)
    namespace = ros.get("namespace")
    if not isinstance(namespace, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", namespace):
        _error(errors, "deployment.ros.namespace", "必须是合法的单层 ROS namespace", "format")
    _integer(ros.get("domain_id"), "deployment.ros.domain_id", errors, 0, 232)
    _boolean(ros.get("localhost_only"), "deployment.ros.localhost_only", errors)
    if ros.get("dds") not in {"fastdds", "cyclone"}:
        _error(errors, "deployment.ros.dds", "只支持 fastdds 或 cyclone", "enum")
    interface = ros.get("cyclonedds_interface")
    if not isinstance(interface, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]+", interface):
        _error(errors, "deployment.ros.cyclonedds_interface", "网卡名称格式非法", "format")

    stand = _object(deployment.get("stand"), "deployment.stand", errors)
    _strict_keys(stand, {"shoulder_width_m", "height_m"}, "deployment.stand", errors)
    _number(stand.get("shoulder_width_m"), "deployment.stand.shoulder_width_m", errors, 0.1, 2.0)
    _number(stand.get("height_m"), "deployment.stand.height_m", errors, 0.1, 3.0)
    shoulder_width = stand.get("shoulder_width_m")
    stand_height = stand.get("height_m")
    if (
        valid_pro_robot_model
        and isinstance(shoulder_width, (int, float))
        and not isinstance(shoulder_width, bool)
        and isinstance(stand_height, (int, float))
        and not isinstance(stand_height, bool)
        and math.isfinite(float(shoulder_width))
        and math.isfinite(float(stand_height))
    ):
        try:
            stand_geometry(robot_model, float(shoulder_width), float(stand_height))
        except ValueError as exc:
            _error(
                errors,
                "deployment.stand.shoulder_width_m",
                str(exc),
                "invalid_geometry",
            )

    profiles = _object(root.get("profiles"), "profiles", errors)
    _strict_keys(profiles, {"pro", "gento"}, "profiles", errors)
    pro_profiles = _object(profiles.get("pro"), "profiles.pro", errors)
    _strict_keys(pro_profiles, set(PRO_ARM_MODELS), "profiles.pro", errors)
    for arm_model in PRO_ARM_MODELS:
        profile_path = f"profiles.pro.{arm_model}"
        profile = _object(pro_profiles.get(arm_model), profile_path, errors)
        _strict_keys(profile, {"robot_control", "teleop", "qp_control"}, profile_path, errors)
        _validate_robot_control(profile.get("robot_control"), f"{profile_path}.robot_control", errors)
        _validate_teleop(profile.get("teleop"), f"{profile_path}.teleop", errors)
        _validate_qp(profile.get("qp_control"), f"{profile_path}.qp_control", errors)
    gento_profiles = _object(profiles.get("gento"), "profiles.gento", errors)
    _strict_keys(gento_profiles, set(GENTO_MODELS), "profiles.gento", errors)
    for model_name in GENTO_MODELS:
        profile_path = f"profiles.gento.{model_name}"
        profile = _object(gento_profiles.get(model_name), profile_path, errors)
        _strict_keys(profile, {"robot_control"}, profile_path, errors)
        _validate_gento_robot_control(
            profile.get("robot_control"), f"{profile_path}.robot_control", errors
        )

    storage = _object(root.get("storage"), "storage", errors)
    _strict_keys(storage, {"bag_storage_root"}, "storage", errors)
    bag_storage_root = storage.get("bag_storage_root")
    if not isinstance(bag_storage_root, str):
        _error(errors, "storage.bag_storage_root", "必须是绝对路径字符串", "type")
    elif (
        not bag_storage_root.startswith("/")
        or bag_storage_root == "/"
        or len(bag_storage_root) > 4096
        or any(char in bag_storage_root for char in (":", ",", "\n", "\r", "\x00"))
        or os.path.normpath(bag_storage_root) != bag_storage_root
    ):
        _error(
            errors,
            "storage.bag_storage_root",
            "必须是规范化绝对路径，不能是根目录，且不能包含冒号、逗号、换行、NUL、. 或 .. 路径段",
            "format",
        )
    else:
        parts = tuple(part for part in bag_storage_root.split("/") if part)
        host_home = os.environ.get("APEX_RUN_HOME", "").strip().rstrip("/")
        allowed_location = (
            (host_home not in {"", "/root"} and host_home.startswith("/") and bag_storage_root.startswith(host_home + "/"))
            or
            (len(parts) >= 3 and parts[0] == "media")
            or (len(parts) >= 2 and parts[0] == "mnt")
            or (len(parts) >= 3 and parts[0] == "home")
        )
        if not allowed_location:
            _error(
                errors,
                "storage.bag_storage_root",
                "仅允许 /media/<用户>/<目录>、/mnt/<目录> 或 /home/<用户>/<目录> 下的专用子目录",
                "unsafe_mount_root",
            )

    recording = _object(root.get("recording"), "recording", errors)
    _strict_keys(recording, {"pro"}, "recording", errors)
    pro_recording = _object(recording.get("pro"), "recording.pro", errors)
    _strict_keys(
        pro_recording, {"allowed_topics", "global_topics"}, "recording.pro", errors
    )
    topic_pattern = re.compile(r"^/[A-Za-z_][A-Za-z0-9_]*(/[A-Za-z_][A-Za-z0-9_]*)*$")
    validated_topic_lists: dict[str, list[str]] = {}
    for key, minimum, maximum in (
        ("allowed_topics", 1, 128), ("global_topics", 0, 32)
    ):
        value = pro_recording.get(key)
        path = f"recording.pro.{key}"
        if not isinstance(value, list):
            _error(errors, path, "必须是 ROS 话题字符串数组", "type")
            continue
        if len(value) < minimum or len(value) > maximum:
            _error(errors, path, f"数量必须在 {minimum} 到 {maximum} 之间", "array_length")
        if len(set(item for item in value if isinstance(item, str))) != len(value):
            _error(errors, path, "不允许重复话题", "unique")
        for index, topic in enumerate(value):
            if not isinstance(topic, str) or not topic_pattern.fullmatch(topic):
                _error(
                    errors,
                    f"{path}[{index}]",
                    "必须是规范化绝对 ROS 话题名，例如 /control/ik_request",
                    "format",
                )
        validated_topic_lists[key] = [item for item in value if isinstance(item, str)]
    allowed_topics = set(validated_topic_lists.get("allowed_topics", []))
    for index, topic in enumerate(validated_topic_lists.get("global_topics", [])):
        if topic not in allowed_topics:
            _error(
                errors,
                f"recording.pro.global_topics[{index}]",
                "全局话题必须同时包含在 allowed_topics 中",
                "subset",
            )

    if not isinstance(root.get("extensions"), dict):
        _error(errors, "extensions", "必须是对象", "type")

    try:
        active_profile_path(root)
    except (KeyError, ValueError) as exc:
        _error(errors, "deployment.robot_model", str(exc), "active_profile")
    if errors:
        raise ConfigValidationError(errors)
    return root


def normalize_runtime_floats(config: dict[str, Any]) -> dict[str, Any]:
    """Normalize fields consumed as ROS doubles without accepting strings."""
    platform, model = active_profile_path(config)
    profile = config["profiles"][platform][model]
    robot = profile["robot_control"]
    impedance_sides = (
        ("left", "right") if platform == "pro" else ("left", "right", "body")
    )
    for side in impedance_sides:
        robot["impedance"][side]["k"] = [float(value) for value in robot["impedance"][side]["k"]]
        robot["impedance"][side]["d"] = [float(value) for value in robot["impedance"][side]["d"]]
    for side in ("left", "right"):
        robot["tool_parameters"][side] = [float(value) for value in robot["tool_parameters"][side]]
    if platform == "pro":
        teleop = profile["teleop"]
        teleop["arm_length_scale"] = float(teleop["arm_length_scale"])
        for key in ("home_joints", "home_velocity_limits", "home_acceleration_limits"):
            teleop[key] = [float(value) for value in teleop[key]]
        qp = profile["qp_control"]
        qp["joint_damping_weights"] = {key: float(value) for key, value in qp["joint_damping_weights"].items()}
        for task in qp["tasks"].values():
            for key in ("position_cost", "orientation_cost", "lm_damping"):
                task[key] = float(task[key])
    for key in ("shoulder_width_m", "height_m"):
        config["deployment"]["stand"][key] = float(config["deployment"]["stand"][key])
    return config
