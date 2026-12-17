"""Native Panda physics with a single synchronous agentview exposure on demand."""

from contextlib import contextmanager
import numpy as np
from lab import Table
from sensing import Frame
from simulator import BudgetStop, CAMERA, task_input

SIZE = 1344
HORIZON = 420


class Bench(Table):
    def advance(self, action, phase):
        u = np.asarray(action, dtype=float)
        if u.shape != (7,) or not np.isfinite(u).all() or np.max(abs(u)) > 1:
            raise ValueError("Expected one bounded OSC pose command")
        if len(self.trace) >= HORIZON:
            raise BudgetStop("Exceeded the common step budget")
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

    def photo(self, reason):
        from robosuite.utils.camera_utils import (
            get_camera_extrinsic_matrix,
            get_camera_intrinsic_matrix,
            get_real_depth_map,
        )

        sim = self._env.sim
        rgb, z = sim.render(width=SIZE, height=SIZE, camera_name=CAMERA, depth=True)
        f = Frame(
            rgb[::-1].copy(),
            get_real_depth_map(sim, z[::-1].squeeze()).copy(),
            get_camera_intrinsic_matrix(sim, CAMERA, SIZE, SIZE),
            get_camera_extrinsic_matrix(sim, CAMERA),
            len(self.trace),
        )
        self.photos.append(
            dict(
                name=f"frame-{len(self.photos):02}.npz",
                reason=reason,
                step=f.step,
                fingerprint=f.fingerprint,
            )
        )
        self.pending_frames.append(f)
        return f


@contextmanager
def trial(folder, identity):
    from libero.libero.envs.env_wrapper import ControlEnv

    desc, bddl, initial = task_input(
        identity["suite"], identity["index"], identity["state"]
    )
    if desc != identity:
        raise ValueError("The LIBERO task or state changed")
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
        episode = Bench(env, env.set_init_state(initial), folder, identity)
        try:
            yield episode
        finally:
            episode.write()
    finally:
        env.close()
