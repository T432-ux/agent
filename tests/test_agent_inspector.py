"""Test blinding, paired denominators, review gating and elapsed control periods."""

import base64
from io import BytesIO
from itertools import product
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "src")] + [
    str(ROOT / "scripts" / ("rua_" + p))
    for p in (
        "unified",
        "affordance",
        "rim",
        "viewpoint",
        "compact",
        "stream",
        "transfer",
    )
]

from compare_rua_unified import paired_tasks, same_survey  # noqa:E402
from rua_inspector import experiment as exp  # noqa:E402
from rua_revisit import correction  # noqa:E402
from verify_rua_inspector import total, verdict  # noqa:E402
from verify_rua_revisit import flags, outcomes, waits  # noqa:E402


def png(color, size=448):
    f = BytesIO()
    Image.new("RGB", (size, size), color).save(f, "PNG")
    return f.getvalue()


class Inspector(unittest.TestCase):
    def test_no_decisions_or_labels(self):
        views = ["first", "start_side", "last", "end_side"]
        colors = ["red", "green", "blue", "yellow"]
        images = {k: png(c) for k, c in zip(views, colors, strict=True)}
        body, h = exp.packet("switch on the stove", images, "views", "test")
        images.update(task_id=0, native=True, previous="move cup", privileged="secret")
        self.assertEqual(
            (body, h), exp.packet("switch on the stove", images, "views", "test")
        )
        self.assertNotIn("secret", str(body))
        data = body["messages"][1]["content"][0]["image_url"]["url"].split(",")[1]
        with Image.open(BytesIO(base64.b64decode(data))) as im:
            self.assertEqual(im.size, (896, 896))
            for i, c in enumerate(colors):
                self.assertEqual(
                    im.getpixel((224 + i % 2 * 448, 224 + i // 2 * 448)),
                    Image.new("RGB", (1, 1), c).getpixel((0, 0)),
                )
        images.pop("end_side")
        with self.assertRaises(ValueError):
            exp.packet("check", images, "views", "test")
        images.pop("start_side")
        self.assertIsNone(exp.packet("check", images, "views", "test"))
        images["early"] = png("red", 64)
        images["late"] = images["last"]
        with self.assertRaises(ValueError):
            exp.packet("check", images, "motion", "test")

    def test_ticks_from_physical_motion(self):
        cs = (
            [dict(phase="settle")] * 10
            + [dict(phase="select")] * 3
            + [dict(phase="infer")] * 2
        )
        self.assertEqual(exp.ticks(dict(controls=cs)), {})
        cs.extend([dict(phase="lift")] * 10)
        t = exp.ticks(dict(controls=cs))
        self.assertEqual(
            [t[x] for x in ("first", "early", "late", "last")], [10, 19, 22, 25]
        )
        self.assertEqual(t["end_side"], 25)

    def test_veto_tradeoff_and_initial_control(self):
        row = dict(
            confirmed=True,
            native=True,
            initially=False,
            complete=True,
            wrong_motion=False,
        )
        no = dict(row, native=False, complete=False)
        items = [
            dict(ms=10, **verdict(k, v, False))
            for k, v in (("X", row), ("Y", row), ("N", no), ("Y", no))
        ]
        sums = total(items)
        self.assertEqual(
            [
                sums[k]
                for k in (
                    "eligible",
                    "retained",
                    "lost",
                    "local_error",
                    "caught",
                    "confirmed_error",
                )
            ],
            [2, 1, 1, 2, 1, 1],
        )
        start = verdict("Y", row, True)
        self.assertTrue(start["false_positive"])
        self.assertFalse(start["retained"] or start["claimed"] or start["local_error"])
        with self.assertRaises(AssertionError):
            verdict("maybe", no, False)

    def test_ambiguity_does_not_authorize_motion(self):
        for a, b in product("YNX", repeat=2):
            want = a + b in ("NN", "XN", "NX")
            self.assertEqual(correction.contradict(a, b), want)
            cases = exp.schedule([0, 1])
            answers = [
                dict(decision={"still": a, "views": b}.get(x["style"], "N"))
                for x in cases
            ]
            for actual in (True, False):
                rows = [dict(confirmed=c, native=actual) for c in (True, False)]
                self.assertEqual(
                    list(flags(rows, dict(cases=cases), answers)), [0] if want else []
                )
        with self.assertRaises(ValueError):
            correction.contradict("N", "no")
        with self.assertRaises(ValueError):
            correction.correct(
                "check",
                [dict(decision="N"), dict(decision="Y")],
                "4b",
                None,
                None,
                None,
            )

    def test_elapsed_wait_and_jaw_veto(self):
        holds = []
        reviews = []
        for n, k in ((50_000_001, 2), (49_999_999, 1)):
            q = dict(sent=11, end=n + 11)
            self.assertEqual(waits(q), k)
            self.assertEqual(correction.duration(q), k)
            reviews.append(dict(decision="N", answer=q))
        with patch.object(correction, "play", side_effect=AssertionError):
            log = correction.correct(
                "check",
                reviews,
                "4b",
                lambda: [0.0] * 8,
                None,
                lambda a, b: holds.append((a, b)),
            )
        self.assertEqual(log["status"], "closed_gripper")
        self.assertEqual(holds, [(correction.HOLD, "review")] * 3)
        self.assertEqual(correction.duration(None), 0)
        with self.assertRaises(ValueError):
            correction.duration(dict(sent=3, end=2))

    def test_unchanged_episodes_in_denominator(self):
        yes = dict(
            native=True,
            complete=True,
            false_confirmation=False,
            wrong_motion=False,
            motion=True,
        )
        no = dict(yes, native=False, complete=False, false_confirmation=True)
        rows = [yes, no, yes, no, yes]
        same = outcomes(rows, {})
        self.assertEqual(same["outcomes"]["native"]["right"], 3)
        changed = outcomes(rows, {0: no, 1: yes})
        self.assertEqual(changed["corrective_motion"], 2)
        t = changed["outcomes"]["complete"]
        self.assertEqual(t["n"], 5)
        self.assertEqual(t["counts"], dict(both=2, lost=1, gained=1, neither=1))

    def test_survey_difference_recorded_before_comparing(self):
        same = dict(survey=("rgbd-a", "a"))
        differs = dict(survey=("rgbd-b", "a"))
        a = {0: same, 1: same, 2: same}
        b = {0: same, 1: differs, 2: same}
        c = {0: same, 1: same, 2: dict(survey=("rgbd-a", "b"))}
        self.assertEqual(same_survey([a, b]), [0, 2])
        self.assertEqual(same_survey([a, b, c]), [0])
        with self.assertRaises(ValueError):
            same_survey([a, {1: same}])
        with self.assertRaises(ValueError):
            same_survey([a])

    def test_stratified_task_clusters(self):
        left = {("a", j, k): False for j in (0, 1) for k in range(5)}
        left["b", 0, 0] = True
        right = {k: k[0] == "a" and k[1] == 0 for k in left}
        t = paired_tasks(left, right, iterations=100)
        self.assertEqual(t, paired_tasks(left, right, iterations=100))
        self.assertEqual(
            [t[k] for k in ("tasks", "better", "worse", "unchanged")], [3, 1, 1, 1]
        )
        self.assertEqual(t["difference_pp"], 36.364)
        with self.assertRaises(ValueError):
            paired_tasks(left, {})
        with self.assertRaises(ValueError):
            paired_tasks({("a", 0, 1): 1}, {("a", 0, 1): True})
