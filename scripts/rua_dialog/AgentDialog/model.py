"""Execute the same observed arm policy with one optional pre-contact restart."""

import os
from XPolicyLab.policy.AgentRUA.model import Model as Base


class Model(Base):
    def __init__(self, model_cfg):
        super().__init__(model_cfg)
        self.reaction = os.environ["RUA_REACTION"]
        if self.reaction not in ("brake", "refresh"):
            raise ValueError("Unknown reaction")

    def _tick(self, obs, idx):
        if self.mode != "probe" and idx not in self.robots:
            from rua_dialog.supervisor import Supervisor

            folder = self.root / f"{self.count:03d}"
            folder.mkdir()
            self.robots[idx] = Supervisor(self.mode, folder, self.reaction)
            self.count += 1
        return super()._tick(obs, idx)
