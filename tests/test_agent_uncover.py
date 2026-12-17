"""Release evidence must require a change, a matching control, and no retries."""

from copy import deepcopy
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts")]
from rua_uncover.proof import exposed, same_control  # noqa: E402


class Verification(unittest.TestCase):
    def test_require_both_surround_and_core(self):
        free = dict(core=0.96, surround=0.93)
        down = dict(core=0.53, surround=0.89)
        self.assertTrue(exposed([free, down, free]))
        for views in (
            [free, free, free],
            [free, down, down],
            [down, down, free],
            [free, dict(down, surround=0.2), free],
            [None, down, free],
            [free, down],
            [free, down, dict(free, core=float("nan"))],
        ):
            self.assertFalse(exposed(views))

    def test_require_original_control(self):
        source = dict(
            centre=[100, 110],
            xy=[0, -0.1],
            diameter=0.065,
            hue=3,
            area=800,
            box=[86, 95, 28, 30],
        )
        after = dict(source, hue=178)
        rim = dict(status="visible", pixels=820, median=[102, 110])
        self.assertTrue(same_control(source, after, rim))
        for key, value in (("xy", [0.009, -0.1]), ("hue", 120), ("diameter", 0.077)):
            self.assertFalse(same_control(source, dict(after, **{key: value}), rim))
        for key, value in (
            ("status", "hidden"),
            ("pixels", 190),
            ("median", [115, 100]),
        ):
            self.assertFalse(same_control(source, after, dict(rim, **{key: value})))

    def test_no_blind_repeat_or_transition(self):
        from verify_rua_uncover import evidence

        def step(event, phase):
            return dict(
                events=[dict(event=event)], saved=True, phase=phase, action={"a": [1]}
            )

        rows = [
            step("acknowledge", "above_button"),
            step("bottom", "lift_button"),
            step("released", "clear_button"),
        ]
        result = dict(selection="G", claim=False, detail={})
        self.assertEqual(evidence(rows, deepcopy(result))["detail"]["uncovered"], 0)
        with self.assertRaises(AssertionError):
            evidence(rows, dict(result, claim=True))
        for phase in ("press", "lower", "approach"):
            with self.assertRaises(AssertionError):
                evidence([*rows, step("arrive", phase)], deepcopy(result))
