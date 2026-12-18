"""Keep the visual constraints, add bounded evidence gathering after withdrawal."""

from rua_anchor.controller import hold
from rua_button_veto.permission import restriction
from rua_dojo.arm import Blocked
from rua_glide.route import aside
from rua_guarded.controller import Controller as Guarded
from rua_layout import board
from rua_layout.controller import confirmation
from rua_pulse.limits import visible_release
from rua_spancheck import planner
from rua_surface.controller import frame
from rua_tap.controller import APERTURE, CLEAR, HIGH
from rua_tap.faces import observe
from rua_uncover.controller import patch
from rua_uncover.proof import exposed, same_control


class Confirmation:
    def acknowledge(self, obs, arms, seen, key, turn):
        if restriction(self.instruction) != "unchanged":
            raise Blocked("Confirmation not permitted")
        cap = board.button(frame(obs), seen.switches[key])
        arm, start = confirmation(arms, cap)
        side = arm.side
        self.mark("acknowledge", turn=turn, key=key, cap=cap.dump(), side=side)
        obs = yield from self.drive(obs, arm, "above_button", start, APERTURE, dwell=2)
        before = yield from self.vertical(obs, arm, cap, "over_button", CLEAR)
        self.sample(before)
        loaded, z, contact, low = yield from self.descend(before, arm, cap, key, turn)
        lifted = yield from self.vertical(loaded, arm, cap, "lift_button", CLEAR)
        high = observe(frame(lifted), cap)
        top = self.height(arm, lifted)
        views = [patch(v, side, cap, z) for v in (before, loaded, lifted)]
        direct = visible_release(low, high)
        self.mark(
            "released",
            key=key,
            rep=turn,
            side=side,
            height=top,
            rim=high,
            visible=direct,
            wrist=views,
            exposed=exposed(views),
        )
        if not contact or z >= 0.056 or top - z < 0.008:
            raise Blocked("Insufficient contact or vertical travel")
        obs = yield from self.vertical(lifted, arm, cap, "clear_button", HIGH)
        obs = yield from self.drive(obs, arm, "leave_button", aside(arm), 1.0, dwell=3)
        # The press is over. Only unchanged joint commands may follow while
        # testing release. Require the same contact witness, same rim criteria,
        # and two consecutive good frames when the first view was ambiguous.
        successive = 0
        for extra in range(5):
            self.sample(obs)
            now = board.button(frame(obs), cap)
            rim = observe(frame(obs), cap)
            if not same_control(cap.dump(), now.dump(), rim):
                raise Blocked("Control not restored after retreat")
            if not direct and not exposed(views):
                raise Blocked("No corroborating wrist exposure")
            confirmed = direct or visible_release(low, rim)
            successive = successive + 1 if confirmed else 0
            if successive >= (1 if extra == 0 else 2):
                self.travel[key].append(z)
                self.mark(
                    "button_returned",
                    turn=turn,
                    key=key,
                    cap=now.dump(),
                    rim=rim,
                    source="immediate" if direct else "wrist_and_retreat",
                    extra=extra,
                )
                return obs
            self.mark(
                "look_again",
                turn=turn,
                key=key,
                rim=rim,
                attempt=extra,
                matched=successive,
            )
            if extra < 4:
                self.phase = "observe_release"
                obs = yield hold(obs["state"])
        raise Blocked("Unconfirmed release after retreat")


class Controller(Confirmation, Guarded):
    def __init__(self, *args, read_request=planner.decide, **kwargs):
        super().__init__(*args, read_request=read_request, **kwargs)
