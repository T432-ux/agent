"""One independent streaming controller per XPolicyLab environment."""

import os
from pathlib import Path
import numpy as np
from XPolicyLab.model_template import ModelTemplate
from XPolicyLab.utils.process_data import (
    get_robot_action_dim_info,
    get_robot_state_schema,
)

from .deploy import CAMERAS


class Model(ModelTemplate):
    def __init__(self, model_cfg):
        super().__init__()
        if model_cfg["env_cfg_type"] != "arx_x5" or model_cfg["action_type"] != "joint":
            raise ValueError(
                "Only simulated arx_x5 dual-arm joint control is supported"
            )
        self.dims = get_robot_action_dim_info(model_cfg["env_cfg_type"])
        self.schema = get_robot_state_schema("joint", self.dims)
        self.mode = model_cfg["ckpt_name"]
        self.root = Path(model_cfg["log_root"])
        self.count = 0
        if self.mode != "probe":
            from rua_revision import checkpoint

            if self.mode not in checkpoint.PROFILES:
                raise ValueError("Unrecognized local endpoint")
            checkpoint.verify(self.mode, Path(os.environ["RUA_SERVER"]))
        self.reset()

    def reset(self):
        self.robots = {}
        self.actions = {}
        self.order = []

    def _tick(self, obs, idx):
        if idx in self.actions:
            raise ValueError("Unconsumed action")
        for k in CAMERAS:
            rgb = obs["vision"][k]["color"]
            if (
                not isinstance(rgb, np.ndarray)
                or rgb.dtype != np.uint8
                or rgb.shape != (480, 640, 3)
            ):
                raise ValueError(f"Unexpected RGB frame for {k}")
        if self.mode == "probe":
            # The debug client supplies zero images and dummy joint measurements.
            # This branch never runs an evaluation or reports a physical score.
            action = {
                k: np.asarray(obs["state"][k], dtype=float).copy() for k in self.schema
            }
        else:
            from rua_dojo.agent import Controller

            if idx not in self.robots:
                d = self.root / f"{self.count:03d}"
                d.mkdir()
                self.robots[idx] = Controller(self.mode, d)
                self.count += 1
            robot = self.robots[idx]
            action = robot.step(obs)
            if action is None:
                return robot.terminal
        if set(action) != set(self.schema):
            raise ValueError("Invalid control keys")
        for k, n in self.schema.items():
            x = np.asarray(action[k])
            if x.shape != (n,) or x.dtype.kind not in "fiu" or not np.isfinite(x).all():
                raise ValueError(f"Invalid control for {k}")
        self.actions[idx] = action
        return None

    def update_obs(self, obs):
        self.order = [0]
        return self._tick(obs, 0)

    def get_action(self):
        return [self.actions.pop(0)]

    def update_obs_batch(self, obs_list):
        self.order = [o["env_idx"] for o in obs_list]
        return [self._tick(o, i) for o, i in zip(obs_list, self.order, strict=True)]

    def get_action_batch(self, env_idx_list=None):
        indices = self.order if env_idx_list is None else env_idx_list
        return [[self.actions.pop(i)] for i in indices]
