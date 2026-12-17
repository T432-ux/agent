"""A remembered button never overrides missing or contradictory current evidence."""

from copy import deepcopy
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from rua_rebind.choice import Menu, Blocked, recall  # noqa:E402
from verify_rua_duplex import check_revision, check_commit  # noqa:E402

WORDS = "Stack from bottom to top in this order: blue, yellow, green."


def surfaces():
    return {
        key: dict(hue=h, xy=[x, 0.0], width=0.036, height=0.035)
        for key, h, x in [("D", 120, 0.18), ("A", 60, -0.14), ("J", 30, 0)]
    }


class RebindTests(unittest.TestCase):
    def setUp(self):
        self.prior = surfaces()
        self.partial = {k: v.copy() for k, v in self.prior.items() if k != "A"}
        self.partial["D"]["xy"] = [0.181, 0.001]
        self.buttons = {k: SimpleNamespace(**p) for k, p in self.prior.items()}

    def test_recall_only_with_consistent_anchors_and_missing_requested_item(self):
        self.assertTrue(recall(WORDS, self.prior, self.partial))
        self.assertFalse(recall(WORDS, self.prior, {}))
        self.assertFalse(recall("Lift blue.", self.prior, self.partial))
        self.assertFalse(recall("Lift red.", self.prior, self.partial))
        self.assertFalse(recall(WORDS, self.prior, self.prior))
        for change in [
            dict(height=0.06),
            dict(width=0.051),
            dict(xy=[0, 0.018]),
            dict(hue=15),
            dict(hue=120),
        ]:
            with self.subTest(change=change):
                seen = deepcopy(self.partial)
                seen["J"].update(change)
                self.assertFalse(recall(WORDS, self.prior, seen))

    def test_order_comes_from_a_choice_with_no_veto_fallback(self):
        menu = Menu.read(self.buttons, WORDS)
        self.assertEqual(menu.interpret("B", WORDS).refs, ("D", "J", "A"))
        for wrong in ("T", "H", "X", "U", "Z", "B T"):
            with self.assertRaises(Blocked):
                menu.interpret(wrong, WORDS)
        opposite = "从上到下叠放蓝色、黄色、绿色。"
        backwards = Menu.read(self.buttons, opposite)
        self.assertEqual(backwards.interpret("T", opposite).refs, ("A", "J", "D"))
        with self.assertRaises(Blocked):
            backwards.interpret("B", opposite)

    def test_conflicting_direction_is_never_resolved_by_the_guard(self):
        words = "从下到上，又从上到下，蓝色、黄色、绿色。"
        for letter in ("B", "T", "H", "U"):
            with self.assertRaises(Blocked):
                Menu.read(self.buttons, words).interpret(letter, words)

    def test_missing_duplicate_cancel_or_non_unique(self):
        for words in [
            "Stop. " + WORDS,
            "Stack red then blue.",
            "Stack green green.",
            "Lift blue or green.",
        ]:
            with self.subTest(words=words), self.assertRaises(Blocked):
                Menu.read(self.buttons, words).interpret("B", words)
        self.buttons["K"] = self.buttons["D"]
        with self.assertRaises(Blocked):
            Menu.read(self.buttons, "Hold blue.").interpret("H", "Hold blue.")

    def answer(self):
        return dict(
            words=WORDS,
            current=self.partial,
            prior=self.prior,
            remembered=True,
            measurements=self.prior,
            prior_photo="first",
            photo="change",
            proposal=dict(operator="T", refs=["D", "J", "A"]),
            reason=None,
        )

    def test_verify_initial_image_and_all_selections(self):
        reply = self.answer()
        call = [dict(text="B", output_tokens=1)]
        history = [dict(images=dict(cam_head="first"))]
        check_revision(dict(display="names"), history, reply, call)
        for bad in [
            dict(prior_photo="other"),
            dict(remembered=False),
            dict(measurements=self.partial),
            dict(proposal=dict(operator="T", refs=["A", "J", "D"])),
        ]:
            with self.assertRaises(AssertionError):
                check_revision(dict(display="names"), history, reply | bad, call)
        with self.assertRaises(AssertionError):
            check_revision(dict(display="current"), history, reply, call)

    def test_recalled_target_requires_fresh_unique_reobservation(self):
        reply = self.answer()
        latest = self.prior.copy()
        latest["K"] = latest.pop("A")
        data = [
            dict(
                tick=0,
                instruction=WORDS,
                started=0,
                decided=1,
                done=2,
                saved=True,
                events=[
                    dict(event="initial", tick=0, surfaces=latest),
                    dict(
                        event="rebound",
                        tick=0,
                        operation="T",
                        photo="change",
                        refs=["D", "J", "K"],
                    ),
                ],
            )
        ]
        self.assertTrue(check_commit(data, reply))
        for make_bad in ("missing", "moved", "ambiguous"):
            trial = deepcopy(data)
            obs = trial[0]["events"][0]["surfaces"]
            if make_bad == "missing":
                del obs["K"]
            elif make_bad == "moved":
                obs["K"]["xy"][1] += 0.022
            else:
                obs["Z"] = obs["K"]
            with self.assertRaises(AssertionError):
                check_commit(trial, reply)


if __name__ == "__main__":
    unittest.main()
