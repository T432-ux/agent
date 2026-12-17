"""Check whether a lateral contact is still appropriate before lowering.

The only inputs to the monitor are measured RGB-D exposures. Mask high
surfaces (e.g. the moving gripper), then check both new and missing material.
"""

from dataclasses import dataclass
import cv2
import numpy as np


def surface(frame, height):
    rgb, depth, _, pose = frame
    z = pose[2, 3] - depth
    if not np.isfinite(z).all() or np.min(depth) <= 0:
        raise ValueError("Invalid depth")
    _, sat, value = cv2.split(cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV))
    material = (sat > 87) & (value > 48) & (np.abs(z - height) < 0.003)
    high = z > height + 0.004
    return material, high


@dataclass(frozen=True)
class Reference:
    mask: np.ndarray
    height: float

    @classmethod
    def capture(cls, frame, height):
        mask, _ = surface(frame, height)
        if mask.sum() < 100:
            raise ValueError("Insufficient surface")
        return cls(mask, height)

    def compare(self, frame):
        current, covered = surface(frame, self.height)
        # Ignore contact shadows and a two-pixel band at occluding edges.
        visible = cv2.dilate(covered.astype("uint8"), np.ones((5, 5), "uint8")) == 0
        area = int(self.mask.sum())
        seen = int((self.mask & visible).sum())
        lost = int((self.mask & visible & ~current).sum())
        extra = int((~self.mask & visible & current).sum())
        # Lack of evidence alone is not a displacement. A large exposed lobe
        # on either side can still contradict a partly hidden footprint.
        fraction = max(lost, extra) / area
        return dict(
            area=area, seen=seen, lost=lost, extra=extra, changed=bool(fraction > 0.115)
        )
