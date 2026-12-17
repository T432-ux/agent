"""Prefer vertical initial contact without relaxing either leg's clearance checks."""

from rua_button_veto.controller import Controller as Parent
from rua_dojo.arm import Blocked
from rua_layout.controller import transfer


def choose(arms, original, *, planner=transfer):
    """Compare already feasible routes before approaching a loose piece."""
    if original.place is None or original.pick.tilt == 0:
        return original
    limit = max(original.pick.tilt, original.place.tilt)
    options = [original]
    for arm in arms:
        if arm.side == original.arm.side:
            continue
        try:
            other = planner([arm], original.source, original.place)
        except Blocked:
            continue
        if (
            other.pick.tilt == 0
            and other.place.tilt <= limit
            and other.place.floor == original.place.floor
            and other.place.xy == original.place.xy
        ):
            options.append(other)
    return min(options, key=lambda leg: (leg.pick.tilt, leg.cost))


class Controller(Parent):
    def arrange(self, obs, arms):
        plan = super().arrange(obs, arms)
        self.survey_arms = tuple(arms)
        return plan

    def relocate(self, obs, route, support=None):
        if self.choice == "G" and support is None and route.place is not None:
            old = route
            route = choose(self.survey_arms, old)
            self.mark(
                "approach_choice",
                default=old.arm.side,
                initial=[old.pick.tilt, old.place.tilt],
                selected=route.arm.side,
                final=[route.pick.tilt, route.place.tilt],
            )
        return (yield from super().relocate(obs, route, support))
