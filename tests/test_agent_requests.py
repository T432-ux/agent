"""The external grader only accepts physically observed, ordered interventions."""

from copy import deepcopy
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from rua_requests.score import outcome  # noqa: E402


def fixture(right=False, press=True):
    # Reverse both simulator label orders. The evaluator has no access to the
    # controller's order, proxy contact estimates or declared end state.
    pads = [[0.14, 0, 0], [0.0, 0, 0], [-0.14, 0, 0]]
    initial = dict(
        objects=[[0.14, 0, 0.03], [-0.14, 0, 0.03]], pads=pads, down=False, up=True
    )
    steps = [(0, 1), (1, 0), (0, 2)] if right else [(1, 1), (0, 2), (1, 0)]
    result = [initial]
    for obj, pad in steps:
        held = deepcopy(result[-1])
        held["objects"][obj][2] += 0.050
        next_frame = deepcopy(result[-1])
        next_frame["objects"][obj][0] = pads[pad][0]
        result.extend([held, next_frame, next_frame, next_frame])
    clear = result[-1]
    if press:
        result.extend([dict(clear, down=True, up=False), clear])
    return result


class PhysicalTests(unittest.TestCase):
    def test_reversed_identity_and_explicit_steps(self):
        self.assertTrue(outcome(0, fixture())["physical"])
        self.assertTrue(outcome(0, fixture(right=True))["physical"])
        self.assertTrue(outcome(4, fixture(right=True))["physical"])
        self.assertFalse(outcome(4, fixture())["physical"])
        self.assertTrue(outcome(5, fixture(press=False))["physical"])
        self.assertTrue(outcome(2, fixture()[:5])["physical"])
        self.assertFalse(outcome(2, fixture(right=True)[:5])["physical"])
        self.assertTrue(outcome(8, fixture()[:1])["physical"])

    def test_no_false_passes_on_wrong_contacts(self):
        rows = fixture()
        for trace in (
            rows[:-1],
            rows[:-2],
            rows + rows[-2:],
            rows[:1] + rows[-3:],
            rows[:5] + [dict(rows[4], down=True, up=False), rows[4]] + rows[5:-2],
            rows[:1] + rows[2:],
            rows[:5] + rows[9:],
            rows[:3] + rows[5:],
        ):
            self.assertFalse(outcome(0, trace)["physical"])
        self.assertTrue(outcome(1, rows[:-2])["physical"])
        self.assertFalse(outcome(1, rows)["physical"])
        self.assertFalse(outcome(9, rows)["physical"])
