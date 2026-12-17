"""Native LIBERO episodes with separate single and two-transfer step budgets."""

from contextlib import contextmanager

import numpy as np

from sensing import Frame
from simulator import CAMERA, SIZE, WRIST, BudgetStop, Episode, task_input

BUDGET = {"libero_90": 300, "libero_object": 300, "libero_10": 520}


class Table(Episode):
    """Same raw sensors and scoring as the single-action study. All changes via env.step."""

    def __init__(self, *args):
        super().__init__(*args)
        self.pending_frames = []

    def photo(self, reason):
        from robosuite.utils.camera_utils import (
            get_camera_extrinsic_matrix,
            get_camera_intrinsic_matrix,
            get_real_depth_map,
        )

        # Robosuite 1.4.0 returns OpenGL bottom-up images. Apply the same row
        # reversal to both planes. Never access its object or segmentation APIs.
        camera = (
            WRIST
            if reason in ("released_wrist", "empty_wrist", "source_wrist")
            else CAMERA
        )
        rgb = self._raw[camera + "_image"][::-1].copy()
        depth = get_real_depth_map(
            self._env.sim, self._raw[camera + "_depth"][::-1].squeeze()
        ).copy()
        size = SIZE
        if reason == "detail":
            # Re-render the same fixed lens without advancing the physics clock.
            size = SIZE * 3
            rgb, gl_depth = self._env.sim.render(
                width=size, height=size, camera_name=camera, depth=True
            )
            rgb = rgb[::-1].copy()
            depth = get_real_depth_map(self._env.sim, gl_depth[::-1].squeeze()).copy()
        frame = Frame(
            rgb,
            depth,
            get_camera_intrinsic_matrix(self._env.sim, camera, size, size),
            get_camera_extrinsic_matrix(self._env.sim, camera),
            len(self.trace),
        )
        filename = f"frame-{len(self.photos):02}.npz"
        self.photos.append(
            dict(
                name=filename,
                reason=reason,
                step=frame.step,
                fingerprint=frame.fingerprint,
            )
        )
        # Capture and fingerprint here. Compressing a high-resolution
        # RGB-D archive on the inference path dominated the first action.
        self.pending_frames.append(frame)
        return frame

    def write(self):
        for record, frame in zip(self.photos, self.pending_frames, strict=True):
            if frame.fingerprint != record["fingerprint"]:
                raise RuntimeError("A sensor buffer changed before archival")
            np.savez_compressed(self.path / record["name"], **vars(frame))
        super().write()
        self.pending_frames.clear()

    def advance(self, action, phase):
        values = np.asarray(action, dtype=float)
        if (
            values.shape != (7,)
            or not np.isfinite(values).all()
            or np.max(np.abs(values)) > 1
        ):
            raise ValueError("Invalid OSC action")
        if len(self.trace) >= BUDGET[self.identity["suite"]]:
            raise BudgetStop("Control budget exceeded")
        self._raw, _, done, _ = self._env.step(values)
        feedback = self.state()
        self.trace.append(
            dict(
                step=len(self.trace) + 1,
                phase=phase,
                action=values.tolist(),
                proprio=feedback.tolist(),
            )
        )
        self._judge(done)
        return feedback


@contextmanager
def trial(folder, requested):
    from libero.libero.envs import OffScreenRenderEnv

    identity, bddl, initial = task_input(
        requested["suite"], requested["index"], requested["state"]
    )
    if identity != requested:
        raise ValueError("Benchmark identity has changed")
    np.random.seed(0)
    env = OffScreenRenderEnv(
        bddl_file_name=bddl,
        camera_names=[CAMERA, WRIST],
        camera_heights=SIZE,
        camera_widths=SIZE,
        camera_depths=True,
        control_freq=20,
        horizon=BUDGET[identity["suite"]],
        ignore_done=True,
    )
    try:
        env.seed(0)
        env.reset()
        episode = Table(env, env.set_init_state(initial), folder, identity)
        try:
            yield episode
        finally:
            episode.write()
    finally:
        env.close()
