"""XPolicyLab adapter for the observed recovery policy."""

import os
from XPolicyLab.policy.AgentRUA.model import Model as Base


class Model(Base):
    def __init__(self, model_cfg):
        super().__init__(model_cfg)
        self.recovery = os.environ["RUA_RECOVERY"]
        if self.recovery not in ("watch", "retry"):
            raise ValueError("Unknown recovery")

    def _tick(self, obs, idx):
        if self.mode != "probe" and idx not in self.robots:
            from rua_regrasp.controller import Controller

            folder = self.root / f"{self.count:03d}"
            folder.mkdir()
            self.robots[idx] = Controller(self.mode, folder, recovery=self.recovery)
            self.count += 1
        return super()._tick(obs, idx)
