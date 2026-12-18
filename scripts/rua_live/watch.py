"""A small RGB and encoder check, deliberately ignorant of the operator test."""

from dataclasses import dataclass
from math import dist

import cv2
import numpy as np

from rua_dojo.arm import Blocked, SIDES
from rua_pending.AgentPending.gate import hands_open


def thumbnail(rgb):
    if rgb.dtype != np.uint8 or rgb.shape != (480, 640, 3):
        raise Blocked("Unexpected overview")
    return cv2.resize(rgb, (160, 120), interpolation=cv2.INTER_AREA)


@dataclass(frozen=True)
class Watch:
    reference: object
    thumbnail: object

    @classmethod
    def begin(cls, state, rgb):
        if not hands_open(state):
            raise Blocked("The pre-contact observer needs both hands open")
        return cls(
            {k: np.asarray(v, dtype=float).copy() for k, v in state.items()},
            thumbnail(rgb),
        )

    def look(self, state, rgb):
        diff = cv2.absdiff(self.thumbnail, thumbnail(rgb))
        mask = diff.max(axis=2) > 38
        # Test overlapping windows so a local change need not affect a large
        # fraction of the table or sit within one grid cell.
        region = cv2.boxFilter(mask.astype(np.float32), -1, (12, 12), normalize=True)

        def gap(name):
            return max(
                float(
                    np.max(
                        np.abs(self.reference[s + name] - np.asarray(state[s + name]))
                    )
                )
                for s in SIDES
            )

        joint = gap("_arm_joint_state")
        xyz = max(
            dist(self.reference[s + "_ee_pose"][:3], state[s + "_ee_pose"][:3])
            for s in SIDES
        )
        peak = float(region.max())
        total = float(mask.mean())
        stable = (
            hands_open(state)
            and joint < 0.018
            and xyz < 0.005
            and peak < 0.16
            and total < 0.015
        )
        return dict(
            stable=bool(stable),
            joint=round(joint, 7),
            metres=round(xyz, 7),
            patch=round(peak, 6),
            pixels=round(total, 6),
        )


def comparable(a, b):
    if (
        a.state != b.state
        or len(a.pads) != len(b.pads)
        or set(a.switches) != set(b.switches)
    ):
        return False
    for old, new in zip(a.pads, b.pads, strict=True):
        if dist(old.xy, new.xy) > 0.004 or abs(old.diameter - new.diameter) > 0.006:
            return False
    return all(
        dist(old.xy, new.xy) < 0.005 and abs(old.width - new.width) < 0.005
        for old, new in zip(a.pieces, b.pieces, strict=True)
    )
