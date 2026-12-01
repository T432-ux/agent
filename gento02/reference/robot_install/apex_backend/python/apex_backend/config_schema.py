from __future__ import annotations

import copy
from typing import Any

from apex_backend.config_models import (
    GENTO_MODELS,
    normalize_gento_model,
    installed_product,
    CONFIG_API_VERSION,
    CURRENT_SCHEMA_VERSION,
    PRO_ARM_MODELS,
    PRO_BASE_MODELS,
    cloned_defaults,
    split_pro_robot_model,
)


HOME_LABELS = [f"Joint{index}_{side}" for side in ("L", "R") for index in range(1, 8)]
TOOL_DYNAMICS_LABELS = [
    "mass", "mcp_x", "mcp_y", "mcp_z",
    "inertia_xx", "inertia_xy", "inertia_xz",
    "inertia_yy", "inertia_yz", "inertia_zz",
]
BODY_LABELS = [f"BodyJoint{index}" for index in range(1, 7)]


def _number(
    title: str,
    unit: str = "",
    minimum: float | None = None,
    maximum: float | None = None,
    danger: str = "normal",
) -> dict[str, Any]:
    value: dict[str, Any] = {
        "title": title,
        "type": "number",
        "x-runtime-type": "float64",
        "x-danger-level": danger,
        "x-field-version": 1,
    }
    if unit:
        value["x-unit"] = unit
    if minimum is not None:
        value["minimum"] = minimum
    if maximum is not None:
        value["maximum"] = maximum
    return value


def _number_array(
    title: str,
    length: int,
    unit: str,
    minimum: float | None = None,
    maximum: float | None = None,
    item_labels: list[str] | None = None,
) -> dict[str, Any]:
    value = {
        "title": title,
        "type": "array",
        "minItems": length,
        "maxItems": length,
        "items": _number("", unit, minimum, maximum),
        "x-field-version": 1,
    }
    if item_labels is not None:
        value["x-item-labels"] = item_labels
    return value


def _object(title: str, properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {
        "title": title,
        "type": "object",
        "properties": properties,
        "required": required or list(properties),
        "additionalProperties": False,
        "x-field-version": 1,
        "x-order": list(properties),
    }


def _with_defaults(node: dict[str, Any], defaults: Any) -> None:
    if "properties" in node and isinstance(defaults, dict):
        for key, child in node["properties"].items():
            if key in defaults:
                _with_defaults(child, defaults[key])
        return
    node["default"] = copy.deepcopy(defaults)


def _active_profile_schema(platform: str) -> dict[str, Any]:
    if platform != "pro":
        def arm_pd(side: str) -> dict[str, Any]:
            labels = [f"Joint{index}_{side}" for index in range(1, 8)]
            return _object(
                "单臂 PD",
                {
                    "k": _number_array("刚度 K", 7, "Nm/rad", 0.0, item_labels=labels),
                    "d": _number_array("阻尼 D", 7, "Nms/rad", 0.0, item_labels=labels),
                },
            )
        body_pd = _object(
            "机身 PD",
            {
                "k": _number_array("刚度 K", 6, "mixed", 0.0, item_labels=BODY_LABELS),
                "d": _number_array("阻尼 D", 6, "mixed", 0.0, item_labels=BODY_LABELS),
            },
        )
        robot_control = _object(
            "Gento Robot",
            {
                "robot_ip": {
                    "title": "Robot IP", "type": "string", "format": "ipv4",
                    "x-danger-level": "high", "x-field-version": 1,
                },
                "pd_cmd_cycle_time_ms": {
                    "title": "PD 指令周期", "type": "integer", "minimum": 1,
                    "maximum": 1000, "x-unit": "ms", "x-danger-level": "high",
                    "x-field-version": 1,
                },
                "publish_cmd_pos_debug": {
                    "title": "发布位置指令调试数据", "type": "boolean", "x-field-version": 1,
                },
                "check_cmd_timestamp": {
                    "title": "检查指令时间戳", "type": "boolean", "x-field-version": 1,
                },
                "impedance": _object(
                    "PD 参数", {"left": arm_pd("L"), "right": arm_pd("R"), "body": body_pd}
                ),
                "tool_parameters": _object(
                    "末端工具动力学参数",
                    {
                        "left": _number_array("左工具参数", 10, "mixed", item_labels=TOOL_DYNAMICS_LABELS),
                        "right": _number_array("右工具参数", 10, "mixed", item_labels=TOOL_DYNAMICS_LABELS),
                    },
                ),
                "speed_ratio": {
                    "title": "速度比例", "type": "integer", "minimum": 1,
                    "maximum": 100, "x-unit": "%", "x-field-version": 1,
                },
                "accel_ratio": {
                    "title": "加速度比例", "type": "integer", "minimum": 1,
                    "maximum": 100, "x-unit": "%", "x-field-version": 1,
                },
            },
        )
        robot_control["x-restart-modules"] = ["robot"]
        robot_control["x-active-model-scoped"] = True
        return _object("当前 Gento 型号", {"robot_control": robot_control})

    def impedance_side(side: str) -> dict[str, Any]:
        labels = [f"Joint{index}_{side}" for index in range(1, 8)]
        return _object(
            "单臂阻抗参数",
            {
                "k": _number_array("刚度 K", 7, "Nm/rad", 0.0, item_labels=labels),
                "d": _number_array("阻尼 D", 7, "Nms/rad", 0.0, item_labels=labels),
            },
        )
    robot_control = _object(
        "机器人控制",
        {
            "robot_ip": {
                "title": "Robot IP", "type": "string", "format": "ipv4",
                "x-danger-level": "high", "x-field-version": 1,
            },
            "impedance": _object("阻抗 K/D", {"left": impedance_side("L"), "right": impedance_side("R")}),
            "tool_parameters": _object(
                "末端工具动力学参数",
                {
                    "left": _number_array("左工具参数", 10, "mixed", item_labels=TOOL_DYNAMICS_LABELS),
                    "right": _number_array("右工具参数", 10, "mixed", item_labels=TOOL_DYNAMICS_LABELS),
                },
            ),
        },
    )
    robot_control["x-restart-modules"] = ["robot"]
    robot_control["x-active-model-scoped"] = True
    teleop = _object(
        "遥操作",
        {
            "use_incremental_control": {"title": "增量控制", "type": "boolean", "default": True, "x-field-version": 1},
            "arm_length_scale": _number("臂长比例", "ratio", 0.1, 3.0, "high"),
            "home_joints": _number_array("Home 关节位置", 14, "rad", -6.5, 6.5, HOME_LABELS),
            "home_velocity_limits": _number_array("Home 速度限制", 14, "rad/s", 0.001, 5.0, HOME_LABELS),
            "home_acceleration_limits": _number_array("Home 加速度限制", 14, "rad/s²", 0.001, 20.0, HOME_LABELS),
        },
    )
    teleop["x-restart-modules"] = ["teleop"]
    teleop["x-active-model-scoped"] = True
    task_schema = _object(
        "QP Task Cost",
        {
            "position_cost": _number("位置权重", minimum=0.0, maximum=10000.0, danger="high"),
            "orientation_cost": _number("姿态权重", minimum=0.0, maximum=10000.0, danger="high"),
            "lm_damping": _number("LM 阻尼", minimum=0.0, maximum=10000.0, danger="high"),
        },
    )
    weights = {
        f"Joint{index}_{side}": _number(f"Joint{index}_{side}", minimum=0.0, maximum=1000.0, danger="high")
        for side in ("L", "R") for index in range(1, 8)
    }
    qp = _object(
        "QP Controller",
        {
            "joint_damping_weights": _object("关节阻尼权重", weights),
            "tasks": _object(
                "IK Tasks",
                {name: task_schema for name in ("left_hand", "right_hand", "left_elbow", "right_elbow")},
            ),
        },
    )
    qp["x-restart-modules"] = ["teleop"]
    qp["x-active-model-scoped"] = True
    return _object("当前 Pro 臂型配置", {"robot_control": robot_control, "teleop": teleop, "qp_control": qp})


def config_patch_schema(platform: str, robot_model: str) -> dict[str, Any]:
    pro_robot_models = [
        f"pro_{arm}_{base}"
        for arm in PRO_ARM_MODELS
        for base in PRO_BASE_MODELS
    ]
    product = installed_product()
    platforms = [product] if product else ["pro", "gento"]
    robot_models = (list(GENTO_MODELS) if product == "gento" else pro_robot_models if product == "pro" else [*pro_robot_models, *GENTO_MODELS])
    deployment = _object(
        "部署配置",
        {
            "robot_platform": {"title": "机器人平台", "type": "string", "enum": platforms, "enumNames": [value.title() for value in platforms], "x-field-version": 1},
            "compute_platform": {"title": "计算平台", "type": "string", "enum": ["orin", "thor"], "enumNames": ["Orin", "Thor"], "readOnly": True, "x-field-version": 1, "x-restart-modules": ["backend"]},
            "robot_model": {
                "title": "机器人型号", "type": "string",
                "enum": robot_models, "enumNames": robot_models,
                "x-models-by-platform": {
                    "pro": pro_robot_models,
                    "gento": list(GENTO_MODELS),
                },
                "x-field-version": 1,
            },
            "teleop_mode": {"title": "遥操输入", "type": "string", "enum": ["controller", "dexhand"], "enumNames": ["手柄", "灵巧手"], "x-field-version": 1},
            "ros": _object(
                "ROS 与 DDS",
                {
                    "namespace": {"title": "ROS Namespace", "type": "string", "pattern": "^[A-Za-z][A-Za-z0-9_]*$", "x-field-version": 1},
                    "domain_id": {"title": "ROS Domain ID", "type": "integer", "minimum": 0, "maximum": 232, "x-field-version": 1},
                    "localhost_only": {"title": "仅本机", "type": "boolean", "x-field-version": 1},
                    "dds": {"title": "DDS", "type": "string", "enum": ["fastdds", "cyclone"], "enumNames": ["Fast DDS", "Cyclone DDS"], "x-field-version": 1},
                    "cyclonedds_interface": {"title": "Cyclone DDS 网卡", "type": "string", "pattern": "^[A-Za-z0-9_.:-]+$", "x-field-version": 1},
                },
            ),
            "stand": _object(
                "支架尺寸",
                {
                    "shoulder_width_m": _number("左右一轴中心距离", "m", 0.1, 2.0, "high"),
                    "height_m": _number("地面到一轴中心高度", "m", 0.1, 3.0, "high"),
                },
            ),
        },
    )
    deployment["properties"]["stand"]["x-read-only"] = not (
        platform == "pro" and robot_model.endswith("_user")
    )
    storage = _object(
        "存储",
        {
            "bag_storage_root": {
                "title": "Bag 存储根目录",
                "description": "宿主机安全存储子目录；仅允许 /media/<用户>/、/mnt/ 或 /home/<用户>/ 下，录制数据位于 recorded_bags 子目录",
                "type": "string",
                "pattern": "^/(media/[^/]+/[^/]+|mnt/[^/]+|home/[^/]+/[^/]+)(/[^,\\r\\n]+)*$",
                "minLength": 2,
                "maxLength": 4096,
                "x-danger-level": "high",
                "x-field-version": 1,
            },
        },
    )
    storage["x-restart-modules"] = ["teleop", "backend"]
    topic_item = {
        "type": "string",
        "pattern": "^/[A-Za-z_][A-Za-z0-9_]*(/[A-Za-z_][A-Za-z0-9_]*)*$",
        "x-field-version": 1,
    }
    recording = _object(
        "Pro 数据录制",
        {
            "pro": _object(
                "Pro 录制话题白名单",
                {
                    "allowed_topics": {
                        "title": "允许录制的话题",
                        "description": "仅白名单内且运行时已发现的话题可写入数据 MCAP；非全局项会自动加 ROS namespace",
                        "type": "array",
                        "minItems": 1,
                        "maxItems": 128,
                        "uniqueItems": True,
                        "items": topic_item,
                        "x-danger-level": "high",
                        "x-field-version": 1,
                    },
                    "global_topics": {
                        "title": "保持全局命名的话题",
                        "description": "必须同时存在于允许录制的话题中；这些话题不会自动加 ROS namespace",
                        "type": "array",
                        "minItems": 0,
                        "maxItems": 32,
                        "uniqueItems": True,
                        "items": topic_item,
                        "x-danger-level": "high",
                        "x-field-version": 1,
                    },
                },
            ),
        },
    )
    recording["x-restart-modules"] = ["teleop"]
    recording["x-applicable-platforms"] = ["pro"]
    result = {
        "$schema": "http://json-schema.org/draft-07/schema#",
        "$id": f"urn:gento:apex:config-patch:v{CURRENT_SCHEMA_VERSION}",
        "title": "Apex 统一配置修改",
        "description": "Schema 描述 patch 字段；未提交字段保持不变，null 表示恢复 Backend 默认值。",
        "type": "object",
        "properties": {
            "deployment": deployment,
            "active_profile": _active_profile_schema(platform),
            "storage": storage,
            "recording": recording,
            "extensions": {"title": "厂商扩展", "type": "object", "x-field-version": 1},
        },
        "additionalProperties": False,
        "x-order": [
            "deployment", "active_profile", "storage", "recording",
            "extensions",
        ],
        "x-api-version": CONFIG_API_VERSION,
        "x-schema-version": CURRENT_SCHEMA_VERSION,
        "x-active-context": {"robot_platform": platform, "robot_model": robot_model},
        "x-supported-pro-arm-models": list(PRO_ARM_MODELS),
        "x-compatibility": {
            "missingField": "use_backend_default",
            "nullPatchValue": "reset_to_backend_default",
            "unknownPatchField": "reject",
            "unknownStoredExtension": "preserve",
            "concurrency": "base_revision_required",
        },
    }
    defaults = cloned_defaults()
    if platform == "pro":
        active_model, _ = split_pro_robot_model(robot_model)
    else:
        active_model = normalize_gento_model(robot_model)
    form_defaults = {
        "deployment": defaults["deployment"],
        "active_profile": defaults["profiles"][platform][active_model],
        "storage": defaults["storage"],
        "recording": defaults["recording"],
        "extensions": defaults["extensions"],
    }
    _with_defaults(result, form_defaults)
    return result
