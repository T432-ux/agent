"""Generate RGB from known synthetic supports and the published X5 visual meshes.

The measurement routine gets RGB and encoder readings. It never sees the
support used by this renderer, visibility masks, class, or acceptance criteria.
"""

from dataclasses import replace
import math
import random
from hashlib import sha256
from types import SimpleNamespace

import cv2
import numpy as np
from scipy.spatial.transform import Rotation

from probe_rua_vantage import draw, REPORT, read
from rua_dojo.arm import Arm, Blocked, TABLE
from rua_dojo.vision import Patch, detect, CENTRE, AXES, EYE, F
from rua_dojo.trajectory import plan
from rua_dojo_follow.agent import Controller, unreliable, view
from rua_dojo_follow.photometry import remeasure, refit, highlights
from rua_dojo_follow.relay import level
from rua_vantage.controller import VISIBILITY
from rua_vantage.visibility import expose, clearance
from rua_x5_optical import MeshArm, Footprint, raster


def patch(spec):
    return Patch(
        **spec,
        height=spec["width"],
        hue=0,
        box=None,
        residual=0.0,
        pixels=0,
        color=None,
    )


def arm_mask(robot, arm, q, opening, view):
    depth = np.zeros_like(view.depth)
    for name, (origin, rot) in robot.transforms(arm, q, opening).items():
        mesh = robot.links[name]
        r = rot.T @ AXES
        offset = (origin - EYE) @ AXES
        bounds = mesh.corners @ r + offset
        if np.min(bounds[:, 2]) > 0.005:
            xy = bounds[:, :2] * F / bounds[:, 2:] + [view.cx, view.cy]
            if (xy.max(0) < 0).any() or (xy.min(0) >= depth.shape[::-1]).any():
                continue
        raster(mesh.triangles, r, offset, depth, F, view.cx, view.cy)
    return (view.depth > 0) & (depth < view.depth)


def appearance(spec, index):
    rng = random.Random(spec["look"] + index)
    return (
        (spec["hue"] + rng.randint(-2, 2)) % 180,
        rng.randint(140, 242),
        rng.randint(154, 232),
        rng.random(),
    )


def render(spec, shape, base, robot=None, arm=None, q=None, opening=None, index=0):
    rgb = np.full((480, 640, 3), (157, 144, 128), np.uint8)
    if shape is None:
        return rgb, 0, 0
    obj = Footprint(shape, base + shape.height)
    clear = obj.depth > 0 if arm is None else arm_mask(robot, arm, q, opening, obj)
    x, y = np.rint(CENTRE - [obj.cx, obj.cy] - 0.5).astype(int)
    h, w = clear.shape
    hue, sat, val, sheen = appearance(spec, index)
    hsv = np.full((h, w, 3), (hue, sat, val), np.uint8)
    v, u = np.indices((h, w))
    hsv[..., 2] = np.clip(val - 32 * (v / h) + 12 * (u / w), 0, 255)
    stripe = abs(u + v * 0.45 - sheen * (w + h * 0.45)) < w * 0.11
    hsv[stripe] = (hue, 68, 227)
    rgb[y : y + h, x : x + w][clear] = cv2.cvtColor(hsv, cv2.COLOR_HSV2RGB)[clear]
    return rgb, int(clear.sum()), obj.area


def read_prior(rgb, base):
    frame = highlights(rgb)
    items = list(detect(frame, base).values())
    if len(items) != 1:
        raise Blocked("Need one unambiguous previous measurement")
    return refit(frame, items[0], base)


def reading(arm, q, rgb):
    xyz, r = arm.fk(q)
    x, y, z, w = Rotation.from_matrix(r).as_quat()
    state = {
        arm.side + "_arm_joint_state": q.copy(),
        arm.side + "_ee_pose": np.r_[xyz, w, x, y, z],
    }
    return {"state": state, "vision": {"cam_head": {"color": rgb}}}


def jitter(spec, index):
    rng = random.Random(spec["error"] + index)
    return np.array([rng.uniform(-0.006, 0.006) for _ in range(6)])


def old_and_retry(instrument, arm, obs, previous, base):
    # The controller before the extra look is the actual, unmodified generator.
    floor = base + previous.height
    old = Controller.inspect(
        instrument, obs, arm, previous, SimpleNamespace(floor=floor), 0.0
    )
    try:
        next(old)
    except StopIteration as done:
        value = done.value[1].dump()
        return dict(original=value)
    except Blocked as exc:
        if str(exc) not in VISIBILITY:
            raise
        reason = str(exc)
    else:
        raise ValueError("Unexpected motion during an optical test")
    q, _ = arm.measured(instrument.last["state"])
    try:
        goal = expose(arm, q, previous, floor)
        fresh = instrument.expose(goal.joints)
        measured, _ = arm.measured(fresh["state"])
        if clearance(arm, measured, previous, floor) < 0.004:
            raise Blocked("Measured arm still crosses the patch")
        part = remeasure(view(fresh), previous, floor - previous.height)
        if unreliable(previous, part):
            raise Blocked("Support remains uncertain in the additional view")
        return dict(refused=reason, recovered=part.dump())
    except Blocked as exc:
        return dict(refused=reason, stop=str(exc))


class Capture:
    """Move the optical fixture only. Do not mock wrist proof or task success."""

    def __init__(self, project):
        self.project = project
        self.frames = []

    def mark(self, *args, **kwargs):
        pass

    def sample(self, obs):
        assert obs is self.last

    def drive(self, obs, arm, phase, goal, grip, **kwargs):
        assert phase == "seek" and obs is self.last
        if False:
            yield
        return self.expose(goal, "seek")

    def expose(self, goal, stage="retry"):
        self.last, frame = self.project(stage, goal)
        self.frames.append(frame)
        return self.last


def observe(robot, arm, q, opening, spec, prior, target, base):
    def camera(stage, goal):
        index = {"lift": 1, "seek": 2, "retry": 3}[stage]
        actual = goal if stage == "lift" else goal + jitter(spec, index)
        rgb, pixels, area = render(
            spec, target, base, robot, arm, actual, opening, index
        )
        return reading(arm, actual, rgb), dict(
            step=stage,
            goal=goal.tolist(),
            actual=actual.tolist(),
            area=area,
            pixels=pixels,
            image=sha256(rgb.tobytes()).hexdigest(),
        )

    sensor = Capture(camera)
    obs = sensor.expose(q, "lift")
    if prior is None:
        result = dict(no_prior=True)
    else:
        result = old_and_retry(sensor, arm, obs, prior, base)
    return dict(frames=sensor.frames, **result)


def generate(root, variation, cases, conditions, *, count):
    cv2.setNumThreads(1)
    assets = read(REPORT.parent / "range/assets.json")["files"]
    robot = MeshArm(root, assets)
    rows = []
    for side, sign, key in cases:
        rng = random.Random(key)
        arm = Arm(side, np.array([sign * 0.30, -0.45, TABLE]), math.pi / 2, np.zeros(6))
        n = 0
        for j in range(50000):
            values = draw(rng, sign)
            src = patch(values["source"])
            part = patch(values["support"])
            base = TABLE + values["base"]
            if math.dist(src.xy, part.xy) < 0.115:
                continue
            try:
                route = plan([arm], src, part, base + part.height)
                if not level(route):
                    continue
                q = route.pick.at(arm, route.top)
            except Blocked:
                continue
            opening = route.clamp * 0.054 - 0.01
            shape = Footprint(part, base + part.height)
            initial = shape.visible(robot, arm, q, opening)
            if 10 * initial > 9 * shape.area:
                continue
            spec, variants = variation(values, key, j)
            prior_rgb, _, _ = render(spec, part, base)
            try:
                prior = read_prior(prior_rgb, base)
            except Blocked:
                prior = None
            data = {}
            for condition in conditions:
                changed = variants[condition]
                target = replace(part, **changed) if changed is not None else None
                data[condition] = observe(
                    robot, arm, q, opening, spec, prior, target, base
                )
            assert data["still"]["frames"][0]["pixels"] == initial
            rows.append(
                dict(
                    side=side,
                    draw=j,
                    scene=values,
                    q=q.tolist(),
                    opening=opening,
                    initial=initial,
                    area=shape.area,
                    photo=spec,
                    prior_image=sha256(prior_rgb.tobytes()).hexdigest(),
                    prior=prior.dump() if prior else None,
                    cases=data,
                )
            )
            n += 1
            if n % 10 == 0:
                print(side, n, j, flush=True)
            if n == count:
                break
        if n != count:
            raise ValueError("Insufficient test cases")
    return rows
