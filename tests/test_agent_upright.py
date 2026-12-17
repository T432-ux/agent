"""Constrain the alternate pick and keep evaluator-only matching explicit."""

from importlib.util import find_spec
from pathlib import Path
import sys
from types import SimpleNamespace as NS
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [
    str(ROOT / k)
    for k in ("scripts", "tests", "src", "scripts/rua_stream", "scripts/rua_transfer")
]
from rua_requests.AgentRequests.stimuli import CASES as EARLIER  # noqa: E402
from rua_upright.AgentUpright.stimuli import CASES  # noqa: E402
from rua_upright.protocol import design  # noqa: E402
from verify_rua_upright import audit_choices  # noqa: E402


def route(side="left", pick=0.08, place=0, point=(0.1, 0.2)):
    return NS(
        arm=NS(side=side),
        source=NS(),
        pick=NS(tilt=pick),
        place=NS(tilt=place, floor=0.767, xy=point),
        cost=1 if side == "left" else 2,
    )


@unittest.skipUnless(
    find_spec("numpy") and find_spec("cv2"), "Needs the local X5 client"
)
class GraspTests(unittest.TestCase):
    def setUp(self):
        from rua_upright.controller import choose

        self.choose = choose
        self.arms = [NS(side=s) for s in ("left", "right")]
        self.old = route()

    def test_vertical_preference_requires_alternate_preflight(self):
        other = route("right", 0, 0.08)

        def alternate(arms, source, dest):
            self.assertEqual(arms, self.arms[1:])
            self.assertIs(source, self.old.source)
            self.assertIs(dest, self.old.place)
            return other

        self.assertIs(self.choose(self.arms, self.old, planner=alternate), other)

    def test_no_change_to_vertical_or_one_arm(self):
        now = route(pick=0)
        self.assertIs(self.choose(self.arms, now, planner=self.fail), now)
        self.assertIs(self.choose(self.arms[:1], self.old, planner=self.fail), self.old)
        self.old.place = None
        self.assertIs(self.choose(self.arms, self.old, planner=self.fail), self.old)

    def test_unreachable_higher_tilt_or_changed_surface_cannot_replace(self):
        from rua_dojo.arm import Blocked

        def blocked(*a):
            raise Blocked("No reach")

        self.assertIs(self.choose(self.arms, self.old, planner=blocked), self.old)
        changed = route("right", 0)
        changed.place.floor += 0.005
        for bad in (
            route("right", 0, 0.12),
            route("right", 0.04, 0),
            route("right", 0, 0, (0.2, 0.1)),
            changed,
        ):
            self.assertIs(
                self.choose(self.arms, self.old, planner=lambda *a: bad), self.old
            )


class MatchTests(unittest.TestCase):
    def test_only_last_case_is_matched(self):
        self.assertEqual(CASES[6], EARLIER[6])
        self.assertFalse(set(CASES[:6]).intersection(EARLIER))
        self.assertEqual(
            design(7)["scoring"],
            [
                ["right", "final"],
                ["left-first", "none"],
                ["right-first", "final"],
                ["exchange", "none"],
                ["left", "none"],
                ["exchange", "final"],
                ["exchange", "final"],
            ],
        )
        with self.assertRaises(ValueError):
            design(6)

    def test_arm_and_selected_tilt_are_tied_to_binding(self):
        events = [
            dict(event="transfer"),
            dict(
                event="approach_choice",
                default="right",
                selected="left",
                initial=[0.08, 0],
                final=[0, 0.08],
            ),
            dict(event="bind", side="left", pick=dict(tilt=0), place=dict(tilt=0.08)),
        ]
        self.assertEqual(audit_choices([dict(events=events)]), 1)
        events[2]["side"] = "right"
        with self.assertRaises(AssertionError):
            audit_choices([dict(events=events)])
        with self.assertRaises(AssertionError):
            audit_choices([dict(events=events[2:])])
