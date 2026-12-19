"""The practice cells' API. This module runs inside the browser's worker."""

import base64
import json
from collections import namedtuple

from table_api import invoke


class Spot(namedtuple("Spot", "x y z")):
    @property
    def xyz(self):
        return tuple(self)


def _ask(op, **args):
    reply = json.loads(invoke(op, json.dumps(args, allow_nan=False)))
    if "error" in reply:
        raise ValueError(reply["error"])
    return reply["value"]


class Table:
    """Single simulated gripper, metres, angles in degrees, top left pixel (0, 0)."""

    @property
    def task(self):
        return _ask("task")

    def state(self):
        return _ask("state")

    def regions(self):
        return _ask("regions")

    def camera(self, camera="overhead"):
        return _ask("camera", camera=camera)

    def look(self, camera="overhead", crop=None, zoom=1, *, grid=False, marks=None):
        cameras = ("overhead", "front", "wrist") if camera == "all" else (camera,)
        for name in cameras:
            _ask("look", camera=name, crop=crop, zoom=zoom, grid=grid, marks=marks)

    def image(self, camera="overhead"):
        """A read-only RGB buffer. im.shape and im[v,u,channel] work without NumPy."""
        frame = _ask("image", camera=camera)
        return memoryview(base64.b64decode(frame["rgb"])).cast("B", frame["shape"])

    def to_world(self, camera, pixel, z=None):
        return Spot(*_ask("to_world", camera=camera, uv=pixel, z=z))

    def to_pixel(self, xyz, camera="overhead"):
        return tuple(_ask("to_pixel", camera=camera, xyz=xyz))

    def goto(
        self,
        xyz=None,
        *,
        by=None,
        roll=None,
        pitch=None,
        yaw=None,
        grip=None,
        dry_run=False,
    ):
        return _ask(
            "goto",
            xyz=xyz,
            by=by,
            roll=roll,
            pitch=pitch,
            yaw=yaw,
            grip=grip,
            dry_run=dry_run,
        )

    def gripper(self, grip):
        return _ask("gripper", grip=grip)

    def home(self):
        return _ask("home")

    def place(self, piece, tray):
        """Resolve the two references on a fresh RGB-D frame and run the local skill."""
        return _ask("place", pick=piece, tray=tray)

    def wait(self, steps=10):
        return _ask("wait", steps=steps)


robot = Table()
