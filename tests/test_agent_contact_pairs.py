"""Development comparisons must preserve the complete common set of layouts."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from analyze_rua_contact_pairs import conditions, inputs, pair, CAMERAS  # noqa: E402


def protocol():
    return dict(
        engine="compat-6.0.1",
        profile="27b",
        seed=0,
        task="test",
        layouts=["l0", "l1"],
        tensor_placement={"cpu_blocks": 18},
        adapter="Left",
        development_ids=[],
        dependencies="original",
        sources={},
        env="arx_x5",
        control="joint",
    )


def initial():
    return dict(
        tick=0,
        saved=True,
        instruction="move them",
        state={"left": [1, 2, 3]},
        images={k: "same" for k in CAMERAS},
    )


class PairTests(unittest.TestCase):
    def test_conditions_require_scene_language_assets_and_split(self):
        first = protocol()
        second = dict(first, adapter="Right", development_ids=[0, 1])
        conditions(first, second, 2)
        for difference in (
            dict(layouts=["l1", "l0"]),
            dict(layouts=["l0", "l0"]),
            dict(seed=1),
            dict(profile="4b"),
            dict(development_ids=[0]),
            dict(dependencies="alternate"),
            dict(tensor_placement={"cpu_blocks": 14}),
            dict(env="other"),
            dict(control="new"),
            dict(task="unknown"),
        ):
            with self.subTest(case=difference), self.assertRaises(ValueError):
                conditions(first, dict(second, **difference), 2)
        with self.assertRaises(ValueError):
            inputs(initial(), dict(initial(), instruction="hold them"))

    def test_scene_comparison_does_not_assume_identical_rgb(self):
        a, b = initial(), initial()
        b["images"]["cam_head"] = "other"
        b["state"]["left"][1] = 2.25
        measure = inputs(a, b)
        self.assertEqual(measure["state_linf"], 0.25)
        self.assertEqual(set(measure["identical"]), CAMERAS - {"cam_head"})

    def test_cannot_silently_shorten_overlap_or_change_pixel_totals(self):
        records = [[initial()], [initial()]]
        runs = {
            "left": (protocol(), records, [dict(success=False), dict(success=True)]),
            "right": (
                dict(protocol(), development_ids=[0, 1]),
                records,
                [dict(success=True), dict(success=False)],
            ),
        }
        observations = {
            f"left/right/{i}": {
                k: dict(values=120, total=0, pixels_over_16=0) for k in CAMERAS
            }
            for i in (0, 1)
        }

        def collect(n=2):
            return pair(runs, "left", "right", n, observations, None)

        with self.assertRaises(ValueError):
            collect(1)
        result = collect()
        self.assertEqual(result["subset"]["ids"]["gained"], [0])
        self.assertEqual(result["subset"]["ids"]["lost"], [1])
        self.assertNotIn("mcnemar_two_sided", result["subset"])
        observations["left/right/1"]["cam_head"]["total"] = 1
        with self.assertRaises(AssertionError):
            collect()
