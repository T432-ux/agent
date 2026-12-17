"""Contact margin depends on actual lateral error, not an evaluator flag."""

from pathlib import Path
import math
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from verify_rua_load import adjustment, confirm  # noqa:E402
from rua_dojo.catalog import roster  # noqa:E402
from rua_dojo.fetch_assets import prefixes  # noqa:E402


def adjusted(d=0.006):
    f = [d, 0.0, 0.941]
    marks = [
        dict(phase="turn", measured_m=f, target_m=[0.0, 0.0, 0.941]),
        dict(phase="adjust", target_m=[0.0, 0.0, 0.941]),
    ]
    return dict(
        public=dict(
            marks=marks,
            status="returned",
            check=dict(jaw_m=0.02, lateral_m=d, span_m=0.06),
            margin=min(math.radians(14), math.atan2(d, 0.03)),
        ),
        mode="feedback",
        controls=[dict(phase="turn", proprio=f + [0.0, 0.0, 1.0, 0.0, 0.02])],
    )


class Load(unittest.TestCase):
    def test_position_and_angular_bound(self):
        feature = dict(xy=[0.0, 0.0], length=0.06)
        self.assertAlmostEqual(adjustment(adjusted(0.012), feature)["degrees"], 14)
        self.assertAlmostEqual(adjustment(adjusted(), feature)["drift_mm"], 6)
        for k, x in (("lateral_m", 0.0), ("jaw_m", 0.03), ("span_m", 0.07)):
            with self.subTest(k=k), self.assertRaises(AssertionError):
                obj = adjusted()
                obj["public"]["check"][k] = x
                adjustment(obj, feature)
        with self.assertRaises(AssertionError):
            adjustment(adjusted(0.015), feature)

    def test_no_unmeasured_correction(self):
        turn = adjusted()
        turn["mode"] = "fixed"
        with self.assertRaises(AssertionError):
            adjustment(turn, dict(xy=[0, 0], length=0.06))

    def test_post_release_times(self):
        item = dict(
            public=dict(status="returned"),
            controls=[{}, {}],
            frames=[{}, {}, dict(reason="released", step=2, fingerprint="f" * 64)],
            visual=dict(reason="ambiguous"),
        )
        self.assertIn("missing", confirm(item, {}))
        item["frames"][-1]["step"] = 1
        with self.assertRaises(AssertionError):
            confirm(item, {})


class Inventory(unittest.TestCase):
    def test_official_schedule(self):
        code = "\n".join(
            [
                "DIMENSIONS="
                + repr(
                    {
                        "Generalization": [f"g{n}" for n in range(12)],
                        **{
                            f"group{k}": [f"t{k}_{n}" for n in range(7 + (k % 2))]
                            for k in range(4)
                        },
                    }
                ),
                "STANDALONE_EPISODES=50",
                "PAIRED_HALF_EPISODES=25",
                "EXPECTED_SEEDS=[0,1,2]",
                "raise Exception('never execute repository code')",
            ]
        )
        self.assertEqual(len(roster(code)["DIMENSIONS"]), 5)
        for text in (
            code.replace("=50", "=2"),
            code.replace("'g0'", "'g1'"),
            code.replace("=25", "=26"),
        ):
            with self.assertRaises(ValueError):
                roster(text)

    def test_optional_table_only_for_belt(self):
        layout = dict(
            Ground=dict(materials=dict(default="floor")),
            Room=dict(default="room"),
            Background=dict(category_name="sky"),
        )
        with self.assertRaises(ValueError):
            list(prefixes(layout))
        layout.update(Dynamic=dict(conveyor=[dict(category_idx=3)]))
        self.assertIn(
            "Assets/Object/RoboDojo/Dynamic/conveyor/00003/", list(prefixes(layout))
        )
        layout["Table"] = dict(default="surface")
        self.assertIn("Assets/Material/surface/", list(prefixes(layout)))
