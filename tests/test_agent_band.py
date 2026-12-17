"""Check optically grounded eligibility, pairing, off-target motion and delivery."""

from importlib.util import find_spec
from pathlib import Path
from types import SimpleNamespace as Obj
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))


@unittest.skipUnless(find_spec("mujoco"), "Separate simulation environment")
class BandTests(unittest.TestCase):
    def setUp(self):
        import run_rua_band

        self.api = run_rua_band

    def test_closed_surface_only(self):
        from rua_band.surfaces import low, coincide, rebound
        from servo import Refusal

        def patch(h=0.018, x=0.07, yaw=0.0, cut=False):
            return Obj(
                xy=(x, -0.210), width=0.030, length=0.080, top=h, yaw=yaw, clipped=cut
            )

        valid = patch()
        self.assertTrue(low(valid, 0))
        for bad in (patch(0.0164), patch(0.020), patch(x=0.405), patch(cut=True)):
            self.assertFalse(low(bad, 0))
        self.assertTrue(coincide(valid, patch(yaw=3.1416)))
        self.assertFalse(coincide(valid, patch(yaw=0.4)))
        self.assertFalse(coincide(valid, patch(x=0.075)))
        active = Obj(fine=valid, coarse=patch(x=0.069))
        self.assertIs(rebound(active, {"A": active}), active)
        for candidates in ({}, {"A": active, "B": active}):
            with self.assertRaises(Refusal):
                rebound(active, candidates)

    def test_cannot_use_new_part_as_a_destination_or_twice(self):
        from rua_band.motion import split_plan
        from servo import Refusal

        self.assertIsNone(split_plan(["IAB", "CB"], "D"))
        self.assertEqual(
            split_plan(["OA", "GDB", "CA"], "D"), (("OA",), "GDB", ("CA",))
        )
        for bad in (["GAD"], ["PD"], ["GDB", "GDA"], ["IAB", "GDC"], ["LDX"]):
            with self.assertRaises(Refusal):
                split_plan(bad, "D")

    def test_late_response_counts_and_fixed_delay(self):
        from rua_band.controller_impl import Delivery, TICKS, valid

        d = [1]
        with Delivery(lambda: d[0], 1) as pool:
            j = pool.submit(lambda: "XX")
            self.assertFalse(j.done())
            with self.assertRaises(ValueError):
                j.result()
            d[0] += TICKS
            self.assertTrue(j.done())
            self.assertEqual(j.result(), "XX")
        good = dict(
            request_sha256="x",
            text="A",
            sent=2,
            first=3,
            end=4,
            input_tokens=1,
            output_tokens=1,
        )
        self.assertEqual(valid(good, "x"), good)
        for bad in (
            dict(good, request_sha256="other"),
            dict(good, first=10),
            dict(good, output_tokens=0),
        ):
            with self.assertRaises(ValueError):
                valid(bad, "x")

    def test_order_and_loss_of_a_pair(self):
        batch = dict(rows=[{"key": i} for i in range(6)], effective=[1, 3])
        assignments = list(self.api.order(batch))
        self.assertEqual(
            [r["arm"] for r in assignments], ["desk", "extra", "extra", "desk"]
        )
        with self.assertRaises(ValueError):
            self.api.compare(batch, [dict(assignment=q) for q in assignments[1:]])

    def test_late_success_is_not_stable_and_stray_movement_is_not_success(self):
        states = [
            dict(poses={"cup_pos": [0, 0, 0], "brick_pos": [0, 0, 0]}, native=True)
            for _ in range(20)
        ]
        obj = dict(
            judge=states,
            controls=[None] * 19,
            public=dict(
                policy=dict(turns=[dict(moved=True, outcome=dict(status="verified"))]),
                views=[],
                requests=[],
            ),
        )

        def result():
            return self.api.score(obj, ["cup_1"])

        states[-1]["poses"]["cup_pos"][0] = 0.045
        self.assertTrue(result()["strict"])
        states[-2]["native"] = False
        self.assertTrue(result()["native"])
        self.assertFalse(result()["strict"])
        states[-2]["native"] = True
        states[12]["poses"]["brick_pos"][0] = 0.0151
        self.assertTrue(result()["wrong"])
        self.assertFalse(result()["strict"])
        states[-1]["native"] = False
        self.assertTrue(result()["false_confirmation"])
