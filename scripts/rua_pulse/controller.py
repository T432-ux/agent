"""Adapt contact depth using only the current episode's observations."""

from rua_dojo.arm import Blocked
from rua_tap.controller import Controller as Parent, CLEAR
from rua_tap.faces import observe
from rua_tap.menu import choose
from rua_pulse.review import check, screened
from rua_pulse.limits import bound, demand, sense, visible_release


class Controller(Parent):
    def __init__(self, *args, choose_controls=choose, review_scope=check, **kwargs):
        self.travel = {}
        super().__init__(
            *args, choose_controls=screened(choose_controls, review_scope), **kwargs
        )

    def stroke(self, obs, arm, cap, label, rep):
        self.phase = "press"
        history = self.travel.setdefault(label, [])
        limit = bound(history)
        trace = []
        z = self.height(arm, obs)
        wait = 0
        for _ in range(27):
            cmd = demand(z, limit, wait)
            obs = yield self.move(obs, arm, cap, cmd)
            measured = self.height(arm, obs)
            trace.append([cmd, measured])
            grip = obs["state"][arm.side + "_ee_joint_state"][0]
            if not 0 <= grip <= 1 or measured - z > 0.005:
                raise Blocked("Unexpected feedback during descent")
            settled, contact = sense(z, cmd, measured, limit)
            wait = wait + 1 if settled else 0
            z = measured
            if wait >= 2:
                break
        else:
            raise Blocked("Unable to locate a stable bottom")
        low = observe(obs["vision"]["cam_head"]["color"], cap)
        self.mark(
            "bottom",
            key=label,
            rep=rep,
            side=arm.side,
            path=trace,
            minimum=limit,
            contact=bool(contact),
            rim=low,
        )
        obs = yield from self.vertical(obs, arm, cap, "lift_button", CLEAR)
        top = self.height(arm, obs)
        high = observe(obs["vision"]["cam_head"]["color"], cap)
        restored = visible_release(low, high)
        self.mark(
            "released",
            key=label,
            rep=rep,
            side=arm.side,
            height=top,
            rim=high,
            visible=restored,
        )
        if z >= 0.056 or top - z < 0.008:
            raise Blocked("Insufficient vertical travel")
        if not contact or not restored:
            raise Blocked("Unconfirmed contact or release")
        history.append(z)
        return obs, True
