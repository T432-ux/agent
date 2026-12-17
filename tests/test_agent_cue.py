"""Visual selection can veto an actuator but cannot grant a new movement."""

from importlib.util import find_spec
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import patch
import sys
import unittest

S = Path(__file__).resolve().parents[1] / "scripts"
sys.path[:0] = [
    str(S / p)
    for p in (
        "rua_affordance",
        "rua_rim",
        "rua_compact",
        "rua_stream",
        "rua_transfer",
        ".",
        "../src",
    )
]


@unittest.skipUnless(find_spec("mujoco"), "Separate simulation environment")
class CueTests(unittest.TestCase):
    def test_one_mover_and_no_preference_for_destination(self):
        from rua_cue.panel import subject, available

        self.assertEqual(subject("OA.IBC.CA"), "IBC")
        self.assertIsNone(subject("GAE.GDC"))
        self.assertIsNone(subject("OA.CA"))
        scene = Obj(
            items=dict(A=Obj(form="wide", width=0.12), B=Obj(form="pinch", width=0.02)),
            table=0.8,
        )
        self.assertEqual(available(scene, "RBA"), ("B",))
        with self.assertRaises(ValueError):
            available(scene, "RAB")

    def test_readonly_surfaces_never_gain_a_grasp(self):
        import numpy as np
        from rua_cue.panel import panels
        from catalog import Feature

        def patch_at(x, clipped=False):
            return Obj(
                xy=(x, 0.0),
                top=0.816,
                width=0.025,
                length=0.044,
                yaw=0.2,
                clipped=clipped,
            )

        f = Obj(
            step=13, rgb=np.zeros((500, 500, 3), dtype=np.uint8), fingerprint="match"
        )
        items = {
            "A": Feature("pinch", (0.02, 0), 0.84, 0.8, 0.042, 0.039, 0),
            "B": Feature("wide", (0.13, 0), 0.93, 0.8, 0.14, 0.092, 0),
        }
        s = Obj(step=13, items=items, table=0.8)
        surfaces = Obj(
            patches=dict(
                old=patch_at(0.02), clip=patch_at(-0.07, True), new=patch_at(-0.17)
            )
        )
        with (
            patch("rua_cue.panel.measure", return_value=surfaces),
            patch("rua_cue.panel.clear_arm", return_value=True),
            patch(
                "rua_cue.panel.pixel",
                side_effect=lambda f, p: (int(250 + p.xy[0] * 800), 250),
            ),
        ):
            meta, arms = panels(
                f, None, s, "LAB", "Move the thin one left of the tall one.", "test"
            )
            self.assertEqual(meta["enabled"], ["A"])
            self.assertEqual(list(meta["tags"]), list("ABC"))
            self.assertEqual(list(s.items), ["A", "B"])
            self.assertNotIn('"C"', arms["limited"]["grammar"])
            self.assertIn('"C"', arms["open"]["grammar"])
            self.assertEqual(
                len(
                    {
                        a["messages"][1]["content"][0]["image_url"]["url"]
                        for a in arms.values()
                    }
                ),
                1,
            )
            self.assertNotIn("LAB", str(arms["open"]["messages"][0]))
            f.step = 14
            with self.assertRaises(ValueError):
                panels(f, None, s, "LAB", "Anything", "test")

    def test_held_back_actions_lose_both_their_failures_and_their_successes(self):
        from rua_cue.suite import table, STYLES

        def example(i, right):
            t = dict(index=i, suite="opaque", language="Put this here", state=0)
            p = dict(
                instruction=t["language"], turns=[dict(code="GAB", tool="A", step=10)]
            )
            trace = dict(
                frames=[dict(fingerprint="image")],
                controls=[dict(step=j + 1) for j in range(10)],
            )
            return (t, (p, trace, None)), dict(
                t,
                moved=True,
                complete=right,
                native=right,
                wrong_motion=not right,
                false_confirmation=not right,
            )

        source, base = zip(example(7, True), example(11, False))
        shown = {
            k: dict(tags={"A": {}, "B": {}}, original=["A"], enabled=["A"])
            for k in ("000", "001")
        }
        records = [
            dict(id=k + m, name=k, mode=m, allowed=list("AB"))
            for k in shown
            for m in STYLES
        ]
        replies = {
            q["id"]: dict(
                request_sha256=q["id"],
                text=dict(limited="A", open="B", cancel="X")[q["mode"]],
            )
            for q in records
        }
        before = table(source, shown, records, replies, base)
        self.assertEqual(before["estimates"]["open"]["success"], 0)
        self.assertEqual(before["estimates"]["limited"]["wrong"], 1)
        self.assertEqual(before["estimates"]["open"]["wrong"], 0)
        self.assertEqual(before["counts"]["canceled_but_named"], [])
        replies["001open"]["text"] = "Z"
        with self.assertRaises(ValueError):
            table(source, shown, records, replies, base)
