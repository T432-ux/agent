"""Text alone cannot authorize new motion or change a published task result."""

from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from rua_focus import reader as initial  # noqa:E402
from rua_scope.contract import packet, policy, mismatch  # noqa:E402
from rua_scope.reader import reader  # noqa:E402
from verify_rua_scope import merge  # noqa:E402


class Endpoint(unittest.TestCase):
    def test_no_scene_metadata_and_no_server_conflict(self):
        self.assertEqual(initial.PORT, 18763)
        self.assertNotEqual(initial.PORT, reader.PORT)
        p = packet("now use the dish", reader.ALIAS)
        self.assertEqual(len(p["messages"]), 2)
        self.assertEqual(
            p["messages"][-1], {"role": "user", "content": "now use the dish"}
        )
        self.assertNotIn("image_url", str(p))

    def test_last_choice_and_unverified_attempts(self):
        self.assertTrue(mismatch("BR", "S"))
        self.assertFalse(mismatch("BR", "R"))
        self.assertFalse(mismatch("RA", "B"))
        claim = dict(route="R", confirmed=True)
        self.assertEqual(policy(claim, "R", True), "keep")
        self.assertEqual(policy(claim, "P", None), "withdraw")
        self.assertEqual(policy(claim, "P", True), "revisit")
        self.assertEqual(policy(claim | dict(confirmed=False), "P", True), "keep")
        with self.assertRaises(ValueError):
            mismatch("R", "RR")

    def test_cannot_make_a_mismatched_success_count_without_a_saved_correction(self):
        a = dict(
            language="dish",
            route="B",
            confirmed=True,
            native=False,
            complete=False,
            wrong_motion=False,
            false_confirmation=True,
        )
        b = dict(
            language="tray",
            route="R",
            confirmed=True,
            native=True,
            complete=True,
            wrong_motion=False,
            false_confirmation=False,
        )
        out = merge([a, b], dict(dish="R", tray="B"), {})
        self.assertEqual(out["counts"], {"withdraw": 2})
        self.assertEqual(out["motions"], 0)
        self.assertEqual(out["outcomes"]["native"]["right"], 1)
        self.assertEqual(out["outcomes"]["complete"]["right"], 0)
        self.assertEqual(out["outcomes"]["false_confirmation"]["right"], 0)
        self.assertTrue(b["complete"])

    def test_branch_is_chosen_before_looking_at_true_or_false(self):
        row = dict(
            suite="example",
            state=2,
            index=42,
            language="tray",
            route="R",
            confirmed=True,
            native=False,
            complete=False,
            wrong_motion=False,
            false_confirmation=True,
        )
        trial = row | dict(
            motion=True, native=True, complete=True, false_confirmation=False
        )
        for branch in (
            trial,
            trial | dict(native=False, complete=False, wrong_motion=True),
        ):
            out = merge([row], dict(tray="B"), {"0": branch})
            self.assertEqual(out["counts"], {"revisit": 1})
            self.assertEqual(out["motions"], 1)
            self.assertEqual(
                out["outcomes"]["wrong_motion"]["right"], int(branch["wrong_motion"])
            )
            self.assertEqual(
                out["outcomes"]["complete"]["right"], int(branch["complete"])
            )
