"""Optional calibrated oblique views of the same LIBERO instant. Simulation only."""

from contextlib import contextmanager
import numpy as np

from lab import trial
from sensing import Frame, support

LENSES = {"left": 122.0, "right": 232.0}
SIZE = 1280


def render(sim, side, step, table, size=SIZE):
    """Move only the viewer camera, without touching any body or physics parameter."""
    from robosuite.utils.camera_utils import get_real_depth_map
    import mujoco

    context = sim._render_context_offscreen
    cam = context.cam
    saved = (
        cam.type,
        cam.fixedcamid,
        cam.azimuth,
        cam.elevation,
        cam.distance,
        cam.lookat.copy(),
    )
    try:
        cam.type = mujoco.mjtCamera.mjCAMERA_FREE
        cam.fixedcamid = -1
        cam.lookat[:] = [0.0, 0.0, table + 0.055]
        cam.distance = 1.10
        cam.azimuth = LENSES[side]
        cam.elevation = -43
        rgb, z = sim.render(width=size, height=size, camera_name=None, depth=True)
        lens = context.scn.camera
        # MuJoCo's mono renderer uses the average of its stereo cameras.
        eye = np.mean([c.pos for c in lens], axis=0, dtype=float)
        forward = np.mean([c.forward for c in lens], axis=0, dtype=float)
        up = np.mean([c.up for c in lens], axis=0, dtype=float)
        f = (
            size
            * float(lens[0].frustum_near)
            / (lens[0].frustum_top - lens[0].frustum_bottom)
        )
        T = np.eye(4)
        T[:3, :3] = np.array([np.cross(forward, up), -up, forward]).T
        T[:3, 3] = eye
        K = np.array([[f, 0.0, size / 2], [0.0, f, size / 2], [0.0, 0.0, 1.0]])
        return Frame(
            rgb[::-1].copy(), get_real_depth_map(sim, z[::-1].copy()), K, T, step
        )
    finally:
        cam.type, cam.fixedcamid, cam.azimuth, cam.elevation, cam.distance, look = saved
        cam.lookat[:] = look


class Rig:
    """The platform owns the renderer. The agent gets immutable sensor frames."""

    def __init__(self, episode):
        self.episode = episode
        self.plane = None
        self.state = episode.state
        self.advance = episode.advance
        self.trace = episode.trace
        self.privileged = episode.privileged

    def photo(self, reason):
        e = self.episode
        if reason not in LENSES:
            f = e.photo(reason)
            if reason == "look":
                self.plane = (f.step, support(f.points()))
            return f
        if self.plane is None or self.plane[0] != len(e.trace):
            raise ValueError("An oblique view needs the current support measurement")
        f = render(e._env.sim, reason, len(e.trace), self.plane[1])
        e.photos.append(
            dict(
                name=f"frame-{len(e.photos):02}.npz",
                reason=reason,
                step=f.step,
                fingerprint=f.fingerprint,
            )
        )
        e.pending_frames.append(f)
        return f


@contextmanager
def equipped(folder, identity):
    with trial(folder, identity) as e:
        yield Rig(e)
