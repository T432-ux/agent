from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

from apex_backend.config_manager import ConfigManager, ConfigManagerError


ALLOWED_SELECTIONS = {
    "APEX_ROBOT_PLATFORM",
    "APEX_COMPUTE_PLATFORM",
    "APEX_ROBOT_MODEL",
    "APEX_STAND_SHOULDER_WIDTH_M",
    "APEX_STAND_HEIGHT_M",
    "APEX_ROBOT_IP",
    "APEX_TELEOP_MODE",
    "APEX_DDS",
    "APEX_CYCLONEDDS_INTERFACE",
    "ROS_DOMAIN_ID",
    "ROS_LOCALHOST_ONLY",
    "APEX_ROS_NAMESPACE",
}


def read_selection(path: str | Path) -> dict[str, str]:
    source = Path(path)
    try:
        payload = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ConfigManagerError(f"Cannot read installer selection: {exc}") from exc
    if not isinstance(payload, dict) or payload.get("schema_version") != 1:
        raise ConfigManagerError("Unsupported installer selection schema")
    values = payload.get("values")
    if not isinstance(values, dict) or any(
        not isinstance(key, str) or not isinstance(value, str)
        for key, value in values.items()
    ):
        raise ConfigManagerError("Installer selection values must be strings")
    unknown = sorted(set(values) - ALLOWED_SELECTIONS)
    if unknown:
        raise ConfigManagerError(
            "Unsupported installer selection fields: " + ", ".join(unknown)
        )
    return values


def _integer(value: str, name: str) -> int:
    try:
        return int(value)
    except ValueError as exc:
        raise ConfigManagerError(f"Invalid installer value for {name}: {value!r}") from exc


def _float(value: str, name: str) -> float:
    try:
        return float(value)
    except ValueError as exc:
        raise ConfigManagerError(f"Invalid installer value for {name}: {value!r}") from exc


def reconcile(manager: ConfigManager, values: dict[str, str]) -> dict[str, Any]:
    snapshot = manager.read()
    initial_revision = int(snapshot["revision"])
    deployment: dict[str, Any] = {}
    direct = {
        "APEX_ROBOT_PLATFORM": "robot_platform",
        "APEX_COMPUTE_PLATFORM": "compute_platform",
        "APEX_ROBOT_MODEL": "robot_model",
        "APEX_TELEOP_MODE": "teleop_mode",
    }
    for environment_key, config_key in direct.items():
        if environment_key in values:
            deployment[config_key] = values[environment_key]

    stand: dict[str, float] = {}
    if "APEX_STAND_SHOULDER_WIDTH_M" in values:
        stand["shoulder_width_m"] = _float(
            values["APEX_STAND_SHOULDER_WIDTH_M"], "APEX_STAND_SHOULDER_WIDTH_M"
        )
    if "APEX_STAND_HEIGHT_M" in values:
        stand["height_m"] = _float(values["APEX_STAND_HEIGHT_M"], "APEX_STAND_HEIGHT_M")
    if stand:
        deployment["stand"] = stand

    ros: dict[str, Any] = {}
    ros_direct = {
        "APEX_DDS": "dds",
        "APEX_CYCLONEDDS_INTERFACE": "cyclonedds_interface",
        "APEX_ROS_NAMESPACE": "namespace",
    }
    for environment_key, config_key in ros_direct.items():
        if environment_key in values:
            ros[config_key] = values[environment_key]
    if "ROS_DOMAIN_ID" in values:
        ros["domain_id"] = _integer(values["ROS_DOMAIN_ID"], "ROS_DOMAIN_ID")
    if "ROS_LOCALHOST_ONLY" in values:
        localhost = _integer(values["ROS_LOCALHOST_ONLY"], "ROS_LOCALHOST_ONLY")
        if localhost not in (0, 1):
            raise ConfigManagerError("ROS_LOCALHOST_ONLY must be 0 or 1")
        ros["localhost_only"] = bool(localhost)
    if ros:
        deployment["ros"] = ros

    if deployment:
        manager.save_patch(
            {"deployment": deployment},
            int(snapshot["revision"]),
            str(snapshot["config"]["deployment"]["robot_model"]),
            int(snapshot["schema_version"]),
            allow_compute_platform_change=True,
        )
        snapshot = manager.read()

    if "APEX_ROBOT_IP" in values:
        manager.save_patch(
            {"active_profile": {"robot_control": {"robot_ip": values["APEX_ROBOT_IP"]}}},
            int(snapshot["revision"]),
            str(snapshot["config"]["deployment"]["robot_model"]),
            int(snapshot["schema_version"]),
        )
        snapshot = manager.read()

    revision = int(snapshot["revision"])
    # A package install recreates the complete stack. Activate the validated
    # current candidate even when this explicit selection is a no-op, so a
    # pre-existing pending candidate can never be marked applied while its old
    # runtime remains active.
    manager.activate_for_apply(revision)
    return {
        "initial_revision": initial_revision,
        "revision": revision,
        "changed": revision != initial_revision,
        "pending_restart": list(snapshot["pending_restart"]),
    }


def main() -> int:
    actions = {"bootstrap", "reconcile", "finalize", "restore"}
    if len(sys.argv) < 2 or sys.argv[1] not in actions:
        print(
            "Usage: python3 -m apex_backend.config_installer "
            "{bootstrap|reconcile FILE|finalize|restore}",
            file=sys.stderr,
        )
        return 2
    manager = ConfigManager(
        legacy_env_file=os.environ.get("APEX_ENV_FILE", "/etc/apex/apex.env")
    )
    action = sys.argv[1]
    if action == "bootstrap":
        snapshot = manager.read()
        result = {"revision": snapshot["revision"]}
    elif action == "reconcile":
        if len(sys.argv) != 3:
            return 2
        result = reconcile(manager, read_selection(sys.argv[2]))
    elif action == "finalize":
        snapshot = manager.read()
        result = manager.mark_applied(
            int(snapshot["revision"]), list(snapshot["pending_restart"])
        )
    else:
        result = {"restored_revision": manager.restore_applied_runtime()}
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
