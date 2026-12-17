"""Do not apply an outward survey offset twice after a pre-contact interruption."""

import numpy as np

from rua_dojo.arm import Blocked
from rua_glide.route import aside
from rua_turns.controller import Controller as Parent


def survey_target(arm, phase, requested):
    # The X5 pose solver uses a conservative 2.2 radian base joint envelope.
    # A new controller's measured home can already be the survey position.
    if abs(requested[0]) < 2.2:
        return requested
    nominal = aside(arm)
    offset = nominal[0] - arm.home[0]
    if (
        phase in ("park", "clear", "leave_button", "reveal")
        and np.array_equal(nominal, requested)
        and abs(arm.home[0] - offset) < 0.018
        and abs(arm.home[0]) < 2.2
    ):
        return arm.home.copy()
    raise Blocked("Base rotation outside the X5 planning envelope")


class Controller(Parent):
    def drive(self, obs, arm, phase, target, grip, **kwargs):
        return (
            yield from super().drive(
                obs, arm, phase, survey_target(arm, phase, target), grip, **kwargs
            )
        )
