"""Finish a single measured stroke by looking again from outside the work area."""

import cv2
import numpy as np

from rua_dojo.arm import Blocked, TABLE
from rua_glide.route import aside
from rua_layout import board
from rua_layout.controller import Controller as Arrange, confirmation
from rua_parallax.optics import wrist
from rua_pulse.limits import bound, demand, sense, visible_release
from rua_readback.occupants import review
from rua_surface.controller import frame
from rua_tap.controller import APERTURE, CLEAR, HIGH
from rua_tap.faces import observe
from .proof import exposed, same_control


def patch(obs, side, cap, depth):
    """Project two sectors in metres, oriented toward the active wrist.

    Inspect the tip and a surrounding band on the *same* estimated plane for
    all three views. A crop moving with the gripper is not a fixed landmark.
    """
    camera = wrist(obs["state"], side)
    rgb = obs["vision"]["cam_" + side + "_wrist"]["color"]
    direction = camera.eye[:2] - cap.xy
    if np.linalg.norm(direction) < 0.005:
        return None
    direction /= np.linalg.norm(direction)
    normal = np.array([-direction[1], direction[0]])
    theta = np.linspace(-1.20, 1.20, 45)[:, None]
    rays = np.cos(theta) * direction + np.sin(theta) * normal
    radius = (
        cap.diameter * np.r_[np.linspace(0.02, 0.10, 5), np.linspace(0.18, 0.34, 9)]
    )
    points = np.empty((len(radius), len(rays), 3))
    points[:, :, :2] = cap.xy + radius[:, None, None] * rays
    points[:, :, 2] = TABLE + depth
    uv = camera.project(points)
    if np.any(uv < 0) or np.any(uv >= [rgb.shape[1] - 1, rgb.shape[0] - 1]):
        return None
    sample = cv2.remap(rgb, uv.astype("f"), None, cv2.INTER_LINEAR)
    hue, sat, val = cv2.split(cv2.cvtColor(sample, cv2.COLOR_RGB2HSV))
    near = abs((hue.astype(float) - cap.hue + 90) % 180 - 90) < 13
    mask = near & (sat >= 80) & (val >= 64)
    return dict(core=float(mask[:5].mean()), surround=float(mask[5:].mean()))


class Controller(Arrange):
    def __init__(self, *args, authorize=review, **kwargs):
        super().__init__(*args, authorize=authorize, **kwargs)

    def descend(self, obs, arm, cap, key, turn):
        self.phase = "press"
        limit = bound(self.travel.setdefault(key, []))
        z = self.height(arm, obs)
        path = []
        wait = 0
        for _ in range(27):
            cmd = demand(z, limit, wait)
            obs = yield self.move(obs, arm, cap, cmd)
            measured = self.height(arm, obs)
            path.append([cmd, measured])
            grip = obs["state"][arm.side + "_ee_joint_state"][0]
            if not 0 <= grip <= 1 or measured - z > 0.005:
                raise Blocked("Unexpected feedback during descent")
            steady, contact = sense(z, cmd, measured, limit)
            wait = wait + 1 if steady else 0
            z = measured
            if wait >= 2:
                break
        else:
            raise Blocked("Unable to locate a stable bottom")
        rim = observe(frame(obs), cap)
        self.mark(
            "bottom",
            key=key,
            rep=turn,
            side=arm.side,
            path=path,
            minimum=limit,
            contact=bool(contact),
            rim=rim,
        )
        return obs, z, contact, rim

    def acknowledge(self, obs, arms, seen, key, turn):
        cap = board.button(frame(obs), seen.switches[key])
        arm, start = confirmation(arms, cap)
        side = arm.side
        self.mark("acknowledge", turn=turn, key=key, cap=cap.dump(), side=side)
        obs = yield from self.drive(obs, arm, "above_button", start, APERTURE, dwell=2)
        before = yield from self.vertical(obs, arm, cap, "over_button", CLEAR)
        self.sample(before)
        loaded, z, contact, low = yield from self.descend(before, arm, cap, key, turn)
        lifted = yield from self.vertical(loaded, arm, cap, "lift_button", CLEAR)
        high = observe(frame(lifted), cap)
        top = self.height(arm, lifted)
        views = [patch(v, side, cap, z) for v in (before, loaded, lifted)]
        direct = visible_release(low, high)
        self.mark(
            "released",
            key=key,
            rep=turn,
            side=side,
            height=top,
            rim=high,
            visible=direct,
            wrist=views,
            exposed=exposed(views),
        )
        if not contact or z >= 0.056 or top - z < 0.008:
            raise Blocked("Insufficient contact or vertical travel")
        # Only retreat is allowed here. Do not touch the control a second time.
        obs = yield from self.vertical(lifted, arm, cap, "clear_button", HIGH)
        obs = yield from self.drive(obs, arm, "leave_button", aside(arm), 1.0, dwell=3)
        self.sample(obs)
        now = board.button(frame(obs), cap)
        rim = observe(frame(obs), cap)
        if not same_control(cap.dump(), now.dump(), rim):
            raise Blocked("Control not restored after retreat")
        if not direct and not (exposed(views) and visible_release(low, rim)):
            raise Blocked("Unconfirmed release after retreat")
        self.travel[key].append(z)
        self.mark(
            "button_returned",
            turn=turn,
            key=key,
            cap=now.dump(),
            rim=rim,
            source="immediate" if direct else "wrist_and_retreat",
        )
        return obs
