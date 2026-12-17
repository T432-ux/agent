"""Use a narrow corroboration test on the frame at dispatch."""

from XPolicyLab.policy.AgentEdit.model import Model as Base


class Model(Base):
    def _tick(self, obs, idx):
        if self.mode != "probe" and idx not in self.robots:
            from rua_rebind.edit import Scheduler
            from rua_fragment.commit import Commit

            folder = self.root / f"{self.count:03d}"
            folder.mkdir()
            self.robots[idx] = Scheduler(
                self.mode, folder, self.reaction, self.display, commit=Commit
            )
            self.count += 1
        return super()._tick(obs, idx)
