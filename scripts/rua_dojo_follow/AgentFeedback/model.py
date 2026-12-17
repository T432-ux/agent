"""Use the same simulated observation, action, reset, and transport contracts."""

from XPolicyLab.policy.AgentRUA.model import Model as Baseline


class Model(Baseline):
    def _tick(self, obs, idx):
        if self.mode != "probe" and idx not in self.robots:
            from rua_dojo_follow.agent import Controller

            folder = self.root / f"{self.count:03d}"
            folder.mkdir()
            self.robots[idx] = Controller(self.mode, folder)
            self.count += 1
        return super()._tick(obs, idx)
