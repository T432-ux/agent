"""Let a new instruction interrupt a pending query while watching both arms."""

import os
from XPolicyLab.policy.AgentRUA.model import Model as Base


class Model(Base):
    def __init__(self, model_cfg):
        super().__init__(model_cfg)
        self.reaction = os.environ["RUA_REACTION"]
        self.display = os.environ["RUA_DISPLAY"]
        if self.reaction != "overlap" or self.display not in (
            "current",
            "tiles",
            "names",
        ):
            raise ValueError("Unknown reaction")

    def _tick(self, obs, idx):
        if self.mode != "probe" and idx not in self.robots:
            from rua_rebind.edit import Scheduler

            folder = self.root / f"{self.count:03d}"
            folder.mkdir()
            self.robots[idx] = Scheduler(self.mode, folder, self.reaction, self.display)
            self.count += 1
        return super()._tick(obs, idx)
