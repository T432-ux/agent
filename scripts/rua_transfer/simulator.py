"""LIBERO data and scoring boundary for a local simulation. Never imports robot SDKs."""

from contextlib import contextmanager
from hashlib import sha256
import json
from pathlib import Path

import numpy as np

from sensing import Frame

CAMERA = "agentview"
WRIST = "robot0_eye_in_hand"
SIZE = 448
SETTLE = 10
MAX_STEPS = 300


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf8")


def asset_hash(path):
    return sha256(Path(path).read_bytes()).hexdigest()


def task_input(suite, index, state_id):
    """Use packaged benchmark states. Do not load demos, policies or memory."""
    import torch
    from libero.libero import benchmark, get_libero_path

    group = benchmark.get_benchmark_dict()[suite]()
    task = group.get_task(index)
    bddl = group.get_task_bddl_file_path(index)
    source = Path(get_libero_path("init_states")) / task.problem_folder / task.init_states_file
    allowed = [
        np.core.multiarray._reconstruct,
        np.ndarray,
        np.dtype,
        type(np.dtype("float64")),
        type(np.dtype("float32")),
    ]
    with torch.serialization.safe_globals(allowed):
        states = torch.load(source, map_location="cpu", weights_only=True)
    if not isinstance(states, np.ndarray) or states.ndim != 2 or not 0 <= state_id < len(states):
        raise ValueError("Invalid benchmark state")
    initial = states[state_id].copy()
    if not np.isfinite(initial).all():
        raise ValueError("Corrupt initial state")
    identity = dict(
        suite=suite,
        index=index,
        state=state_id,
        language=task.language,
        bddl_sha256=asset_hash(bddl),
        init_file_sha256=asset_hash(source),
        state_sha256=sha256(initial.tobytes()).hexdigest(),
    )
    return identity, bddl, initial


class BudgetStop(RuntimeError):
    """The simulator has executed all allowed steps."""


class Episode:
    """Own private state and native scores. Expose only sensors and step to the servo."""

    def __init__(self, env, raw, path, identity):
        self._env = env
        self._raw = raw
        self.path = path
        self.identity = identity
        self.trace = []
        self.privileged = []
        self.photos = []
        self._judge()
        for _ in range(SETTLE):
            self.advance(np.array([0.0, 0.0, 0.0, 0.0, 0.0, 0.0, -1.0]), "settle")

    def _judge(self, done=None):
        passed = bool(self._env.check_success())
        if done is not None and passed != bool(done):
            raise ValueError("LIBERO termination and independent check disagree")
        poses = {
            k: np.asarray(v).tolist()
            for k, v in self._raw.items()
            if k.endswith("_pos")
            and "_to_robot" not in k
            and not k.startswith("robot")
            and np.asarray(v).shape == (3,)
        }
        self.privileged.append({"step": len(self.trace), "native": passed, "poses": poses})

    def state(self):
        pos, quat, joint = (self._raw["robot0_" + key] for key in ("eef_pos", "eef_quat", "gripper_qpos"))
        feedback = np.r_[pos, quat, joint[0] - joint[1]]
        if feedback.shape != (8,) or not np.isfinite(feedback).all():
            raise ValueError("Invalid simulated proprioception")
        return feedback

    def advance(self, action, phase):
        action = np.asarray(action, dtype=float)
        if action.shape != (7,) or not np.isfinite(action).all() or np.max(np.abs(action)) > 1:
            raise ValueError("Expected one bounded seven-dimensional OSC_POSE control")
        if len(self.trace) >= MAX_STEPS:
            raise BudgetStop("Simulation step budget reached")
        self._raw, _, done, _ = self._env.step(action)
        feedback = self.state()
        self.trace.append(
            dict(step=len(self.trace) + 1, phase=phase, action=action.tolist(), proprio=feedback.tolist())
        )
        self._judge(done)
        return feedback

    def photo(self, reason):
        from robosuite.utils.camera_utils import (
            get_camera_extrinsic_matrix,
            get_camera_intrinsic_matrix,
            get_real_depth_map,
        )

        # Robosuite 1.4.0 returns OpenGL bottom-up images. Apply the same row
        # reversal to both planes. Never access its object or segmentation APIs.
        camera = WRIST if reason in ("released_wrist", "empty_wrist") else CAMERA
        rgb = self._raw[camera + "_image"][::-1].copy()
        depth = get_real_depth_map(self._env.sim, self._raw[camera + "_depth"][::-1].squeeze()).copy()
        size = SIZE
        if reason == "detail":
            # Re-render the same fixed lens without advancing the physics clock.
            size = SIZE * 3
            rgb, gl_depth = self._env.sim.render(width=size, height=size, camera_name=camera, depth=True)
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
        self.photos.append(dict(name=filename, reason=reason, step=frame.step, fingerprint=frame.fingerprint))
        np.savez_compressed(self.path / filename, **vars(frame))
        return frame

    def write(self):
        save(self.path / "trace.json", {"controls": self.trace, "frames": self.photos})
        save(self.path / "judge.json", {"identity": self.identity, "native_trace": self.privileged})


@contextmanager
def simulate(folder, requested):
    """Load one benchmark state. The only state changes thereafter are env.step()."""
    from libero.libero.envs import OffScreenRenderEnv

    identity, bddl, initial = task_input(requested["suite"], requested["index"], requested["state"])
    if identity != requested:
        raise ValueError("Task or initial state changed after registration")
    np.random.seed(0)
    env = OffScreenRenderEnv(
        bddl_file_name=bddl,
        camera_names=[CAMERA, WRIST],
        camera_heights=SIZE,
        camera_widths=SIZE,
        camera_depths=True,
        control_freq=20,
        horizon=MAX_STEPS,
        ignore_done=True,
    )
    try:
        env.seed(0)
        env.reset()
        episode = Episode(env, env.set_init_state(initial), folder, identity)
        try:
            yield episode
        finally:
            episode.write()
    finally:
        env.close()
