"""Sensor-only policy. One client request issues at most one joint command."""

from XPolicyLab.policy.AgentRUA.model import Model as Base


class Model(Base):
    def _tick(self, obs, idx):
        if self.mode != "probe" and idx not in self.robots:
            import cv2
            from rua_layout.controller import Controller
            from rua_readback.occupants import review

            cv2.setNumThreads(1)

            folder = self.root / f"{self.count:03d}"
            folder.mkdir()
            self.robots[idx] = Controller(self.mode, folder, authorize=review)
            self.count += 1
        return super()._tick(obs, idx)
