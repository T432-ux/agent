"""A parked pose is a valid new observation, not a second relative offset."""

from importlib.util import find_spec
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [
    str(ROOT / p)
    for p in ("scripts", "src", "scripts/rua_transfer", "scripts/rua_stream")
]


@unittest.skipUnless(find_spec("mujoco"), "Use the simulation environment")
class ReentryTests(unittest.TestCase):
    def test_ordinary_view_and_repeated_view_for_both_sides(self):
        import numpy as np
        from rua_glide.route import aside
        from rua_reentry.controller import survey_target

        for sign in (-1, 1):
            arm = SimpleNamespace(base=np.array([sign * 0.3, 0, 0]), home=np.zeros(6))
            initial = aside(arm)
            self.assertTrue(
                np.array_equal(survey_target(arm, "park", initial), initial)
            )
            arm.home[0] = initial[0] * 0.9999
            self.assertGreater(abs(aside(arm)[0]), 2.2)
            for phase in ("park", "clear", "leave_button", "reveal"):
                got = survey_target(arm, phase, aside(arm))
                self.assertTrue(np.array_equal(got, arm.home))
                self.assertIsNot(got, arm.home)

    def test_only_the_calibrated_survey_may_be_reused(self):
        import numpy as np
        from rua_dojo.arm import Blocked
        from rua_glide.route import aside
        from rua_reentry.controller import survey_target

        arm = SimpleNamespace(base=np.array([-0.3, 0, 0]), home=np.zeros(6))
        arm.home = aside(arm)
        other = aside(arm)
        other[2] += 0.1
        with self.assertRaises(Blocked):
            survey_target(arm, "clear", other)
        with self.assertRaises(Blocked):
            survey_target(arm, "approach", aside(arm))
        arm.home[0] -= 0.2
        with self.assertRaises(Blocked):
            survey_target(arm, "park", aside(arm))


if __name__ == "__main__":
    unittest.main()
