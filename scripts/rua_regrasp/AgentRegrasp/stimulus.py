"""A one-time missed pinch stimulus in SIMULATION. No policy- or task-side inputs."""

DELAY = 11
KEYS = ("left_ee_joint_state", "right_ee_joint_state")


class Lag:
    """Ignore the first few requests to close one gripper, then resume normally."""

    def __init__(self, mode):
        if mode not in ("normal", "delay"):
            raise ValueError("Invalid local intervention")
        self.mode = mode
        self.selected = None
        self.used = 0

    def apply(self, action):
        if self.mode == "normal" or self.used >= DELAY:
            return action, None
        if self.selected is None:
            first = [key for key in KEYS if float(action[key][0]) < 0.9]
            if not first:
                return action, None
            if len(first) != 1:
                raise ValueError("Expected a single active simulated gripper")
            self.selected = first[0]
        key = self.selected
        if float(action[key][0]) >= 0.9:
            self.used = DELAY
            return action, None
        self.used += 1
        # All six arm joints and the other hand come through unchanged.
        import numpy as np

        return {**action, key: np.ones_like(action[key])}, key
