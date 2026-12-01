from __future__ import annotations

import shlex
from pathlib import Path
from typing import Any

import yaml

from apex_backend.config_models import active_profile_path, split_pro_robot_model


RUNTIME_FILES = (
    "runtime.env",
    "module-runtime.env",
    "robot_control.yaml",
    "teleop.yaml",
    "qp_controller.yaml",
    "qp_ik_tasks.yaml",
    "recording_playback.yaml",
)


def _ros_parameters(parameters: dict[str, Any]) -> dict[str, Any]:
    return {"/**": {"ros__parameters": parameters}}


def _dump_yaml(path: Path, value: dict[str, Any]) -> None:
    path.write_text(
        yaml.safe_dump(value, sort_keys=False, allow_unicode=True, default_flow_style=False),
        encoding="utf-8",
    )


def _runtime_env(config: dict[str, Any]) -> str:
    deployment = config["deployment"]
    ros = deployment["ros"]
    values: dict[str, Any] = {
        "APEX_CONFIG_SCHEMA_VERSION": config["schema_version"],
        "APEX_CONFIG_REVISION": config["revision"],
        "APEX_ROBOT_PLATFORM": deployment["robot_platform"],
        "APEX_COMPUTE_PLATFORM": deployment["compute_platform"],
        "APEX_ROBOT_MODEL": deployment["robot_model"],
        "APEX_TELEOP_MODE": deployment["teleop_mode"],
        "APEX_ROS_NAMESPACE": ros["namespace"],
        "ROS_DOMAIN_ID": ros["domain_id"],
        "ROS_LOCALHOST_ONLY": 1 if ros["localhost_only"] else 0,
        "APEX_DDS": ros["dds"],
        "APEX_CYCLONEDDS_INTERFACE": ros["cyclonedds_interface"],
        "APEX_STAND_SHOULDER_WIDTH_M": deployment["stand"]["shoulder_width_m"],
        "APEX_STAND_HEIGHT_M": deployment["stand"]["height_m"],
        "BAG_STORAGE_ROOT": config["storage"]["bag_storage_root"],
    }
    try:
        _, base_model = split_pro_robot_model(deployment["robot_model"])
        values["APEX_BASE_MODEL"] = base_model
    except ValueError:
        pass
    return "".join(f"export {key}={shlex.quote(str(value))}\n" for key, value in values.items())


def _qp_task_list(profile: dict[str, Any]) -> list[dict[str, Any]]:
    templates = {
        "left_hand": {
            "type": "relative_frame", "frame_name": "left_tool", "frame_type": "body",
            "root_name": "base_link", "root_type": "body",
        },
        "right_hand": {
            "type": "relative_frame", "frame_name": "right_tool", "frame_type": "body",
            "root_name": "base_link", "root_type": "body",
        },
        "left_elbow": {"type": "frame", "frame_name": "Link4_L", "frame_type": "body"},
        "right_elbow": {"type": "frame", "frame_name": "Link4_R", "frame_type": "body"},
    }
    result: list[dict[str, Any]] = []
    for name in ("left_hand", "right_hand", "left_elbow", "right_elbow"):
        task = {"name": name, **templates[name], **profile["qp_control"]["tasks"][name]}
        task["offset_se3"] = [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0]
        result.append(task)
    return result


def render_runtime(config: dict[str, Any], revision_dir: Path) -> None:
    revision_dir.mkdir(parents=True, exist_ok=False)
    platform, model = active_profile_path(config)
    profile = config["profiles"][platform][model]

    (revision_dir / "runtime.env").write_text(_runtime_env(config), encoding="utf-8")
    ros = config["deployment"]["ros"]
    common = {
        "BAG_STORAGE_ROOT": config["storage"]["bag_storage_root"],
        "ROS_DOMAIN_ID": ros["domain_id"], "ROS_LOCALHOST_ONLY": int(ros["localhost_only"]),
        "APEX_ROS_NAMESPACE": ros["namespace"],
        "APEX_CYCLONEDDS_INTERFACE": ros["cyclonedds_interface"],
        "RMW_IMPLEMENTATION": "rmw_cyclonedds_cpp" if ros["dds"] == "cyclone" else "rmw_fastrtps_cpp",
        "CYCLONEDDS_URI": "file:///etc/apex/cyclonedds.xml" if ros["dds"] == "cyclone" else "",
    }
    (revision_dir / "module-runtime.env").write_text(
        "".join(f"export {key}={shlex.quote(str(value))}\n" for key, value in common.items()), encoding="utf-8"
    )

    if platform == "pro":
        robot = profile["robot_control"]
        _dump_yaml(
            revision_dir / "robot_control.yaml",
            _ros_parameters({
                "robot_ip": robot["robot_ip"],
                "left_kd": robot["impedance"]["left"],
                "right_kd": robot["impedance"]["right"],
                "left_tool": robot["tool_parameters"]["left"],
                "right_tool": robot["tool_parameters"]["right"],
            }),
        )
        teleop = profile["teleop"]
        _dump_yaml(
            revision_dir / "teleop.yaml",
            _ros_parameters({
                "position_scale": teleop["arm_length_scale"],
                "use_incremental_control": teleop["use_incremental_control"],
                "home_joints": teleop["home_joints"],
                "home_vel_limit": teleop["home_velocity_limits"],
                "home_acc_limit": teleop["home_acceleration_limits"],
            }),
        )
        _dump_yaml(
            revision_dir / "qp_controller.yaml",
            _ros_parameters({}),
        )
        _dump_yaml(
            revision_dir / "qp_ik_tasks.yaml",
            {
                "joint_damping_weights": profile["qp_control"]["joint_damping_weights"],
                "tasks": _qp_task_list(profile),
            },
        )
    else:
        robot = profile["robot_control"]
        _dump_yaml(
            revision_dir / "robot_control.yaml",
            _ros_parameters({
                "robot_ip": robot["robot_ip"],
                "pd_cmd_cycle_time_ms": robot["pd_cmd_cycle_time_ms"],
                "publish_cmd_pos_debug": robot["publish_cmd_pos_debug"],
                "check_cmd_timestamp": robot["check_cmd_timestamp"],
                "left_pd": robot["impedance"]["left"],
                "right_pd": robot["impedance"]["right"],
                "body_pd": robot["impedance"]["body"],
                "left_tool": robot["tool_parameters"]["left"],
                "right_tool": robot["tool_parameters"]["right"],
                "speed_ratio": robot["speed_ratio"],
                "accel_ratio": robot["accel_ratio"],
            }),
        )
        _dump_yaml(revision_dir / "teleop.yaml", _ros_parameters({}))
        _dump_yaml(revision_dir / "qp_controller.yaml", _ros_parameters({}))
        _dump_yaml(revision_dir / "qp_ik_tasks.yaml", {})

    pro_recording = config["recording"]["pro"]
    _dump_yaml(
        revision_dir / "recording_playback.yaml",
        {
            "/**/data_bag_recorder": {
                "ros__parameters": {
                    "allowed_topics": pro_recording["allowed_topics"],
                    "global_topics": pro_recording["global_topics"],
                }
            }
        },
    )

    # Verify every generated YAML is parseable before the caller activates it.
    for filename in RUNTIME_FILES:
        if not filename.endswith(".yaml"):
            continue
        with (revision_dir / filename).open("r", encoding="utf-8") as stream:
            yaml.safe_load(stream)
