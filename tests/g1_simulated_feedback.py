"""Synthetic G1 test packets. No DDS, captured states, scene names or task geometry."""
import json
from pathlib import Path

from gpt_g1.g1_feedback import ARM_NAMES


def simulated_feedback():
    """Build fresh, independent joint and actuator messages at the configured reset pose."""
    reset = json.loads((Path(__file__).resolve().parents[1] / "config/reset_perdon.json").read_bytes())
    messages = {
        "arms": {"name": list(ARM_NAMES), "position": reset["arms_rad"]},
        "motion": {"mode": 1, "error_code": 0},
        # An unrelated fault must stay visible without granting control over the chassis.
        "body": {"chassis_error": 4097, "waist_error": 0, "lift_error": 0, "neck_error": 0},
    }
    for side in ("left", "right"):
        messages["body"].update({
            f"{side}_arm_estop": False, f"{side}_arm_control": True, f"{side}_arm_error": 0,
            f"{side}_end_error": 0, f"{side}_end_model": "omnipicker",
        })
        messages[side] = {
            "name": [f"{side}_gripper_joint1"], "type": 2, "controlled": True,
            "end_state": [{"enable": True, "status": 0, "err_code": 0, "position": 120.}],
        }
    for part, names, values in (
        ("head", ["joint_head_yaw", "joint_head_pitch"], reset["head_rad"]),
        ("waist", ["joint_lift_body", "joint_body_pitch"], [reset["waist_lift_m"], reset["waist_pitch_rad"]]),
    ):
        messages[part] = {
            "name": names,
            "motor_states": [{"position": value, "enable": True, "err_code": 0} for value in values],
        }
    # FakeG1.advance supplies monotonically increasing source timestamps.
    return {topic: {"message": dict(data, header={}), "synthetic": True} for topic, data in messages.items()}
