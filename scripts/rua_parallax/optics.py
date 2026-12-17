"""Static X5 link calibration and pinhole views from the live end-effector pose.

The controller consumes the same pose vector and RGB array as the X5 policy.
No imports from the simulator, no scene state or image segmentation service.
"""

from dataclasses import dataclass
import math
import numpy as np

from rua_dojo.arm import Blocked, sensors, ry, rz, SIDES
from rua_dojo.vision import EYE, AXES, F, CENTRE

# Robot geometry from X5A.urdf, then robot_config.yml, D435 and the renderer
# optical convention. RoboDojo uses intrinsic XYZ Euler angle composition.
MOUNT = rz(-3.1416)
LINK = MOUNT @ rz(math.pi) @ ry(0.3491)
SHIFT = np.array([0.057, 0, 0]) + MOUNT @ [-0.0275, 0, 0.05] + LINK @ [0, 0, 0.001]
OPTICAL = LINK @ ry(math.radians(-80)) @ rz(-math.pi / 2) @ np.diag([1, -1, -1])
WRIST_FOCAL = 640 * 13 / 20.955


@dataclass(frozen=True)
class Camera:
    eye: np.ndarray
    basis: np.ndarray
    focal: float

    def project(self, pts):
        relative = (np.asarray(pts) - self.eye) @ self.basis
        if not np.isfinite(relative).all() or np.any(relative[..., 2] < 0.005):
            raise Blocked("Object outside positive optical depth")
        return CENTRE + self.focal * relative[..., :2] / relative[..., 2:]

    def rays(self, uv):
        xy = (np.asarray(uv) - CENTRE) / self.focal
        if xy.shape[-1] != 2 or not np.isfinite(xy).all():
            raise Blocked("Invalid pixel")
        return (
            np.concatenate((xy, np.ones((*xy.shape[:-1], 1))), axis=-1) @ self.basis.T
        )

    def plane(self, uv, z):
        ray = self.rays(uv)
        if not np.isfinite(z) or np.any(np.abs(ray[..., 2]) < 0.02):
            raise Blocked("Unobservable plane")
        s = (z - self.eye[2]) / ray[..., 2:]
        if np.any(s <= 0.005):
            raise Blocked("No positive plane intercept")
        return self.eye + ray * s


HEAD = Camera(EYE, AXES, F)


def wrist(state, side):
    if side not in SIDES:
        raise Blocked("Unknown wrist")
    _, position, frame = sensors(state, side)
    return Camera(position + frame @ SHIFT, frame @ OPTICAL, WRIST_FOCAL)
