"""A single simulated Panda and calibrated camera interface across task suites."""

from contextlib import contextmanager
import numpy as np

from rig import LENSES, render
from sensing import Frame, support
from simulator import BudgetStop, Episode, CAMERA, WRIST, task_input

HORIZON = 520
DETAIL = {"detail", "initial", "preflight", "outcome"}
WRIST_VIEWS = {"released_wrist", "empty_wrist", "source_wrist"}
FRONT = {"survey", "look", "recheck", "after", "pre_grasp", "transport"}


class Platform(Episode):
    """Only public observations, the gripper state and env.step are exposed."""

    def __init__(self, *args, keep=False):
        self.keep = keep
        self.plane = None
        super().__init__(*args)

    def advance(self, action, phase):
        u = np.asarray(action, dtype=float)
        if u.shape != (7,) or not np.isfinite(u).all() or np.max(abs(u)) > 1:
            raise ValueError("One bounded OSC_POSE command required")
        if len(self.trace) >= HORIZON:
            raise BudgetStop("Common action budget exhausted")
        self._raw, _, done, _ = self._env.step(u)
        h = self.state()
        self.trace.append(
            dict(
                step=len(self.trace) + 1,
                phase=phase,
                action=u.tolist(),
                proprio=h.tolist(),
            )
        )
        self._judge(done)
        return h

    def capture(self, reason):
        from robosuite.utils.camera_utils import (
            get_camera_extrinsic_matrix,
            get_camera_intrinsic_matrix,
            get_real_depth_map,
        )

        sim = self._env.sim
        step = len(self.trace)
        if reason in LENSES:
            if not self.plane or self.plane[0] != step:
                raise ValueError("Unsynchronized side view")
            return render(sim, reason, step, self.plane[1])
        if reason not in DETAIL | WRIST_VIEWS | FRONT:
            raise ValueError(f"Unknown sensor exposure {reason!r}")
        lens = WRIST if reason in WRIST_VIEWS else CAMERA
        size = 1344 if reason in DETAIL else 448
        rgb, z = sim.render(width=size, height=size, camera_name=lens, depth=True)
        frame = Frame(
            rgb[::-1].copy(),
            get_real_depth_map(sim, z[::-1].squeeze()).copy(),
            get_camera_intrinsic_matrix(sim, lens, size, size),
            get_camera_extrinsic_matrix(sim, lens),
            step,
        )
        if reason == "look":
            self.plane = step, support(frame.points())
        return frame

    def photo(self, reason):
        f = self.capture(reason)
        name = f"frame-{len(self.photos):02}.npz"
        self.photos.append(
            dict(name=name, reason=reason, step=f.step, fingerprint=f.fingerprint)
        )
        if self.keep:
            np.savez(self.path / name, **vars(f))
        return f


@contextmanager
def trial(folder, identity, *, keep=False):
    from libero.libero.envs.env_wrapper import ControlEnv

    desc, bddl, initial = task_input(
        identity["suite"], identity["index"], identity["state"]
    )
    if desc != identity:
        raise ValueError("LIBERO task or initial state changed")
    np.random.seed(0)
    env = ControlEnv(
        bddl_file_name=bddl,
        use_camera_obs=False,
        has_renderer=False,
        has_offscreen_renderer=True,
        control_freq=20,
        horizon=HORIZON,
        ignore_done=True,
    )
    try:
        env.seed(0)
        env.reset()
        e = Platform(env, env.set_init_state(initial), folder, identity, keep=keep)
        try:
            yield e
        finally:
            e.write()
    finally:
        env.close()
