"""Compare the same two projected wrist regions before and after lifting."""

import cv2
import numpy as np
from rua_dojo.arm import Blocked, PAD, sensors
from rua_parallax.grip import polygon, stencil
from rua_parallax.optics import wrist


def samples(obs, side, item, goal):
    _, pos, hand = sensors(obs["state"], side)
    location = pos + hand[:, 0] * PAD
    camera = wrist(obs["state"], side)
    rgb = obs["vision"]["cam_" + side + "_wrist"]["color"]
    if (
        rgb.shape != (480, 640, 3)
        or rgb.dtype != np.uint8
        or location[2] - goal.low < 0.047
    ):
        raise Blocked("Missing elevated wrist reference")
    hold = stencil(
        rgb.shape[:2], polygon(camera, item, location[2] - goal.offset, location[:2])
    )
    rest = stencil(rgb.shape[:2], polygon(camera, item, goal.floor, item.xy))
    kernel = np.ones((11, 11), np.uint8)

    def core(mask, other):
        inner = cv2.distanceTransform(mask, cv2.DIST_L2, 3) > max(
            5, np.sqrt(mask.sum()) * 0.13
        )
        visible = inner & (cv2.dilate(other, kernel) == 0)
        if visible.sum() < 100:
            raise Blocked("Too little of the wrist view separates holding from resting")
        return np.nonzero(visible)

    return location, core(hold, rest), core(rest, hold)


def check(above, near, lift, side, item, goal):
    # All frames are from this binding. The high poses should largely coincide,
    # the near view shows the object close up with the pads already closed.
    point, held, rest = samples(above, side, item, goal)
    _, pos, hand = sensors(lift["state"], side)
    now = pos + hand[:, 0] * PAD
    shift = float(np.linalg.norm(now - point))
    if shift > 0.004 or now[2] - goal.low < 0.047:
        raise Blocked("Wrist reference drift")
    before, closed, after = (
        x["vision"]["cam_" + side + "_wrist"]["color"] for x in (above, near, lift)
    )
    if any(a.shape != (480, 640, 3) or a.dtype != np.uint8 for a in (closed, after)):
        raise Blocked("Uncalibrated grip witness")

    def difference(x, y, idx):
        return float(np.median(np.abs(x[idx].astype(np.int16) - y[idx]).mean(1)))

    appeared = difference(before, after, held)
    departed = difference(before, after, rest)
    retained = difference(closed, after, held)
    passed = departed >= 15 and appeared >= 14 and retained < min(46, appeared * 0.8)
    return dict(
        held=bool(passed),
        shift=shift,
        height=float(now[2] - goal.low),
        appeared=appeared,
        departed=departed,
        retained=retained,
        near_count=len(held[0]),
        far_count=len(rest[0]),
    )
