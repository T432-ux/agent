from __future__ import annotations

import os
import sys

import rclpy

from apex_backend.ros_state import ApexStateNode
from apex_backend.tool_context import tool_glove_mode


def _timeout_sec() -> float:
    try:
        value = float(os.environ.get("APEX_TELEOP_GUARD_TIMEOUT_SEC", "5.0"))
    except ValueError:
        return 5.0
    return value if 0.1 <= value <= 60.0 else 5.0


def main() -> int:
    try:
        tool_glove_mode()
    except (OSError, ValueError) as exc:
        print(f"Teleop guard rejected start: {exc}", file=sys.stderr)
        return 1
    if not rclpy.ok():
        rclpy.init()

    node = ApexStateNode()
    try:
        if node.mode_client.wait_for_service(timeout_sec=_timeout_sec()):
            print(
                f"Teleop guard passed: Robot Control service is available "
                f"({node.mode_service_name})"
            )
            return 0

        print(
            f"Teleop guard rejected start: Robot Control service is unavailable "
            f"({node.mode_service_name})",
            file=sys.stderr,
        )
        return 1
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    raise SystemExit(main())
