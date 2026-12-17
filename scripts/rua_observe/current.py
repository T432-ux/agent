"""Simulated pinhole observations. Cache geometry only inside an owned exposure."""

from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
from threading import Lock
from time import monotonic_ns

import numpy as np

from gpt_g1.g1_perception import CameraGeometry
from sensing import Frame


def freeze(values):
    data = np.ascontiguousarray(values)
    if data.dtype.kind not in "fiub":
        raise ValueError("Unexpected sensor array type")
    return np.frombuffer(data.tobytes(), dtype=data.dtype).reshape(data.shape)


def owned(frame):
    return Frame(
        *(freeze(v) for v in (frame.rgb, frame.depth, frame.K, frame.T)),
        int(frame.step),
    )


def pinhole(frame):
    """Exactly the registered simulation projection on the half-pixel grid."""
    h, w = frame.depth.shape
    if frame.rgb.shape != (h, w, 3) or frame.rgb.dtype != np.uint8 or frame.step < 0:
        raise ValueError("Inconsistent calibrated view")
    k = np.asarray(frame.K, dtype=float)
    camera = CameraGeometry(
        w,
        h,
        tuple(k),
        (),
        tuple(frame.T),
        1.0,
        "sim-agentview",
        rgb_depth_registered=True,
        distortion_model="none",
    )
    camera.validate()
    z = np.asarray(frame.depth, float)
    if not np.isfinite(z).all() or np.any(z <= 0):
        raise ValueError("Invalid metric depth")
    x = (np.arange(w, dtype=float) + 0.5 - k[0, 2]) / k[0, 0]
    y = (np.arange(h, dtype=float) + 0.5 - k[1, 2]) / k[1, 1]
    xyz = np.empty((h, w, 3), dtype=float)
    np.multiply(x[None, :], z, out=xyz[..., 0])
    np.multiply(y[:, None], z, out=xyz[..., 1])
    xyz[..., 2] = z
    world = xyz.reshape(-1, 3) @ frame.T[:3, :3].T
    world += frame.T[:3, 3]
    return world.reshape(h, w, 3)


class Exposure:
    """Private immutable inputs, never keyed by an object name or global frame number."""

    __slots__ = ("_frame", "_xyz", "_lock", "_signature")

    def __init__(self, frame):
        self._frame = owned(frame)
        self._xyz = None
        self._lock = Lock()
        self._signature = None

    @property
    def rgb(self):
        return self._frame.rgb

    @property
    def depth(self):
        return self._frame.depth

    @property
    def T(self):
        return self._frame.T

    @property
    def K(self):
        return self._frame.K

    @property
    def step(self):
        return self._frame.step

    @property
    def fingerprint(self):
        with self._lock:
            if self._signature is None:
                self._signature = self._frame.fingerprint
            return self._signature

    def points(self):
        with self._lock:
            if self._xyz is None:
                points = pinhole(self._frame)
                points.base.setflags(write=False)
                points.setflags(write=False)
                self._xyz = points
            return self._xyz


def state_key(frame, hand, profile, blocked, epoch):
    q = np.asarray(hand, dtype=float)
    if (
        q.shape != (8,)
        or not np.isfinite(q).all()
        or type(epoch) is not int
        or epoch < 0
    ):
        raise ValueError("Require current robot state and motion generation")
    reason = None if blocked is None else (blocked["tool"], blocked["reason"])
    arrays = tuple(
        (a.shape, a.dtype.str) for a in (frame.rgb, frame.depth, frame.K, frame.T)
    )
    return (
        epoch,
        profile,
        reason,
        arrays,
        frame.fingerprint,
        sha256(q.tobytes()).hexdigest(),
    )


TOKEN = "__CURRENT_INSTRUCTION__"


@dataclass(frozen=True)
class Prepared:
    key: tuple
    stamp: int
    scene: object
    failure: str | None
    body: dict
    meta: dict

    def bind(
        self,
        frame,
        hand,
        words,
        profile,
        blocked,
        epoch,
        *,
        now=None,
        max_age_ns=1_500_000_000,
    ):
        if not isinstance(words, str) or not words.strip():
            raise ValueError("Current instruction is missing")
        if not isinstance(frame, Exposure):
            raise ValueError("Use the latest owned frame")
        if state_key(frame, hand, profile, blocked, epoch) != self.key:
            raise ValueError("Scene or motion changed")
        now = monotonic_ns() if now is None else now
        if not 0 <= now - self.stamp <= max_age_ns:
            raise ValueError("Expired view")
        body = deepcopy(self.body)
        current = body["messages"][1]["content"][-1]
        if not current["text"].endswith("Request: " + TOKEN):
            raise ValueError("Unexpected packet template")
        current["text"] = current["text"][: -len(TOKEN)] + words
        return deepcopy(self.scene), self.failure, (body, deepcopy(self.meta))


def prepare(frame, hand, profile, blocked, epoch, stamp):
    from rua_desk.point import expose

    if not isinstance(frame, Exposure):
        raise ValueError("The planner needs an owned frame")
    key = state_key(frame, hand, profile, blocked, epoch)
    scene, failure, (body, meta) = expose(frame, hand, TOKEN, profile, blocked)
    return Prepared(key, stamp, scene, failure, body, meta)
