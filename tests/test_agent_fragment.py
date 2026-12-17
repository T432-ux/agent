"""Counterexamples to a three-view identity check. No policies or renderer required."""

from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from rua_fragment.evidence import reconcile  # noqa: E402


def marker(x, y, h):
    return dict(
        hue=h,
        xy=[x / 1000, y / 1000],
        box=[x, y, 30, 25],
        width=0.036,
        height=0.035,
        pixels=505,
    )


class FragmentTests(unittest.TestCase):
    def setUp(self):
        prior = {
            "A": marker(100, 160, 60),
            "B": marker(140, 250, 120),
            "C": marker(340, 190, 30),
        }
        self.fresh = {k: deepcopy(prior[v]) for k, v in zip("XYZ", "CAB", strict=True)}
        current = deepcopy(prior)
        current["A"].update(
            xy=[0.082, 0.169],
            box=[101, 165, 9, 14],
            width=0.014,
            height=0.017,
            pixels=71,
        )
        self.reply = dict(
            remembered=False,
            proposal=dict(operator="T", refs=["C", "B", "A"]),
            prior=prior,
            current=current,
            measurements=deepcopy(current),
        )

    def decide(self):
        return reconcile(self.reply, self.fresh)

    def test_unique_fragment_refs_do_not_require_stable_letters(self):
        orig = deepcopy(self.reply)
        self.assertEqual(self.decide(), {"A": self.reply["prior"]["A"]})
        self.assertEqual(self.reply, orig)

    def test_failed_on_actual_translation_even_inside_old_box(self):
        self.fresh["Y"]["xy"][0] += 0.006
        self.assertIsNone(self.decide())

    def test_changes_of_anchor_order_or_pose(self):
        self.fresh["Z"]["xy"][1] += 0.023
        self.assertIsNone(self.decide())

    def test_wrong_fragment_may_not_replace_a_full_object(self):
        self.reply["current"]["A"]["box"][1] += 23
        self.reply["measurements"] = deepcopy(self.reply["current"])
        self.assertIsNone(self.decide())

    def test_changing_size_or_color_blocks_dispatch(self):
        for field in ("width", "height", "hue"):
            p = self.fresh["Y"]
            x = p[field]
            p[field] = x * 1.35
            self.assertIsNone(self.decide())
            p[field] = x

    def test_no_confirmation_after_disappearance(self):
        del self.fresh["Y"]
        self.assertIsNone(self.decide())

    def test_same_colour_and_ambiguous_identity(self):
        self.fresh["Q"] = marker(102, 158, 59)
        self.assertIsNone(self.decide())

    def test_two_partial_measurements_cannot_be_fixed_at_once(self):
        self.reply["current"]["B"].update(
            xy=[0.120, 0.246],
            box=[142, 250, 9, 12],
            width=0.016,
            height=0.018,
            pixels=85,
        )
        self.reply["measurements"] = deepcopy(self.reply["current"])
        self.assertIsNone(self.decide())

    def test_no_repair_without_an_actual_selection(self):
        for p in (None, {"operator": "T", "refs": ["C", "B"]}):
            self.reply["proposal"] = p
            self.assertIsNone(self.decide())

    def test_ordinary_small_body_is_not_a_fragment(self):
        self.fresh["Y"] = deepcopy(self.reply["current"]["A"])
        self.assertIsNone(self.decide())

    def test_forged_or_already_recalled_measurements(self):
        self.reply["remembered"] = True
        self.assertIsNone(self.decide())
        self.reply["remembered"] = False
        self.reply["measurements"]["A"]["pixels"] += 2
        self.assertIsNone(self.decide())


if __name__ == "__main__":
    unittest.main()
